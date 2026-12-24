"""The bar under the page while reading. Run: python -m unittest discover tests"""
import unittest
from pathlib import Path

import test_tags_and_mcp as base
from main_window import MainWindow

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


if __name__ == "__main__":
    unittest.main()
