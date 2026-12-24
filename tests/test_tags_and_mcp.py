"""Tags in the library and app, and the AI connection. Uses a folder of its own.

Run: python -m unittest discover tests
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = tempfile.TemporaryDirectory(prefix="dokusha-test-", ignore_cleanup_errors=True)
os.environ["DOKUSHA_DATA"] = HOME.name  # before any app import: never the real library
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import main  # noqa: E402
from library import Library, _default_db_path  # noqa: E402
from library_scanner import LibraryScanner  # noqa: E402

app = QApplication.instance() or QApplication([])
main.prepare(app)
COMICS = Path(HOME.name, "Comics")
NAMES = ["Alpha 1", "Alpha 2", "Beta [Group] 日本", "Gamma"]


def spin(seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def setUpModule():
    for name in NAMES:
        path = COMICS / name.split()[0] / f"{name}.cbz"
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            for i in range(3):
                page = Path(HOME.name, "p.png")
                Image.new("RGB", (200, 300), (40 * i, 80, 120)).save(page)
                z.write(page, f"[x] {i}.png")
    lib = Library()
    LibraryScanner(lib, folder=COMICS).run()
    lib.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.assertTrue(str(_default_db_path()).startswith(HOME.name))
        self.lib = Library()
        self.ids = {c.title or Path(c.file_path).stem: c.id for c in self.lib.get_all_comics()}
        self.ids = dict(sorted(self.ids.items()))
        self.all = list(self.ids.values())
        self.assertEqual(len(self.all), 4)
        for i in self.all:
            self.lib.set_tags_for_comic(i, [])

    def tearDown(self):
        self.lib.close()


class LibraryTags(Base):
    def test_counts_and_all_of_several(self):
        a, b, *_ = self.all
        self.lib.add_tags_to_comics([a, b], ["Horror"])
        self.lib.add_tags_to_comics([a], ["Short"])
        self.assertEqual(self.lib.get_tag_counts(), [("Horror", 2), ("Short", 1)])
        self.assertEqual([c.id for c in self.lib.get_comics_with_tags(["horror", "SHORT"])], [a])

    def test_rename_and_merge(self):
        a, b, *_ = self.all
        self.lib.add_tags_to_comics([a], ["Scary"])
        self.lib.add_tags_to_comics([a, b], ["Horror"])
        self.lib.rename_tag("horror", "HORROR")
        self.assertEqual(self.lib.get_tags_for_comic(b), ["HORROR"])
        self.lib.rename_tag("Scary", "Horror")
        self.assertEqual(self.lib.get_tag_counts(), [("HORROR", 2)])
        self.lib.delete_tag("horror")
        self.assertEqual(self.lib.get_all_tags(), [])


    def test_numbers_sort_as_numbers(self):
        from library import natural_key
        names = ["Ch 10", "ch 2", "10 days", "Ch 2b", "²", "日本 3"]
        self.assertEqual(sorted(names, key=natural_key),
                         ["10 days", "ch 2", "Ch 2b", "Ch 10", "²", "日本 3"])


class App(Base):
    def setUp(self):
        super().setUp()
        from main_window import MainWindow
        self.w = MainWindow()
        self.w.resize(1200, 800)
        self.w.show()
        spin()

    def tearDown(self):
        self.w.close()
        spin(0.1)
        super().tearDown()

    def test_tag_page_filter_and_live_change(self):
        shelf = self.w._bookshelf
        self.lib.add_tags_to_comics(self.all[:2], ["Horror"])
        self.lib.add_tags_to_comics(self.all[:1], ["Short"])
        self.w._show_tags()
        spin()
        from tags_view import TagsPage
        self.assertTrue(shelf._grid_widget.findChildren(TagsPage))
        shelf.show_tags(["Horror"])
        spin()
        self.assertEqual(len(shelf._comic_tiles), 2)
        shelf._narrow_tags("Short")
        spin()
        self.assertEqual(len(shelf._comic_tiles), 1)
        shelf._narrow_tags("Short")
        spin()
        # Another program (this second connection) tags a third comic.
        self.lib.add_tags_to_comics([self.all[2]], ["Horror"])
        self.w._check_library_changes()
        spin()
        self.assertEqual(len(shelf._comic_tiles), 3)
        shelf._on_back_clicked()
        self.assertEqual(shelf._active_tags, [])

    def test_covers_load_and_rows_fill_the_window(self):
        import bookshelf
        self.w._bookshelf.show_tags([])
        self.lib.add_tags_to_comics(self.all, ["All"])
        self.w._bookshelf.show_tags(["All"])
        spin(1)
        tiles = self.w._bookshelf._ordered_tiles
        self.assertTrue(all(t._pixmap is not None for t in tiles))
        cols = self.w._bookshelf._n_cols()
        used = cols * bookshelf.TILE_W + (cols - 1) * bookshelf.TILE_SPACING
        room = self.w._bookshelf._scroll.viewport().width() - 2 * bookshelf.GRID_MARGIN
        self.assertLess(room - used, cols)

    def test_dialog_only_saves_changes(self):
        from tags_view import TagDialog
        d = TagDialog("x", [("Horror", 2), ("Short", 1)], ["Short"])
        d._toggle("Short")
        d._input.setText("horror, Brand  new")
        d._enter()
        self.assertEqual(sorted(d.added()), ["Brand new", "Horror"])
        self.assertEqual(d.removed(), ["Short"])

    def test_menu_shortcuts_work_without_a_menu_bar(self):
        if sys.platform != "darwin":
            owned = set(self.w.actions())
            for menu in (self.w._file_menu, self.w._nav_menu, self.w._library_menu):
                self.assertTrue({a for a in menu.actions() if not a.isSeparator()} <= owned)


class Mcp(Base):
    def talk(self, steps):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def run():
            params = StdioServerParameters(
                command=sys.executable, args=[str(ROOT / "tools/library_mcp.py"), "--simple"],
                env=dict(os.environ))
            async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                out = []
                for name, args in steps:
                    res = await s.call_tool(name, args)
                    self.assertFalse(res.isError, res.content)
                    out.append(json.loads(res.content[0].text))
                return names, out

        return asyncio.run(run())

    def test_simple_tools(self):
        a, b, c, d = self.all
        self.lib.add_tags_to_comics([a], ["Horror"])
        names, out = self.talk([
            ("add_tags", {"comic_ids": [b], "tags": ["horor"]}),
            ("add_tags", {"comic_ids": [b, c], "tags": ["HORROR", "Fresh"], "allow_new": True}),
            ("add_tags", {"comic_ids": [b, 99999], "tags": ["Fresh"]}),
            ("find_comics", {"tags": ["horror"], "without_tags": ["Fresh"]}),
            ("find_comics", {"untagged": True}),
            ("find_comics", {"tags": ["nope"]}),
            ("find_comics", {"text": "日本"}),
            ("remove_tags", {"comic_ids": [c], "tags": ["fresh"]}),
            ("add_comics_to_shelf", {"comic_ids": [a, b], "shelf_name": "To read"}),
            ("add_comics_to_shelf", {"comic_ids": [c], "shelf_name": "to READ"}),
        ])
        self.assertEqual(len(names), 9)
        self.assertFalse(any("delete" in n for n in names))
        self.assertEqual(out[0]["did_you_mean"], {"horor": ["Horror"]})
        self.assertEqual(out[1]["tags"][str(b)], ["Fresh", "Horror"])
        self.assertIn("Nothing was changed", out[2]["error"])
        self.assertEqual([x["id"] for x in out[3]["comics"]], [a])
        self.assertEqual([x["id"] for x in out[4]["comics"]], [d])
        self.assertIn("error", out[5])
        self.assertEqual([x["id"] for x in out[6]["comics"]], [c])
        self.assertEqual(out[7]["tags"][str(c)], ["Horror"])
        self.assertTrue(out[8]["new_shelf"])
        self.assertEqual((out[9]["shelf"], out[9]["new_shelf"], out[9]["comics_on_shelf"]),
                         ("To read", False, 3))
        self.assertEqual(self.lib.get_tags_for_comic(b), ["Fresh", "Horror"])


if __name__ == "__main__":
    unittest.main()
