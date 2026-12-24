"""Covers whose picture is gone come back by themselves, for comics and folders."""
import unittest
from pathlib import Path

import test_tags_and_mcp as base
from library_scanner import CoverMender, LibraryScanner
from main_window import MainWindow

setUpModule = base.setUpModule


class MissingCovers(unittest.TestCase):
    def setUp(self):
        self.w = MainWindow()
        self.addCleanup(self.w.close)
        self.library = self.w._library
        base.spin(0.3)
        for comic in self.library.get_all_comics():
            if comic.cover_path:
                Path(comic.cover_path).unlink(missing_ok=True)
            self.library.set_cover_path(comic.id, "/gone/away.jpg")

    def assert_all_there(self):
        for comic in self.library.get_all_comics():
            self.assertTrue(Path(comic.cover_path).is_file(), comic.cover_path)

    def test_mended_when_dokusha_opens(self):
        self.w.show()
        base.spin(5)
        self.assert_all_there()

    def test_mended_by_a_scan(self):
        folder = Path(self.library.get_all_comics()[0].file_path).parent.parent
        LibraryScanner(self.library, folder).run()
        self.assertTrue(any(Path(c.cover_path).is_file() for c in self.library.get_all_comics()))

    def test_a_folder_with_a_lost_picture_shows_a_comic(self):
        folder = str(Path(self.library.get_all_comics()[0].file_path).parent)
        self.library._conn.execute(
            "INSERT OR REPLACE INTO folder_covers (folder_path, cover_path) VALUES (?, ?)",
            (folder, "/gone/folder.jpg"))
        self.assertNotIn(folder, self.library._folder_cover_overrides())
        CoverMender(self.library).run()
        self.assert_all_there()


if __name__ == "__main__":
    unittest.main()
