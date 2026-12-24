from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from comichelper import tidy


class TidyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / 'Comics'

    def add(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding='utf-8')

    def tree(self, root):
        return {p.relative_to(root).as_posix(): p.read_text(encoding='utf-8') for p in root.rglob('*') if p.is_file()}

    def copied(self, linked=False):
        work = tidy.Tidy(self.base / 'tidy.json')
        work.start(str(self.root), linked)
        for _ in range(200):
            if not work.running:
                break
            time.sleep(.01)
        self.assertEqual((work.errors, work.saved['finished']), ([], True))
        return work, Path(work.saved['to'])

    def suggested(self):
        return {Path(f['old']).as_posix(): g['name'] + f['tail'] for g in tidy.plan(self.root) for f in g['files']}

    def test_names(self):
        self.add('A/[Grp] naruto c5.cbz', 'B/Naruto - Chapter 012.5 - The Fight [HQ].cbz', 'B/Naruto Vol. 3 Ch. 100.cbr', 'Akira.cbz', 'Room 101.cbz',
                 'Snow.cbz', 'C/Snow 2.cbz', 'Bleach/001v2.cbz', 'Bleach/002.cbz', 'Solo： Up 1.cbz', 'Solo： Up 2.cbz')
        got = self.suggested()
        self.assertEqual(got.get('A/[Grp] naruto c5.cbz', '').casefold(), 'naruto ch 005 [grp].cbz')
        self.assertEqual({k: v for k, v in got.items() if 'aruto' not in k}, {
            'Snow.cbz': 'Snow 01.cbz', 'C/Snow 2.cbz': 'Snow 02.cbz', 'Bleach/001v2.cbz': 'Bleach 01 [v2].cbz', 'Bleach/002.cbz': 'Bleach 02.cbz',
            'Solo： Up 1.cbz': 'Solo： Up 01.cbz', 'Solo： Up 2.cbz': 'Solo： Up 02.cbz'})
        self.assertEqual(got['B/Naruto - Chapter 012.5 - The Fight [HQ].cbz'].casefold(), 'naruto ch 012.5 - the fight [hq].cbz')
        self.assertEqual(got['B/Naruto Vol. 3 Ch. 100.cbr'].casefold(), 'naruto vol 03 ch 100.cbr')

    def test_doubtful_groups_are_marked(self):
        self.add('Martial Peak ch 1.cbz', 'Martial Peak ch 2.cbz', 'Marshal Peak ch 3.cbz', '[Ann] Rain 1.cbz', '[Bob] Rain 2.cbz')
        found = {g['name']: bool(g['check']) for g in tidy.plan(self.root)}
        self.assertEqual(found, {'Martial Peak': True, 'Rain': True})

    def test_copy_rename_undo_leaves_originals_alone(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.root = self.base / ('Comics linked' if linked else 'Comics copy')
                self.add('A/Foo 1.cbz', 'B/foo c2.cbz', 'B/foo ch 2.cbz', 'B/note.txt', 'Pics ch 1/1.jpg', 'Pics ch 1/2.jpg', 'Pics ch 1/3.jpg', 'Pics ch 2.cbz', 'Akira.cbz')
                before = self.tree(self.root)
                work, copy = self.copied(linked)
                self.assertEqual(self.tree(copy), before)
                chosen = {g['id']: 'Bar: Two' if g['id'] == 'foo' else g['name'] for g in work.groups()}
                self.assertEqual(work.rename(chosen)['failed'], [])
                after = self.tree(copy)
                self.assertEqual(sorted(after.values()), sorted(before.values()))          # nothing lost or overwritten
                self.assertLessEqual({'A/Bar： Two Ch 01.cbz', 'B/Bar： Two Ch 02.cbz', 'B/Bar： Two Ch 02 (2).cbz', 'Pics Ch 01/1.jpg', 'Akira.cbz', 'B/note.txt'}, set(after))
                self.assertEqual(self.tree(self.root), before)
                again = tidy.Tidy(work.path)                                               # as after closing the program
                self.assertEqual(again.undo()['failed'], [])
                self.assertEqual(self.tree(copy), before)
                self.assertRaises(ValueError, again.undo)
                again.path.unlink()

    def test_names_cannot_leave_the_copy(self):
        self.add('Foo 1.cbz', 'Foo 2.cbz')
        work, copy = self.copied()
        work.rename({'foo': '../../evil'})
        self.assertEqual(len(self.tree(copy)), 2)
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), ['Comics', 'Comics - renamed copy', 'tidy.json'])

    def test_not_enough_space_and_a_deleted_copy(self):
        self.add('Foo 1.cbz')
        work = tidy.Tidy(self.base / 'tidy.json')
        with mock.patch.object(tidy.shutil, 'disk_usage', return_value=mock.Mock(free=5)):
            self.assertRaises(ValueError, work.start, str(self.root), False)
        self.assertRaises(ValueError, work.groups)
        work, copy = self.copied()
        tidy.shutil.rmtree(copy)
        self.assertIsNone(work.state()['copy'])

    def test_a_stopped_copy_carries_on(self):
        self.add('Foo 1.cbz', 'Foo 2.cbz')
        work = tidy.Tidy(self.base / 'tidy.json')
        with mock.patch.object(work, '_copy_one', side_effect=lambda *a: setattr(work, 'stop', True)):
            work.start(str(self.root), False)
            while work.running:
                time.sleep(.01)
        self.assertFalse(work.state()['copy']['finished'])
        again, copy = self.copied()
        self.assertEqual((self.tree(copy), copy.name), (self.tree(self.root), 'Comics - renamed copy'))


if __name__ == '__main__':
    unittest.main()
