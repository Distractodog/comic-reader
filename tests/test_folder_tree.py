"""The library shows the folders as they are on the disk. Run: python -m unittest discover tests"""
import unittest
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base
import library as library_module
import names
from library import Library, is_inside
from main_window import MainWindow

HOME = Path(base.HOME.name, "Tree")
FILES = ["Loose 2.cbz", "Loose 10.cbz", "Manga/Short.cbz", "Manga/Long/Vol 2/b.cbz", "Manga/Long/Vol 1/z.cbz",
         "Manga/Long/Vol 1/a.cbz", "Manga/Long/Vol 10/c.cbz", "Manga Extra/e.cbz", "West/Deep/Deeper/w.cbz"]


class Tree(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        with self.lib.transaction() as cur:
            cur.execute("DELETE FROM comics")
        for name in FILES:
            path = HOME / name
            comic = self.lib.add_comic(str(path), page_count=3, file_size=1, title="Chapter 1", source_folder=str(HOME))
            self.lib.set_cover_path(comic, f"cover of {path.stem}")
        self.w = MainWindow()
        self.shelf = self.w._bookshelf
        self.addCleanup(self.lib.close)
        self.addCleanup(self.w.close)
        self.w.show()
        base.spin(0.4)

    def shown(self):
        """Folders as "name (comics)", comics by the name on the tile."""
        base.spin(0.6)
        return [f"{t._folder.name} ({t._folder.comic_count})" if hasattr(t, "_folder")
                else library_module.comic_name(t._comic)
                for t in self.shelf._ordered_tiles if hasattr(t, "_folder") or hasattr(t, "_comic")]

    def test_down_and_up_again(self):
        self.assertEqual(self.shown(), ["Loose 2", "Loose 10", "Manga (5)", "Manga Extra (1)", "West (1)"])
        self.shelf._show_comics(str(HOME / "Manga"))
        self.assertEqual(self.shown(), ["Long (4)", "Short"])
        self.shelf._show_comics(str(HOME / "Manga" / "Long"))
        self.assertEqual(self.shown(), ["Vol 1 (2)", "Vol 2 (1)", "Vol 10 (1)"])
        self.shelf._show_comics(str(HOME / "Manga" / "Long" / "Vol 1"))
        self.assertEqual(self.shown(), ["a", "z"])
        for name in ("Long", "Manga"):
            self.shelf._on_back_clicked()
            self.assertEqual(Path(self.shelf._current_folder).name, name)
        self.shelf._on_back_clicked()
        self.assertIsNone(self.shelf._current_folder)
        self.assertFalse(self.shelf._header.has_back)

    def test_covers_come_from_the_first_comic(self):
        covers = {f.name: f.cover_path for f in self.lib.get_subfolders(None)}
        self.assertEqual(covers, {"Manga": "cover of Short", "Manga Extra": "cover of e", "West": "cover of w"})
        self.assertEqual(self.lib.get_subfolders(str(HOME / "Manga"))[0].cover_path, "cover of a")

    def test_back_to_the_same_place(self):
        for i in range(120):
            self.lib.add_comic(str(HOME / f"Z {i:03}" / "x.cbz"), page_count=1, file_size=1, source_folder=str(HOME))
        self.shelf.refresh()
        base.spin(0.8)
        bar = self.shelf._scroll.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        at = bar.value()
        self.assertGreater(at, 200)
        self.shelf._show_comics(str(HOME / "Manga"))
        base.spin(0.8)
        self.assertEqual(bar.value(), 0)
        self.shelf._on_back_clicked()
        base.spin(1.0)
        self.assertEqual(bar.value(), at)

    def test_names_as_in_cover(self):
        for i in range(10):
            self.lib.add_comic(str(HOME / "Many" / f"abc-{i}_-_[x]_y.cbz"), page_count=1, file_size=1, source_folder=str(HOME))
        self.shelf._show_comics(str(HOME / "Many"))
        self.assertEqual(self.shown()[:2], ["0 - [x] y", "1 - [x] y"])
        library_module.smart_names = False
        self.addCleanup(setattr, library_module, "smart_names", True)
        self.shelf._show_comics(str(HOME / "Many"))
        self.assertEqual(self.shown()[0], "abc-0_-_[x]_y")

    def test_the_beginning_that_all_comics_of_a_folder_share_is_left_out(self):
        many = [f"ab-{n}" for n in range(100, 109)]
        for stems, shown in (
                (["ab-1", "ab-2", "ab-3"], ["ab-1", "ab-2", "ab-3"]),               # too few
                (["[A (B)] x", "[A (B)] y", "[A (B)] z", "[A (B)] w"], ["x", "y", "z", "w"]),
                (["[A (B)] x", "[A_(B)]_y", "[A (B)] z", "[A (B)] w"], ["(B)] x", "(B)] y", "(B)] z", "(B)] w"]),
                (["[Aa] x", "[ab] y", "[Ac] z", "[Ad]_w"], ["a] x", "b] y", "c] z", "d] w"]),
                (["Ab_cd x", "ab_ce y", "ab_cf z", "ab_cg"], ["cd x", "ce y", "cf z", "cg"]),
                (["ab-1", "ab-2", "ab-3", "x"], ["ab-1", "ab-2", "ab-3", "x"]),
                (many + ["x"], [m[3:] for m in many] + ["x"])):                    # nearly all; numbers stay whole
            paths = [str(HOME / "Few" / f"{s}.cbz") for s in stems]
            with mock.patch.object(names, "all_paths", lambda: paths):
                names.forget()
                self.assertEqual([names.clean(p) for p in paths], shown)
        names.forget()

    def test_empty_shelves_are_not_shown_unless_just_made(self):
        new = self.lib.create_shelf("Aaa")
        self.addCleanup(lambda: [self.lib.delete_shelf(s.id) for s in self.lib.get_shelves() if s.name == "Aaa"])
        self.shelf.refresh()
        base.spin(0.6)
        self.assertFalse([t for t in self.shelf._ordered_tiles if hasattr(t, "_shelf")])
        self.shelf._fresh_shelves.add(new)
        self.addCleanup(self.shelf._fresh_shelves.clear)
        self.shelf.refresh()
        base.spin(0.6)
        self.assertTrue(hasattr(self.shelf._ordered_tiles[-1], "_shelf"))

    def test_several_library_folders_are_tiles_of_their_own(self):
        self.lib.add_comic(str(HOME.parent / "Other" / "Sub" / "o.cbz"), page_count=1, file_size=1,
                           source_folder=str(HOME.parent / "Other"))
        self.shelf.refresh()
        self.assertEqual(self.shown(), ["Other (1)", "Tree (9)"])
        self.shelf._show_comics(str(HOME))
        self.assertIn("Manga (5)", self.shown())
        self.shelf._on_back_clicked()
        self.assertEqual(self.shown(), ["Other (1)", "Tree (9)"])

    def test_filter_search_choice_and_hiding_reach_the_deeper_folders(self):
        comic = next(c for c in self.lib.get_all_comics() if c.file_path.endswith("w.cbz"))
        self.lib.set_favorites([comic.id], True)
        self.shelf._on_filter_changed("favorite")
        self.assertEqual(self.shown(), ["West (1)"])
        self.shelf._on_filter_changed("")
        self.shelf._selected_folder_paths = {str(HOME / "Manga")}
        self.assertEqual(len(self.shelf._resolve_batch_comic_ids()), 5)
        self.assertEqual([f.name for f in self.lib.search_library("deep")[0]], ["Deep", "Deeper"])
        self.lib.hide_folder(str(HOME / "Manga"))
        self.shelf.refresh()
        self.assertEqual(self.shown(), ["Loose 2", "Loose 10", "Manga Extra (1)", "West (1)"])

    def test_windows_paths(self):
        self.assertTrue(is_inside("C:\\Comics\\A", "C:\\Comics"))
        self.assertTrue(is_inside("C:\\A", "C:\\"))
        self.assertFalse(is_inside("C:\\Comics Two", "C:\\Comics"))


if __name__ == "__main__":
    unittest.main()
