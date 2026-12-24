from pathlib import Path
import tempfile
import time
import unittest
import zipfile

from comichelper import chat, collect, library as lib, memory, pages

def ask(question, library, *before):
    """The reply to a question, after any earlier ones."""
    talk = memory.Memory()
    for earlier in before:
        talk.ask(earlier, library)
    return talk.ask(question, library)


class CollectTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / 'Comics'
        for name, n, writer in (('Horror/[Kuro] Owl.cbz', 20, ''), ('Horror/[Studio X (Ann Lee)] Bat.cbz', 25, ''), ('Romance/[Kuro] Long One.cbz', 200, ''),
                                ('Romance/Cat Tale.cbz', 24, 'Bob Ray, Zed &amp; Co'), ('Mina Ito/Rain.cbz', 28, ''), ('One Piece/001.cbz', 19, ''), ('Romance/[Kuro] Owl.cbz', 22, '')):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(path, 'w') as z:
                for i in range(n):
                    z.writestr(f'{i}.jpg', name)
                if writer:
                    z.writestr('ComicInfo.xml', f'<ComicInfo><Writer>{writer}</Writer></ComicInfo>')
        for i in range(3):
            path = self.root / 'Horror' / '[Kuro] Loose Pages' / f'{i}.jpg'
            path.parent.mkdir(exist_ok=True)
            path.write_text('x')
        items = lib.scan([self.root])[0]
        for item in items:
            item.pages, item.credits = pages.count(item.path), pages.credits(item.path)
        self.library = lib.group(items)

    def ask(self, question):
        return ask(question, self.library)['make']

    def found(self, asked):
        return sorted(i.path.stem for i in collect.find(self.library, asked)[0])

    def test_requests(self):
        for question, expected in (
            ('make a new folder for all things under 30 pages by Kuro and Ann Lee', {'authors': ['Ann Lee', 'Kuro'], 'high': 29}),
            ('create a folder called Short Reads with comics between 10 and 25 pages by kuro', {'authors': ['Kuro'], 'low': 10, 'high': 25, 'name': 'Short Reads'}),
            ('put everything by bob ray, mina ito in a new folder named "Best of"', {'authors': ['Bob Ray', 'Mina Ito'], 'name': 'Best of'}),
            ('make a folder of everything over 100 pages from the romance folder', {'low': 101, 'folder': 'Romance'}),
            ('make a folder with these authors: Kuro, Nobody Here', {'authors': ['Kuro', 'Nobody Here']}),
            ('build a folder with cat in the title', {'title': 'cat'}),
            ('make a folder of kurro comics by kurro', {'authors': ['Kuro']}),
            ('create a new folder of 20+ page comics by Ann Lee', {'authors': ['Ann Lee'], 'low': 20})):
            with self.subTest(question):
              got = {k: sorted(v) if k == 'authors' else v for k, v in self.ask(question).items() if v not in ('', None, [])}
              self.assertEqual(got, expected, question)

    def test_sorting_a_folder_is_not_making_one(self):
        for question in ('sort the Romance folder by page count', 'sort the comics in the Romance folder by pages', 'longest comics in the Romance folder'):
            self.assertNotIn('make', ask(question, self.library), question)

    def test_find(self):
        self.assertEqual(self.found({'authors': ['Kuro', 'ann lee'], 'high': 29}), ['[Kuro] Loose Pages', '[Kuro] Owl', '[Kuro] Owl', '[Studio X (Ann Lee)] Bat'])
        self.assertEqual(self.found({'authors': ['Bob Ray', 'Mina Ito']}), ['Cat Tale', 'Rain'])        # credits inside the comic, and a folder name
        self.assertEqual(self.found({'folder': 'Romance', 'low': 100}), ['[Kuro] Long One'])
        self.assertEqual(collect.find(self.library, {'authors': ['Kuro', 'Nobody']})[1], ['Nobody'])

    def test_plain_questions_about_authors(self):
        self.assertIn('4 comics by Kuro', ask('show me everything by Kuro', self.library)['text'])
        card = ask('comics by kuro under 30 pages', self.library)['cards'][0]
        self.assertEqual(len(card['table']), 3)

    def make(self, items, name, linked):
        maker = collect.Collector()
        maker.start(items, collect.home([self.root]), name, linked)
        while maker.running:
            time.sleep(.005)
        self.assertEqual(maker.errors, [])
        return maker

    def test_make(self):
        before = {p: p.stat().st_size for p in self.root.rglob('*') if p.is_file()}
        items = [i for t in self.library for i in t['items'] if not i.pages or i.pages < 30]
        for linked, name in ((True, 'Short: reads'), (False, '../../full')):
            maker = self.make(items, name, linked)
            made = Path(maker.to)
            self.assertEqual(made.parent, self.root.parent / collect.HOME)
            self.assertEqual({p.name for p in made.iterdir()}, {'[Kuro] Owl.cbz', '[Kuro] Owl (2).cbz', '[Studio X (Ann Lee)] Bat.cbz', 'Cat Tale.cbz', 'Rain.cbz',
                                                                'One Piece 001.cbz', '[Kuro] Loose Pages'})
            self.assertEqual(self.make(items, name, linked).skipped, len(items))                       # asking again adds nothing twice
            self.assertEqual(len(list(made.iterdir())), len(items))
        self.assertEqual({p: p.stat().st_size for p in self.root.rglob('*') if p.is_file()}, before)
        self.assertRaises(ValueError, collect.Collector().start, items, self.root, ' .. ', True)


if __name__ == '__main__':
    unittest.main()
