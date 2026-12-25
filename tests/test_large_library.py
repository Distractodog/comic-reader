"""Thousands of comics: a page makes only the tiles it needs, and the library is read once
until something in it changes. Run: python -m unittest discover tests"""
import time
import unittest

import test_tags_and_mcp as base
import bookshelf
from library import Library
from main_window import MainWindow
from PyQt6.QtCore import Qt

ROOT = base.HOME.name + "/Many"
FOLDERS, EACH = 200, 10


def setUpModule():
    base.setUpModule()
    lib = Library()
    row = dict(lib._conn.execute("SELECT * FROM comics LIMIT 1").fetchone())
    del row["id"]
    with lib.transaction() as cur:
        cur.execute("DELETE FROM comics")
        for i in range(FOLDERS * EACH):
            place = f"{ROOT}/Shelf {i % FOLDERS % 9}/Owl {i % FOLDERS}"
            new = {**row, "file_path": f"{place}/Rain {i}.cbz", "parent_dir": place, "source_folder": ROOT,
                   "title": None, "content_hash": str(i)}
            cur.execute(f"INSERT INTO comics ({','.join(new)}) VALUES ({','.join('?' * len(new))})", list(new.values()))
    lib.close()


class Kept(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)

    def test_search_is_quick_and_finds_folders_with_all_in_them(self):
        start = time.perf_counter()
        folders, comics = self.lib.search_library("owl 19")
        self.assertLess(time.perf_counter() - start, 1.0)       # it was many seconds
        self.assertEqual(sorted(f.name for f in folders), sorted(["Owl 19"] + [f"Owl {n}" for n in range(190, 200)]))
        self.assertEqual((len(comics), {f.comic_count for f in folders}), (11 * EACH, {EACH}))
        self.assertEqual([f.name for f in self.lib.search_library("shelf")[0]], [f"Shelf {n}" for n in range(9)])

    def test_a_change_is_seen_at_once(self):
        def read():
            return sum(f.read_count for f in self.lib.get_subfolders(None))

        ids = [c.id for c in self.lib.get_unsorted_comics()]
        self.assertEqual(read(), 0)
        self.lib.set_read_status(ids[0], "read")
        self.assertEqual(read(), 1)
        other = Library()                                       # another program
        other.set_read_status(ids[1], "read")
        self.assertEqual(read(), 2)
        with self.assertRaises(KeyError), self.lib.transaction() as cur:
            cur.execute("UPDATE comics SET read_status = 'read'")
            self.assertEqual(read(), len(ids))
            raise KeyError
        self.assertEqual(read(), 2)                             # taken back
        self.lib.gone = {ids[0]}
        self.assertEqual((read(), len(self.lib.get_unsorted_comics())), (1, len(ids) - 1))
        self.lib.gone = set()
        for i in ids[:2]:
            other.set_read_status(i, "unread")
        other.close()

    def test_a_list_given_out_can_be_changed(self):
        self.lib.get_unsorted_comics().clear()
        self.lib.get_folders().clear()
        self.assertEqual((len(self.lib.get_unsorted_comics()), len(self.lib.get_folders())), (FOLDERS * EACH, FOLDERS))


class Page(unittest.TestCase):
    def setUp(self):
        self.w = MainWindow()
        self.addCleanup(self.w.close)
        self.w.resize(1366, 768)
        self.w.show()
        base.spin(1)
        self.shelf = self.w._bookshelf
        self.shelf.search("rain")
        base.spin(1.2)
        self.bar = self.shelf._scroll.verticalScrollBar()

    def test_rows_come_when_the_page_gets_there(self):
        shelf, bar, total = self.shelf, self.bar, FOLDERS * EACH
        first, long = len(shelf._ordered_tiles), bar.maximum()
        self.assertLess(first, 60)
        self.assertEqual(len(shelf.displayed_comic_order()), total)
        bar.setValue(long // 3)
        middle = len(shelf._ordered_tiles)
        self.assertTrue(first < middle < total)
        self.assertGreaterEqual(shelf._tile_top(middle - 1) + bookshelf.tile_height(), bar.value() + shelf._scroll.viewport().height() - 8)
        bar.setValue(long)
        base.spin(0.2)
        self.assertEqual((len(shelf._ordered_tiles), bar.maximum()), (total, long))     # the page is as long as before

    def test_end_key_and_select_all_reach_every_comic(self):
        shelf = self.shelf
        shelf._grid_key(Qt.Key.Key_Down)
        self.assertEqual(shelf._focus_at, shelf._last_n_cols)
        shelf._grid_key(Qt.Key.Key_End)
        self.assertEqual(shelf._focus_at, FOLDERS * EACH - 1)
        shelf.refresh()
        base.spin(0.2)
        shelf._toggle_selection_mode()
        shelf._select_all(True)
        self.assertEqual(len(shelf._selected_ids), FOLDERS * EACH)
        shelf._exit_selection_mode()

    def test_a_tile_is_drawn_once_until_it_changes(self):
        tile = self.shelf._ordered_tiles[0]
        self.w.grab()
        drawn = tile._rest_drawn
        self.w.grab()
        self.assertIs(tile._rest_drawn, drawn)
        tile.set_note("Waiting")
        self.w.grab()
        self.assertIsNot(tile._rest_drawn, drawn)
        self.bar.setValue(self.bar.maximum())
        for at in range(0, 9000, 500):
            self.bar.setValue(at)
            self.w.grab()
        self.assertLessEqual(sum(t._rest_drawn is not None for t in self.shelf._ordered_tiles), bookshelf.DRAWN_TILES)


if __name__ == "__main__":
    unittest.main()
