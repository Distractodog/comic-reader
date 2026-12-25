"""Which questions go to the AI, and what comes back. The AI itself is played by a small server."""
import http.server
import json
import threading
import unittest
from unittest import mock

from comichelper import chat, library as lib, memory, talk
import chat_messages as made

LIFE = '''what is the capital of france|who won the world cup in 2018|tell me a joke|how do i cook rice|write a short poem about winter|explain how black holes work|what does isekai mean
who is the main character of naruto|what is the difference between manga and manhwa|how are you|who are you|what is love|can you translate good morning to japanese|why is the sky blue
is horror better than romance|what's a good horror movie|how long does it take to fly to japan|what year did dragon ball start|give me a tip for sleeping better|how do trains work
what does kuro mean in japanese|summarize the plot of one piece|do you like cats|my cat is sick what should i do|how many pages does war and peace have|what time is it|how do i clean up a wine stain'''.replace('\n', '|').split('|')
COMICS = '''what should i read next|i feel like reading something scary|recommend me something good|do i have bleach|whats in the cooking folder|naruto|horror|who is junji ito|how many comics do i have|which series are incomplete|what is in romance
is steel fang in the horror folder|can you delete naruto|zzzz|what tags do i have|how many horror comics are under 30 pages|show me naruto|hello|thanks|help|what can you do|comics by nobody'''.replace('\n', '|').split('|')


class FakeAI(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.sent.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        self.send_response(200)
        self.end_headers()
        for word in ('It ', 'is ', 'Paris.'):
            self.wfile.write(json.dumps({'message': {'content': word}}).encode() + b'\n')

    def log_message(self, *_):
        pass


class TalkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = lib.group(made.items())

    def setUp(self):
        self.ai = http.server.HTTPServer(('127.0.0.1', 0), FakeAI)
        self.ai.sent = []
        threading.Thread(target=self.ai.serve_forever, daemon=True).start()
        self.addCleanup(self.ai.server_close)
        self.addCleanup(self.ai.shutdown)
        for patch in (mock.patch.object(chat, 'API', f'http://127.0.0.1:{self.ai.server_address[1]}'), mock.patch.object(talk, 'awake', return_value=True),
                      mock.patch.object(chat, 'ask_model', side_effect=OSError)):
            patch.start()
            self.addCleanup(patch.stop)

    def finish(self, talk_):
        while not (t := talk_.talk.so_far(10**6))['done']:
            pass
        return t

    def test_who_answers(self):
        for wanted, questions in ((True, LIFE), (False, COMICS)):
            for question in questions:
                with self.subTest(question):
                    self.assertEqual(bool(memory.Memory().ask(question, self.library).get('talk')), wanted)

    def test_a_conversation(self):
        m = memory.Memory()
        self.assertEqual(m.ask('what is the capital of france', self.library)['talk'], True)
        self.assertEqual(self.finish(m), {'text': 'It is Paris.', 'done': True, 'failed': False})
        for more in ('why?', 'and of germany', 'tell me more', 'how big is it'):
            self.assertTrue(m.ask(more, self.library).get('talk'), more)
            self.finish(m)
        self.assertEqual([s['content'] for s in self.ai.sent[1]['messages'][1:]], ['what is the capital of france', 'It is Paris.', 'why?'])
        self.assertFalse(m.ask('horror comics by kuro', self.library).get('talk'))
        self.assertIn('Horror', str(m.ask('only under 30 pages', self.library)['parts']))      # the list goes on as before
        self.assertIn('came from', m.ask('why', self.library)['text'])
        m.forget()
        self.assertEqual(m.talk.said, [])

    def test_sums(self):
        for question, told in (("what's 23 * 47", '1,081'), ('10/4', '2.5'), ('what is (2+3) x 4?', '20'), ('1,000 - 1', '999')):
            self.assertEqual(memory.Memory().ask(question, self.library)['text'], told)
        for question in ('5/0', '2018', '1-', 'under 30'):
            self.assertIsNone(talk.worked_out(question))

    def test_without_the_ai(self):
        with mock.patch.object(talk, 'awake', return_value=False):
            result = memory.Memory().ask('what is the capital of france', self.library)
        self.assertEqual((result['offline'], 'talk' in result), (True, False))
        self.ai.shutdown()
        self.ai.server_close()
        m = memory.Memory()
        m.ask('what is the capital of france', self.library)
        self.assertEqual((self.finish(m)['failed'], m.talk.said), (True, []))


if __name__ == '__main__':
    unittest.main()
