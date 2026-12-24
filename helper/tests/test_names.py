import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from comichelper import library as lib, names


class NamesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / 'Main'
        self.root.mkdir()
        self.file = Path(folder.name).resolve() / 'names.json'
        self.names = names.Names(self.file)

    def comic(self, name, text='x'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def pictures(self, name):
        for n in range(3):
            self.comic(f'{name}/{n}.jpg')
        return self.root / name

    def here(self):
        return sorted(p.name for p in self.root.iterdir())

    def put(self, path, *tags):
        return self.names.apply(self.names.plan([(path, list(tags))]))

    def test_put_replace_remove_undo(self):
        path = self.comic('Dr. Owl v1.5.cbz')
        self.assertEqual(self.names.plan([(path, ['horror', 'school'])]),
                         [{'path': str(path), 'old': 'Dr. Owl v1.5.cbz', 'new': 'Dr. Owl v1.5 {horror, school}.cbz', 'left_out': []}])
        self.assertEqual(self.put(path, 'horror', 'school'), {'renamed': 1, 'failed': []})
        path = self.root / 'Dr. Owl v1.5 {horror, school}.cbz'
        self.assertEqual(self.names.plan([(path, ['school', 'horror'])]), [])
        self.put(path, 'space')
        self.assertEqual(self.here(), ['Dr. Owl v1.5 {space}.cbz'])
        self.put(self.root / 'Dr. Owl v1.5 {space}.cbz')
        self.assertEqual(self.here(), ['Dr. Owl v1.5.cbz'])
        for left in ('Dr. Owl v1.5 {space}.cbz', 'Dr. Owl v1.5 {horror, school}.cbz', 'Dr. Owl v1.5.cbz'):
            self.names = names.Names(self.file)             # after a restart
            self.assertEqual((self.names.state()['can_undo'], self.names.undo()), (1, {'renamed': 1, 'failed': []}))
            self.assertEqual(self.here(), [left])
        self.assertEqual(self.names.state(), {'can_undo': 0, 'when': ''})
        self.assertRaises(ValueError, self.names.undo)

    def test_folders_of_pictures(self):
        outer, inner = self.pictures('Dr. Owl'), self.pictures('Dr. Owl/ch 1')
        self.assertEqual(self.names.apply(self.names.plan([(outer, ['horror']), (inner, ['dr. who'])])), {'renamed': 2, 'failed': []})
        self.assertTrue((self.root / 'Dr. Owl {horror}' / 'ch 1 {dr. who}' / '1.jpg').exists())
        self.assertEqual(self.names.undo(), {'renamed': 2, 'failed': []})
        self.assertTrue((inner / '1.jpg').exists())

    def test_a_group_the_comic_came_with_stays(self):
        path = self.comic('Rain {Digital}.cbz')
        self.put(path, 'horror')
        self.assertEqual(self.here(), ['Rain {Digital} {horror}.cbz'])
        self.put(self.root / 'Rain {Digital} {horror}.cbz')
        self.assertEqual(self.here(), ['Rain {Digital}.cbz'])
        self.assertEqual(self.names.plan([(path, [])]), [])

    def test_ours_is_known_after_renaming_by_hand_or_losing_the_record(self):
        self.put(self.comic('Owl.cbz', 'owl'), 'horror')
        moved = (self.root / 'Owl {horror}.cbz').rename(self.root / 'Owl Song {horror}.cbz')
        self.assertEqual(self.names.plan([(moved, ['space'])])[0]['new'], 'Owl Song {space}.cbz')
        fresh = names.Names(self.file.with_name('other.json'))
        self.assertEqual(fresh.plan([(moved, ['horror', 'space'])])[0]['new'], 'Owl Song {horror, space}.cbz')

    def test_odd_characters(self):
        path = self.comic('Owl.cbz')
        self.put(path, 'who? what: a/b\\c', ' {x, y}. ', 'Who? What: a/b\\c', '\n')
        self.assertEqual(self.here(), ['Owl {who？ what： a／b＼c, x y .}.cbz'])
        self.assertEqual(names.strip('Owl {who？ what： a／b＼c, x y .}'), 'Owl')

    def test_too_long(self):
        path = self.comic('Owl.cbz')
        room = names.PATH_MOST - len(str(path.with_name('Owl {}.cbz')))
        row = self.names.plan([(path, ['a' * (room - 5), 'b' * 10, 'ccc', 'd'])])[0]
        self.assertEqual((row['left_out'], len(str(path.with_name(row['new'])))), (['b' * 10, 'd'], names.PATH_MOST))
        self.assertEqual(self.names.apply([row])['renamed'], 1)
        folder = self.pictures('Book')
        self.comic('Book/' + 'p' * 100 + '.jpg')
        room = names.PATH_MOST - len(str(folder)) - 105 - len(' {}')
        self.assertEqual(self.names.plan([(folder, ['a' * (room + 1), 'b' * room])])[0]['left_out'], ['a' * (room + 1)])
        self.assertEqual((self.names.plan([(folder, ['a' * 300])]), self.names.no_room), ([], ['Book']))

    def test_only_tags_can_change(self):
        path, note = self.comic('Owl.cbz'), self.comic('note.txt')
        self.pictures('Book')
        (self.root / 'Papers').mkdir()
        good = {'path': str(path), 'old': 'Owl.cbz', 'new': 'Owl {a}.cbz'}
        bad = [{**good, 'new': new} for new in ('Rain {a}.cbz', 'Owl {a}.zip', 'Owl {a}', '../Owl {a}.cbz', 'Owl/x {a}.cbz', 'Owl {a/b}.cbz', 'Owl {a:b}.cbz', 'Owl {a} {b}.cbz', 'Owl {}.cbz',
                                                'Owl {a,b}.cbz', 'Owl  {a}.cbz', 'Owl {' + 'a' * 250 + '}.cbz', '')]
        bad += [{**good, 'old': 'Rain.cbz'}, {**good, 'path': 'Owl.cbz'}, {**good, 'path': f'{self.root}/Papers/../Owl.cbz'}, {},
                {'path': str(note), 'old': 'note.txt', 'new': 'note {a}.txt'}, {'path': str(self.root / 'Papers'), 'old': 'Papers', 'new': 'Papers {a}'},
                {'path': str(self.root / 'Gone.cbz'), 'old': 'Gone.cbz', 'new': 'Gone {a}.cbz'}]
        got = self.names.apply(bad)
        self.assertEqual((got['renamed'], len(got['failed'])), (0, len(bad)), got)
        self.assertEqual(self.here(), ['Book', 'Owl.cbz', 'Papers', 'note.txt'])
        self.assertFalse(self.file.exists())
        original = self.comic('Rain {Digital}.cbz')
        self.assertEqual(self.names.apply([{'path': str(original), 'old': original.name, 'new': 'Rain.cbz'}])['renamed'], 0)

    def test_clashes_and_open_files_do_not_stop_the_rest(self):
        self.comic('Owl {a}.cbz', 'other')
        paths = [self.comic(n) for n in ('Owl.cbz', 'Open.cbz', 'Rain.cbz')]
        rename = os.rename

        def locked(now, to):
            if 'Open' in str(now):
                raise PermissionError(13, 'in use')
            rename(now, to)
        with mock.patch.object(names.os, 'rename', locked):
            got = self.names.apply(self.names.plan([(p, ['a']) for p in paths]))
        self.assertEqual((got['renamed'], [f['name'] for f in got['failed']]), (1, ['Owl.cbz', 'Open.cbz']))
        self.assertIn('open in Cover', got['failed'][1]['why'])
        self.assertEqual((self.root / 'Owl {a}.cbz').read_text(encoding='utf-8'), 'other')
        self.assertEqual(self.here(), ['Open.cbz', 'Owl {a}.cbz', 'Owl.cbz', 'Rain {a}.cbz'])
        self.assertEqual(self.names.state()['can_undo'], 1)

    def test_only_capitals_change(self):
        self.put(self.comic('Owl.cbz'), 'Horror')
        self.assertEqual(self.put(self.root / 'Owl {Horror}.cbz', 'horror'), {'renamed': 1, 'failed': []})
        self.assertEqual(self.here(), ['Owl {horror}.cbz'])
        self.names.undo()
        self.assertEqual(self.here(), ['Owl {Horror}.cbz'])

    def test_a_crash_half_way_can_be_undone(self):
        paths = [self.comic(f'Owl {n}.cbz') for n in range(4)]
        rename, count = os.rename, []

        def crash(now, to):
            count.append(now)
            if len(count) == 3:
                raise KeyboardInterrupt
            rename(now, to)
        with mock.patch.object(names.os, 'rename', crash), self.assertRaises(KeyboardInterrupt):
            self.names.apply(self.names.plan([(p, ['a']) for p in paths]))
        self.names = names.Names(self.file)
        self.assertEqual(self.names.undo(), {'renamed': 2, 'failed': []})
        self.assertEqual(self.here(), [p.name for p in paths])

    def test_nothing_is_renamed_when_the_record_cannot_be_saved(self):
        path = self.comic('Owl.cbz')
        with mock.patch.object(names.os, 'replace', side_effect=OSError(28, 'full')):
            self.assertRaises(ValueError, self.put, path, 'a')
        self.assertEqual((self.here(), self.names.state()['can_undo']), (['Owl.cbz'], 0))

    def test_undo_leaves_what_has_changed_since(self):
        paths = [self.comic(f'{n}.cbz') for n in ('Changed', 'Fine', 'Gone', 'Open', 'Taken')]
        self.names.apply(self.names.plan([(p, ['a']) for p in paths]))
        self.comic('Changed {a}.cbz', 'longer')
        (self.root / 'Gone {a}.cbz').unlink()
        self.comic('Taken.cbz')
        rename = os.rename

        def locked(now, to):
            if 'Open' in str(now):
                raise PermissionError(13, 'in use')
            rename(now, to)
        with mock.patch.object(names.os, 'rename', locked):
            got = self.names.undo()
        self.assertEqual((got['renamed'], sorted(f['name'][:5] for f in got['failed'])), (1, ['Chang', 'Gone ', 'Open ', 'Taken']))
        self.assertEqual(names.Names(self.file).undo(), {'renamed': 1, 'failed': []})       # only the open one was kept for later
        self.assertEqual(self.here(), ['Changed {a}.cbz', 'Fine.cbz', 'Open.cbz', 'Taken {a}.cbz', 'Taken.cbz'])

    def test_library_reads_names_as_if_there_were_no_tags(self):
        plain = ['One Piece v01 (Digital) [Group]', '[Kuro] Rain', '[Kuro]', 'Naruto Vol. 3 Ch. 21', 'Bleach 001v2', '012', 'Trip 2020-05-01', 'Batman (2016) 001 (2017)', 'Mob Psycho 100',
                 'Akira', 'Akira (2)', 'Room 101', 'Room 305', '斗破苍穹 第12话', 'Owl {Digital}', '{Odd}']
        tail = ' {ch 5, season 2, [x], 1980s, dr. who, vol 3}'

        def seen(folder, tail):
            for name in plain:
                self.comic(f'{folder}/Files/{name}{tail}.cbz')
                self.pictures(f'{folder}/Dr. Books/{name}{tail}')
            self.comic(f'{folder}/Berserk Volume 2{tail}/ch 5.cbz')
            library = lib.group(lib.scan([self.root / folder])[0])
            facts = sorted((t['name'], t['key'], t['numbered'], sorted((i.series, str(i.volume), str(i.chapter), i.unsure, i.tag) for i in t['items'])) for t in library)
            return facts, sorted((t['name'], len(i)) for t, i in lib.duplicates(library)), lib.incomplete(library).__len__()
        self.assertEqual(seen('A', ''), seen('B', tail))

    def test_the_record_holds_whole_paths(self):
        self.put(self.comic('Owl.cbz'), 'a')
        saved = json.loads(self.file.read_text(encoding='utf-8'))
        self.assertEqual(Path(saved['runs'][0]['moves'][0][1]).name, 'Owl {a}.cbz')


if __name__ == '__main__':
    unittest.main()
