import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace as Bag
import unittest
from unittest import mock

from PIL import Image

import comichelper
from comichelper import job as jobs, library as lib, store as st


class Tags:
    """Stands in for tags.TagList."""
    def __init__(self, *names):
        self.also, self.suggestions = {}, []
        self.set(*names)

    def set(self, *names, **also):
        self.tags, self.also = [Bag(name=n) for n in names], also

    def find(self, word):
        word = self.also.get(word, word)
        return next((t for t in self.tags if t.name == word), None)

    def suggest(self, word, title):
        self.suggestions.append((word, title))


class Fakes:
    """Stands in for reader.py, story.py and names.py. A comic is a text file with one page per line."""
    def __init__(self):
        self.read, self.asked, self.looked = [], [], []
        self.on_page = self.on_tag = lambda *a: None
        fakes = self
        reader, story, names = ModuleType('reader'), ModuleType('story'), ModuleType('names')

        def pages(path):
            for n, line in enumerate(Path(path).read_text(encoding='utf-8').splitlines(), 1):
                image = Image.new('RGB', (20, 30), (n % 256, 0, 0))
                image.info['text'] = line
                yield n, image

        class Reader:
            def read(self, image):
                fakes.on_page(image.info['text'])
                fakes.read.append(image.info['text'])
                return image.info['text']

        class Pictures:
            def tags(self, image):
                fakes.looked.append(image.getpixel((0, 0))[0])
                return {'school uniform': .5, f'only {len(fakes.looked)}': .5}

        class Stopped(Exception):
            pass

        def look(kind):
            def ask(title, pages, seen, tags, stopped):
                fakes.on_tag(title)
                if stopped():
                    raise Stopped
                fakes.asked.append((kind, title, [t.name for t in tags]))
                return {'tags': [{'name': t.name, 'sure': .7, 'why': pages[0], 'page': 1} for t in tags], 'suggested': ['pirates']}
            return ask
        reader.pages, reader.Reader, reader.Pictures = pages, Reader, Pictures
        reader.ready = lambda: {'text': True, 'pictures': True, 'missing': []}
        story.tag_comic, story.check_tags, story.Stopped = look('all'), look('new'), Stopped
        names.strip = lambda name: name.split(' {')[0]
        self.modules = {'reader': reader, 'story': story, 'names': names}

    def install(self, case):
        for name, module in self.modules.items():
            for patch in (mock.patch.dict(sys.modules, {f'comichelper.{name}': module}), mock.patch.object(comichelper, name, module, create=True)):
                patch.start()
                case.addCleanup(patch.stop)


def comic(root, name, pages=3, where='f', known=True):
    path = root / where / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text('\n'.join(f'{name} page {n}' for n in range(1, pages + 1)), encoding='utf-8')
    return lib.Item(path, path.parent, where, name, pages=pages if known else None)


class JobTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.fakes = Fakes()
        self.fakes.install(self)
        self.store = st.Store(self.root / 'reading.db')
        self.addCleanup(self.store.close)
        self.tags = Tags('horror', 'school')
        self.job = jobs.Job(self.store, self.tags)

    def run_job(self, items, **more):
        self.job.start(items, **more)
        self.wait()
        return self.job.state()

    def wait(self):
        until = time.time() + 10
        while self.job.running and time.time() < until:
            time.sleep(.002)
        self.assertFalse(self.job.running)

    def names(self, item):
        return [t['name'] for t in self.store.tags(self.store.key(item.path), self.tags)]

    def test_reads_and_tags(self):
        items = [comic(self.root, 'One {old tag}.cbz', 12), comic(self.root, 'Two.cbz', where='g'), comic(self.root, '012.cbz', where='g')]
        state = self.run_job(items)
        self.assertEqual(state, {'running': False, 'done': 3, 'total': 3, 'now': '', 'left_minutes': None, 'failed': [], 'error': '',
                                 'folders': [{'where': 'f', 'done': 1, 'total': 1}, {'where': 'g', 'done': 2, 'total': 2}]})
        key = self.store.key(items[0].path)
        self.assertEqual(len(self.store.text(key)), 12)
        self.assertEqual(self.store.seen(key), {'school uniform': .5})
        self.assertEqual(self.names(items[0]), ['horror', 'school'])
        self.assertEqual([a[1] for a in self.fakes.asked], ['One', 'Two', 'g 012'])
        self.assertEqual(self.tags.suggestions[0], ('pirates', 'One'))
        self.assertEqual(len(self.fakes.looked[:8]), 8)
        self.assertNotIn(1, self.fakes.looked[:8])
        self.assertNotIn(12, self.fakes.looked[:8])
        self.fakes.read.clear()
        self.assertEqual(self.run_job(items)['done'], 3)
        self.assertEqual(self.fakes.read, [])
        self.assertEqual(len(self.fakes.asked), 3)

    def test_sample(self):
        for total, count in ((1, 1), (3, 3), (6, 4), (30, 8), (400, 8)):
            sample = jobs._Sample()
            for n in range(1, total + 1):
                sample.add(n, Image.new('RGB', (10, 10), (n // 256, n % 256, 0)))
                self.assertLessEqual(len(sample.kept), 24)
            got = [i.getpixel((0, 0))[0] * 256 + i.getpixel((0, 0))[1] for i in sample.pick(total)]
            self.assertEqual((len(got), len(set(got))), (count, count))
            if total > 5:
                self.assertTrue(1 < got[0] and got[-1] < total)
            if total >= 30:
                self.assertTrue(got[0] < total * .2 and got[-1] > total * .8, got)

    def test_combine(self):
        self.assertEqual(jobs.combine([{'a': .4, 'b': .5, 'c': .9}, {'a': .6}]), {'a': .6, 'c': .9})

    def test_stop_and_resume(self):
        items = [comic(self.root, f'{n}x.cbz') for n in range(4)]

        def stop(text):
            self.job.stop = text == '2x.cbz page 2'
        self.fakes.on_page = stop
        state = self.run_job(items)
        self.assertEqual((state['done'], state['error'], state['failed']), (2, '', []))
        self.assertEqual(self.fakes.read[-1], '2x.cbz page 2')
        self.fakes.read.clear()
        self.fakes.on_page = lambda text: None
        state = self.run_job(items)
        self.assertEqual((state['done'], state['folders']), (4, [{'where': 'f', 'done': 4, 'total': 4}]))
        self.assertEqual({t[:2] for t in self.fakes.read}, {'2x', '3x'})

    def test_stop_while_tagging_keeps_the_text(self):
        items = [comic(self.root, 'a.cbz')]
        self.fakes.on_tag = lambda title: setattr(self.job, 'stop', True)
        state = self.run_job(items)
        self.assertEqual((state['done'], state['failed']), (0, []))
        self.assertEqual(self.store.status(self.store.key(items[0].path)), 'read')
        self.fakes.on_tag = lambda title: None
        self.fakes.read.clear()
        self.assertEqual(self.run_job(items)['done'], 1)
        self.assertEqual(self.fakes.read, [])

    def test_crash_between_reading_and_tagging(self):
        items = [comic(self.root, 'a.cbz'), comic(self.root, 'b.cbz')]
        self.store.close()
        code = '''import os, sys, time
from pathlib import Path
from tests.test_job import *
class Case:
    def addCleanup(self, *a): pass
fakes = Fakes(); fakes.install(Case())
fakes.on_tag = lambda title: title == "b" and os._exit(7)
root = Path(sys.argv[1])
job = jobs.Job(st.Store(root / "reading.db"), Tags("horror", "school"))
job.start([comic(root, "a.cbz"), comic(root, "b.cbz")])
time.sleep(20)'''
        done = subprocess.run([sys.executable, '-c', code, str(self.root)], cwd=Path(__file__).parents[1], timeout=30)
        self.assertEqual(done.returncode, 7)
        self.store = self.job.store = st.Store(self.root / 'reading.db')
        self.addCleanup(self.store.close)
        self.assertEqual([self.store.status(self.store.key(i.path)) for i in items], ['tagged', 'read'])
        self.assertEqual(self.run_job(items)['done'], 2)
        self.assertEqual((self.fakes.read, self.fakes.asked), ([], [('all', 'b', ['horror', 'school'])]))

    def test_moved_renamed_and_copied(self):
        a, b = comic(self.root, 'a.cbz'), comic(self.root, 'b.cbz')
        self.run_job([a, b])
        (self.root / 'new').mkdir()
        a.path = a.path.rename(self.root / 'new' / 'a {horror}.cbz')
        a.folder = a.path.parent
        twin = comic(self.root, 'b.cbz', where='twin')
        self.fakes.read.clear()
        state = self.run_job([a, b, twin])
        self.assertEqual((state['done'], state['total'], self.fakes.read), (3, 3, []))

    def test_same_comic_twice_is_read_once(self):
        state = self.run_job([comic(self.root, 'a.cbz'), comic(self.root, 'a.cbz', where='g')])
        self.assertEqual((state['done'], len(self.fakes.read)), (2, 3))

    def test_retag(self):
        items = [comic(self.root, 'a.cbz'), comic(self.root, 'b.cbz')]
        self.run_job(items)
        key = self.store.key(items[0].path)
        self.store.hand(key, 'horror', False)
        self.store.hand(key, 'sad', True)
        self.tags.set('horror', 'school', 'sad', 'war')
        self.fakes.read.clear(), self.fakes.asked.clear()
        unread = comic(self.root, 'c.cbz')
        state = self.run_job(items + [unread], retag=True)
        self.assertEqual((state['done'], state['total'], self.fakes.read), (2, 2, []))
        self.assertEqual(self.fakes.asked, [('new', 'a', ['sad', 'war']), ('new', 'b', ['sad', 'war'])])
        self.assertEqual(self.names(items[0]), ['sad', 'school', 'war'])
        self.fakes.asked.clear()
        self.fakes.on_tag = lambda title: setattr(self.job, 'stop', title == 'b')
        self.run_job(items, retag=True)                       # nothing new, so everything is looked at afresh
        self.assertEqual(self.fakes.asked, [('all', 'a', ['horror', 'school', 'sad', 'war'])])
        self.assertEqual(self.names(items[0]), ['sad', 'school', 'war'])
        self.fakes.on_tag = lambda title: None
        self.run_job(items)                                   # and Read finishes what was stopped
        self.assertEqual([a[:2] for a in self.fakes.asked], [('all', 'a'), ('all', 'b')])

    def test_merged_tag_is_not_new(self):
        items = [comic(self.root, 'a.cbz')]
        self.run_job(items)
        self.tags.set('scary', school='scary', horror='scary')
        self.fakes.asked.clear()
        self.run_job(items)
        self.assertEqual((self.fakes.asked, self.names(items[0])), ([], ['scary']))

    def test_no_tags_yet(self):
        items = [comic(self.root, 'a.cbz')]
        self.tags.set()
        for _ in range(2):
            self.assertEqual(self.run_job(items)['done'], 1)
            self.assertEqual((self.store.status(self.store.key(items[0].path)), len(self.fakes.read), self.fakes.asked), ('read', 3, []))
        with self.assertRaisesRegex(ValueError, 'tags'):
            self.job.start(items, retag=True)
        self.tags.set('horror')
        self.run_job(items)
        self.assertEqual((len(self.fakes.read), self.names(items[0])), (3, ['horror']))

    def test_bad_comics_are_skipped_and_tried_again(self):
        items = [comic(self.root, f'{n}x.cbz') for n in range(6)]

        def fail(text):
            if text[0] in '0123':
                raise OSError('broken data stream')
        self.fakes.on_page = fail
        gone = comic(self.root, 'gone.cbz')
        gone.path.unlink()
        state = self.run_job(items + [gone])
        self.assertEqual((state['done'], len(state['failed']), state['error']), (2, 5, ''))
        self.assertEqual(state['failed'][1], {'name': '0x.cbz', 'why': 'The file could not be read, it may be damaged'})
        self.fakes.on_page = lambda text: None
        self.assertEqual(self.run_job(items)['done'], 6)

    def test_same_reason_three_times_stops(self):
        items = [comic(self.root, f'{n}x.cbz') for n in range(6)]
        self.fakes.on_tag = mock.Mock(side_effect=ConnectionRefusedError)
        state = self.run_job(items)
        self.assertEqual((state['done'], len(state['failed'])), (0, 3))
        self.assertTrue(state['error'].startswith('The small AI did not answer. This stopped 3 comics in a row'))
        self.fakes.on_tag = lambda title: None
        self.fakes.on_page = mock.Mock(side_effect=OSError(errno.ENOSPC, 'x'))
        self.assertIn('disk is full', self.run_job(items)['error'])
        self.fakes.on_page = lambda text: None
        state = self.run_job(items)
        self.assertEqual((state['done'], state['error'], state['failed']), (6, '', []))

    def test_missing_drive_and_missing_parts(self):
        items = [comic(self.root, f'{n}x.cbz') for n in range(6)]
        self.fakes.modules['reader'].ready = lambda: {'text': False, 'pictures': True, 'missing': ['the page reader']}
        self.assertEqual(self.run_job(items)['error'], 'Reading is not set up yet, still missing: the page reader')
        os.rename(self.root / 'f', self.root / 'elsewhere')
        state = self.run_job(items)
        self.assertIn('could not be found', state['error'])
        self.assertEqual(len(state['failed']), 3)

    def test_online_only_is_not_read(self):
        items = [comic(self.root, 'a.cbz')]
        self.store.key(items[0].path)
        with mock.patch.object(jobs, 'online', return_value=True):
            self.assertIn('OneDrive', self.run_job(items)['failed'][0]['why'])
        self.assertEqual(self.fakes.read, [])

    def test_running_and_time_left(self):
        go, seen = threading.Event(), []
        items = [comic(self.root, f'{n}x.cbz', 10, known=n % 2) for n in range(5)]

        def page(text):
            seen.append(self.job.state()['left_minutes'])
            if text == '3x.cbz page 1':
                go.wait(5)
        self.fakes.on_page = page
        self.job.start(items)
        with self.assertRaisesRegex(ValueError, 'already'):
            self.job.start(items)
        go.set()
        self.wait()
        self.assertEqual(seen[:20], [None] * 20)
        self.assertEqual(seen[-1], 1)
        with self.assertRaises(ValueError):
            self.job.start([])

    def test_asked_for_one_by_one(self):
        sent, items = [], [comic(self.root, f'{n}.cbz') for n in range(4)]
        self.job.each = lambda: sent.append(len(self.fakes.asked)) or ''
        wanted = comic(self.root, 'Wanted.cbz')

        def page(text):
            if text == '0.cbz page 1':
                self.job.ask([('w', wanted), ('3', items[3])])
                self.job.ask([('w', wanted)])                       # twice changes nothing
                self.assertEqual(self.job.asked_state()['w'], {'state': 'waiting'})
            if text == 'Wanted.cbz page 2':
                self.assertEqual(self.job.asked_state()['w'], {'state': 'reading', 'page': 2})
        self.fakes.on_page = page
        state = self.run_job(items)
        self.assertEqual([a[1] for a in self.fakes.asked], ['f 0', 'Wanted', 'f 3', 'f 1', 'f 2'])      # before the rest
        self.assertEqual((state['done'], state['total'], state['error']), (6, 6, ''))
        self.assertEqual(sent[:5], [1, 2, 3, 4, 5])                 # handed over after every comic
        self.assertEqual(self.job.asked_state()['w'], {'state': 'done', 'tags': ['horror', 'school'], 'unsent': ''})
        self.fakes.read.clear()
        self.job.ask([('w', wanted)])                               # again: tagged afresh, not read again
        self.wait()
        self.assertEqual((self.fakes.read, self.fakes.asked[-1][:2]), ([], ('all', 'Wanted')))

    def test_asked_for_and_not_possible(self):
        self.job.ask([('gone', lib.Item(self.root / 'f' / 'x.cbz', self.root, 'f', 'x', pages=3)), ('ok', comic(self.root, 'ok.cbz'))])
        self.wait()
        now = self.job.asked_state()
        self.assertEqual((now['gone']['state'], now['ok']['state']), ('failed', 'done'))
        self.assertTrue(now['gone']['why'])
        self.fakes.on_page = lambda text: self.job.halt()
        self.job.ask([('a', comic(self.root, 'a.cbz')), ('b', comic(self.root, 'b.cbz'))])
        self.wait()
        self.assertEqual({self.job.asked_state()[n]['why'] for n in 'ab'}, {'It was stopped'})
        sys.modules['comichelper.reader'].ready = lambda: {'text': False, 'pictures': True, 'missing': ['text reader']}
        self.job.ask([('c', comic(self.root, 'c.cbz')), ('d', comic(self.root, 'd.cbz'))])
        self.wait()
        self.assertTrue(all('text reader' in self.job.asked_state()[n]['why'] for n in 'cd'))
        self.tags.set()
        with self.assertRaisesRegex(ValueError, 'tags'):
            self.job.ask([('ok', comic(self.root, 'ok.cbz'))])

    def test_time_left_goes_by_pages(self):
        self.job.running = True
        self.job.todo = {'a': ({'read', 'tag'}, 100), 'b': ({'tag'}, 50)}
        self.job.spent = {'read': [300, 30, 1], 'tag': [60, 60, 2]}       # 10 and 1 seconds a page
        self.assertEqual(self.job.state()['left_minutes'], 20)             # 1000 + 150 seconds
        self.job.spent['tag'][2] = 1
        self.assertIsNone(self.job.state()['left_minutes'])

    def test_keeps_windows_awake(self):
        with mock.patch.object(jobs, '_awake') as awake:
            self.fakes.on_page = mock.Mock(side_effect=RuntimeError)
            self.run_job([comic(self.root, 'a.cbz')])
        self.assertEqual([c.args for c in awake.call_args_list], [(True,), (False,)])


if __name__ == '__main__':
    unittest.main()
