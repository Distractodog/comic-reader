from pathlib import Path
import random
import tempfile
import time
import unittest

from comichelper.tags import Tag, TagList


class TagsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name, 'tags.json')
        self.list = TagList(self.file)

    def names(self):
        return [t.name for t in self.list.tags]

    def test_a_pasted_list(self):
        got = self.list.load('\ufeffGenres:\r\n\r\n  • horror*,  scary , spooky =  meant to  frighten\r\n2) *Slice of  Life\r\n- high-school\r\nHigh School, academy\r\n'
                             '# Places\r\n1980s\r\nspace {x}\r\ncomedy *\r\n')
        self.assertEqual(self.list.tags, [Tag('horror', ('scary', 'spooky'), True, 'meant to frighten'), Tag('Slice of Life', (), True),
                                          Tag('high-school', ('academy',)), Tag('1980s'), Tag('space x'), Tag('comedy', (), True)])
        self.assertEqual({k: got[k] for k in ('added', 'joined', 'total', 'removed', 'words', 'lists')}, {'added': 6, 'joined': 1, 'total': 6, 'removed': 0, 'words': 3, 'lists': 0})
        with self.assertRaises(ValueError):
            self.list.load(' \n Genres:\n')
        self.assertEqual(len(self.names()), 6)

    def test_star_or_bullet(self):
        self.list.load('* horror*\n* school\n* revenge')
        self.assertEqual([t.star for t in self.list.tags], [True, False, False])
        self.list.load('* horror\nschool\nrevenge')
        self.assertEqual([t.star for t in self.list.tags], [True, False, False])

    def test_commas(self):
        for text, total, lists in (('horror, scary, spooky', 1, 0), ('horror, school, revenge, space, comedy', 5, 1), ('horror*, school*, space', 3, 1),
                                   ('Genres: horror, school, revenge, space, comedy.', 5, 1), ('horror, school,\nspace, comedy', 3, 1),
                                   ('a1, b1, c1, d1, e1, f1 = one tag', 1, 0), ('vampire\n' + ', '.join(f'word{n}' for n in range(60)), 61, 1)):
            got = self.list.load(text)
            self.assertEqual((got['total'], got['lists']), (total, lists), text)
        self.assertEqual(self.list.load('horror, scary\nschool, academy', split=True)['total'], 4)
        self.assertEqual(self.list.load('horror, a1, b1, c1, d1, e1', split=False)['total'], 1)

    def test_text_can_be_pasted_back(self):
        self.list.load('horror*, scary = to = frighten, badly\nschool\nhighschool\nyuri: x\ncat')
        for n in range(15):
            self.list.rename('cat' if not n else f'cat {n - 1}', f'cat {n}')
        self.list.merge('school', 'highschool')
        self.list.rename('yuri: x', '- 3. "girls: love:"')
        self.list.separate('horror', 'school')
        before, apart = self.list.tags, self.list.apart
        for paste in (self.list.text(), self.list.text().replace('\n', '\r\n')):
            self.assertEqual(self.list.load(paste)['apart'], [])
            self.assertEqual((self.list.tags, self.list.apart), (before, apart))
        self.list.load('\n'.join(line for line in self.list.text().splitlines() if not line.startswith('horror')))
        self.assertEqual(self.list.tags, before[1:])
        self.list.load('\n'.join(self.list.text().splitlines()[1:2]))
        self.assertEqual(TagList(self.file).tags, self.list.tags)
        for text in ('cat, a1, b1, c1, d1, e1 =', 'cat\n' + 'dog, ' + ', '.join(f'd{n}' for n in range(20)) + ' ='):
            self.list.load(text)
            before = self.list.tags
            self.list.load(self.list.text())
            self.assertEqual(self.list.tags, before)

    def test_adding_keeps_joined_words_joined(self):
        self.list.load('high school*\nhighschool\nhorror')
        self.list.merge('high school', 'highschool')
        got = self.list.load('high school\nhighschool\nspace = up there', add=True)
        self.assertEqual((self.names(), got['added'], got['joined'], got['removed']), (['high school', 'horror', 'space'], 1, 1, 0))
        self.assertTrue(self.list.tags[0].star)
        self.assertEqual(self.list.load('high school\nhighschool')['apart'], ['highschool'])
        self.list.undo()
        self.assertEqual(self.names(), ['high school', 'horror', 'space'])

    def test_find(self):
        self.list.load('sci-fi, science fiction\nwitch\nzombies\nold woman\nglass\nglasses\nstory\nhigh school\n18+')
        for word, name in (('Sci Fi', 'sci-fi'), ('Science-Fiction', 'sci-fi'), ('witches', 'witch'), ('zombie', 'zombies'), ('old women', 'old woman'), ('glasses', 'glasses'),
                           ('stories', 'story'), ('HIGH_SCHOOL', 'high school'), ('18+', '18+')):
            self.assertEqual(self.list.find(word).name, name)
        for word in ('witc', 'school', '', '  ', '18'):
            self.assertIsNone(self.list.find(word), word)

    def test_wider(self):
        self.list.load('school\nhigh school, campus\nschool life\npreschool\nold man\nthreshold\nmale lead\nfemale lead\nhuman\nnon-human\nhorror, scary\nhorror comedy')
        for word, found in (('school', {'school', 'high school', 'school life'}), ('Schools', {'school', 'high school', 'school life'}), ('old', {'old man'}),
                            ('male', {'male lead'}), ('human', {'human'}), ('scary', {'horror', 'horror comedy'}), ('campus', {'high school'}), ('', set()), ('dragon', set())):
            self.assertEqual(self.list.wider(word), found, word)

    def pairs(self, text):
        self.list.load(text)
        return {frozenset((p['a'], p['b'])) for p in self.list.lookalikes()}

    def test_lookalikes(self):
        for a, b in (('highschool', 'high school'), ('sci-fi', 'science fiction'), ('ghost', 'ghosts'), ('horror', 'horor'), ('martial arts', 'marital arts'),
                     ('school romance', 'romance school'), ('shounen', 'shonen'), ('Colour pages', 'color page'), ('reincarnation', 'reincaration'), ('yuri', "girls' love"),
                     ('slice of life', 'daily life'), ('supernatural', 'supernaturel')):
            self.assertEqual(self.pairs(f'{a}\n{b}\nspace'), {frozenset((a, b))}, a)
        self.assertEqual(self.pairs('horror, scary\nspace\nscary'), {frozenset(('horror', 'scary'))})
        self.assertEqual(self.pairs('\n'.join((
            'male lead', 'female lead', 'horror', 'horror comedy', 'hunter', 'hunger', 'prince', 'princess', 'dance', 'dancer', 'enemies to lovers', 'lovers to enemies',
            '1980s', '1990s', 'older man', 'older woman', 'younger man', 'school', 'school life', 'fighter', 'lighter', 'human', 'non-human', 'vampire', 'vampire hunter',
            'requited love', 'unrequited love', 'witch', 'watch', 'bride', 'bridge', 'gods', 'dogs', 'shy', 'sky', 'part 1', 'part 2', 'mother', 'brother', 'angel', 'anger'))), set())

    def test_answers_are_remembered(self):
        self.pairs('highschool\nhigh school\nghost\nghosts')
        self.list.separate('ghost', 'ghosts')
        self.list = TagList(self.file)
        self.assertEqual([p['a'] for p in self.list.lookalikes()], ['highschool'])
        self.list.rename('ghosts', 'Ghosts')
        self.list.merge('high school', 'highschool')
        self.assertEqual((self.list.lookalikes(), self.list.find('highschool').name), ([], 'high school'))
        for _ in range(3):
            self.list.undo()
        self.assertEqual(len(TagList(self.file).lookalikes()), 2)

    def test_changes_and_undo(self):
        self.list.load('horror, scary = to frighten\nterror*\nspace')
        self.list.merge('horror', 'terror')
        self.assertEqual(self.list.tags[0], Tag('horror', ('scary', 'terror'), True, 'to frighten'))
        self.list.rename('space', 'Outer Space')
        self.list.star('Outer Space', True)
        self.assertEqual((self.list.find('space').name, self.list.can_undo()), ('Outer Space', 'Put Outer Space in file names'))
        self.list = TagList(self.file)
        for _ in range(3):
            self.list.undo()
        self.assertEqual(self.list.text(), 'horror, scary = to frighten\nterror*\nspace')
        self.list.undo()
        self.assertEqual(self.list.tags, [])
        with self.assertRaises(ValueError):
            self.list.undo()
        self.list.load('a\nb')
        for bad in (lambda: self.list.rename('a', 'B'), lambda: self.list.rename('a', 'x, y'), lambda: self.list.rename('a', ' * '), lambda: self.list.rename('a', 'x = y'),
                    lambda: self.list.merge('a', 'a'), lambda: self.list.merge('a', 'zz'), lambda: self.list.star('zz', True)):
            self.assertRaises(ValueError, bad)
        for n in range(60):
            self.list.star('a', n % 2 == 0)
        self.assertEqual(len(TagList(self.file).history), 50)

    def test_suggestions(self):
        self.list.load('horror\nhigh school')
        for word, title in (('ninja', 'Owl'), ('Ninjas', 'Rain'), ('ninja', 'Owl'), ('knight', 'Owl'), ('Horror', 'Owl'), ('highschool', 'Owl'), ('car', 'Owl')):
            self.list.suggest(word, title)
        self.list = TagList(self.file)
        self.assertEqual([(s['name'], s['count'], s['titles']) for s in self.list.suggested()], [('ninja', 2, ['Owl', 'Rain']), ('car', 1, ['Owl']), ('knight', 1, ['Owl'])])
        self.list.dismiss('car')
        self.list.accept('ninja')
        self.list.suggest('cars', 'Rain')
        self.assertEqual(([s['name'] for s in self.list.suggested()], self.names()), (['knight'], ['horror', 'high school', 'ninja']))
        self.list.undo()
        self.assertEqual([s['name'] for s in TagList(self.file).suggested()], ['ninja', 'knight'])

    def test_a_damaged_file_is_kept(self):
        self.file.write_text('{"tags": [', encoding='utf-8')
        self.assertEqual(TagList(self.file).tags, [])
        self.assertTrue(self.file.with_name('tags.json.broken').exists())

    def test_a_thousand_tags_are_quick(self):
        pick = random.Random(1)
        parts = [a + b + c for a in ('ba', 'ko', 'mi', 'ra', 'tsu', 'le') for b in ('ran', 'mel', 'dor', 'vi') for c in ('to', 'ska', 'ne', 'lum', 'gri')]
        self.list.load('\n'.join({' '.join(pick.sample(parts, pick.choice((1, 2, 2, 3)))) for _ in range(1300)}))
        self.assertGreater(len(self.names()), 1000)
        start = time.perf_counter()
        self.list.lookalikes()
        self.assertLess(time.perf_counter() - start, 3)


if __name__ == '__main__':
    unittest.main()
