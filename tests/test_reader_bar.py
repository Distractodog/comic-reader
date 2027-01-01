"""The bar under the page while reading. Run: python -m unittest discover tests"""
import unittest
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base
import themes
from main_window import MainWindow
from PyQt6.QtWidgets import QDialog
from tags_view import TagDialog

setUpModule = base.setUpModule


class ReaderBar(unittest.TestCase):
    def setUp(self):
        self.w = w = MainWindow()
        self.addCleanup(w.close)
        w.resize(1366, 768)
        w.show()
        base.spin(0.5)
        comic = next(c for c in w._library.get_all_comics() if "Alpha 1" in c.file_path)
        w._bookshelf._show_comics(str(Path(comic.file_path).parent))
        base.spin(0.4)
        w._open_comic_from_bookshelf(comic.file_path)
        base.spin(1)

    def test_bars_come_and_go_together(self):
        w = self.w
        parts = (w._sidebar, w._reader_bar, w._reader_footer, w._page_dim, w._next_thumb_ov)
        self.assertTrue(all(p.isHidden() for p in parts))
        w._toggle_reading_chrome()
        base.spin(0.6)
        self.assertFalse(any(p.isHidden() for p in parts))
        bar, content = w._reader_footer, w._content
        self.assertEqual((bar.x(), bar.height(), bar.geometry().bottom()), (48, 64, content.height() - 1))
        self.assertEqual((w._reader_bar.x(), w._reader_bar.height()), (48, 50))
        self.assertEqual(w._next_thumb_ov.geometry().bottom(), content.height() - 9)
        w._toggle_reading_chrome()
        base.spin(0.6)
        self.assertTrue(all(p.isHidden() for p in parts))

    def test_rail_leaves_the_comic(self):
        w = self.w
        w._toggle_reading_chrome()
        w._sidebar._btn_tags.click()
        base.spin(0.8)
        self.assertFalse(w._is_reading_view())
        self.assertFalse(w._sidebar.isHidden())
        self.assertEqual(w._sidebar._active, "tags")

    def test_slider_ends_are_first_and_last_page(self):
        slider = self.w._seek_bar
        slider.set_page_count(40)
        self.assertEqual(slider._page_from_ratio(slider._ratio_from_x(0)), 0)
        self.assertEqual(slider._page_from_ratio(slider._ratio_from_x(slider.width())), 39)
        for page in (0, 7, 39):
            slider.set_page(page)
            x = slider._x_from_ratio(slider._ratio)
            self.assertEqual(slider._page_from_ratio(slider._ratio_from_x(x)), page)

    def test_favorite(self):
        w = self.w
        before = w._library.get_comic_by_id(w._current_comic_id).favorite
        w._reader_bar._favorite_btn.click()
        self.assertNotEqual(bool(before), bool(w._library.get_comic_by_id(w._current_comic_id).favorite))

    def test_tags_without_leaving_the_comic(self):
        w = self.w
        comic, page = w._current_comic_id, w._current_page
        with (mock.patch.object(TagDialog, "exec", lambda d: QDialog.DialogCode.Accepted),
              mock.patch.object(TagDialog, "added", lambda d: ["While reading"]),
              mock.patch.object(TagDialog, "removed", lambda d: [])):
            w._reader_bar._tags_btn.click()
        self.assertEqual(w._library.get_tags_for_comic(comic), ["While reading"])
        self.assertTrue(w._is_reading_view())
        self.assertEqual((w._current_comic_id, w._current_page), (comic, page))
        w._library.remove_tags_from_comics([comic], ["While reading"])

    def test_every_button_fits(self):
        bar = self.w._reader_bar
        self.w._toggle_reading_chrome()
        base.spin(0.6)
        for state, progress in (("can", ""), ("busy", " 100%")):
            bar.set_translate(state, progress)
            for width in (1366, 1100, 950, 948, 800):
                self.w.resize(width, 768)
                base.spin(0.1)
                shown = [b for b in bar.findChildren(type(bar._tags_btn)) if b.isVisible()]
                shown.sort(key=lambda b: b.x())
                self.assertIn(bar._tags_btn, shown)
                self.assertTrue(all(a.geometry().right() < b.x() for a, b in zip(shown, shown[1:])), width)
                if width in (1366, 800):
                    self.assertEqual(bar._tags_btn._show_words, width == 1366)
                self.assertLessEqual(shown[-1].geometry().right(), bar.width(), width)

    def test_the_short_menus(self):
        w = self.w
        shelf, comic, seen = w._bookshelf, w._current_comic_id, []
        w._library.set_favorites([comic], False)
        folder = str(Path(w._library.get_comic_by_id(comic).file_path).parent)
        w._back_to_library()
        base.spin(0.5)
        with mock.patch.object(themes.TileMenu, "pop_up",
                               lambda m, *_: seen.append([a.text() for a in m.actions() if a.text()])):
            shelf._on_comic_context_menu(comic, 0, 0)
            shelf._show_folder_menu(folder, 0, 0)
            shelf._toggle_selection_mode()
            shelf._select_all(True)
            shelf._on_comic_context_menu(comic, 0, 0)
        optional = {"Read and tag", "Read and tag (2 selected)", "Translate to English", "Translate to English (2 selected)", "Use as cover for"}
        one, whole, two = ([t for t in texts if t not in optional] for texts in seen)
        self.assertEqual(one, ["Mark as read", "Mark as unread", "Add to favorites", "Tags…", "Set as background",
                               "Set as folder cover", "Change cover", "Remove from library…", "Delete from disk…"])
        self.assertEqual(whole, ["Mark as read", "Mark as unread", "Add to favorites", "Tag all 2 comics…", "Set as background",
                                 "Choose cover image…", "Hide this folder"])
        self.assertEqual(two, ["Mark as read", "Mark as unread", "Add to favorites", "Tags… (2 selected)",
                               "Remove 2 from library…", "Delete 2 from disk…"])


if __name__ == "__main__":
    unittest.main()
