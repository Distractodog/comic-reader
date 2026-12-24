import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

from comichelper import __main__ as app, chat, library as lib


class AppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)      # pages.json may still be being saved
        self.addCleanup(folder.cleanup)
        self.comics = Path(folder.name, 'comics')
        self.comics.mkdir()
        for n in (1, 2, 4):
            (self.comics / f'Demon Slayer ch {n}.cbz').touch()
        settings = Path(folder.name, 'settings.json')
        settings.write_text(json.dumps({'folders': [str(self.comics)]}), encoding='utf-8-sig')
        server = app.Server(('127.0.0.1', 0), app.Handler)
        port = server.server_address[1]
        for patch in (mock.patch.object(app, 'SETTINGS', settings), mock.patch.object(app, 'PORT', port)):
            patch.start()
            self.addCleanup(patch.stop)
        self.address = f'http://127.0.0.1:{port}'
        server.library = app.Library()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, path, body=None, **headers):
        headers = {'Origin': self.address, **headers}
        request = urllib.request.Request(self.address + path, None if body is None else json.dumps(body).encode(), headers)
        with urllib.request.urlopen(request, timeout=10) as reply:
            return json.load(reply)

    def test_ask_with_and_without_the_model(self):
        with mock.patch.object(chat, 'ask_model', return_value='{"action": "incomplete", "title": "Invented"}'):
            found = self.call('/ask', {'question': 'any gaps?'})
        self.assertEqual((found['cards'][0]['strips'][0]['missing'], found['offline'], found['title']), ('3', False, ''))
        with mock.patch.object(chat, 'ask_model', side_effect=OSError):
            found = self.call('/ask', {'question': "what's missing from it"})
        self.assertEqual((found['cards'][0]['strips'][0]['missing'], found['offline'], found['title']), ('3', False, ''))

    def test_folders_and_state(self):
        self.call('/scan', {})
        self.assertEqual(self.call('/state')['summary'], '3 comics: 1 series and 0 one-offs')
        self.assertTrue(app.running(app.PORT))
        made = self.comics.parent / app.collect.HOME / 'Short reads'      # copies made here are not counted again
        inside = self.comics / 'Horror'
        self.assertEqual(self.call('/folders', {'folders': [str(made), str(inside), str(self.comics)]})['folders'], [str(self.comics)])
        self.assertEqual(self.call('/folders', {'folders': []})['folders'], [])
        self.assertEqual(len(list(self.comics.iterdir())), 3)

    def test_one_folder_can_be_asked_about(self):
        for name in ('Action/Foo ch 2.cbz', 'Drama/Missing.cbz'):
            path = self.comics / name
            path.parent.mkdir()
            path.touch()
        self.call('/scan', {})
        with mock.patch.object(chat, 'ask_model', return_value='{"action": "incomplete", "title": "Action"}'):
            found = self.call('/ask', {'question': 'what is missing in the action folder'})
        self.assertEqual(([c['title'] for c in found['cards']], found['cards'][0]['where']), (['Foo'], 'Action'))

    def test_what_goes_with_a_title_in_a_big_folder(self):
        for n in range(101):
            (self.comics / f'{chr(97 + n % 26) * 5}{chr(97 + n // 26) * 5}.cbz').touch()
        (self.comics / 'Demon Slayer Extra Stories.cbz').touch()
        self.call('/scan', {})
        with mock.patch.object(chat, 'ask_model', return_value='{"action": "together", "title": "Demon Slayer"}'):
            found = self.call('/ask', {'question': 'what goes with demon slayer'})
        self.assertEqual([c['title'] for c in found['cards']], ['Demon Slayer + Demon Slayer Extra Stories'])

    def test_requests_to_change_files_are_declined(self):
        self.assertIn('cannot move, mark or delete', self.call('/ask', {'question': 'delete the copies'})['text'])
        self.assertTrue(self.call('/ask', {'question': 'can you suggest renames'})['tidy'])

    def test_naming_a_folder_always_finds_it(self):
        for name in ('Old_Stuff/Cat.cbz', 'Old_Stuff/Dog.cbz', 'Horror/Deep/Owl.cbz'):
            path = self.comics / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.call('/scan', {})
        for question, folder in (('tell me about old stuff', 'Old_Stuff'), ('whats in horror', 'Horror'), ('what about the horor folder', 'Horror'),
                                 ('look at the folder called deep', 'Deep')):
            with mock.patch.object(chat, 'ask_model', return_value='{"action": "talk", "title": ""}'):
                self.assertIn(f'The {folder} folder has', self.call('/ask', {'question': question})['text'], question)

    def test_a_part_of_the_search_can_be_taken_off(self):
        (self.comics / 'Horror').mkdir()
        for name in ('[Kuro] Owl {school, tanaka}', '[Kuro] Bat', 'Cat by Kuro', '[Tanaka] Dog'):
            (self.comics / 'Horror' / f'{name}.cbz').touch()
        self.call('/scan', {})
        found = self.call('/ask', {'question': 'horror comics by kuro'})
        self.assertEqual(([p['text'] for p in found['parts']], len(found['cards'][0]['table'])), (['Folder: Horror', 'By: Kuro'], 3))
        left = self.call('/drop', {'id': found['parts'][1]['id']})
        self.assertEqual(([p['text'] for p in left['parts']], len(left['cards'][0]['table'])), (['Folder: Horror'], 4))
        self.assertEqual(len(self.call('/ask', {'question': 'comics by tanaka'})['cards'][0]['table']), 1)      # tags at the end of a name are not its author

    def test_other_websites_are_refused(self):
        for headers in ({'Origin': 'https://example.com'}, {'Host': 'example.com'}):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.call('/folders', {'folders': []}, **headers)
            self.assertEqual(caught.exception.code, 403)
            caught.exception.close()


