"""Thousands of comics: a page makes only the tiles it needs, and the library is read once
until something in it changes. Run: python -m unittest discover tests"""
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base
import bookshelf
import names
from library import Library, comic_name
from main_window import MainWindow
from PyQt6.QtCore import Qt

ROOT = str(Path(base.HOME.name, "Many"))
FOLDERS, EACH = 200, 10


def setUpModule():
    base.setUpModule()
    lib = Library()
    row = dict(lib._conn.execute("SELECT * FROM comics LIMIT 1").fetchone())
    del row["id"]
    with lib.transaction() as cur:
        cur.execute("DELETE FROM comics")
        for i in range(FOLDERS * EACH):
            place = str(Path(ROOT, f"Shelf {i % FOLDERS % 9}", f"Owl {i % FOLDERS}"))
            new = {**row, "file_path": str(Path(place, f"Rain {i}.cbz")), "parent_dir": place, "source_folder": ROOT,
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

    def test_reading_on_keeps_what_did_not_change(self):
        first, second = self.lib.get_unsorted_comics()[:2]
        with mock.patch.object(names, "_clean", side_effect=names._clean) as cleaned:
            self.lib.update_progress(first.id, 3)
            again = {c.id: c for c in self.lib.get_unsorted_comics()}
            self.assertEqual(cleaned.call_count, 0)
            self.assertEqual(again[first.id].current_page, 3)
            self.assertIs(again[second.id], second)
            with self.lib.transaction() as cur:     # a file with another name: all names again
                cur.execute("UPDATE comics SET file_path = replace(file_path, 'Rain 7.', 'Snow 7.')")
            self.assertIn("Snow 7", [comic_name(c) for c in self.lib.get_unsorted_comics()])
            with self.lib.transaction() as cur:
                cur.execute("UPDATE comics SET file_path = replace(file_path, 'Snow 7.', 'Rain 7.')")
        self.lib.set_read_status(first.id, "unread")

    def test_names_can_be_forgotten_while_one_is_made(self):
        def stem(path, real=names.stem):
            names.forget()                          # the refresh beside the window does this
            return real(path)

        with mock.patch.object(names, "stem", stem):
            self.assertEqual(names.clean("Owl.cbz"), "Owl")

    def test_the_refresh_can_read_at_the_same_time(self):
        wrong, stop = [], time.perf_counter() + 2

        def read():
            while time.perf_counter() < stop and not wrong:
                try:
                    self.lib.gone = set()
                    self.lib.library_roots()
                except Exception as e:
                    wrong.append(e)

        threads = [threading.Thread(target=read) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(wrong, [])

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
        first, long = len(shelf._tiles), bar.maximum()
        self.assertLess(first, 60)
        self.assertEqual(len(shelf.displayed_comic_order()), total)
        for at in (long // 3, long, 0, long // 2):
            bar.setValue(at)            # a jump makes what is seen there, at once, and nothing on the way
            seen, cols = shelf._tiles_in_view(), shelf._last_n_cols
            self.assertGreaterEqual(len(seen), cols)
            self.assertLess(len(shelf._tiles), 120)
            i = seen[0]
            self.assertEqual(shelf._tiles[i]._comic.id, shelf.displayed_comic_order()[i])
            self.assertEqual(shelf._tile_top(i) - shelf._tile_top(0), i // cols * (bookshelf.tile_height() + bookshelf.ROW_SPACING))
        bar.setValue(long)
        self.assertIn(total - 1, shelf._tiles)
        base.spin(0.3)
        self.assertEqual(bar.maximum(), long)       # the page is as long as before

    def test_tiles_far_away_are_let_go_and_come_back(self):
        shelf, bar = self.shelf, self.bar
        shelf._toggle_selection_mode()
        shelf._select_all(True)
        for at in range(0, bar.maximum(), shelf._scroll.viewport().height()):
            bar.setValue(at)
            shelf._load_visible_covers()
        self.assertLess(len(shelf._tiles), 250)
        self.assertEqual(len(shelf._comic_tiles), len(shelf._tiles))
        self.assertNotIn(0, shelf._tiles)
        bar.setValue(0)
        self.assertTrue(shelf._tiles[0]._selected and shelf._tiles[0]._selection_mode)
        shelf._exit_selection_mode()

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
