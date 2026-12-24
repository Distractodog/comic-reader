"""The bar under the page while reading. Run: python -m unittest discover tests"""
import unittest

import test_tags_and_mcp as base
from main_window import MainWindow
from PyQt6.QtCore import QEvent

setUpModule = base.setUpModule


class ReaderBar(unittest.TestCase):
    def test_covers_only_when_pointed_at(self):
        w = MainWindow()
        self.addCleanup(w.close)
        w.resize(1366, 768)
        w.show()
        base.spin(0.5)
        comic = next(c for c in w._library.get_all_comics() if "Alpha 1" in c.file_path)
        w._bookshelf._show_comics(str(comic.file_path).rsplit("/", 1)[0].rsplit("\\", 1)[0])
        base.spin(0.4)
        w._open_comic_from_bookshelf(comic.file_path)
        base.spin(1)
        w._show_reader_footer(animated=False)
        base.spin(0.2)
        bar = w._reader_footer
        self.assertEqual(bar.height(), 40)
        self.assertTrue(w._prev_thumb_ov.isHidden() and w._next_thumb_ov.isHidden())
        self.assertTrue(w._next_thumb_ov.has_cover())
        bar._next_btn.enterEvent(QEvent(QEvent.Type.Enter))
        self.assertFalse(w._next_thumb_ov.isHidden())
        self.assertLess(w._next_thumb_ov.geometry().bottom(), bar.y())
        bar._next_btn.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertTrue(w._next_thumb_ov.isHidden())


if __name__ == "__main__":
    unittest.main()
