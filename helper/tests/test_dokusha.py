"""Against the real Dokusha connection, with a made-up library."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from comichelper import chat, dokusha, library as lib

SOURCE = Path(__file__).resolve().parents[2]
APP_PYTHON = Path(os.environ.get('LOCALAPPDATA', '')) / 'Dokusha' / 'venv' / 'Scripts' / 'python.exe'
PYTHON = APP_PYTHON if os.name == 'nt' and APP_PYTHON.is_file() else Path(sys.executable)
NAMES = ['Steel Fang 1', 'Steel Fang 2', 'Quiet Garden', '日本 [Kuro]']
MAKE = '''import sys; sys.path.insert(0, sys.argv[1] + "/src")
from PyQt6.QtCore import QCoreApplication
from app_info import *
QCoreApplication.setOrganizationName(APP_ORGANIZATION); QCoreApplication.setApplicationName(APP_INTERNAL_NAME)
import zipfile
from pathlib import Path
from library import Library
from library_scanner import LibraryScanner
with Library() as l:
    LibraryScanner(l, folder=Path(sys.argv[2])).run()'''


@unittest.skipUnless(SOURCE.is_dir() and PYTHON.is_file(), 'Dokusha is not on this computer')
class DokushaTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(home.cleanup)
        self.home, comics = Path(home.name), Path(home.name, 'comics')
        comics.mkdir()
        import zipfile
        for name in NAMES:
            with zipfile.ZipFile(comics / f'{name}.cbz', 'w') as z:
                z.writestr('1.png', b'not a picture')
        self.files = {name: str(comics / f'{name}.cbz') for name in NAMES}
        (self.home / 'mcp.json').write_text(json.dumps({'mcpServers': {'dokusha': {'command': str(PYTHON), 'args': [str(SOURCE / 'tools/library_mcp.py'), '--simple']}}}))
        for patch in (mock.patch.dict(os.environ, DOKUSHA_DATA=str(self.home / 'data'), DOKUSHA_MCP=str(self.home / 'mcp.json')),):
            patch.start()
            self.addCleanup(patch.stop)
        subprocess.run([PYTHON, '-c', MAKE, SOURCE, comics], check=True, capture_output=True, timeout=60)
        self.dokusha = dokusha.Dokusha(self.home)
        self.addCleanup(self.dokusha.link.close)

    def comic(self, name, tags):
        item = lib.Item(Path(self.files.get(name, f'/elsewhere/{name}.cbz')), self.home, '', name, None, None, False, None, 1, '')
        item.read, item.tags = True, tuple(tags)
        return item

    def tags(self):
        return {c['title']: sorted(c['tags']) for c in self.dokusha.link.call('find_comics')['comics']}

    def say(self, question, shown=(), **form):
        with mock.patch.object(chat, 'ask_model', return_value=json.dumps(form)):
            return self.dokusha.ask(question, list(shown))

    def test_tags_follow(self):
        fang = NAMES[0]
        self.dokusha.link.call('change_tags_by_file', add={self.files[fang]: ['my own']})
        self.assertEqual(self.dokusha.sync([self.comic(fang, ['horror', 'school']), self.comic(NAMES[3], ['maid']), self.comic('gone', ['x'])]), {'changed': 2, 'missing': 1})
        self.assertEqual(self.dokusha.sync([self.comic(fang, ['horror', 'school'])]), {'changed': 0, 'missing': 0})
        self.dokusha.sync([self.comic(fang, ['horror'])])
        have = self.tags()
        self.assertEqual(sorted(sum(have.values(), [])), ['horror', 'maid', 'my own'])
        self.assertIn(['horror', 'my own'], have.values())

    def test_change_needs_the_button(self):
        reply = self.say('tag Steel Fang as Horror', do='add_tags', text='Steel Fang', tags=['Horror'])
        self.assertEqual(len(reply['cards'][0]['members']), 2, reply)
        self.assertEqual(sum(self.tags().values(), []), [])
        self.dokusha.carry_out(reply['dokusha']['id'])
        self.assertEqual(sum(self.tags().values(), []), ['Horror', 'Horror'])
        with self.assertRaises(ValueError):
            self.dokusha.carry_out(reply['dokusha']['id'])
        reply = self.say('mark these as read', [self.files[NAMES[2]], '/x/other.cbz'], do='mark', mark='read')
        self.assertIn('1 of the ones listed is not in Dokusha', reply['text'])
        self.dokusha.carry_out(reply['dokusha']['id'])
        self.assertEqual(self.dokusha.link.call('find_comics', status='read')['total'], 1)
        reply = self.say('put my Horror comics on a shelf called Weekend', do='put_on_shelf', having_tags=['Horror'], shelf='Weekend')
        self.assertIn('2 comics', self.dokusha.carry_out(reply['dokusha']['id'])['text'])
        self.assertIn('Did you mean Horror', self.say('which horor comics are in dokusha', do='list', having_tags=['horor'])['text'])

    def test_no_guessing(self):
        for question, form in (('tag Steel Fang', dict(do='add_tags', text='Steel Fang', tags=['invented'])), ('tag as horror', dict(do='add_tags', tags=['horror'])),
                               ('tag these as horror', dict(do='add_tags', tags=['horror'])), ('shelf please', dict(do='unclear'))):
            self.assertNotIn('dokusha', self.say(question, **form), question)

    def test_starts_again_after_a_stop(self):
        self.tags()
        self.dokusha.link.process.kill()
        self.dokusha.link.process.wait()
        self.assertEqual(len(self.tags()), 4)

    def test_which_messages(self):
        for yes in ('tag these as horror', 'mark those as read', 'put these on a shelf called X', 'can you add the tag horror to these', 'take the tag horror off these', 'what is unread in dokusha'):
            self.assertTrue(self.dokusha.wants(yes), yes)
        for no in ('comics tagged horror', 'which series are incomplete?', 'only horror', 'make a folder of these', 'remove the horror tag', 'unread romance', 'what tags are there'):
            self.assertFalse(self.dokusha.wants(no), no)
        with mock.patch.dict(os.environ, DOKUSHA_MCP='/nowhere'):
            self.assertFalse(self.dokusha.wants('tag these as horror'))


if __name__ == '__main__':
    unittest.main()
