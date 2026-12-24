"""Which pages stand side by side, long strips, and making covers again."""
import time
import unittest
import zipfile
from pathlib import Path

import test_tags_and_mcp as base
import prefs
from library_scanner import LibraryScanner
from main_window import MainWindow
from PyQt6.QtCore import QBuffer, QIODevice
from PyQt6.QtGui import QColor, QImage

setUpModule = base.setUpModule


def picture(width, height):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#884422"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


class PagePairs(unittest.TestCase):
    def setUp(self):
        self.made = []
        self.addCleanup(lambda: [path.unlink(missing_ok=True) for path in self.made])
        self.w = MainWindow()
        self.addCleanup(self.w.close)       # runs first: Windows keeps open files
        self.w.show()
        base.spin(0.3)
        prefs.set_value(prefs.DEFAULT_SPREAD, True)
        prefs.set_value(prefs.DEFAULT_FIT, "page")
        self.folder = Path(self.w._library.get_all_comics()[0].file_path).parent

    def open(self, name, sizes):
        path = self.folder / f"{name}.cbz"
        self.made.append(path)
        with zipfile.ZipFile(path, "w") as z:
            for i, size in enumerate(sizes):
                z.writestr(f"{i:03}.png", picture(*size))
        self.w.load_file(str(path))
        base.spin(1)

    def now(self):
        return self.w._current_page, self.w._shown

    def walk(self, step, times):
        seen = []
        for _ in range(times):
            step()
            base.spin(0.1)
            seen.append(self.now())
        return seen

    def test_cover_and_wide_pages_stand_alone_both_ways(self):
        tall, wide = (400, 600), (800, 600)
        self.open("pairs", [tall, tall, tall, wide, tall, tall, wide, wide, tall, tall])
        self.assertEqual(self.now(), (0, 1))
        groups = [(1, 2), (3, 1), (4, 2), (6, 1), (7, 1), (8, 2)]
        self.assertEqual(self.walk(self.w.next_page, 6), groups)
        self.assertTrue(self.w._is_at_last_page())
        self.assertEqual(self.walk(self.w.prev_page, 6), groups[-2::-1] + [(0, 1)])
        self.w.seek_to_page(5)
        self.assertEqual(self.now(), (4, 2))
        self.w.last_page()
        self.assertEqual(self.now(), (8, 2))

    def test_pages_flicked_through_at_once_all_count(self):
        self.open("fast", [(400, 600)] * 41)
        for _ in range(20):
            self.w.next_page()
        base.spin(1)
        self.assertEqual(self.now(), (39, 2))
        self.assertIsNotNone(self.w._cache.get(39))

    def test_a_long_strip_scrolls_unless_pages_were_chosen(self):
        self.open("strip", [(300, 1500)] * 5)
        self.assertTrue(self.w._webtoon_mode)
        self.assertEqual(self.w._stack.currentIndex(), 2)
        self.w._step(1)
        base.spin(0.6)
        view = self.w._webtoon_viewer
        self.assertAlmostEqual(view.verticalScrollBar().value(), 0.8 * view.viewport().height(), delta=3)
        self.w._toggle_webtoon()
        path = self.w._reader.file_path
        self.w.load_file(path)
        base.spin(1)
        self.assertFalse(self.w._webtoon_mode)

    def test_two_pages_are_kept_for_a_comic(self):
        prefs.set_value(prefs.DEFAULT_SPREAD, False)
        comic = next(c for c in self.w._library.get_all_comics() if not c.series)
        self.w.load_file(comic.file_path, start_at_top=True)
        base.spin(0.6)
        self.assertFalse(self.w._spread_mode)
        self.w._toggle_spread()
        self.w.load_file(comic.file_path, start_at_top=True)
        base.spin(0.6)
        self.assertTrue(self.w._spread_mode)

    def test_the_left_key_goes_to_the_end_of_the_page_before(self):
        prefs.set_value(prefs.DEFAULT_FIT, "width")
        prefs.set_value(prefs.DEFAULT_SPREAD, False)
        self.open("back", [(400, 900)] * 4)
        self.w.seek_to_page(2)
        base.spin(0.4)
        self.w._step(-1)
        base.spin(0.4)
        bar = self.w.viewer.verticalScrollBar()
        self.assertEqual((self.w._current_page, bar.value()), (1, bar.maximum()))
        self.assertGreater(bar.maximum(), 0)

    def test_reading_fills_the_screen_and_the_library_does_not(self):
        self.w._reading_fills_screen = True
        self.open("full", [(400, 600)] * 3)
        self.assertTrue(self.w.isFullScreen())
        self.w._toggle_reading_chrome()
        base.spin(0.4)
        self.assertTrue(self.w._page_dim.isVisible())
        self.w._back_to_library()
        base.spin(0.8)
        self.assertFalse(self.w.isFullScreen())
        self.assertFalse(self.w._page_dim.isVisible())

    def test_a_held_key_stops_at_the_end(self):
        self.open("held", [(400, 600)] * 12)
        for _ in range(60):
            self.w._step(1)
            base.spin(0.033)
        self.assertTrue(self.w._is_at_last_page())
        self.assertIn("held", self.w._reader.file_path)

    def test_every_comic_starts_at_full_width_once(self):
        self.w._settings.remove("starts_like_cover")
        self.w._start_like_cover()
        self.assertEqual({c.fit_mode for c in self.w._library.get_all_comics()}, {"width"})
        self.assertFalse(prefs.get_bool(prefs.DEFAULT_SPREAD))
        prefs.set_value(prefs.DEFAULT_SPREAD, True)
        self.w._start_like_cover()
        self.assertTrue(prefs.get_bool(prefs.DEFAULT_SPREAD))

    def test_the_first_window_fits_the_screen(self):
        self.w._settings.remove("geometry")
        window = MainWindow()
        self.addCleanup(window.close)
        free = window.screen().availableGeometry()
        self.assertTrue(free.contains(window.geometry()), (free, window.geometry()))

    def test_covers_are_all_made_again(self):
        LibraryScanner(self.w._library, self.folder).run()
        self.w._cover_mender.wait()
        covers = [Path(c.cover_path) for c in self.w._library.get_all_comics() if c.cover_path]
        before = {c: c.stat().st_mtime_ns for c in covers}
        time.sleep(0.02)
        self.w._cover_mender.everything = True
        self.w._cover_mender.run()
        self.assertTrue(covers and all(c.stat().st_mtime_ns > before[c] for c in covers))


if __name__ == "__main__":
    unittest.main()
