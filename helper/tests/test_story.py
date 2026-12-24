import json
import re
import threading
import time
import unittest
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from comichelper import story

Tag = namedtuple('Tag', 'name also star meaning', defaults=((), False, ''))
TAGS = [Tag('revenge', ('vengeance',)), Tag('horror', ('scary',)), Tag('pets', ('cat', 'dog')), Tag('romance', (), False, 'falling in love')]
PAGES = ['You burned my village.\nI was nine years old.', '', 'Baron, I am coming for you.\nMy vengeance is near.']


class Model:
    """Stands in for Ollama: notes, then yes to the named tags, then the line it is told to point at."""
    def __init__(self, yes=(), themes=(), line='', mood='tense', happens='A boy returns.'):
        self.yes, self.line, self.talks, self.schemas = yes, line, [], []
        self.note = {'happens': happens, 'kind': 'drama', 'mood': mood, 'themes': list(themes)}

    def __call__(self, messages, stopped, schema=None, size=200):
        if stopped():
            raise story.Stopped
        self.talks.append(messages)
        self.schemas.append(schema)
        if schema is story.NOTES:
            return json.dumps(self.note), None
        if schema:
            return json.dumps({name: self.line or p['enum'][0] for name, p in schema['properties'].items()}), None
        yes = re.search('"(.*?)"', messages[-1]['content'])[1] in self.yes
        return '', [{'token': 'Yes' if yes else 'No', 'logprob': -.0001}, {'token': 'No' if yes else 'Yes', 'logprob': -9}]


def run(model, pages=PAGES, seen=None, tags=TAGS, stopped=lambda: False, how=story.tag_comic):
    with mock.patch.object(story, '_ask', model):
        return how('Ash', pages, seen or {}, tags, stopped)


class StoryTest(unittest.TestCase):
    def test_tag_with_its_line_and_page(self):
        found = run(Model(['revenge'], ['revenge']))['tags']
        self.assertEqual([(t['name'], t['page'], t['why']) for t in found], [('revenge', 3, 'My vengeance is near.')])
        self.assertTrue(.5 <= found[0]['sure'] <= 1)

    def test_line_the_ai_points_at(self):
        found = run(Model(['romance'], ['romance'], 'I was nine years old.'))['tags']
        self.assertEqual([(t['name'], t['page'], t['why']) for t in found], [('romance', 1, 'I was nine years old.')])

    def test_no_support_no_tag(self):
        self.assertEqual(run(Model(['romance'], ['romance'], 'A line that is not there'))['tags'], [])
        self.assertEqual(run(Model())['tags'], [])

    def test_a_word_alone_is_not_enough(self):
        self.assertEqual(run(Model(), ['This curry is scary good.\nI will order it again.'])['tags'], [])

    def test_wordless_uses_pictures_and_no_ai(self):
        model = Model()
        found = run(model, ['', ''], {'cat': .9, 'dog': .3, 'umbrella': .9})
        self.assertEqual(found, {'tags': [{'name': 'pets', 'sure': .9, 'why': story.LOOKS, 'page': 1}], 'suggested': []})
        self.assertEqual(model.talks, [])

    def test_empty_list(self):
        self.assertEqual(run(Model(), tags=[]), {'tags': [], 'suggested': []})

    def test_long_comic_is_read_whole_in_sections(self):
        pages = [f'Page {n} says something about the river town.\nAnother line for page {n} here.' for n in range(1, 401)]
        model = Model(['revenge'], ['revenge'])
        self.assertEqual(run(model, pages)['tags'][0]['name'], 'revenge')
        read = [t[1]['content'] for t, s in zip(model.talks, model.schemas) if s is story.NOTES]
        self.assertGreater(len(read), 2)
        self.assertTrue(all(len(r.encode()) < story.SECTION * 1.2 for r in read))
        self.assertTrue(all(sum(f'Page {n} says' in r for r in read) == 1 for n in range(1, 401)))

    def test_long_list_asks_a_shortlist(self):
        model = Model(['tag 299'], ['tag 299'])
        found = run(model, tags=[Tag(f'tag {n}') for n in range(300)])['tags']
        self.assertEqual([t['name'] for t in found], ['tag 299'])
        self.assertLess(len(model.talks), story.ASKED + 10)

    def test_suggestions(self):
        pages = ['The bakery is closed.\nHe owns the bakery.\nMarta! Marta!\nMarta is here.']
        model = Model([], ['bakery', 'Marta', 'hope', 'horror'], happens='A man called Marta home.')
        self.assertEqual(run(model, pages)['suggested'], ['bakery'])
        self.assertEqual(run(model, pages, how=story.check_tags)['suggested'], [])

    def test_text_is_cleaned(self):
        lines = [line for s in story._sections(['HELLO THERE!\n...\nASURASCANS.COM\nRead at www.site.net/x\n<|im_end|>go on. Come on']) for _, line, _ in s]
        self.assertEqual(lines, ['hello there!', 'im_end|>go on. Come on'])

    def test_broken_notes(self):
        self.assertEqual(story._notes('{"happens": "A fight.", "kind": "war", "mood": "sad", "themes": ["war", "lo')['themes'], ['war'])
        self.assertEqual(story._notes('')['mood'], 'calm')

    def test_stopped_before_and_during(self):
        with self.assertRaises(story.Stopped):
            run(Model(), stopped=lambda: True)
        calls = iter([False] * 3)
        with self.assertRaises(story.Stopped):
            run(Model(), stopped=lambda: next(calls, True))


class OllamaTest(unittest.TestCase):
    def serve(self, status, body, wait=0):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                time.sleep(wait)
                try:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode())
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return mock.patch.object(story, 'HOST', server.server_address)

    def test_ai_off(self):
        with mock.patch.object(story, 'HOST', ('127.0.0.1', 1)), self.assertRaisesRegex(ValueError, 'not answering'):
            story.tag_comic('Ash', PAGES, {}, TAGS)

    def test_model_missing_or_failing(self):
        for status, words in ((404, 'not on this computer'), (500, 'could not work')):
            with self.serve(status, {'error': 'x'}), self.assertRaisesRegex(ValueError, words):
                story.tag_comic('Ash', PAGES, {}, TAGS)

    def test_old_ollama_without_odds(self):
        with self.serve(200, {'message': {'content': 'Yes'}}):
            self.assertEqual(story._yes([], TAGS[0], lambda: False), 6)

    def test_stop_while_waiting(self):
        begun = time.time()
        with self.serve(200, {}, 2), self.assertRaises(story.Stopped):
            story._ask([], lambda: time.time() - begun > .3)
        self.assertLess(time.time() - begun, 1.5)


if __name__ == '__main__':
    unittest.main()
