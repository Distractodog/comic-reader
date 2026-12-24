"""One main folder, two groups inside it, and the real folders inside those."""
from pathlib import Path
import tempfile
import time
import unittest
import zipfile
from unittest import mock

from comichelper import chat, collect, library as lib, memory, pages, tidy

def ask(question, library, *before):
    """The reply to a question, after any earlier ones."""
    talk = memory.Memory()
    for earlier in before:
        talk.ask(earlier, library)
    return talk.ask(question, library)


class NestedTest(unittest.TestCase):
    def setUp(self):
        sizes = {'Comics/Romance': 44, 'Comics/Witch': 12, 'Manga/Action': 165, 'Manga/Romance': 90}
        items = []
        for where, n in sizes.items():
            for i in range(n):
                path = Path('/Main', where, f'{chr(65 + i // 26)}{chr(65 + i % 26)}{where[0]}x.cbz')
                items.append(lib.Item(path, path.parent, where, path.stem, None, None, False, ''))
        self.library = lib.group(items)
        for name in ('ask_model',):
            patch = mock.patch.object(chat, name, side_effect=OSError)
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, question):
        return ask(question, self.library)['text']

    def test_biggest_folder_is_the_same_however_it_is_asked(self):
        for question in ('what is my biggest folder', 'which folder is the biggest', 'which folder has the most comics', 'which folder is it', 'Which folder?',
                         'whats the largest subfolder', 'how many files are in my biggest folder', 'what is the biggest folder in my comics'):
            self.assertIn('The biggest is Manga/Action, with 165 comics.', self.ask(question), question)
        self.assertIn('The smallest is Comics/Witch, with 12', self.ask('smallest folder'))
        self.assertIn('In the Comics folder: The biggest is Comics/Romance, with 44', self.ask('biggest folder in the comics folder'))

    def test_my_comics_means_all_of_them(self):
        self.assertNotIn('44', self.ask('find similar titles in my comics'))
        self.assertIn('The biggest one here is Comics/Romance, with 44', self.ask('find similar titles in the comics folder'))

    def test_same_name_in_both_groups(self):
        self.assertIn('2 folders together: Manga/Romance (90), Comics/Romance (44)', self.ask('what is in the romance folder'))
        self.assertIn('has 90 comics', self.ask('what is in the manga romance folder'))

    def test_typos_still_work(self):
        self.assertIn('Comics/Witch', str(ask('show me the wich folder', self.library)))


class ZipTest(unittest.TestCase):
    def test_plain_zips_are_comics(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / 'Main'
            for name, inside in (('Night Shop 1.zip', ''), ('Night Shop 3.ZIP', 'Night Shop 3/'), ('[Kuro] Rain.zip', 'pages/')):
                path = root / 'Comics' / 'Romance' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(path, 'w') as z:
                    for i in range(12):
                        z.writestr(f'{inside}{i:02}.jpg', 'x')
                    z.writestr('ComicInfo.xml', '<ComicInfo><Writer>Ann Lee</Writer></ComicInfo>')
            items, problems = lib.scan([root])
            for item in items:
                item.pages, item.credits = pages.count(item.path), pages.credits(item.path)
            library = lib.group(items)
            self.assertEqual((len(items), problems, {i.pages for i in items}, {i.credits for i in items}), (3, [], {12}, {'Ann Lee'}))
            self.assertEqual([t['name'] for t in lib.incomplete(library)], ['Night Shop'])
            self.assertIn('with 3 comics', ask('biggest folder', library)['text'])
            maker = collect.Collector()
            maker.start(collect.find(library, {'authors': ['Ann Lee'], 'high': 20})[0], collect.home([root]), 'Short', True)
            while maker.running:
                time.sleep(.005)
            self.assertEqual({p.name for p in Path(maker.to).iterdir()}, {'Night Shop 1.zip', 'Night Shop 3.ZIP', '[Kuro] Rain.zip'})


class DotFolderTest(unittest.TestCase):
    def test_folders_starting_with_a_dot(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(chat, 'ask_model', side_effect=OSError):
            root = Path(folder).resolve() / 'Main'
            for name in ('Comics/.singles/Rain.zip', 'Comics/.singles/Owl.cbz', 'Comics/.singles/.hack 1.cbz', 'Comics/.singles/._Owl.cbz', 'Comics/Romance/Bat.cbz',
                         '$RECYCLE.BIN/Gone.cbz', '.Trash-1000/Gone.cbz', '.Trashes/Gone.cbz'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(path, 'w') as z:
                    z.writestr('1.jpg', 'x')
            items = lib.scan([root])[0]
            self.assertEqual({i.path.name for i in items}, {'Rain.zip', 'Owl.cbz', '.hack 1.cbz', 'Bat.cbz'})
            library = lib.group(items)
            self.assertIn('.singles, with 3 comics', ask('what is my biggest folder', library)['text'])
            for question in ('what is in .singles', "what's in the .singles folder", 'show me the singles folder'):
                self.assertIn('.singles folder has 3 comics', ask(question, library)['text'], question)
            wanted = ask('make a folder of everything from the .singles folder', library)['make']
            self.assertEqual(len(collect.find(library, wanted)[0]), 3)
            maker = collect.Collector()
            maker.start(collect.find(library, wanted)[0], collect.home([root]), 'Picked', True)
            while maker.running:
                time.sleep(.005)
            self.assertEqual((maker.errors, len(list(Path(maker.to).iterdir()))), ([], 3))
            self.assertIn(root / 'Comics' / '.singles' / 'Rain.zip', set(tidy._files(root)))


if __name__ == '__main__':
    unittest.main()
