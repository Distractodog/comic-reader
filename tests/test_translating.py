"""Translating a comic, with folders that stand in for Manga Drop. Run: python -m unittest discover tests"""
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base  # sets DOKUSHA_DATA before anything else
import translating
from library import Library
from main_window import MainWindow

setUpModule = base.setUpModule


class Translate(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(home.cleanup)
        self.places = [Path(home.name, n) for n in ("in", "out", "bad")]
        for p in (*self.places, self.places[0] / "Done"):
            p.mkdir()
        Path(home.name, "config.json").write_text(json.dumps(dict(zip(("inbox", "outbox", "problems"), map(str, self.places)))))
        for p in (mock.patch.dict(os.environ, DOKUSHA_MANGADROP=home.name), mock.patch.object(translating, "_start_manga_drop"),
                  mock.patch.object(translating, "_running", return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        Path(translating._default_db_path()).with_name("translating.json").unlink(missing_ok=True)
        self.window = MainWindow()
        self.window.resize(1366, 768)
        self.window.show()
        base.spin(0.5)
        self.shelf = self.window._bookshelf
        self.t = self.shelf.translator
        self.lib = self.window._library
        self.addCleanup(self.window.close)
        self.comic = next(c for c in self.lib.get_all_comics() if "Beta" in c.file_path and "English" not in c.file_path)

    def finish(self, job, partial=False):
        """What Manga Drop does at the end."""
        inbox, outbox, bad = self.places
        shutil.copy(inbox / job["name"], outbox / job["name"])
        shutil.move(inbox / job["name"], (bad if partial else inbox / "Done") / job["name"])
        self.t.check()
        base.spin(1)

    def test_whole_way(self):
        original = Path(self.comic.file_path)
        before = original.read_bytes()
        self.lib.add_tags_to_comics([self.comic.id], ["Horror"])
        self.window._open_comic_from_bookshelf(str(original))
        base.spin(1)
        self.assertEqual(self.window._reader_bar._translate_btn._words, "Translate")
        self.assertFalse(self.window._reader_bar._translate_btn.isHidden())
        self.window._translate_current()
        base.spin(0.6)
        job = self.t.jobs[0]
        self.assertEqual(job["state"], "waiting")
        self.assertEqual(self.window._reader_bar._translate_btn._words, "Translating")
        self.assertEqual(self.t.start([self.comic.id]), 0, "not twice")
        self.places[1].joinpath("_status.txt").write_text(f"Current: {job['name']} \u2014 page 2/3: reading\nQueue: 1\n", encoding="utf-8")
        self.t.check()
        self.assertEqual(self.t.short(self.comic.id), "Translating, page 2 of 3")
        self.assertEqual(self.window._reader_bar._translate_btn._words, "Translating 33%")
        with zipfile.ZipFile(self.places[0] / "Aaa from elsewhere.zip", "w") as z:
            for i in range(10):
                z.writestr(f"{i}.png", b"x")
        rows = self.t.queue()
        self.assertEqual([(r["pages"], r["page"], bool(r["job"])) for r in rows], [(3, 2, True), (10, 0, False)])
        self.assertEqual([round(r["ends"]) for r in rows], [110, 660])
        self.finish(job)
        self.assertEqual(job["state"], "ready", job)
        english = self.lib.get_comic_by_id(job["english"])
        self.assertEqual(Path(english.file_path).parent, original.parent)
        self.assertTrue(english.title.endswith("(English)"))
        self.assertTrue(english.cover_path)
        self.assertEqual(self.lib.get_tags_for_comic(english.id), ["Horror"])
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(list(self.places[0].rglob("Beta*")) + list(self.places[1].glob("*.cbz")), [])
        with mock.patch.object(translating.QFile, "moveToTrash", side_effect=lambda p: (os.remove(p) or True, "")) as trash:
            self.shelf._drop_originals([job])
        trash.assert_called_once_with(str(original))
        self.assertIsNone(self.lib.get_comic_by_id(self.comic.id))
        self.assertTrue(Path(english.file_path).is_file())
        self.assertEqual(self.t.jobs, [])
        Path(english.file_path).rename(original)  # as it was, for the other tests
        self.lib.remove_comic(english.id)
        base.LibraryScanner(self.lib, folder=base.COMICS).run()

    def test_failed_partial_cancel_and_restart(self):
        ids = [c.id for c in self.lib.get_all_comics() if "Alpha" in c.file_path and "English" not in c.file_path]
        self.t.start(ids)
        base.spin(0.8)
        one, two = self.t.jobs
        (self.places[2] / (one["name"] + ".problem.txt")).write_text("One\n\nNo text was found.")
        shutil.move(self.places[0] / one["name"], self.places[2] / one["name"])
        self.t.check()
        self.assertEqual((one["state"], one["why"]), ("failed", "No text was found."))
        self.assertEqual(self.shelf._translate_bar.height(), 88 + 3)
        again = Path(self.t._file).read_text(encoding="utf-8")
        self.assertEqual(json.loads(again)[1]["state"], "waiting", "kept for the next start")
        self.finish(two, partial=True)
        self.assertIn("could not be translated", self.t.describe(two))
        os.remove(two["file"])
        self.assertIn("kept the original", self.t.drop_original(two))
        self.assertTrue(Path(two["source"]).is_file())
        self.lib.remove_comic(two["english"])
        self.t.forget(two)
        self.t.start([one["comic"]])
        base.spin(0.6)
        self.t.cancel(self.t.jobs[0])
        self.assertEqual((self.t.jobs, list(self.places[0].glob("*.cbz"))), ([], []))

    def test_not_offered_without_manga_drop(self):
        with mock.patch.dict(os.environ, DOKUSHA_MANGADROP="/nowhere"):
            self.assertFalse(self.t.available)
            self.assertEqual(self.t.start([self.comic.id]), 0)


class Page(Translate):
    test_whole_way = test_failed_partial_cancel_and_restart = test_not_offered_without_manga_drop = None

    def test_queue_page(self):
        from PyQt6.QtWidgets import QLabel, QPushButton
        self.assertFalse(self.window._sidebar._btn_translations.isHidden())
        self.window._sidebar._btn_translations.click()
        base.spin(0.4)
        page = lambda: self.shelf._grid_widget.findChild(translating.TranslationsPage)
        words = lambda: " | ".join(w.text() for w in page()._body.findChildren(QLabel))
        self.assertIn("Nothing to translate", words())
        ids = [c.id for c in self.lib.get_all_comics() if "Alpha" in c.file_path]
        self.t.start(ids)
        base.spin(0.6)
        self.assertIn("To translate: 2 comics, 6 pages, about 6 min", words())
        self.assertIn("ready", words())
        self.assertTrue(self.shelf._translate_bar.isHidden())
        next(b for b in page()._body.findChildren(QPushButton) if b.text() == "Cancel").click()
        base.spin(0.3)
        self.assertIn("1 comic, 3 pages", words())
        self.window._sidebar._btn_home.click()
        base.spin(0.4)
        self.assertFalse(self.shelf._translate_bar.isHidden())
        self.t.cancel(self.t.jobs[0])
        base.spin(0.1)
        self.assertTrue(self.shelf._translate_bar.isHidden())

    def test_times(self):
        self.assertEqual([translating._about(s) for s in (5, 1500, 3600, 7800)],
                         ["about 1 min", "about 25 min", "about 1 h", "about 2 h 10 min"])
        self.assertIn("tomorrow", translating._clock(86400))


if __name__ == "__main__":
    unittest.main()
