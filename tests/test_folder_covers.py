"""A folder's cover is also the background inside it, as in Cover. Run: python -m unittest discover tests"""
import sqlite3
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base
import cover_choices
import helper_pages
import themes
from library import Library
from main_window import MainWindow
from PyQt6.QtGui import QImage

HOME = Path(base.HOME.name, "Covers")
FILES = ["Many/A/a1.cbz", "Many/A/a2.cbz", "Many/B/b1.cbz", "Many/B/b2.cbz", "Mixed/m.cbz", "Mixed/In/i.cbz"]


class Covers(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)
        with self.lib.transaction() as cur:
            cur.execute("DELETE FROM comics")
            cur.execute("DELETE FROM folder_covers")
        self.cover = {}
        (HOME / "pictures").mkdir(parents=True, exist_ok=True)
        for name in FILES:
            comic = self.lib.add_comic(str(HOME / name), page_count=3, file_size=1, source_folder=str(HOME))
            stem = Path(name).stem
            self.cover[stem] = str(HOME / "pictures" / f"{stem}.png")
            QImage(8, 12, QImage.Format.Format_RGB32).save(self.cover[stem])
            self.lib.set_cover_path(comic, self.cover[stem])

    def tiles(self, *folder):
        return {f.name: Path(f.cover_path).stem for f in self.lib.get_subfolders(str(HOME.joinpath(*folder)))}

    def inside(self, *folder):
        cover, comic = self.lib.folder_picture(str(HOME.joinpath(*folder)) if folder else None)
        self.assertEqual(comic.cover_path, cover)
        return Path(cover).stem

    def test_the_tile_and_the_page_inside_have_one_picture(self):
        self.lib.set_folder_cover(str(HOME / "Many" / "A"), self.cover["a2"])
        self.assertEqual(self.tiles(), {"Many": "a2", "Mixed": "m"})
        self.assertEqual(self.tiles("Many"), {"A": "a2", "B": "b1"})
        self.assertEqual([self.inside("Many"), self.inside("Many", "A"), self.inside("Mixed")], ["a2", "a2", "m"])

    def test_a_folder_of_folders_shows_the_one_last_gone_into(self):
        self.lib.went_into(str(HOME / "Many" / "B"))
        self.assertEqual((self.tiles(), self.inside()), ({"Many": "b1", "Mixed": "m"}, "b1"))
        self.lib.set_folder_cover(str(HOME / "Mixed"), self.cover["m"])     # its own comic was chosen
        self.lib.went_into(str(HOME / "Mixed" / "In"))
        self.assertEqual((self.tiles(), self.inside()), ({"Many": "b1", "Mixed": "m"}, "m"))

    def test_a_chosen_cover_stays(self):
        many, a, b = (str(HOME / p) for p in ("Many", "Many/A", "Many/B"))
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(0.3)
        shelf = w._bookshelf
        shelf._show_comics(many)
        shelf._use_folder_as_cover(b, many)
        base.spin(0.5)
        self.assertEqual(Path(shelf._folder_backdrop).stem, "b1")
        shelf._show_comics(a)
        self.lib.went_into(a)
        self.assertEqual((self.tiles()["Many"], self.inside("Many")), ("b1", "b1"))
        again = Library()                       # and after the next start
        self.addCleanup(again.close)
        again.went_into(a)
        self.assertEqual(Path(again.folder_picture(many)[0]).stem, "b1")
        copy = HOME / "library.json"
        self.lib.export_to_json(copy)
        self.lib.clear_folder_cover(many)       # Reset cover: it follows again
        self.lib.went_into(a)
        self.assertEqual(self.tiles()["Many"], "a1")
        self.lib.import_from_json(copy)
        self.lib.went_into(a)
        self.assertEqual(self.tiles()["Many"], "b1")

    def test_the_menu_offers_the_folders_above(self):
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(0.3)
        shelf, seen = w._bookshelf, []

        def pop_up(menu, *_):
            subs = {x.text(): x.menu() for x in menu.actions() if x.menu()}
            seen.append(subs.get("Use as cover for"))
            if seen[-1]:
                self.assertEqual([x.text() for x in seen[-1].actions()], ["Many"])
                seen[-1].actions()[0].trigger()

        with mock.patch.object(themes.TileMenu, "pop_up", pop_up):
            shelf._show_folder_menu(str(HOME / "Many" / "B"), 0, 0)
            shelf._show_folder_menu(str(HOME / "Many"), 0, 0)
        self.assertEqual((seen[1], self.tiles()["Many"]), (None, "b1"))
        self.lib.went_into(str(HOME / "Many" / "A"))
        self.assertEqual(self.tiles()["Many"], "b1")

    def test_the_background_follows(self):
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(0.3)
        shelf = w._bookshelf
        shelf._show_comics(str(HOME / "Many"))
        shelf._show_comics(str(HOME / "Many" / "B"))
        self.assertEqual(Path(shelf._folder_backdrop).stem, "b1")
        shelf._set_background(self.cover["b2"])
        self.assertEqual(Path(shelf._folder_backdrop).stem, "b2")
        shelf._on_back_clicked()
        self.assertEqual((self.tiles("Many")["B"], Path(shelf._folder_backdrop).stem), ("b2", "b2"))
        shelf._on_back_clicked()
        self.assertIsNone(shelf._folder_backdrop)       # the Library page has a random one
        shelf._show_comics(str(HOME / "Many" / "B"))
        self.assertTrue(shelf._scope_has_own_background())
        shelf._clear_background()
        self.assertEqual(Path(shelf._folder_backdrop).stem, "b1")

    def test_every_page_has_a_picture_behind_it(self):
        real = HOME / "Mixed" / "m.cbz"         # the only file that is there and can be read
        real.parent.mkdir(parents=True, exist_ok=True)
        picture = Path(self.cover["m"]).read_bytes()
        with zipfile.ZipFile(real, "w") as z:
            z.writestr("1.png", picture)
        self.addCleanup(real.unlink)
        broken = HOME / "Many" / "A" / "a1.cbz"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_bytes(b"no comic")
        self.addCleanup(broken.unlink)
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(0.3)
        shelf = w._bookshelf
        pages = [shelf.show_source_folders, shelf.show_translations, shelf.show_tags, shelf.show_currently_reading,
                 shelf.show_bookmarks, lambda: shelf._show_comics(str(HOME / "Many" / "B")),
                 *(lambda k=k: shelf.show_page(k) for k in helper_pages.PAGES)]
        for number, show in enumerate(pages):
            with self.subTest(number):
                show()
                base.spin(1.6)
                self.assertEqual((shelf._bg_label.isVisible(), shelf._bg_label._share), (True, 1.0))
                self.assertEqual(Path(shelf._bg_key[0]).stem, "m")
        w._open_settings()
        base.spin(0.5)
        self.assertFalse(w._settings_view._ground.isNull())

    def test_the_picture_changes_and_fades_in_after_the_page(self):
        for name in FILES:
            path = HOME / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(path, "w") as z:
                z.write(self.cover[path.stem], "1.png")
            self.addCleanup(path.unlink)
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(1.8)
        shelf = w._bookshelf
        back, seen = shelf._bg_label, []
        for _ in range(3):
            for show in (shelf.show_source_folders, shelf.show_translations, shelf.go_to_root):
                show()
                base.spin(0.25)
                self.assertEqual(back._share, 0.0)      # the page comes first
                base.spin(1.5)
                self.assertEqual((back._share, back._shown.cacheKey()), (1.0, back._next.cacheKey()))
                seen.append(shelf._bg_key[0])
        self.assertTrue(all(a != b for a, b in zip(seen, seen[1:])), seen)
        shelf._show_comics(str(HOME / "Many"))
        base.spin(1.8)
        self.assertEqual(shelf._bg_key[0], self.lib.folder_picture(str(HOME / "Many"))[1].file_path)
        shelf.refresh()                                 # the same page: nothing moves
        self.assertEqual(back._share, 1.0)
        shelf.show_tags()                               # quickly on and on: the last one counts
        shelf.show_translations()
        shelf._show_comics(str(HOME / "Mixed"))
        base.spin(1.8)
        self.assertEqual((Path(shelf._bg_key[0]).stem, back._share), ("m", 1.0))

    def test_the_picture_waits_for_a_slow_page(self):
        path = HOME / FILES[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            z.write(self.cover[path.stem], "1.png")
        self.addCleanup(path.unlink)
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        base.spin(1.8)
        shelf, page = w._bookshelf, w._settings_view
        moving = lambda: shelf._page_wait.isActive() or shelf._page_anim.state() == shelf._page_anim.State.Running
        shelf.show_translations()
        base.spin(0.25)                                 # the old picture is gone
        time.sleep(0.8)                                 # a computer that is busy
        seen = []
        while moving():
            seen.append(shelf._bg_label._share)
            base.spin(0.01)
        self.assertEqual((len(seen) > 5, max(seen)), (True, 0.0))
        base.spin(1.2)
        self.assertEqual(shelf._bg_label._share, 1.0)
        w._open_settings()
        seen = []
        while page._opened:
            seen.append(page._ground_fade.state() == page._ground_fade.State.Running)
            base.spin(0.01)
        self.assertEqual((len(seen) > 5, any(seen)), (True, False))
        base.spin(1.2)
        self.assertEqual((page._ground.isNull(), page._ground_fade.currentValue()), (False, 1.0))

    def test_choices_are_taken_over_from_cover(self):
        with tempfile.TemporaryDirectory() as state:
            with closing(sqlite3.connect(Path(state, "_books.db"))) as db:
                db.execute("CREATE TABLE Book (Id TEXT, FullPath TEXT)")
                db.executemany("INSERT INTO Book VALUES (?, ?)", [(Path(f).stem.upper(), str(HOME / f)) for f in FILES])
                db.commit()
            books = lambda *names: "<Books>" + "".join(f'<Book Id="{n}"/>' for n in names) + "</Books>"
            Path(state, "_library.xml").write_text(
                f'<Library><Folders/><Shelf Id="r" BackgroundSourceId="many"><Shelves>'
                f'<Shelf Id="MANY" BackgroundSourceId="B"><Shelves>'
                f'<Shelf Id="a" BackgroundSourceId="0"><Shelves/>{books("a2", "a1")}</Shelf>'
                f'<Shelf Id="b" BackgroundSourceId="b2"><Shelves/>{books("b1", "b2")}</Shelf></Shelves><Books/></Shelf>'
                f'<Shelf Id="x" BackgroundSourceId="gone"><Shelves/>{books("m")}</Shelf></Shelves><Books/></Shelf></Library>')
            self.lib.set_folder_cover(str(HOME / "Mixed"), self.cover["i"])     # chosen in Dokusha: stays
            self.assertEqual(cover_choices.take_over(self.lib, Path(state)), 4)
        self.assertEqual((self.inside(), self.tiles()), ("b2", {"Many": "b2", "Mixed": "i"}))
        self.assertEqual(self.tiles("Many"), {"A": "a2", "B": "b2"})

    def test_reading_goes_on_where_cover_was(self):
        when = "2026-12-01 21:12:58.8129054"
        books = [("Many/A/a1.cbz", 1, 1, when), ("Many/A/a2.cbz", 2, 2, when), ("Many/B/b1.cbz", 0, 0, None),
                 ("Many/B/b2.cbz", 0, 2, when), ("Mixed/m.cbz", 1, 1, "2020-01-01 10:00:00.0000000"),
                 ("Mixed/In/i.cbz", 9, 1, when), ("Gone/x.cbz", 1, 1, when)]
        self.lib.update_progress(self.lib.get_comic(str(HOME / "Mixed/m.cbz")).id, 2)      # read here since
        with tempfile.TemporaryDirectory() as state:
            with closing(sqlite3.connect(Path(state, "_books.db"))) as db:
                db.execute("CREATE TABLE Book (FullPath TEXT, CurrentPage INT, Status INT, DateLastRead BIGINT)")
                db.executemany("INSERT INTO Book VALUES (?, ?, ?, ?)", [(str(HOME / f), *rest) for f, *rest in books])
                db.commit()
            self.assertEqual(cover_choices.take_over_progress(self.lib, Path(state)), 4)
            self.assertEqual(cover_choices.take_over_progress(self.lib, Path(state)), 0)
        now = {Path(c.file_path).stem: (c.current_page, c.read_status) for c in self.lib.get_all_comics()}
        self.assertEqual(now, {"a1": (1, "in_progress"), "a2": (2, "read"), "b1": (0, "unread"), "b2": (0, "read"),
                               "m": (2, "read"), "i": (2, "in_progress")})
        read = datetime.fromisoformat(self.lib.get_comic(str(HOME / "Many/A/a1.cbz")).last_read)
        self.assertEqual(read.astimezone().replace(tzinfo=None), datetime(2026, 12, 1, 21, 12, 58, 812905))

    def test_favorites_come_along(self):
        self.lib.set_favorites([self.lib.get_comic(str(HOME / "Mixed/m.cbz")).id], True)
        with tempfile.TemporaryDirectory() as state:
            with closing(sqlite3.connect(Path(state, "_books.db"))) as db:
                db.execute("CREATE TABLE Book (FullPath TEXT, IsFavorite INT)")
                db.executemany("INSERT INTO Book VALUES (?, ?)", [(str(HOME / f), f in FILES[:2]) for f in (*FILES, "Gone/x.cbz")])
                db.commit()
            self.assertEqual([cover_choices.take_over_favorites(self.lib, Path(state)) for _ in range(2)], [2, 0])
        self.assertEqual({Path(c.file_path).stem for c in self.lib.get_all_comics() if c.favorite}, {"a1", "a2", "m"})


setUpModule = base.setUpModule

if __name__ == "__main__":
    unittest.main()
