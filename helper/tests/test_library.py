from pathlib import Path
import tempfile
import unittest

from comichelper import library as lib


class ParseTest(unittest.TestCase):
    def test_names(self):
        for name, series, volume, chapter in (
            ('One Piece v01 (Digital) [Group]', 'One Piece', 1, None), ('[Group] Martial Peak - Chapter 012.5', 'Martial Peak', None, 12.5),
            ('Naruto Vol. 3 Ch. 21', 'Naruto', 3, 21), ('Naruto c001-010', 'Naruto', None, (1, 10)),
            ('Bleach Ch 5 - 100 Ways', 'Bleach', None, 5), ('Batman (2016) 001 (2017) (Digital)', 'Batman (2016)', None, 1),
            ('Batman (2016) #12', 'Batman (2016)', None, 12), ('20th Century Boys 03', '20th Century Boys', None, 3),
            ('Mob Psycho 100 v02', 'Mob Psycho 100', 2, None), ('Tower_of_God_S2_Ch_14', 'Tower of God Season 2', None, 14),
            ('斗破苍穹 第12话', '斗破苍穹', None, 12), ('ワンピース 第3巻', 'ワンピース', 3, None), ('012', '', None, 12),
            ('Solo Leveling 007 - The Gate', 'Solo Leveling', None, 7), ('Akira', 'Akira', None, None), ('Dr. Stone 4', 'Dr Stone', None, 4),
            ('Vagabond Season 2', 'Vagabond Season 2', None, None), ('Death Note Special 2008', 'Death Note Special 2008', None, None),
            ("The Girl's 2", "The Girl's", None, 2), ('Bleach 001v2', 'Bleach', None, 1), ('Agent No. 5', 'Agent', None, 5),
            ('Trip 2020-05-01', 'Trip', None, None), ('Monthly 2019-05', 'Monthly 2019-05', None, None)):
            span = lambda n: None if n is None else n if isinstance(n, tuple) else (n, n)
            self.assertEqual(lib.parse(name)[:3], (series, span(volume), span(chapter)), name)


class LibraryTest(unittest.TestCase):
    def library(self, *names):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in names:
            path = Path(folder.name, 'Big', name if name.endswith('.jpg') else name + '.cbz')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        items, problems = lib.scan([folder.name])
        self.assertEqual((problems, len(items)), ([], len(names) if not names[0].endswith('.jpg') else 1))
        return lib.group(items)

    def missing(self, *names):
        return {s['name']: [(t['unit'], lib.runs_text(t['missing'])) for t in lib.strips(s) if t['missing']]
                for s in lib.incomplete(self.library(*names))}

    def test_gaps(self):
        self.assertEqual(self.missing('A Tale ch 1', 'A Tale ch 2', 'A Tale ch 5', 'A Tale ch 7'), {'A Tale': [('chapter', '3-4, 6')]})
        self.assertEqual(self.missing('Late ch 3', 'Late ch 4'), {'Late': [('chapter', '1-2')]})
        self.assertEqual(self.missing('Lone v03'), {'Lone': [('volume', '1-2')]})
        self.assertEqual(self.missing('Bare 1', 'Bare 2', 'Bare 4'), {'Bare': [('chapter', '3')]})
        self.assertEqual(self.missing('X Y ch 0', 'X Y ch 1.1', 'X Y ch 1.2', 'X Y ch 2-4', 'X Y ch 4.5', 'X Y ch 5'), {})
        self.assertEqual(self.missing('Q v01', 'Q v02', 'Q ch 18', 'Q ch 20'), {'Q': [('chapter', '19')]})

    def test_one_offs_are_not_broken_series(self):
        for names in (['300'], ['1234', '3321', '4410'], ['Room 101', 'Room 305'], ['My Oneshot v2'], ['Cool Title C95'], ['Summer 5'],
                      ['Mob Psycho 100'], ['Trip 2020-05-01', 'Trip 2020-07-09'], ['Monthly 2019-05', 'Monthly 2019-07'], ['228922', '177013']):
            found = self.library(*names)
            self.assertEqual((lib.incomplete(found), any(t['numbered'] for t in found)), ([], False), names)

    def test_first_of_a_series_without_a_number(self):
        self.assertEqual(self.missing('Summer Story', 'Summer Story 2', 'Summer Story 3'), {})
        self.assertEqual(self.missing('Summer Story', 'Summer Story 3'), {'Summer Story': [('chapter', '2')]})

    def test_folders_are_separate(self):
        self.assertEqual(self.missing('A/Gantz ch 1', 'B/Gantz ch 2'), {'Gantz': [('chapter', '1')]})
        self.assertEqual(lib.duplicates(self.library('A/Gantz ch 1', 'B/Gantz ch 1', 'A/Solo', 'B/Solo')), [])

    def test_numbered_files_take_the_folder_name(self):
        self.assertEqual(self.missing('One Piece/001', 'One Piece/003', 'Berserk/Volume 2/ch 5', 'Berserk/Volume 2/ch 7'),
                         {'One Piece': [('chapter', '2')], 'Berserk': [('chapter', '1-4, 6')]})

    def test_image_folders_are_comics(self):
        found = self.library('Lone Wolf ch 1/1.jpg', 'Lone Wolf ch 1/2.jpg', 'Lone Wolf ch 1/3.jpg')
        self.assertEqual([s['name'] for s in found], ['Lone Wolf'])

    def test_similar_titles_only_over_100_comics_in_one_folder(self):
        names = ['Naruto 1', 'Naruto 2', 'Naruto Shippuden 1', 'Naruto Shippuden 2', 'Marshal Peak ch 1', 'Martial Peak ch 2', 'Summer', 'Summer Job',
                 '[Kuro] Red Door', '[Kuro] Old Lamp', '(C95) [Kuro] Nightfall', '[English] Cat', '[English] Dog', '[English] Owl']
        filler = [f'{a}{b}{c}' for a in 'bdfgk' for b in ('axo', 'emi', 'uru', 'ily') for c in ('qat', 'zop', 'wen', 'jiv', 'hud')]
        self.assertEqual(lib.lookalikes(self.library(*names, *filler[:86])), [])                                   # exactly 100
        self.assertEqual(lib.lookalikes(self.library(*names, *['Other/' + f for f in filler])), [])               # 114 across two folders
        found = {why: sorted(s['name'] for s in g) for why, g in lib.lookalikes(self.library(*names, *filler[:87]))}
        for why, group in {'One title starts with the other': ['Naruto', 'Naruto Shippuden'], 'Almost the same spelling': ['Marshal Peak', 'Martial Peak'],
                           'All marked [Kuro]': ['Nightfall', 'Old Lamp', 'Red Door']}.items():
            self.assertEqual(found.get(why), group)
        self.assertFalse(any('Summer' in g or 'Cat' in g for g in found.values()))

    def test_copies(self):
        self.assertEqual([len(i) for _, i in lib.duplicates(self.library('Akira', 'Akira (2)', 'Gantz ch 1', 'Gantz ch 1 [HQ]', 'Gantz ch 2'))], [2, 2])

    def test_missing_folder_is_reported(self):
        self.assertEqual(len(lib.scan(['/no/such/place'])[1]), 1)


if __name__ == '__main__':
    unittest.main()
