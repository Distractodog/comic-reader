import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as Bag
import unittest
from unittest import mock

from comichelper import store as st


class Tags:
    """Stands in for tags.TagList."""
    def __init__(self, *names, **also):
        self.names, self.also, self.tags = list(names), also, [Bag(name=n) for n in names]

    def find(self, word):
        word = self.also.get(word, word)
        return Bag(name=word) if word in self.names else None


def tag(name, sure=.5, why='', page=1):
    return {'name': name, 'sure': sure, 'why': why, 'page': page}


class StoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = self.open()

    def open(self):
        store = st.Store(self.root / 'data' / 'reading.db')
        self.addCleanup(store.close)
        return store

    def comic(self, name, data):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def test_key_follows_the_content(self):
        big = os.urandom(500_000)
        a = self.comic('a.cbz', big)
        key = self.store.key(a)
        copy = Path(shutil.copy(a, self.root / 'copy.cbz'))
        os.utime(copy, (1, 1))
        self.assertEqual(self.store.key(copy), key)
        moved = self.root / 'sub' / 'b.cbz'
        moved.parent.mkdir()
        os.rename(a, moved)
        self.assertEqual(self.store.key(moved), key)
        self.assertNotEqual(self.store.key(self.comic('end.cbz', big[:-1] + bytes([big[-1] ^ 1]))), key)      # same size and start
        self.assertNotEqual(self.store.key(self.comic('mid.cbz', big[:250_000] + b'!!!!' + big[250_004:])), key)
        moved.write_bytes(b'something else')
        self.assertNotEqual(self.store.key(moved), key)

    def test_remembered_without_opening(self):
        a = self.comic('a.cbz', b'x' * 1000)
        key = self.store.key(a)
        self.store.flush()
        os.rename(a, self.root / 'a {horror}.cbz')
        again = self.open()
        with mock.patch.object(st, '_fingerprint', side_effect=AssertionError):
            self.assertEqual(again.key(self.root / 'a {horror}.cbz'), key)

    def test_folder_of_pictures(self):
        for n in range(4):
            self.comic(f'f/{n}.jpg', bytes([n]) * 100)
        key = self.store.key(self.root / 'f')
        shutil.copytree(self.root / 'f', self.root / 'g')
        self.comic('g/Thumbs.db', b'junk')
        self.assertEqual(self.store.key(self.root / 'g'), key)
        self.comic('g/9.jpg', b'new')
        os.utime(self.root / 'g', (5, 5))
        self.assertNotEqual(self.store.key(self.root / 'g'), key)
        (self.root / 'empty').mkdir()
        with self.assertRaisesRegex(ValueError, 'no pictures'):
            self.store.key(self.root / 'empty')

    def test_online_only_is_never_opened(self):
        a = self.comic('a.cbz', b'x')
        with mock.patch.object(st, 'online', return_value=True), mock.patch('builtins.open', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, 'OneDrive'):
                self.store.key(a)
        with self.assertRaisesRegex(ValueError, 'moved or deleted'):
            self.store.key(self.root / 'gone.cbz')

    def test_save_and_reopen(self):
        self.assertEqual((self.store.status('k'), self.store.text('k'), self.store.seen('k')), ('', None, {}))
        self.store.save('k', 'T', ['one', '', 'thrée'], {'school uniform': .9})
        self.assertEqual(self.store.status('k'), 'read')
        self.store.set_tags('k', [tag('horror')], ['horror', 'school'])
        self.store.close()
        again = self.open()
        self.assertEqual((again.status('k'), again.text('k'), again.seen('k')), ('tagged', ['one', '', 'thrée'], {'school uniform': .9}))
        self.assertEqual(again.checked('k'), {'horror', 'school'})
        with self.assertRaises(ValueError):
            again.save('k', 'T', [], {})
        self.assertEqual(len(again.text('k')), 3)

    def test_own_decisions_survive(self):
        tags = Tags('horror', 'school', 'sad')
        self.store.save('k', 'T', ['x'], {})
        self.store.hand('k', 'sad', True)
        self.store.hand('k', 'horror', False)
        for _ in range(2):
            self.store.set_tags('k', [tag('horror', .9), tag('school', .6, 'line', 4)])
            self.assertEqual(self.store.tags('k', tags), [
                {'name': 'sad', 'sure': 1.0, 'why': '', 'page': None, 'hand': True},
                {'name': 'school', 'sure': .6, 'why': 'line', 'page': 4, 'hand': False}])
        self.store.hand('k', 'horror', None)
        self.assertEqual([t['name'] for t in self.store.tags('k', tags)], ['sad', 'horror', 'school'])

    def test_merged_tags_show_as_one(self):
        self.store.save('k', 'T', ['x'], {})
        self.store.set_tags('k', [tag('ghost', .5), tag('ghosts', .8), tag('dropped', .9)])
        apart, joined = Tags('ghost', 'ghosts'), Tags('ghost', ghosts='ghost')
        self.assertEqual([t['name'] for t in self.store.tags('k', apart)], ['ghosts', 'ghost'])
        self.assertEqual([(t['name'], t['sure']) for t in self.store.tags('k', joined)], [('ghost', .8)])
        self.store.hand('k', 'ghosts', True)
        self.store.hand('k', 'ghost', False)            # the latest decision counts
        self.assertEqual(self.store.tags('k', joined), [])

    def test_adding_new_tags(self):
        self.store.save('k', 'T', ['x'], {})
        self.store.set_tags('k', [tag('a')], ['a', 'b'])
        self.store.set_tags('k', [tag('c')], ['c'], add=True)
        self.assertEqual([t['name'] for t in self.store.tags('k', Tags('a', 'b', 'c'))], ['a', 'c'])
        self.assertEqual(self.store.checked('k'), {'a', 'b', 'c'})
        self.store.tag_again(['k'])
        self.assertEqual((self.store.status('k'), len(self.store.tags('k', Tags('a', 'c')))), ('read', 2))

    def test_known(self):
        a, b, c = (Bag(path=self.comic(f'{n}.cbz', n.encode() * 50)) for n in 'abc')
        key = self.store.key(a.path)
        self.store.save(key, 'A', ['x'], {})
        self.store.set_tags(key, [tag('low', .3), tag('high', .9)])
        self.store.hand(self.store.key(b.path), 'low', True)
        gone = Bag(path=self.root / 'gone.cbz')
        with mock.patch.object(st, '_fingerprint', side_effect=AssertionError):
            self.assertEqual(self.store.known([a, b, c, gone], Tags('low', 'high')), {
                a.path: ('tagged', ('high', 'low')), b.path: ('', ('low',)), c.path: ('', ()), gone.path: ('', ())})

    def test_find_text(self):
        self.store.save('a', 'A', ['HELLO\nThe GHOSTS of a high-school!', 'education', '100% É_x'], {})
        self.store.save('b', 'B', ['a ghost', '私は学校に行く'], {})
        find = lambda word, keys=None: [(f['key'], f['page'], f['line']) for f in self.store.find_text(word, keys)]
        self.assertEqual(find('ghost'), [('a', 1, 'The GHOSTS of a high-school!'), ('b', 1, 'a ghost')])
        self.assertEqual(find('ghost', ['b']), [('b', 1, 'a ghost')])
        self.assertEqual(find('ghost', []), [])
        self.assertEqual(len(find('High School')), 1)
        self.assertEqual(find('cat'), [])
        self.assertEqual(len(find('é_X')), 1)
        self.assertEqual(len(find('学校')), 1)
        self.assertEqual(find('%'), [])

    def test_damaged_file_is_set_aside(self):
        self.store.save('k', 'T', ['some words ' * 500] * 40, {})
        self.store.close()
        file = self.store.file
        whole = file.read_bytes()
        for bad in (b'\0' * len(whole), whole[:len(whole) // 2], whole[:8192] + b'\xff' * (len(whole) - 8192)):
            file.write_bytes(bad)
            store = self.open()
            self.assertIn('damaged', store.problem)
            self.assertEqual(store.status('k'), '')
            store.save('n', 'T', ['x'], {})
            store.close()
            aside = [p for p in file.parent.iterdir() if ' damaged ' in p.name]
            self.assertEqual([p.read_bytes() for p in aside], [bad])
            aside[0].unlink()

    def test_newer_or_busy_file_is_left_alone(self):
        self.store.close()
        db = sqlite3.connect(self.store.file)
        db.execute('PRAGMA user_version = 99')
        db.close()
        before = self.store.file.read_bytes()
        with self.assertRaisesRegex(ValueError, 'newer'):
            self.open()
        self.assertEqual(self.store.file.read_bytes(), before)
        with mock.patch.object(st.sqlite3, 'connect', side_effect=sqlite3.OperationalError('unable to open database file')):
            with self.assertRaisesRegex(ValueError, 'could not be used'):
                self.open()
        self.assertEqual(len(list(self.store.file.parent.iterdir())), 1)

    def test_failed_save_keeps_the_old_text(self):
        self.store.save('k', 'T', ['old'], {})
        with self.assertRaises(ValueError):
            self.store.save('k', 'T', ['new', object()], {})
        self.assertEqual(self.store.text('k'), ['old'])

    def test_threads_and_backup(self):
        errors, stop = [], threading.Event()

        def read():
            while not stop.is_set():
                try:
                    self.store.known([], Tags('a'))
                    self.store.find_text('word')
                    self.assertIn(len(self.store.text('k') or 'x' * 5), (5,))
                except Exception as error:
                    errors.append(error)
        threads = [threading.Thread(target=read) for _ in range(6)]
        [t.start() for t in threads]
        for n in range(60):
            self.store.save('k', 'T', [f'word {n}'] * 5, {})
            if n % 20 == 10:
                self.store.backup(self.root / 'copies' / 'c.db')
        stop.set()
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        copy = st.Store(self.root / 'copies' / 'c.db')
        self.addCleanup(copy.close)
        self.assertEqual(copy.text('k'), ['word 50'] * 5)
        self.assertEqual([p.name for p in (self.root / 'copies').iterdir()], ['c.db'])
        with self.assertRaises(ValueError):
            self.store.backup(self.store.file)

    def test_killed_while_writing(self):
        file = self.root / 'killed.db'
        code = ('import sys; from comichelper.store import Store; s = Store(sys.argv[1]); n = 0\n'
                'while True: n += 1; s.save("k", "T", [f"{n} " * 3000] * 30, {}); print(n, flush=True)')
        for _ in range(3):
            run = subprocess.Popen([sys.executable, '-c', code, str(file)], stdout=subprocess.PIPE, cwd=Path(__file__).parents[1])
            for _ in range(3):
                run.stdout.readline()
            time.sleep(.013)
            run.kill()
            said = int((run.stdout.read().split() or [3])[-1])
            run.wait()
            run.stdout.close()
            store = st.Store(file)
            pages = store.text('k')
            store.close()
            self.assertEqual((store.problem, len(pages), len(set(pages))), ('', 30, 1))
            self.assertGreaterEqual(int(pages[0].split()[0]), said)


class CrashTest(unittest.TestCase):
    setUp, open = StoreTest.setUp, StoreTest.open

    def test_file_is_known_after_a_crash(self):
        path = self.root / 'a.cbz'
        path.write_bytes(b'x' * 5000)
        self.store.save(self.store.key(path), 'A', ['hello'], {})
        again = self.open()              # the first one never got to tidy up
        self.assertEqual(again.known([Bag(path=path)], Tags())[path][0], 'read')


if __name__ == '__main__':
    unittest.main()
