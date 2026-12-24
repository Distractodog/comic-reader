"""Takes over which comic Cover (the Windows reader) shows for each folder. Reads a
copy of Cover's own files, never the files themselves, and only looks."""

from __future__ import annotations

import ntpath
import os
import shutil
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

_FILES = ("_books.db", "_books.db-wal", "_library.xml")


def _cover_state() -> Path | None:
    packages = Path(os.environ.get("LOCALAPPDATA", ""), "Packages")
    found = list(packages.glob("FrenchFry.Cover_*/LocalState")) if sys.platform == "win32" else []
    return found[0] if found else None


def _long(path: str) -> str:
    """Cover keeps short Windows names (ABCDEF~1) where a path is long."""
    if sys.platform != "win32":
        return path
    import ctypes
    room = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetLongPathNameW("\\\\?\\" + path.replace("\\\\?\\", ""), room, len(room))
    return (room.value if size else path).replace("\\\\?\\", "")


def read(state: Path) -> dict[str, str]:
    """Folder -> the comic whose cover it shows; "" is the Library page."""
    with tempfile.TemporaryDirectory() as copy:
        for name in _FILES:
            if (state / name).exists():
                shutil.copy2(state / name, copy)
        with closing(sqlite3.connect(Path(copy, "_books.db"))) as db:
            path = {i.lower(): p for i, p in db.execute("SELECT Id, FullPath FROM Book") if p}
        root = ET.parse(Path(copy, "_library.xml")).getroot().find("Shelf")
    shelves = {s.get("Id", "").lower(): s for s in root.iter("Shelf")}

    def own(shelf) -> list[str]:
        return [i for b in shelf.findall("Books/*") if (i := b.get("Id", "").lower()) in path]

    def folder(shelf) -> str:           # a shelf has no path of its own
        if books := own(shelf):
            return ntpath.dirname(_long(path[books[0]]))
        return next((ntpath.dirname(f) for kid in shelf.findall("Shelves/Shelf") if (f := folder(kid))), "")

    def comic(shelf, seen=()) -> str | None:
        want = shelf.get("BackgroundSourceId", "").lower()
        if want in path:
            return want
        if want in shelves and want not in seen:
            return comic(shelves[want], (*seen, want))
        return next(iter(own(shelf)), None) or next(
            (c for kid in shelf.findall("Shelves/Shelf") if (c := comic(kid, seen))), None)

    found = {}
    for shelf in shelves.values():
        place = "" if shelf is root else folder(shelf)
        if (place or shelf is root) and (chosen := comic(shelf)):
            found[place] = _long(path[chosen])
    return found


def take_over(library, state: Path | None = None) -> int:
    """Give the folders that have no chosen cover yet the one from Cover. How many got one."""
    state = state or _cover_state()
    if state is None:
        return 0
    same = lambda p: os.path.normcase(os.path.normpath(p))
    comics = {same(c.file_path): c for c in library.get_all_comics()}
    folders = {same(str(p)): str(p) for c in comics.values() for p in Path(c.file_path).parents}
    done = 0
    for place, path in read(state).items():
        place = folders.get(same(place)) if place else library.home_folder() or ""
        comic = comics.get(same(path))
        if (place is not None and comic and comic.cover_path and os.path.isfile(comic.cover_path)
                and library.get_folder_cover(place) is None):
            library.set_folder_cover(place, comic.cover_path)
            done += 1
    return done
