"""Whole conversations. The AI is off, so these check the rules alone."""
from pathlib import Path
import unittest
from unittest import mock

from comichelper import chat, collect, library as lib, memory, search, talk


class MemoryTest(unittest.TestCase):
    def setUp(self):
        items = []
        def add(where, name, pages):
            path = Path('/Main', where, name + '.zip')
            series, volume, chapter, unsure = lib.parse(name)
            items.append(lib.Item(path, path.parent, where, series, volume, chapter, unsure, lib._tag(name), pages))
        for i in range(120):
            add('Comics/.singles', f'[{"Kuro" if i % 3 else "Ann Lee"}] {chr(65 + i // 26)}{chr(65 + i % 26)}one', 10 + i)
        for i in range(44):
            add('Comics/Romance', f'[Kuro] {chr(65 + i // 26)}{chr(65 + i % 26)}two', 20 + i)
        for i in (1, 2, 4):
            add('Manga/Action', f'Snow Letters ch {i}', 30)
        for i in (1, 3):
            add('Manga/Action', f'Steel Fang ch {i}', 40)
        self.library = lib.group(items)
        for patch in (mock.patch.object(chat, 'ask_model', side_effect=OSError), mock.patch.object(talk, 'awake', return_value=False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.memory = memory.Memory()

    def talk(self, *questions):
        for question in questions:
            result = self.memory.ask(question, self.library)
        return result

    def count(self, result):
        return sum(len(c.get('table', [])) for c in result['cards'])

    def test_that_folder(self):
        for second in ("what's in it", 'what is in there', 'show me that folder', 'whats in that folder'):
            self.memory.forget()
            self.assertIn('.singles folder has 120', self.talk('what is my biggest folder', second)['text'], second)
        self.assertIn('Comics/.singles, with 120', self.talk('what is my biggest folder', 'which folder is it')['text'])

    def test_which_folder_after_a_smaller_answer(self):
        self.assertIn('Manga/Action, with 5', self.talk('find similar titles in the manga folder', 'which folder is that')['text'])

    def test_which_of_those(self):
        found = self.talk('what is in the .singles folder', 'which of those are under 30 pages')
        self.assertEqual((self.count(found), [p['text'] for p in found['parts']]), (20, ['Folder: .singles', 'Under 30 pages']))
        self.assertEqual(self.count(self.talk('just the ones by Ann Lee')), 7)
        self.assertEqual(self.count(self.talk('show them')), 7)
        self.assertEqual(self.count(self.talk('longest first')), 7)

    def test_make_a_folder_of_those(self):
        for last in ('make a folder of those', 'put them in a new folder called Short', 'make a folder out of them', 'make a new folder with that'):
            self.memory.forget()
            made = self.talk('comics by Ann Lee under 30 pages', last)['make']
            self.assertEqual((made['onlyCount'], len(collect.find(self.library, {**made, 'paths': self.memory.lists[made['only']]})[0])), (7, 7), last)
        self.talk('what is in the romance folder')
        self.assertEqual(len(self.memory.lists[made['only']]), 7)
        self.assertNotIn('only', self.talk('make a folder with these authors: Kuro, Ann Lee')['make'])

    def test_what_about(self):
        self.assertIn('Romance folder has 44', self.talk('what is in the .singles folder', 'what about romance')['text'])
        self.memory.forget()
        self.assertEqual(self.count(self.talk('comics under 25 pages in the .singles folder', 'and in romance?')), 5)
        self.assertEqual(self.count(self.talk('what about under 30 pages')), 10)
        self.memory.forget()
        self.assertEqual(self.count(self.talk('comics by Ann Lee under 30 pages', 'what about Kuro')), 23)

    def test_titles(self):
        self.talk('what am i missing from snow letters')
        self.assertIn('Manga/Action (3 files)', self.talk('which folder is it in')['text'])
        self.talk('what am i missing from snow letters')
        self.assertEqual(self.talk('what about steel fang')['cards'][0]['strips'][0]['missing'], '2')

    def test_a_new_question_is_not_held_back(self):
        for question, expected in (('how many comics do i have', '169 comics'), ('what is my biggest folder', '.singles, with 120'), ('show me everything by Kuro', '124 comics by Kuro'),
                                   ('Sort by pages', '169 comics'), ('Which series are incomplete?', '2 of 2')):
            self.memory.forget()
            self.assertIn(expected, self.talk('what is in the romance folder', question)['text'], question)

    def test_more_ways_to_follow_up(self):
        self.assertIn('longest first', self.talk('comics by Ann Lee in the .singles folder', 'how long are they')['text'])
        self.assertIn('longest first', self.talk('sort them by pages')['text'])
        self.assertIn('40 comics in the .singles folder by Ann Lee', self.talk('how many are there')['text'])
        self.memory.forget()
        self.assertIn('44 comics in the Romance folder by Kuro', self.talk('show me everything by Kuro', 'how many of those are in romance')['text'])
        self.memory.forget()
        self.assertIn('40 comics in the .singles folder by Ann Lee', self.talk('what is in the .singles folder', 'and by ann lee?')['text'])
        self.memory.forget()
        self.assertIn('no comics in the Romance folder in series', self.talk('tell me about the romance folder', 'does it have any series')['text'])
        self.assertIn('Manga/Action', self.talk('do i have snow letters', 'where is it')['text'])
        self.memory.forget()
        self.assertEqual(self.count(self.talk('what is in the romance folder', 'which of those are under 25 pages', 'what about under 30 pages')), 10)
        self.memory.forget()
        self.assertIn('In the Romance folder: There are no numbered series', self.talk('what series are incomplete', 'which folder are they in', 'what about in romance')['text'])

    def test_author_not_in_that_folder(self):
        self.assertEqual(self.talk('what is in the romance folder', 'and by ann lee?')['text'], 'I found no comics in the Romance folder by Ann Lee. Without "Folder: Romance" there are 40.')

    def folder_question(self, question):
        self.memory.forget()
        return [p.value[0] for p in search.read(question, search.Shelf(self.library)).of('folder')]

    def test_several_folders(self):
        for i, where in enumerate(('Comics/Horror', 'Manga/Slice of Life', 'Manga/Food, Drink')):
            for n in range(5 + i):
                path = Path('/Main', where, f'[Kuro] {"Ghost" if n % 2 else "Owl"} {chr(65 + n)}{chr(65 + i)}q.zip')
                self.library += lib.group([lib.Item(path, path.parent, where, path.stem, None, None, False, lib._tag(path.stem), 10 * (n + 1))])
        for question, expected in (
                ('pull together things from romance, horror and action', 'Romance, Horror and Action'), ('pull together things from the romance folder and the horror folder', 'Romance and Horror'),
                ('things from these folders: horror, romance, slice of life', 'Horror, Romance and Slice of Life'), ('what is in horror and romance', 'Horror and Romance'),
                ('comics in the horor and romance folders', 'Horror and Romance'), ('comics in the horror and romanse folders', 'Horror and Romance'),
                ('from the folders horror romance action', 'Horror, Romance and Action'), ('comics from romance', 'Romance'), ('from food, drink and horror', 'Food, Drink and Horror'),
                ('from the romance folder with ghost in the title', 'Romance'), ('in romance by kuro and ann lee', 'Romance')):
            self.assertEqual(self.folder_question(question), expected.replace(' and ', ', ').split(', ') if 'Food' not in expected else ['Food, Drink', 'Horror'], question)
        made = self.talk('pull together things from horror, romance and food, drink under 35 pages by kuro with owl in the title')['make']
        self.assertEqual({k: v for k, v in made.items() if v}, {'authors': ['Kuro'], 'high': 34, 'title': 'owl', 'folder': 'Horror, Romance, Food, Drink'})
        self.assertEqual({(i.where, i.pages) for i in collect.find(self.library, made)[0]}, {('Comics/Horror', 10), ('Comics/Horror', 30), ('Manga/Food, Drink', 10), ('Manga/Food, Drink', 30)})
        self.memory.forget()
        self.assertIn('Horror and Romance folders have 49', self.talk('what is in horror and romance')['text'])
        self.assertEqual(self.count(self.talk('which of those are under 25 pages')), 7)
        self.assertIn('Romance and Horror folders', self.talk('what is in .singles', 'what about romance and horror')['text'])

    def test_the_rest_of_the_sentence_counts(self):
        for question, n in (('show me the kuro ones in .singles', 80), ('.singles folder but only under 20', 10), ('in the .singles folder by ann lee under 20 pages', 4),
                            ('what is in the .singles folder with AAone in the title', 1), ('show me the .singles folder AAone', 1)):
            self.memory.forget()
            self.assertEqual(self.count(self.talk(question)), n, question)

    def test_ways_to_ask_for_a_folder(self):
        for question in ('combine romance and action into a new folder called Mix', 'group things together from the romance and action folders', 'i want everything from romance and action in one place',
                         'pull together romance and action', 'grab everything from romance and action'):
            self.memory.forget()
            self.assertEqual(self.talk(question)['make']['folder'], 'Romance, Action', question)
        for question in ('what belongs together', 'which comics go together in romance', 'pull up everything from romance', 'group similar titles from romance', 'show me things from romance and action'):
            self.memory.forget()
            self.assertNotIn('make', self.talk(question), question)
        self.memory.forget()
        self.assertIn('shortest first', self.talk('can you get me the short ones from .singles and romance')['text'])

    def test_first_question_and_starting_over(self):
        self.assertEqual(self.count(self.talk('which of those are under 30 pages')), 30)
        self.assertIn('fresh', self.talk('start over')['text'])
        self.assertEqual((self.memory.request, self.memory.past), (None, []))


if __name__ == '__main__':
    unittest.main()