class TagsTest(unittest.TestCase):
    def test_dokushas_own_tags_count(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            db, comic = Path(folder, 'library.db'), Path(folder, 'Owl.cbz')
            link = sqlite3.connect(db)
            link.executescript('CREATE TABLE comics (id, file_path); CREATE TABLE tags (id, name); CREATE TABLE comic_tags (comic_id, tag_id);')
            link.execute('INSERT INTO comics VALUES (1, ?)', (str(comic),))
            link.execute("INSERT INTO tags VALUES (7, 'horror')")
            link.execute('INSERT INTO comic_tags VALUES (1, 7)')
            link.commit()
            link.close()
            with mock.patch.dict(os.environ, DOKUSHA_DB=str(db)):
                self.assertEqual(app.Library.dokusha_tags(), {os.path.normcase(comic): ('horror',)})
            with mock.patch.dict(os.environ, DOKUSHA_DB=str(db) + 'x'):
                self.assertEqual(app.Library.dokusha_tags(), {})


class EndTest(unittest.TestCase):
    def test_it_stops_after_dokusha_closes_and_not_before(self):
        code = ("import time, types\nfrom comichelper import __main__ as m\nm.PORTS = (0,)\nm.chat.start_ollama = lambda: None\n"
                "m.time = types.SimpleNamespace(time=time.time, sleep=lambda s: time.sleep(s / 300))\nm.main()")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            env = {**os.environ, 'COMICHELPER_SETTINGS': str(Path(folder, 'settings.json')), 'COMICHELPER_DATA': folder}
            run = subprocess.Popen([sys.executable, '-c', code], cwd=Path(__file__).parents[1], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.addCleanup(run.stdout.close)
            run.stdout.readline()
            with self.assertRaises(subprocess.TimeoutExpired):
                run.wait(1.5)
            run.stdin.close()
            self.assertEqual(run.wait(5), 0)


if __name__ == '__main__':
    unittest.main()
