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
        self.assertEqual([round(r["ends"]) for r in rows], [12, 72])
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

    def translated(self, job, index, names=("[x] 0.png", "[x] 1.png", "[x] 2.png"), colour=(250, 0, 0)):
        """What Manga Drop leaves for a page that is done."""
        folder = self.places[0].parent / "live" / job["name"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "pages.json").write_text(json.dumps(names))
        base.Image.new("RGB", (200, 300), colour).save(folder / f"{index}.png")
        (folder / f"{index}.png").rename(folder / f"{index}.page")
        self.places[1].joinpath("_status.txt").write_text(
            f"Current: {job['name']} \u2014 page {index + 2}/3: x\nQueue: 1\n", encoding="utf-8")
        self.t.check()

    def red(self):
        pixel = self.window.viewer._source_pixmap.toImage().pixelColor(5, 5)
        return pixel.red() > 200 and pixel.green() < 60

    def test_read_while_it_translates(self):
        w = self.window
        w._open_comic_from_bookshelf(self.comic.file_path)
        base.spin(1)
        if w._webtoon_mode:
            w._toggle_webtoon()
        if w._spread_mode:
            w._toggle_spread()
        w._translate_current()
        base.spin(0.6)
        job = self.t.jobs[0]
        self.assertFalse(self.red())
        w.viewer.zoom_in()
        w.viewer.zoom_in()
        base.spin(1)
        w.viewer.verticalScrollBar().setValue(40)
        zoom, at = w.viewer._zoom_factor, w.viewer.verticalScrollBar().value()
        self.assertEqual(at, 40)
        self.translated(job, 0)
        base.spin(0.6)
        self.assertTrue(self.red(), "the page on screen turned English")
        self.assertEqual((w.viewer._zoom_factor, w.viewer.verticalScrollBar().value()), (zoom, at))
        w._current_page = 1
        w._show_current_page()
        base.spin(0.5)
        self.assertFalse(self.red(), "not done yet")
        self.translated(job, 1)
        base.spin(0.6)
        self.assertTrue(self.red())
        w._toggle_webtoon()
        base.spin(0.8)
        w._webtoon_viewer._scroll_to(2)
        base.spin(0.6)
        self.assertLess(w._webtoon_viewer._originals[2].pixelColor(5, 5).red(), 200)
        self.translated(job, 2)
        base.spin(0.8)
        self.assertGreater(w._webtoon_viewer._originals[2].pixelColor(5, 5).red(), 200)
        w._toggle_webtoon()
        base.spin(0.4)
        # Finished: Manga Drop's folder goes, and the pages come from the new comic.
        with zipfile.ZipFile(self.places[0] / job["name"]) as z:
            names = z.namelist()
        red = Path(self.places[0].parent, "r.png")
        base.Image.new("RGB", (200, 300), (250, 0, 0)).save(red)
        with zipfile.ZipFile(self.places[0] / job["name"], "w") as z:
            for n in names:
                z.write(red, n)
        self.finish(job)
        self.assertEqual(job["state"], "ready", job)
        shutil.rmtree(self.places[0].parent / "live")
        w._cache.clear()
        w._current_page = 1
        w._show_current_page()
        base.spin(0.5)
        self.assertTrue(self.red())
        w._back_to_library()
        self.assertEqual(self.lib.get_comic_by_id(job["english"]).current_page, 1)
        # The original itself is as it was.
        w._open_comic_from_bookshelf(self.comic.file_path)
        base.spin(1)
        self.assertFalse(self.red())
        w._back_to_library()
        self.lib.remove_comic(job["english"])
        os.remove(job["file"])
        self.t.forget(job)

    def test_open_from_the_bar_and_a_repacked_comic(self):
        from PyQt6.QtWidgets import QPushButton
        self.t.start([self.comic.id])
        base.spin(0.6)
        job = self.t.jobs[0]
        self.translated(job, 0, ("0001.png", "0002.png", "0003.png"))
        base.spin(0.3)
        buttons = self.shelf._translate_bar.findChildren(QPushButton)
        next(b for b in buttons if b.text() == "Read now").click()
        base.spin(1.2)
        self.assertEqual(self.window._current_comic_id, self.comic.id)
        self.assertEqual(self.window._reader.live.done, {0})
        self.window._current_page = 0
        self.window._show_current_page()
        base.spin(0.5)
        self.assertTrue(self.red())
        self.window._back_to_library()
        job["page"] = 0
        self.t.cancel(job)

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
    test_whole_way = test_read_while_it_translates = test_open_from_the_bar_and_a_repacked_comic = test_failed_partial_cancel_and_restart = test_not_offered_without_manga_drop = None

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
        self.assertIn("To translate: 2 comics, 6 pages, about 1 min", words())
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

    def press(self, where, words):
        from PyQt6.QtWidgets import QPushButton
        next(b for b in where._body.findChildren(QPushButton) if b.text() == words).click()
        base.spin(0.4)

    def ready(self):
        """Both Alpha comics in English."""
        self.t.start([c.id for c in self.lib.get_all_comics() if "Alpha" in c.file_path and "English" not in c.file_path])
        base.spin(0.8)
        for job in list(self.t.jobs):
            self.finish(job)
        jobs = list(self.t.jobs)
        self.assertEqual([j["state"] for j in jobs], ["ready", "ready"])
        return jobs

    def test_the_keep_buttons_finish_the_job_and_say_so(self):
        bar = self.shelf._translate_bar
        jobs = self.ready()
        self.press(bar, "Keep both for all")
        self.assertEqual((self.t.jobs, self.t.note), ([], "Kept both versions of 2 comics."))
        self.assertFalse(bar.isHidden())            # says so for a moment
        self.t.say("")
        self.assertTrue(bar.isHidden())
        for j in jobs:
            os.remove(j["file"])
            self.lib.remove_comic(j["english"])

        jobs = self.ready()
        kept = {j["source"]: Path(j["source"]).read_bytes() for j in jobs}
        with mock.patch.object(translating.QFile, "moveToTrash", side_effect=lambda p: (os.remove(p) or True, "")):
            self.shelf.show_translations()
            base.spin(0.4)
            self.press(self.shelf._grid_widget.findChild(translating.TranslationsPage), "Keep only English")
            self.assertEqual(len(self.t.jobs), 1)
            self.assertIn("Recycle Bin", self.t.note)
            self.window._sidebar._btn_home.click()
            base.spin(0.4)
            self.press(bar, "Keep only English")
        self.assertEqual((self.t.jobs, json.loads(self.t._file.read_text())), ([], []))
        self.assertEqual([p for p in kept if Path(p).exists()], [])
        for j in jobs:                              # as it was, for the other tests
            os.remove(j["file"])
            self.lib.remove_comic(j["english"])
            Path(j["source"]).write_bytes(kept[j["source"]])
        base.LibraryScanner(self.lib, folder=base.COMICS).run()

    def test_what_was_chosen_before_is_cleared(self):
        one, two = self.ready()
        source = Path(one["source"])
        data = source.read_bytes()
        source.unlink()                             # its row stayed in the version before
        os.remove(two["file"])
        self.t.check()
        self.assertEqual(self.t.jobs, [])
        source.write_bytes(data)
        os.remove(one["file"])
        for j in (one, two):
            self.lib.remove_comic(j["english"])

    def test_closing_the_bar_and_a_translator_that_stopped(self):
        bar = self.shelf._translate_bar
        first, second = [c.id for c in self.lib.get_all_comics() if "Alpha" in c.file_path]
        self.t.start([first])
        base.spin(0.6)
        job = self.t.jobs[0]
        self.places[1].joinpath("_status.txt").write_text(f"Current: {job['name']} \u2014 page 2/3: x\n", encoding="utf-8")
        self.t.check()
        self.press(bar, "\u2715")
        self.assertTrue(bar.isHidden())
        self.t.check()
        self.assertTrue(bar.isHidden())
        self.assertEqual(job["page"], 2)            # it goes on
        self.t.start([second])
        base.spin(0.6)
        self.assertFalse(bar.isHidden())            # another comic was sent
        translating._start_manga_drop.reset_mock()
        with mock.patch.object(translating, "_running", return_value=False):
            self.t.check()
            base.spin(0.3)
            self.t.check()
            base.spin(0.3)
            translating._start_manga_drop.assert_called_once()      # by itself, but not again and again
            self.press(bar, "Start it")
            self.assertEqual(translating._start_manga_drop.call_count, 2)
            self.press(bar, "Cancel")               # also the one it was in the middle of
            self.press(bar, "Cancel")
        self.assertEqual((self.t.jobs, list(self.places[0].glob("*.cbz"))), ([], []))
        self.assertTrue(bar.isHidden())

    def test_times(self):
        self.assertEqual([translating._about(s) for s in (5, 1500, 3600, 7800)],
                         ["about 1 min", "about 25 min", "about 1 h", "about 2 h 10 min"])
        self.assertIn("tomorrow", translating._clock(86400))

    def test_pace_of_the_comic_being_translated(self):
        t = mock.Mock(_seen=[])
        pace = lambda at, page, name="a": self.at(t, at, (name, page))
        self.assertIsNone(pace(0, 7))
        self.assertIsNone(pace(100, 8))
        self.assertIsNone(pace(105, 9))
        self.assertAlmostEqual(pace(115, 11), 5)
        self.assertAlmostEqual(pace(180, 11), 20)       # stuck on a page
        self.assertIsNone(pace(200, 1, "b"))            # the next comic
        self.assertIsNone(self.at(t, 210, None))
        self.assertEqual(t._seen, [])

    @staticmethod
    def at(t, seconds, now):
        with mock.patch.object(translating.time, "monotonic", return_value=seconds):
            return translating.Translator._pace_now(t, now)


if __name__ == "__main__":
    unittest.main()
