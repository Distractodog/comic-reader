"""Read and tag from a comic's own menu, with a stand-in for the helper. Run: python -m unittest discover tests"""
import unittest
from unittest import mock

import test_tags_and_mcp as base
import themes
from helper_client import Helper
from main_window import MainWindow

setUpModule = base.setUpModule


class ReadAndTag(unittest.TestCase):
    def setUp(self):
        self.asked, self.sent = {}, []
        with mock.patch("helper_client._python", return_value=base.ROOT / "README.md"):
            self.w = MainWindow()
        self.addCleanup(self.w.close)
        patch = mock.patch.object(Helper, "call", self.call)
        patch.start()
        self.addCleanup(patch.stop)
        self.w.resize(1366, 768)
        self.w.show()
        base.spin(0.4)
        self.shelf, self.lib = self.w._bookshelf, self.w._library
        self.shelf.tagger._timer.setInterval(10)
        self.said = []
        self.shelf.tagger.said.connect(self.said.append)
        self.comics = [c for c in self.lib.get_all_comics() if "Alpha" in c.file_path]
        self.shelf._show_comics(str(base.Path(self.comics[0].file_path).parent))
        base.spin(0.4)
        for c in self.comics:
            self.lib.set_tags_for_comic(c.id, [])

    def call(self, path, body=None, done=None, failed=None, owner=None):
        self.sent.append((path, body))
        if path.startswith("/tags") and done:
            done({"asked": dict(self.asked)})

    def menu(self, comic_id):
        found = {}
        with mock.patch.object(themes.TileMenu, "pop_up", lambda m, *_: found.update({a.text(): a for a in m.actions()})):
            self.shelf._on_comic_context_menu(comic_id, 0, 0)
        return found

    def test_from_the_menu_to_the_tags(self):
        comic = self.comics[0]
        self.asked[comic.file_path] = {"state": "reading", "page": 2}
        self.menu(comic.id)["Read and tag"].trigger()
        self.assertIn(("/tags/these", {"comics": [comic.file_path]}), self.sent)
        self.assertEqual(self.shelf._comic_tiles[comic.id]._note, "Reading, page 2 of 3")
        self.assertNotIn("Read and tag", self.menu(comic.id))       # it is under way
        self.asked[comic.file_path] = {"state": "done", "tags": ["Horror", "School"], "unsent": ""}
        base.spin(0.3)
        self.assertEqual(self.lib.get_tags_for_comic(comic.id), ["Horror", "School"])     # also when the helper thinks it has them already
        self.assertEqual(self.shelf._comic_tiles[comic.id]._note, "")
        self.assertTrue(self.said[-1].endswith(": Horror, School"))
        self.assertFalse(self.shelf._translate_bar.isHidden())
        self.assertIn("Read and tag", self.menu(comic.id))

    def test_several_and_what_went_wrong(self):
        first, second = self.comics
        self.shelf._toggle_selection_mode()
        self.shelf._select_all(True)
        self.asked = {first.file_path: {"state": "waiting"}, second.file_path: {"state": "failed", "why": "The file could not be read"}}
        self.menu(first.id)["Read and tag (2 selected)"].trigger()
        self.assertIn("The file could not be read", self.said[-1])
        self.assertFalse(self.shelf._selection_mode)
        self.asked = {}                                             # the helper was started again and knows nothing of it
        base.spin(0.4)
        self.assertIn("stopped halfway", self.said[-1])
        self.assertEqual(self.shelf.tagger._waiting, {})

    def test_while_reading_the_comic(self):
        comic, button = self.comics[0], self.w._reader_bar._tags_btn
        self.w._open_comic_from_bookshelf(comic.file_path)
        base.spin(1)
        self.asked[comic.file_path] = {"state": "reading", "page": 1}
        self.shelf.read_and_tag([comic.id])
        self.assertEqual(button._words, "Reading, page 1 of 3")
        self.asked[comic.file_path] = {"state": "done", "tags": [], "unsent": ""}
        base.spin(0.3)
        self.assertEqual((button._words, self.w._is_reading_view()), ("No tag fits", True))
        self.assertIn("no tag on your list", button.toolTip())
        self.w._tagged_off.setInterval(0)
        self.w._tagged_off.start()
        base.spin(0.1)
        self.assertEqual(button._words, "Tags")
        self.assertIn("no tag on your list", self.said[-1])


if __name__ == "__main__":
    unittest.main()
