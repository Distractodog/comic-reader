import io
from pathlib import Path
import tarfile
import tempfile
import time
import unittest
from unittest import mock
import zipfile

from comichelper import library as lib, memory, pages

def ask(question, library, *before):
    """The reply to a question, after any earlier ones."""
    talk = memory.Memory()
    for earlier in before:
        talk.ask(earlier, library)
    return talk.ask(question, library)


class PagesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, 'Comics')
        self.root.mkdir()

    def comic(self, name, n):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(path, 'w') as z:
            for i in range(n):
                z.writestr(f'p/{i}.JPG', b'x')
            z.writestr('ComicInfo.xml', b'x')
            z.writestr('__MACOSX/p/._0.jpg', b'x')
        return path

    def test_counts(self):
        self.assertEqual(pages.count(self.comic('a.cbz', 12)), 12)
        self.assertEqual(pages.count(self.comic('really a zip.cbr', 3)), 3)
        with tarfile.open(self.root / 'b é.cbt', 'w') as t:
            for i in range(4):
                t.addfile(tarfile.TarInfo(f'{i}.png'), io.BytesIO())
        self.assertEqual(pages.count(self.root / 'b é.cbt'), 4)
        (self.root / 'c.pdf').write_bytes(b'%PDF /Type /Pages /Count 2 /Type /Page /Type/Page\n')
        self.assertEqual(pages.count(self.root / 'c.pdf'), 2)
        (self.root / 'broken.cbz').write_bytes(b'nope')
        self.assertIsNone(pages.count(self.root / 'broken.cbz'))
        self.assertIsNone(pages.count(self.root / 'gone.cbz'))

    def test_online_only_files_are_not_opened(self):
        path = mock.Mock(is_dir=lambda: False, stat=lambda: mock.Mock(st_file_attributes=0x400000))
        with mock.patch.object(pages.zipfile, 'is_zipfile', side_effect=AssertionError):
            self.assertIsNone(pages.count(path))

    def library(self, store):
        items = lib.scan([self.root])[0]
        store.start(items)
        while store.left or len(pages.Pages(store.file).known) < len(items):      # counted, and saved
            time.sleep(.005)
        for item in items:
            item.pages, item.credits = store.get(item.path)
        return lib.group(items)

    def test_questions_and_memory(self):
        for name, n in (('Horror/Owl.cbz', 20), ('Horror/Bat.cbz', 200), ('Romance/Cat Tale.cbz', 24), ('Romance/Snow 1.cbz', 30), ('Romance/Snow 2.cbz', 31)):
            self.comic(name, n)
        (self.root / 'Romance' / 'Bad.cbz').write_bytes(b'nope')
        store = pages.Pages(self.root.parent / 'pages.json')
        library = self.library(store)
        for question, names, order in (
            ('Sort by pages', {'Owl', 'Bat', 'Cat Tale', 'Snow 1', 'Snow 2', 'Bad'}, 'most'), ('what are the shortest comics', {'Owl', 'Bat', 'Cat Tale', 'Snow 1', 'Snow 2', 'Bad'}, 'fewest'),
            ('comics under 30 pages', {'Owl', 'Cat Tale'}, 'fewest'), ('at least 31 pages', {'Bat', 'Snow 2'}, 'most'), ('between 24 and 30 pages', {'Cat Tale', 'Snow 1'}, 'most'),
            ('which comics have 24 pages', {'Cat Tale'}, 'most'), ('longest in the horror folder', {'Owl', 'Bat'}, 'most'), ('how many pages is cat tale', {'Cat Tale'}, 'most'),
            ('how many pages does snow have', {'Snow 1', 'Snow 2'}, 'most')):
            card = ask(question, library)['cards'][0]
            self.assertEqual(({Path(r['name']).stem for r in card['table']}, card['sort']), (names, order), question)
        self.assertIn('61 pages in 2 files', ask('how many pages does snow have', library)['text'])
        with mock.patch.object(pages, 'count', side_effect=AssertionError):       # remembered after closing
            self.library(pages.Pages(store.file))
        self.comic('Horror/Owl.cbz', 21)
        again = pages.Pages(store.file)
        self.library(again)
        self.assertEqual(again.get(self.root / 'Horror' / 'Owl.cbz')[0], 21)


if __name__ == '__main__':
    unittest.main()
