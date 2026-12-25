"""Takes over from Cover (the Windows reader) which comic it shows for each folder, and
how far every comic was read. Reads a copy of Cover's own files, never the files
themselves, and only looks."""

from __future__ import annotations

import ntpath
import os
import shutil
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime, timezone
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
            library.set_folder_cover(place, comic.cover_path, kept=False)
            done += 1
    return done


def _books(state: Path, query: str) -> list[tuple]:
    with tempfile.TemporaryDirectory() as copy:
        for name in _FILES[:2]:
            if (state / name).exists():
                shutil.copy2(state / name, copy)
        with closing(sqlite3.connect(Path(copy, "_books.db"))) as db:
            return db.execute(query).fetchall()


def _same(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _by_path(library) -> dict:
    return {_same(c.file_path): c for c in [*library.get_all_comics(), *library.get_hidden_comics()]}


def read_progress(state: Path) -> list[tuple[str, int, str, str]]:
    """(comic, page counted from 0, read status, when) for every comic opened in Cover."""
    rows = _books(state, "SELECT FullPath, CurrentPage, Status, DateLastRead FROM Book"
                         " WHERE Status IN (1, 2) AND FullPath <> '' AND DateLastRead IS NOT NULL")
    # Its dates are in local time, with more digits than Python takes.
    return [(_long(path), max(0, page or 0), "read" if status == 2 else "in_progress",
             datetime.fromisoformat(when[:26]).astimezone(timezone.utc).isoformat()) for path, page, status, when in rows]


def take_over_progress(library, state: Path | None = None) -> int:
    """Go on where Cover was, except in comics read in Dokusha since. How many were changed."""
    state = state or _cover_state()
    if state is None:
        return 0
    comics = _by_path(library)
    changes = []
    for path, page, status, when in read_progress(state):
        comic = comics.get(_same(path))
        if comic and (not comic.last_read or datetime.fromisoformat(comic.last_read) < datetime.fromisoformat(when)):
            changes.append((min(page, comic.page_count - 1) if comic.page_count else page, status, when, comic.id))
    library.set_progress(changes)
    return len(changes)


def take_over_favorites(library, state: Path | None = None) -> int:
    """Cover's favorites are favorites here too. How many were added."""
    state = state or _cover_state()
    if state is None:
        return 0
    comics = _by_path(library)
    found = [comics.get(_same(_long(path))) for path, in _books(
        state, "SELECT FullPath FROM Book WHERE IsFavorite = 1 AND FullPath <> ''")]
    new = [c.id for c in found if c and not c.favorite]
    library.set_favorites(new, True)
    return len(new)
