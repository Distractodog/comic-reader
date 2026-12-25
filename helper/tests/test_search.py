"""What people type, and which comics should come back. The AI is off, so these check the rules alone."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from comichelper import chat, collect, library as lib, memory, tags, talk
import chat_messages as made


def bare(item):
    return re.sub(r'\[.*?\]|\(.*?\)', '', item.path.stem).strip().casefold()


def rows(result, library, lists):
    """The comics a reply holds, in the order the page shows them."""
    by_path = {str(i.path): i for t in library for i in t['items']}
    if 'make' in result:
        return collect.find(library, {**result['make'], 'paths': lists.get(result['make'].get('only'))})[0]
    out = []
    for card in result['cards']:
        inside = [by_path[r['id']] for r in card.get('table', [])] + [by_path[p] for p in card.get('ids', [])]
        if card.get('sort') in ('most', 'fewest'):
            inside.sort(key=made.longest if card['sort'] == 'most' else made.shortest)
        out += inside
    return out


def wrong(expected, result, library, lists=None):
    """What is wrong with a reply, or ''."""
    everything = [i for t in library for i in t['items']]
    if expected is None:                         # only there to move the conversation on
        return ''
    if isinstance(expected, tuple):
        return wrong(expected[0], result, library, lists) or wrong(expected[1], result, library, lists)
    got = rows(result, library, lists or {})
    horror = [i for i in everything if made.HORROR(i)]
    if isinstance(expected, str):
        known = lambda some: [i.pages for i in some if i.pages]
        if expected.startswith('NAME '):
            return '' if result.get('make', {}).get('name') == expected[5:] else f'name is {result.get("make", {}).get("name")!r}'
        if expected in ('THOSE HORROR', 'COPIES HORROR'):
            return '' if 0 < len(got) < (len(horror) if expected[0] == 'T' else 13) and all(map(made.HORROR, got)) else f'{len(got)} comics'
        if expected == 'BOTH ROMANCE':
            names = [{bare(i) for i in everything if i.where == where} for where in ('Read/Romance', 'Unread/Romance')]
            expected = made.Rule(lambda i: made.ROMANCE(i) and bare(i) in names[0] & names[1])
        else:
            facts = {'MOST COMMON': lambda: max(made.AUTHORS, key=lambda a: sum(a in f'{i.path.name} {i.credits}' for i in everything)),
                     'AVERAGE': lambda: rf'\b{round(sum(known(everything)) / len(known(everything)))}\b', 'TOTAL HORROR': lambda: f'{sum(known(horror)):,}'}
            pattern = facts[expected]() if expected in facts else expected
            return '' if re.search(pattern, result['text'], re.I) else f'answer lacks {pattern!r}'
    if isinstance(expected, int):
        return '' if len(got) == expected else f'{len(got)} comics, not {expected}'
    right = [i for i in everything if expected(i)]
    if expected.count is not None:
        if len(got) != min(expected.count, len(right)) or not all(map(expected, got)):
            return f'{len(got)} comics, {sum(map(expected, got))} of them fit'
        if expected.order:                       # any of the equally long ones will do
            return '' if list(map(expected.order, got)) == sorted(map(expected.order, right))[:expected.count] else 'not the first ones'
        return ''
    if {i.path for i in got} != {i.path for i in right}:
        return f'{len(got)} comics, not {len(right)}'
    if expected.order and list(map(expected.order, got)) != sorted(map(expected.order, right)):
        return 'wrong order'
    return ''


class SearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.taglist = tags.TagList(Path(folder.name, 'tags.json'))
        cls.taglist.load('\n'.join(made.TAGS))
        cls.library = lib.group(made.items())

    def setUp(self):
        for patch in (mock.patch.object(chat, 'ask_model', side_effect=OSError), mock.patch.object(talk, 'awake', return_value=False)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_all(self, conversations):
        for conversation in conversations:
            talk = memory.Memory()
            for message, expected in conversation:
                result = talk.ask(message, self.library, self.taglist)
                with self.subTest(message):
                    self.assertEqual(wrong(expected, result, self.library, talk.lists), '', result['text'][:300])

    def test_awkward_messages(self):
        self.run_all(made.FIRST)

    def test_tags_exclusions_and_conversations(self):
        self.run_all(made.SECOND)

    def test_other_wording(self):
        self.run_all(made.THIRD)

    def ask(self, *messages, library=None, taglist='default'):
        talk = memory.Memory()
        for message in messages:
            result = talk.ask(message, library or self.library, self.taglist if taglist == 'default' else taglist)
        return talk, result

    def test_a_part_can_be_taken_off(self):
        talk, result = self.ask('comedy and school comics by kuro in .singles under 40 pages, not monsters')
        self.assertEqual([p['text'] for p in result['parts']], ['Tag: comedy', 'Tag: school', 'By: Kuro', 'Folder: .singles', 'Under 40 pages', 'Not: monster'])
        self.assertEqual(wrong(made.tag('comedy') & made.SCHOOL & made.KURO & made.SINGLES & made.pages(1, 39) & ~made.tag('monster'), result, self.library), '')
        for gone, left in (('Tag: school', made.tag('comedy') & made.KURO & made.SINGLES & made.pages(1, 39) & ~made.tag('monster')), ('Not: monster', made.tag('comedy') & made.KURO & made.SINGLES & made.pages(1, 39)),
                           ('Under 40 pages', made.tag('comedy') & made.KURO & made.SINGLES), ('Folder: .singles', made.tag('comedy') & made.KURO), ('Tag: comedy', made.KURO)):
            result = talk.drop(next(p['id'] for p in result['parts'] if p['text'] == gone), self.library, self.taglist)
            self.assertEqual((wrong(left, result, self.library), gone in [p['text'] for p in result['parts']]), ('', False), gone)
        self.assertEqual(talk.drop(result['parts'][0]['id'], self.library, self.taglist)['parts'], [])
        self.assertEqual(memory.Memory().drop('x', self.library)['parts'], [])
        talk, result = self.ask('make a folder of horror by kuro')
        self.assertEqual(wrong(made.HORROR, talk.drop(result['parts'][1]['id'], self.library, self.taglist), self.library, talk.lists), '')

    def test_reply_is_plain_json(self):
        for message in ('comics by kuro not in romance', 'what belongs together', 'make a folder of 10 shortest comedy comics not by kuro', 'hey', 'zzzz'):
            result = json.loads(json.dumps(self.ask(message)[1]))
            self.assertEqual({'text', 'cards', 'parts', 'try', 'offline', 'title'} - set(result), set(), message)
            self.assertNotIn('shown', result)
        form = result = json.loads(json.dumps(self.ask('make a folder of 10 shortest comedy comics not by kuro')[1]['make']))
        self.assertEqual([p['text'] for p in form['also']], ['First 10', 'Shortest first', 'Tag: comedy', 'Not by: Kuro'])
        self.assertEqual(len(collect.find(self.library, form)[0]), 10)

    def test_rows_have_author_and_tags(self):
        row = next(r for r in self.ask('comics tagged comedy by kuro')[1]['cards'][0]['table'] if r['name'].startswith('[Kuro]'))
        self.assertEqual((row['author'], 'comedy' in row['tags'], set(row)), ('Kuro', True, {'id', 'name', 'where', 'pages', 'author', 'tags'}))
        table = self.ask('romance by author')[1]['cards'][0]
        names = [r['author'].casefold() for r in table['table']]
        self.assertEqual((table['sort'], names), ('author', sorted(names, key=lambda n: (not n, n))))

    def test_before_anything_is_read(self):
        library = lib.group(made.items(tagged=False))
        for message in ('comedy', 'comics without comedy', 'horror and school', 'what tags do i have'):
            result = self.ask(message, library=library)[1]
            self.assertIn('Read and tag', result['text'], message)
            self.assertEqual(result['cards'], [], message)
        self.assertIn('Read and tag', self.ask('make a folder of comedy comics', library=library)[1]['text'])
        self.assertEqual(wrong(made.HORROR, self.ask('horror', library=library)[1], library), '')
        self.assertIn('comedy', self.ask('comedy', library=library, taglist=None)[1]['text'])      # no list yet: simply not a word it knows

    def test_without_a_tag_list(self):
        self.assertEqual(wrong(made.tag('comedy') & made.KURO, self.ask('comedy by kuro', taglist=None)[1], self.library), '')

    def test_unread_comics_are_never_passed_off_as_checked(self):
        text = self.ask('.singles without comedy')[1]['text']
        unread = sum(made.SINGLES(i) and not i.read for t in self.library for i in t['items'])
        self.assertIn(f'{unread} others are not read yet', text)

    def test_the_ai_only_suggests(self):
        with mock.patch.object(chat, 'ask_model', return_value='{"kind": "duplicates"}'):
            result = self.ask('what is the best thing here')[1]
        self.assertEqual((result['cards'], result['try'][0], result['offline']), ([], 'Do I have any copies?', False))
        with mock.patch.object(chat, 'ask_model', return_value='nonsense'):
            self.assertTrue(self.ask('what is the best thing here')[1]['try'])

    def test_random_picks_stay_the_same(self):
        talk, first = self.ask('5 random comics by kuro')
        again = talk.ask('sort them by name', self.library, self.taglist)
        ids = lambda result: {r['id'] for c in result['cards'] for r in c['table']}
        self.assertEqual((len(ids(first)), ids(first)), (5, ids(again)))
        self.assertGreater(len({frozenset(ids(self.ask('5 random comics by kuro')[1])) for _ in range(5)}), 1)

    def test_newest_first(self):
        with tempfile.TemporaryDirectory() as folder:
            for n, name in enumerate(('Owl', 'Bat', 'Cat')):
                path = Path(folder, f'{name}.cbz')
                path.touch()
                os.utime(path, (n * 1000 + 1, n * 1000 + 1))
            result = self.ask('newest comics', library=lib.group(lib.scan([folder])[0]))[1]
        self.assertEqual(([r['name'] for r in result['cards'][0]['table']], result['cards'][0]['sort']), (['Cat.cbz', 'Bat.cbz', 'Owl.cbz'], 'given'))

    def test_no_comics_yet(self):
        for message in ('hey', 'comics by kuro', 'which series are incomplete', 'everything', 'make a folder of everything'):
            self.assertTrue(memory.Memory().ask(message, [], None)['text'], message)


if __name__ == '__main__':
    unittest.main()
