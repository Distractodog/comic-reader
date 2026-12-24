"""Asking and organizing inside the app, with the real helper. Run: python -m unittest discover tests"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base  # sets DOKUSHA_DATA before anything else
from main_window import MainWindow

setUpModule = base.setUpModule


class Pages(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, DOKUSHA_HELPER_PYTHON=sys.executable, DOKUSHA_MCP="/nowhere")
        patch.start()
        self.addCleanup(patch.stop)
        self.window = MainWindow()
        self.window.resize(1366, 768)
        self.window.show()
        base.spin(0.4)
        self.shelf, self.lib = self.window._bookshelf, self.window._library
        self.addCleanup(self.end)
        self.comics = {Path(c.file_path).stem: c for c in self.lib.get_all_comics()}
        for c in self.comics.values():
            self.lib.set_tags_for_comic(c.id, [])

    def end(self):
        process = self.shelf.helper._process
        self.window.close()
        if process:
            process.kill()
            process.wait()
            process.stdout.close()

    def until(self, check, seconds=20):
        end = time.time() + seconds
        while time.time() < end and not check():
            base.spin(0.05)
        self.assertTrue(check())

    def ask(self, words):
        page = self.shelf._desk_pages["ask"]
        page.ask(words)
        self.until(lambda: not page._busy)
        return page

    def test_ask_uses_the_tags_and_opens_the_comics(self):
        self.lib.add_tags_to_comics([self.comics["Alpha 1"].id, self.comics["Gamma"].id], ["Horror"])
        self.window._sidebar._btn_ask.click()
        base.spin(0.3)
        self.assertTrue(self.shelf._scroll.isHidden())
        self.assertEqual(self.window._sidebar._active, "ask")
        import helper_pages
        page = self.ask("horror comics")
        tiles = page.findChildren(helper_pages.ComicTile)
        self.assertEqual({t._comic.id for t in tiles}, {self.comics["Alpha 1"].id, self.comics["Gamma"].id})
        opened = []
        self.shelf.comic_opened.connect(opened.append)
        tiles[0]._on_click()
        self.assertEqual(opened, [tiles[0]._comic.file_path])
        self.window._back_to_library()
        base.spin(0.8)
        self.assertFalse(self.shelf._desk.isHidden())

    def test_found_comics_are_a_normal_page_with_a_way_back(self):
        self.shelf.show_page("ask")
        ids = [self.comics["Gamma"].id, self.comics["Alpha 1"].id]
        self.shelf.show_found("Found", ids)
        base.spin(0.5)
        self.assertEqual(list(self.shelf._comic_tiles), ids)      # in the order they were given
        self.assertTrue(self.shelf._desk.isHidden())
        self.assertTrue(self.shelf._is_selectable_view())
        self.shelf._on_back_clicked()
        base.spin(0.3)
        self.assertEqual((self.shelf._page, self.shelf._scroll.isHidden()), ("ask", True))
        self.shelf.show_tags()
        base.spin(0.3)
        self.assertEqual((self.shelf._page, self.shelf._scroll.isHidden(), self.shelf._tabs.isHidden()), ("", False, False))
        self.shelf.go_to_root()
        base.spin(0.3)
        self.assertTrue(self.shelf._tabs.isHidden())

    def test_group_on_a_shelf(self):
        self.shelf.show_page("make")
        maker = self.shelf._desk_pages["make"].column.itemAt(0).widget()
        self.until(lambda: len(maker._rows) == 4)
        maker.title.setText("Alpha")
        self.until(lambda: len(maker._rows) == 2)
        maker._shelf()
        self.assertIn("name", maker._note.text())
        maker.name.setText("Weekend")
        maker._shelf()
        maker._shelf()                      # twice changes nothing
        shelves = [s for s in self.lib.get_shelves() if s.name == "Weekend"]
        self.assertEqual(len(shelves), 1)
        self.assertEqual({c.id for c in self.lib.get_comics_in_shelf(shelves[0].id)}, {self.comics["Alpha 1"].id, self.comics["Alpha 2"].id})

    def test_a_list_being_typed_is_never_replaced(self):
        self.shelf.show_page("list")
        page = self.shelf._desk_pages["list"]
        self.until(lambda: "tag" in page._told.text())
        page._box.setPlainText("horror*, scary\nmystery")
        page.enter()
        base.spin(1)
        self.assertIn("horror", page._box.toPlainText())
        page._send("load", {"text": page._box.toPlainText()})
        self.until(lambda: page._told.text().startswith("2 tags"))
        self.assertEqual(self.lib.get_tag_counts(), [])   # a list alone gives no comic a tag

    def test_renamed_files_keep_their_tags(self):
        comic = self.comics["Gamma"]
        self.lib.add_tags_to_comics([comic.id], ["Quiet"])
        old = Path(comic.file_path)
        new = old.with_name("Gamma {quiet}.cbz")
        old.rename(new)
        self.addCleanup(lambda: (new.rename(old), self.shelf._library.follow_renamed_files()) if new.exists() else None)
        self.shelf.files_renamed()
        now = self.lib.get_comic_by_id(comic.id)
        self.assertEqual((now.file_path, self.lib.get_tags_for_comic(comic.id)), (str(new), ["Quiet"]))
        new.rename(old)
        self.shelf.files_renamed()
        self.assertEqual(self.lib.get_comic_by_id(comic.id).file_path, str(old))

    def test_without_manga_drop_nothing_of_it_shows(self):
        with mock.patch.dict(os.environ, DOKUSHA_HELPER_PYTHON="/nowhere/python"):
            window = MainWindow()
        self.addCleanup(window.close)
        self.assertTrue(window._sidebar._btn_ask.isHidden())
        window._bookshelf.show_tags()
        base.spin(0.3)
        self.assertIsNone(window._bookshelf._tabs)


if __name__ == "__main__":
    unittest.main()
