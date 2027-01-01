"""Local SQLite library database — tracks comics, reading progress, and metadata."""

from __future__ import annotations

from app_info import writable_location

import json
import os
import re
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import names
from archive_handler import comic_size, is_picture_folder, pictures_in
from long_paths import on_disk, shown


@dataclass
class Folder:
    path: str
    name: str
    comic_count: int
    cover_path: str | None
    read_count: int = 0  # comics with read_status == 'read'


@dataclass
class Shelf:
    id: int
    name: str
    kind: str        # 'manual' | 'smart'
    smart_key: str | None
    sort_order: int


@dataclass
class DisplayOrder:
    id: int
    scope_key: str
    name: str
    created_at: str


@dataclass
class ReadingSettings:
    """Viewer settings that can be set per series or per folder.

    Each field is None when "inherit" — only resolve_reading_settings()
    returns a fully-populated instance.
    """
    reading_mode: str | None = None   # 'single' | 'webtoon'
    spread: bool | None = None
    fit_mode: str | None = None       # 'actual' | 'width' | 'page'
    zoom: float | None = None


@dataclass
class Bookmark:
    id: int
    comic_id: int
    page_index: int
    label: str | None
    created_at: str


@dataclass
class BookmarkEntry:
    id: int
    comic_id: int
    page_index: int
    label: str | None
    created_at: str
    file_path: str
    title: str | None
    series: str | None
    series_number: float | None
    page_count: int
    cover_path: str | None


@dataclass
class Annotation:
    id: int
    comic_id: int
    page_index: int
    body: str
    created_at: str
    updated_at: str


@dataclass
class Comic:
    id: int
    file_path: str
    content_hash: str | None
    title: str | None
    series: str | None
    series_number: float | None
    author: str | None
    publisher: str | None
    year: int | None
    page_count: int
    file_size: int
    cover_path: str | None
    date_added: str
    last_read: str | None
    current_page: int
    read_status: str  # 'unread' | 'in_progress' | 'read'
    source_folder: str | None
    is_manga: bool = False
    reading_mode: str = "single"  # 'single' | 'webtoon'
    hidden: bool = False
    fit_mode: str = "page"        # 'actual' | 'width' | 'page'
    zoom: float = 1.0
    cover_override: bool = False  # cover set manually; skip auto-regeneration
    favorite: bool = False
    # Webtoon-only: fraction (0..1) into `current_page` where the viewport top
    # sat. Lets continuous-scroll comics resume at the exact pixel offset, not
    # just the page top. Always 0 for paged (single/spread) readers.
    current_page_fraction: float = 0.0
    spread: bool | None = None    # None: as set in Settings


def _default_db_path() -> Path:
    from PyQt6.QtCore import QStandardPaths
    base = Path(
        writable_location(
            QStandardPaths.StandardLocation.AppDataLocation
        )
    )
    base.mkdir(parents=True, exist_ok=True)
    return base / "library.db"


# The name a comic goes by. As in Cover that is its file name; the title stored
# inside the file only when Settings asks for it.
stored_titles = False
smart_names = True          # only the important part of a file's or folder's name
show_hidden = False         # hidden comics stay in the library, pale


def comic_name(comic) -> str:
    """The name shown for a comic (or a bookmark's comic), and the one it is sorted by."""
    if stored_titles and comic.title:
        return comic.title
    return names.clean(comic.file_path) if smart_names else names.stem(comic.file_path)


@lru_cache(maxsize=40000)
def folder_name(path: str) -> str:
    """The name shown for a folder."""
    return Path(path).name or path


def is_inside(path: str, folder: str) -> bool:
    """True for the folder itself and everything below it."""
    sep = "\\" if "\\" in folder else "/"
    return path == folder or path.startswith(folder.rstrip(sep) + sep)


def _steps_below(path: str, folder: str) -> list[str]:
    """The names of the folders on the way from *folder* down to *path*, which is inside it."""
    sep = "\\" if "\\" in folder else "/"
    return path[len(folder.rstrip(sep)) + 1:].split(sep) if path != folder else []


def _parent_dir(file_path: str) -> str:
    """The immediate parent directory of a comic file — how the folder grid groups."""
    return _parent_of(file_path)


@lru_cache(maxsize=40000)
def _parent_of(path: str) -> str:
    return str(Path(path).parent)


@lru_cache(maxsize=40000)
def _tree_key(path: str) -> tuple:
    """Sorts paths as a tree: those with fewer steps first, then by name."""
    parts = Path(path).parts
    return len(parts), [natural_key(p) for p in parts]


def _row_to_comic(row: sqlite3.Row) -> Comic:
    return Comic(
        id=row["id"],
        file_path=row["file_path"],
        content_hash=row["content_hash"],
        title=row["title"],
        series=row["series"],
        series_number=row["series_number"],
        author=row["author"],
        publisher=row["publisher"],
        year=row["year"],
        page_count=row["page_count"],
        file_size=row["file_size"],
        cover_path=row["cover_path"],
        date_added=row["date_added"],
        last_read=row["last_read"],
        current_page=row["current_page"],
        read_status=row["read_status"],
        source_folder=row["source_folder"],
        is_manga=bool(row["is_manga"]),
        reading_mode=row["reading_mode"],
        hidden=bool(row["hidden"]),
        fit_mode=row["fit_mode"],
        zoom=float(row["zoom"]),
        cover_override=bool(row["cover_override"]),
        favorite=bool(row["favorite"]),
        current_page_fraction=float(row["current_page_fraction"]),
        spread=None if row["spread"] is None else bool(row["spread"]),
    )


def _natural_sort_key(name: str) -> list:
    """Sort filenames so page2.jpg comes before page10.jpg."""
    parts = re.split(r"(\d+)", name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


_ISSUE_SUFFIX_PATTERNS = (
    re.compile(r"[-_\s]#\s*(\d+(?:\.\d+)?)\s*$", re.IGNORECASE),
    re.compile(r"[-_\s]\(\s*(\d+(?:\.\d+)?)\s*\)\s*$", re.IGNORECASE),
    re.compile(r"[-_\s]v(?:ol)?\.?\s*(\d+(?:\.\d+)?)\s*$", re.IGNORECASE),
    re.compile(r"[-_\s](\d+(?:\.\d+)?)\s*$", re.IGNORECASE),
)


def _infer_issue_number(stem: str) -> float | None:
    """Best-effort issue number from a filename stem (e.g. 'Saga 042' → 42)."""
    for pat in _ISSUE_SUFFIX_PATTERNS:
        m = pat.search(stem)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                continue
    return None


def _infer_series_name_from_stem(stem: str) -> tuple[str | None, float | None]:
    """Split a filename stem like 'Saga 042' into ('Saga', 42)."""
    for pat in _ISSUE_SUFFIX_PATTERNS:
        m = pat.search(stem)
        if m:
            try:
                number = float(m.group(1))
            except ValueError:
                continue
            name = stem[: m.start()].strip(" -_")
            if name and len(name) >= 2:
                return name, number
    return None, None


def enrich_series_metadata(file_path: str, meta: dict) -> dict:
    """Fill series / issue from the filename when ComicInfo did not provide them."""
    if meta.get("series"):
        return meta
    stem = names.stem(file_path)
    series, number = _infer_series_name_from_stem(stem)
    if not series:
        return meta
    out = dict(meta)
    out["series"] = series
    if number is not None and out.get("series_number") is None:
        out["series_number"] = number
    return out


def _comic_series_sort_key(c: Comic) -> tuple:
    """Sort key for comics within a series — issue # first, then filename order."""
    stem = names.stem(c.file_path)
    nat = _natural_sort_key(stem)
    if c.series_number is not None:
        return (0, c.series_number, nat)
    inferred = _infer_issue_number(stem)
    if inferred is not None:
        return (0, inferred, nat)
    return (1, nat)


natural_key = names.order


def _sort_comics(comics: list, sort_by: str, order: str) -> list:
    reverse = order.lower() == "desc"
    if sort_by == "title":
        return sorted(comics, key=lambda c: natural_key(comic_name(c)), reverse=reverse)
    if sort_by == "date_added":
        return sorted(comics, key=lambda c: c.date_added or "", reverse=reverse)
    if sort_by == "last_read":
        has = sorted([c for c in comics if c.last_read], key=lambda c: c.last_read, reverse=reverse)
        return has + [c for c in comics if not c.last_read]
    if sort_by == "chapter":
        ordered = sorted(comics, key=_comic_series_sort_key)
        return list(reversed(ordered)) if reverse else ordered
    if sort_by == "custom":
        return list(comics)
    return sorted(comics, key=lambda c: natural_key(comic_name(c)))


def apply_custom_display_order(comics: list[Comic], order_ids: list[int]) -> list[Comic]:
    """Reorder comics by saved positions; unknown comics trail alphabetically."""
    order_keys = [f"comic:{i}" for i in order_ids]
    return apply_custom_display_order_items(
        comics,
        order_keys,
        key_fn=lambda c: f"comic:{c.id}",
        label_fn=comic_name,
    )


def apply_custom_display_order_items(
    items: list,
    order_keys: list[str],
    *,
    key_fn,
    label_fn,
) -> list:
    """Reorder heterogeneous grid items; unknown items trail alphabetically."""
    by_key = {key_fn(item): item for item in items}
    ordered = [by_key[k] for k in order_keys if k in by_key]
    seen = {key_fn(item) for item in ordered}
    extras = sorted(
        [item for item in items if key_fn(item) not in seen],
        key=lambda item: label_fn(item).lower(),
    )
    return ordered + extras


def compute_content_signature(file_path: str) -> str:
    """A cheap, offline content fingerprint for duplicate detection.

    Hashing every byte of thousands of comics (PDFs can be hundreds of MB) is
    too slow. Instead we hash (file_size, first 64 KB, last 64 KB) — enough to
    identify the same file copied to multiple places without reading whole
    archives. Returns a hex sha256 digest.
    """
    import hashlib

    chunk = 64 * 1024
    h = hashlib.sha256()
    file_path = on_disk(file_path)
    size = comic_size(file_path)
    if os.path.isdir(file_path):
        file_path = os.path.join(file_path, pictures_in(file_path)[0])
    h.update(str(size).encode("ascii"))
    with open(file_path, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(0, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()


def _derive_status(current_page: int, page_count: int) -> str:
    if page_count <= 0:
        return "unread"
    if current_page <= 0:
        return "unread"
    if current_page >= page_count - 1:
        return "read"
    return "in_progress"


_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS comics (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path       TEXT    NOT NULL UNIQUE,
    content_hash    TEXT,
    title           TEXT,
    series          TEXT,
    series_number   REAL,
    author          TEXT,
    publisher       TEXT,
    year            INTEGER,
    page_count      INTEGER NOT NULL DEFAULT 0,
    file_size       INTEGER NOT NULL DEFAULT 0,
    cover_path      TEXT,
    date_added      TEXT    NOT NULL,
    last_read       TEXT,
    current_page    INTEGER NOT NULL DEFAULT 0,
    read_status     TEXT    NOT NULL DEFAULT 'unread'
                    CHECK(read_status IN ('unread', 'in_progress', 'read'))
);

CREATE INDEX IF NOT EXISTS idx_comics_title      ON comics(title);
CREATE INDEX IF NOT EXISTS idx_comics_series     ON comics(series);
CREATE INDEX IF NOT EXISTS idx_comics_last_read  ON comics(last_read);
CREATE INDEX IF NOT EXISTS idx_comics_date_added ON comics(date_added);
"""

_SCHEMA_V2_MIGRATION = "ALTER TABLE comics ADD COLUMN source_folder TEXT;"

_SCHEMA_V3_MIGRATION = """
CREATE TABLE IF NOT EXISTS shelves (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL DEFAULT 'manual'
                CHECK(kind IN ('manual', 'smart')),
    smart_key   TEXT,
    cover_path  TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS comic_shelves (
    comic_id    INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    shelf_id    INTEGER NOT NULL REFERENCES shelves(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (comic_id, shelf_id)
);
CREATE INDEX IF NOT EXISTS idx_comic_shelves_shelf ON comic_shelves(shelf_id);
"""

_SCHEMA_V4_MIGRATION = """
CREATE TABLE IF NOT EXISTS tags (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS comic_tags (
    comic_id INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id)   ON DELETE CASCADE,
    PRIMARY KEY (comic_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_comic_tags_tag ON comic_tags(tag_id);
"""

_SCHEMA_V5_MIGRATION_TABLES = """
CREATE TABLE IF NOT EXISTS bookmarks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    comic_id    INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    page_index  INTEGER NOT NULL,
    label       TEXT,
    created_at  TEXT    NOT NULL,
    UNIQUE(comic_id, page_index)
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_comic ON bookmarks(comic_id);
"""

_SCHEMA_V7_MIGRATION = """
CREATE TABLE IF NOT EXISTS folder_covers (
    folder_path TEXT PRIMARY KEY,
    cover_path  TEXT NOT NULL
);
"""

_SCHEMA_V8_FIT_MODE = "ALTER TABLE comics ADD COLUMN fit_mode TEXT NOT NULL DEFAULT 'page';"
_SCHEMA_V8_ZOOM     = "ALTER TABLE comics ADD COLUMN zoom REAL NOT NULL DEFAULT 1.0;"

# Marks a cover as a manual override so automatic regeneration leaves it alone.
_SCHEMA_V9_COVER_OVERRIDE = (
    "ALTER TABLE comics ADD COLUMN cover_override INTEGER NOT NULL DEFAULT 0;"
)

# Index content_hash so duplicate-detection grouping is cheap.
_SCHEMA_V10_HASH_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_comics_content_hash ON comics(content_hash);"
)

# Per-day reading events, for reading statistics.
_SCHEMA_V11_READING_EVENTS = """
CREATE TABLE IF NOT EXISTS reading_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    comic_id   INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    event_date TEXT    NOT NULL,
    pages_read INTEGER NOT NULL DEFAULT 0,
    seconds    INTEGER NOT NULL DEFAULT 0,
    UNIQUE(comic_id, event_date)
);
CREATE INDEX IF NOT EXISTS idx_reading_events_date ON reading_events(event_date);
"""

# User-curated "read next" list. position keeps an explicit manual order;
# the row is removed automatically if the comic is deleted (FK CASCADE).
_SCHEMA_V12_READING_QUEUE = """
CREATE TABLE IF NOT EXISTS reading_queue (
    comic_id INTEGER PRIMARY KEY REFERENCES comics(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    added_at TEXT    NOT NULL
);
"""

_SCHEMA_V13_ANNOTATIONS = """
CREATE TABLE IF NOT EXISTS annotations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    comic_id   INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    page_index INTEGER NOT NULL,
    body       TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_annotations_comic ON annotations(comic_id);
"""

_SCHEMA_V14_READING_SETTINGS = """
CREATE TABLE IF NOT EXISTS folder_reading_settings (
    folder_path  TEXT PRIMARY KEY,
    reading_mode TEXT,
    spread       INTEGER,
    fit_mode     TEXT,
    zoom         REAL
);
CREATE TABLE IF NOT EXISTS series_reading_settings (
    folder_path  TEXT NOT NULL,
    series_name  TEXT NOT NULL,
    reading_mode TEXT,
    spread       INTEGER,
    fit_mode     TEXT,
    zoom         REAL,
    PRIMARY KEY (folder_path, series_name)
);
"""

_SCHEMA_V15_FAVORITES = """
ALTER TABLE comics ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0;
"""

# Per-view manual comic order (folder or shelf+folder scope).
_SCHEMA_V16_DISPLAY_ORDER = """
CREATE TABLE IF NOT EXISTS comic_display_order (
    scope_key   TEXT    NOT NULL,
    comic_id    INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    PRIMARY KEY (scope_key, comic_id)
);
CREATE INDEX IF NOT EXISTS idx_comic_display_order_scope
    ON comic_display_order(scope_key, position);
"""

# Named display orders per scope (user-saved presets).
_SCHEMA_V17_NAMED_DISPLAY_ORDERS = """
CREATE TABLE IF NOT EXISTS display_orders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_key   TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    is_primary  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    UNIQUE(scope_key, name)
);
CREATE INDEX IF NOT EXISTS idx_display_orders_scope
    ON display_orders(scope_key, is_primary);

CREATE TABLE IF NOT EXISTS comic_display_order_v2 (
    order_id    INTEGER NOT NULL REFERENCES display_orders(id) ON DELETE CASCADE,
    comic_id    INTEGER NOT NULL REFERENCES comics(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    PRIMARY KEY (order_id, comic_id)
);
CREATE INDEX IF NOT EXISTS idx_comic_display_order_v2_order
    ON comic_display_order_v2(order_id, position);
"""

_IMPORTED_DISPLAY_ORDER_NAME = "Imported layout"

_CURRENT_VERSION = 20

_VALID_SORT_COLUMNS = {"title", "series", "date_added", "last_read"}
_CLIENT_SORT_MODES = _VALID_SORT_COLUMNS | {"chapter", "custom"}


class Library:
    def __init__(self, db_path: Path | str | None = None):
        if db_path is None:
            db_path = _default_db_path()
        self._gone: set[int] = set()
        self._kept: tuple = (None, {})
        self._one_reader = threading.RLock()        # the refresh beside the window reads here too
        self._named: list[str] | None = None        # the paths the names were made from
        self._comics: dict[int, tuple] = {}         # id -> (its row, the comic made from it)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA temp_store = MEMORY")
        self._migrate()
        self._migrate_cover_store()
        names.all_paths = self._all_paths
        names.forget()

    @property
    def gone(self) -> set[int]:
        """Comics whose file is no longer on the disk."""
        return self._gone

    @gone.setter
    def gone(self, ids: set[int]) -> None:
        self._gone, self._kept = ids, (None, {})

    def _keep(self, what, make):
        """What make() gave, until anything in the library changes. Reading and sorting
        thousands of comics for every page that is opened can be felt."""
        with self._one_reader:
            state = self._conn.total_changes, self.data_version(), show_hidden
            kept = self._kept
            if kept[0] != state:
                kept = self._kept = state, {}
                if names.all_paths == self._all_paths and (paths := self._all_paths()) != self._named:
                    self._named = paths
                    names.forget()
            if what not in kept[1]:
                kept[1][what] = make()
            return kept[1][what]

    def _comic(self, row: sqlite3.Row) -> Comic:
        """The comic of a row, made again only when something in the row is different."""
        now, (before, comic) = tuple(row), self._comics.get(row["id"], (None, None))
        if now != before:
            comic = _row_to_comic(row)
            self._comics[comic.id] = now, comic
        return comic

    def _all_paths(self) -> list[str]:
        return [row[0] for row in self._conn.execute("SELECT file_path FROM comics")]

    def _migrate_cover_store(self) -> None:
        """Move covers into persistent storage and repoint stored paths at it.

        Covers used to live in the OS cache, which gets purged — taking folder
        covers and background source images with it. This moves the files into
        AppData and rewrites every absolute cache path saved in the DB. Idempotent.
        """
        try:
            from thumbnails import (
                migrate_cover_store,
                legacy_cover_base,
                cover_store_base,
            )
        except Exception:
            return
        migrate_cover_store()
        old_base = legacy_cover_base()
        new_base = cover_store_base()
        if not old_base or old_base == new_base:
            return
        old_prefix = old_base.rstrip(os.sep) + os.sep
        new_prefix = new_base.rstrip(os.sep) + os.sep
        tail_start = len(old_prefix) + 1  # SQLite substr() is 1-indexed
        with self.transaction() as cur:
            for table in ("comics", "folder_covers"):
                cur.execute(
                    f"UPDATE {table} SET cover_path = ? || substr(cover_path, ?)"
                    f" WHERE cover_path LIKE ? || '%'",
                    (new_prefix, tail_start, old_prefix),
                )

    def _migrate(self):
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            self._conn.executescript(_SCHEMA_V1)
            self._conn.execute("PRAGMA user_version = 1")
            self._conn.commit()
            version = 1
        if version < 2:
            self._conn.execute(_SCHEMA_V2_MIGRATION)
            self._conn.execute("PRAGMA user_version = 2")
            self._conn.commit()
            version = 2
        if version < 3:
            self._conn.executescript(_SCHEMA_V3_MIGRATION)
            self._seed_smart_shelves()
            self._conn.execute("PRAGMA user_version = 3")
            self._conn.commit()
            version = 3
        if version < 4:
            self._conn.executescript(_SCHEMA_V4_MIGRATION)
            self._conn.execute("PRAGMA user_version = 4")
            self._conn.commit()
            version = 4
        if version < 5:
            self._conn.execute(
                "ALTER TABLE comics ADD COLUMN reading_mode TEXT NOT NULL DEFAULT 'single'"
            )
            self._conn.execute(
                "ALTER TABLE comics ADD COLUMN is_manga INTEGER NOT NULL DEFAULT 0"
            )
            self._conn.executescript(_SCHEMA_V5_MIGRATION_TABLES)
            self._conn.execute("PRAGMA user_version = 5")
            self._conn.commit()
            version = 5
        if version < 6:
            # Indexed immediate-parent directory, so folder queries no longer
            # need a full table scan + per-row Path() parsing in Python.
            self._conn.execute("ALTER TABLE comics ADD COLUMN parent_dir TEXT")
            rows = self._conn.execute("SELECT id, file_path FROM comics").fetchall()
            for r in rows:
                self._conn.execute(
                    "UPDATE comics SET parent_dir = ? WHERE id = ?",
                    (_parent_dir(r["file_path"]), r["id"]),
                )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_comics_parent ON comics(parent_dir)"
            )
            self._conn.execute("PRAGMA user_version = 6")
            self._conn.commit()
            version = 6
        if version < 7:
            # Soft-hide flag (remove from app without deleting from disk) +
            # per-folder cover overrides.
            self._conn.execute(
                "ALTER TABLE comics ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_comics_hidden ON comics(hidden)"
            )
            self._conn.executescript(_SCHEMA_V7_MIGRATION)
            self._conn.execute("PRAGMA user_version = 7")
            self._conn.commit()
            version = 7
        if version < 8:
            # Per-comic viewer state: remember fit mode and zoom level.
            self._conn.execute(_SCHEMA_V8_FIT_MODE)
            self._conn.execute(_SCHEMA_V8_ZOOM)
            self._conn.execute("PRAGMA user_version = 8")
            self._conn.commit()
            version = 8
        if version < 9:
            # Per-comic manual cover override flag (survives rescans).
            self._conn.execute(_SCHEMA_V9_COVER_OVERRIDE)
            self._conn.execute("PRAGMA user_version = 9")
            self._conn.commit()
            version = 9
        if version < 10:
            # Index content_hash for duplicate detection.
            self._conn.execute(_SCHEMA_V10_HASH_INDEX)
            self._conn.execute("PRAGMA user_version = 10")
            self._conn.commit()
            version = 10
        if version < 11:
            # Reading-events log for statistics.
            self._conn.executescript(_SCHEMA_V11_READING_EVENTS)
            self._conn.execute("PRAGMA user_version = 11")
            self._conn.commit()
            version = 11
        if version < 12:
            # User-curated reading queue ("read next").
            self._conn.executescript(_SCHEMA_V12_READING_QUEUE)
            self._conn.execute("PRAGMA user_version = 12")
            self._conn.commit()
            version = 12
        if version < 13:
            # Per-page annotations for image comic readers.
            self._conn.executescript(_SCHEMA_V13_ANNOTATIONS)
            self._conn.execute("PRAGMA user_version = 13")
            self._conn.commit()
            version = 13
        if version < 14:
            # Per-series and per-folder reading settings (webtoon/spread/fit/zoom).
            self._conn.executescript(_SCHEMA_V14_READING_SETTINGS)
            self._conn.execute("PRAGMA user_version = 14")
            self._conn.commit()
            version = 14
        if version < 15:
            # Favorites flag on comics.
            self._conn.execute(_SCHEMA_V15_FAVORITES.strip())
            self._conn.execute("PRAGMA user_version = 15")
            self._conn.commit()
            version = 15
        if version < 16:
            self._conn.executescript(_SCHEMA_V16_DISPLAY_ORDER)
            self._conn.execute("PRAGMA user_version = 16")
            self._conn.commit()
            version = 16
        if version < 17:
            self._migrate_v17_named_display_orders()
            self._conn.execute("PRAGMA user_version = 17")
            self._conn.commit()
            version = 17
        if version < 18:
            self._migrate_v18_display_order_item_keys()
            self._conn.execute("PRAGMA user_version = 18")
            self._conn.commit()
            version = 18
        if version < 19:
            self._migrate_v19_display_order_locked()
            self._conn.execute("PRAGMA user_version = 19")
            self._conn.commit()
            version = 19
        if version < 20:
            self._migrate_v20_drop_primary_orders()
            self._conn.execute("PRAGMA user_version = 20")
            self._conn.commit()
            version = 20
        # NOTE: v21 was an abandoned attempt at webtoon scroll persistence
        # (`webtoon_scroll_offset`, absolute pixels). Its code was reverted, but
        # the column survives in any DB whose app already ran that migration.
        # v22 is the canonical version: it adds the fraction-based column and
        # drops the orphaned pixel column. Written idempotently so it heals DBs
        # at v20 (fresh), v21 (ran the abandoned attempt), or v21-with-fraction.
        if version < 22:
            self._migrate_v22_webtoon_fraction()
            self._conn.execute("PRAGMA user_version = 22")
            self._conn.commit()
            version = 22
        if version < 23:
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(comics)")}
            if "spread" not in cols:        # one or two pages, once chosen for a comic
                self._conn.execute("ALTER TABLE comics ADD COLUMN spread INTEGER")
            self._conn.execute("PRAGMA user_version = 23")
            self._conn.commit()
        if version < 24:        # 1: chosen by hand, so going into other folders leaves it alone
            if "kept" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(folder_covers)")}:
                self._conn.execute("ALTER TABLE folder_covers ADD COLUMN kept INTEGER NOT NULL DEFAULT 0")
            self._conn.execute("PRAGMA user_version = 24")
            self._conn.commit()

    def _migrate_v22_webtoon_fraction(self) -> None:
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(comics)")}
        if "current_page_fraction" not in cols:
            self._conn.execute(
                "ALTER TABLE comics ADD COLUMN"
                " current_page_fraction REAL NOT NULL DEFAULT 0"
            )
        if "webtoon_scroll_offset" in cols:
            self._conn.execute(
                "ALTER TABLE comics DROP COLUMN webtoon_scroll_offset"
            )

    def _migrate_v20_drop_primary_orders(self) -> None:
        """Delete legacy primary-order rows and drop obsolete columns."""
        legacy_ids = [
            r["id"]
            for r in self._conn.execute(
                "SELECT id FROM display_orders"
                " WHERE is_primary = 1 OR name = 'Primary order'"
            ).fetchall()
        ]
        for order_id in legacy_ids:
            self._conn.execute(
                "DELETE FROM display_order_items WHERE order_id = ?", (order_id,)
            )
            self._conn.execute("DELETE FROM display_orders WHERE id = ?", (order_id,))
        self._conn.executescript("""
            CREATE TABLE display_orders_new (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_key   TEXT    NOT NULL,
                name        TEXT    NOT NULL,
                created_at  TEXT    NOT NULL,
                UNIQUE(scope_key, name)
            );
            INSERT INTO display_orders_new (id, scope_key, name, created_at)
                SELECT id, scope_key, name, created_at FROM display_orders;
            DROP TABLE display_orders;
            ALTER TABLE display_orders_new RENAME TO display_orders;
            CREATE INDEX IF NOT EXISTS idx_display_orders_scope
                ON display_orders(scope_key);
        """)

    def _migrate_v19_display_order_locked(self) -> None:
        """Legacy migration — adds is_locked; cleaned up in v20."""
        self._conn.execute(
            "ALTER TABLE display_orders ADD COLUMN is_locked INTEGER NOT NULL DEFAULT 0"
        )
        self._conn.execute(
            "UPDATE display_orders SET is_locked = 1 WHERE is_primary = 1"
        )
        self._conn.execute("UPDATE display_orders SET is_primary = 0")

    def _migrate_v18_display_order_item_keys(self) -> None:
        """Store grid order as typed item keys (comic/shelf/folder), not comic ids only."""
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS display_order_items (
                order_id    INTEGER NOT NULL REFERENCES display_orders(id) ON DELETE CASCADE,
                item_key    TEXT    NOT NULL,
                position    INTEGER NOT NULL,
                PRIMARY KEY (order_id, item_key)
            );
            CREATE INDEX IF NOT EXISTS idx_display_order_items_order
                ON display_order_items(order_id, position);
        """)
        rows = self._conn.execute(
            "SELECT order_id, comic_id, position FROM comic_display_order"
        ).fetchall()
        for row in rows:
            self._conn.execute(
                "INSERT INTO display_order_items (order_id, item_key, position)"
                " VALUES (?, ?, ?)",
                (row["order_id"], f"comic:{row['comic_id']}", row["position"]),
            )
        self._conn.execute("DROP TABLE comic_display_order")

    def _migrate_v17_named_display_orders(self) -> None:
        """Upgrade single-scope orders to named presets."""
        self._conn.executescript(_SCHEMA_V17_NAMED_DISPLAY_ORDERS)
        now = datetime.now(timezone.utc).isoformat()
        scope_keys = [
            r["scope_key"]
            for r in self._conn.execute(
                "SELECT DISTINCT scope_key FROM comic_display_order"
            ).fetchall()
        ]
        for scope_key in scope_keys:
            cur = self._conn.execute(
                "INSERT INTO display_orders (scope_key, name, is_primary, created_at)"
                " VALUES (?, ?, 0, ?)",
                (scope_key, _IMPORTED_DISPLAY_ORDER_NAME, now),
            )
            order_id = cur.lastrowid
            rows = self._conn.execute(
                "SELECT comic_id, position FROM comic_display_order"
                " WHERE scope_key = ? ORDER BY position",
                (scope_key,),
            ).fetchall()
            for row in rows:
                self._conn.execute(
                    "INSERT INTO comic_display_order_v2 (order_id, comic_id, position)"
                    " VALUES (?, ?, ?)",
                    (order_id, row["comic_id"], row["position"]),
                )
        self._conn.execute("DROP TABLE comic_display_order")
        self._conn.execute(
            "ALTER TABLE comic_display_order_v2 RENAME TO comic_display_order"
        )

    def _seed_smart_shelves(self):
        now = datetime.now(timezone.utc).isoformat()
        for order, (name, key) in enumerate([
            ("Recently Added",    "recently_added"),
            ("Currently Reading", "currently_reading"),
            ("Unread",            "unread"),
            ("Finished",          "finished"),
        ]):
            self._conn.execute(
                "INSERT OR IGNORE INTO shelves (name, kind, smart_key, sort_order, created_at)"
                " VALUES (?, 'smart', ?, ?, ?)",
                (name, key, order, now),
            )
        self._conn.commit()

    def _get_smart_shelf_comics(
        self, smart_key: str, sort_by: str, order: str
    ) -> list[Comic]:
        from datetime import timedelta
        if smart_key == "recently_added":
            cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
            rows = self._conn.execute(
                "SELECT * FROM comics WHERE hidden = 0 AND date_added >= ?", (cutoff,)
            ).fetchall()
        elif smart_key == "currently_reading":
            rows = self._conn.execute(
                "SELECT * FROM comics WHERE hidden = 0 AND read_status = 'in_progress'"
            ).fetchall()
        elif smart_key == "unread":
            rows = self._conn.execute(
                "SELECT * FROM comics WHERE hidden = 0 AND read_status = 'unread'"
            ).fetchall()
        elif smart_key == "finished":
            rows = self._conn.execute(
                "SELECT * FROM comics WHERE hidden = 0 AND read_status = 'read'"
            ).fetchall()
        else:
            return []
        return _sort_comics([_row_to_comic(r) for r in rows], sort_by, order)

    def close(self) -> None:
        if names.all_paths == self._all_paths:
            names.all_paths = None
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @contextmanager
    def transaction(self):
        """Context manager for batch operations — commits on exit, rolls back on error."""
        cursor = self._conn.cursor()
        try:
            yield cursor
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            self._kept = None, {}
            raise

    # ----- Comics CRUD -----

    def add_comic(
        self,
        file_path: str,
        *,
        page_count: int,
        file_size: int,
        title: str | None = None,
        series: str | None = None,
        series_number: float | None = None,
        author: str | None = None,
        publisher: str | None = None,
        year: int | None = None,
        source_folder: str | None = None,
        reading_defaults: ReadingSettings | None = None,
    ) -> int:
        """Insert a comic. If the path already exists, returns the existing id."""
        now = datetime.now(timezone.utc).isoformat()
        reading_mode = (
            reading_defaults.reading_mode
            if reading_defaults and reading_defaults.reading_mode
            else "single"
        )
        fit_mode = (
            reading_defaults.fit_mode
            if reading_defaults and reading_defaults.fit_mode
            else "page"
        )
        zoom = (
            reading_defaults.zoom
            if reading_defaults and reading_defaults.zoom is not None
            else 1.0
        )
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO comics
                    (file_path, page_count, file_size, title, series, series_number,
                     author, publisher, year, date_added, source_folder, parent_dir,
                     reading_mode, fit_mode, zoom)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO NOTHING
                """,
                (file_path, page_count, file_size, title, series, series_number,
                 author, publisher, year, now, source_folder, _parent_dir(file_path),
                 reading_mode, fit_mode, float(zoom)),
            )
        row = self._conn.execute(
            "SELECT id FROM comics WHERE file_path = ?", (file_path,)
        ).fetchone()
        return row["id"]

    def get_comic(self, file_path: str) -> Comic | None:
        row = self._conn.execute(
            "SELECT * FROM comics WHERE file_path = ?", (file_path,)
        ).fetchone()
        return _row_to_comic(row) if row else None

    def get_comic_by_id(self, comic_id: int) -> Comic | None:
        row = self._conn.execute(
            "SELECT * FROM comics WHERE id = ?", (comic_id,)
        ).fetchone()
        return _row_to_comic(row) if row else None

    def get_all_comics(
        self,
        *,
        sort_by: str = "date_added",
        order: str = "desc",
    ) -> list[Comic]:
        if sort_by not in _VALID_SORT_COLUMNS:
            sort_by = "date_added"
        order = "DESC" if order.lower() == "desc" else "ASC"
        rows = self._conn.execute(
            f"SELECT * FROM comics WHERE hidden = 0 ORDER BY {sort_by} {order}"
        ).fetchall()
        return [self._comic(r) for r in rows]

    def comic_exists(self, file_path: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM comics WHERE file_path = ?", (file_path,)
        ).fetchone()
        return row is not None

    def remove_comic(self, comic_id: int) -> None:
        comic = self.get_comic_by_id(comic_id)
        if comic and comic.cover_path:
            try:
                Path(comic.cover_path).unlink(missing_ok=True)
            except OSError:
                pass
        with self.transaction() as cur:
            cur.execute("DELETE FROM comics WHERE id = ?", (comic_id,))

    def remove_source_folder(self, source_folder: str) -> int:
        """Remove every comic added from ``source_folder`` from the library.

        Does NOT touch any files on disk — only the library index and cached
        cover thumbnails. Comic-linked rows (tags, shelves, bookmarks, etc.)
        drop via ON DELETE CASCADE. Returns the number of comics removed.
        """
        rows = self._conn.execute(
            "SELECT cover_path FROM comics WHERE source_folder = ?",
            (source_folder,),
        ).fetchall()
        for r in rows:
            if r["cover_path"]:
                try:
                    Path(r["cover_path"]).unlink(missing_ok=True)
                except OSError:
                    pass
        with self.transaction() as cur:
            cur.execute("DELETE FROM comics WHERE source_folder = ?", (source_folder,))
        return len(rows)

    def reset_library(self) -> int:
        """Wipe the whole library — every comic, folder grouping, manual shelf,
        tag, bookmark, and reading record — WITHOUT deleting any files on disk.

        Smart shelves are kept (they reseed the default views). Returns the
        number of comics removed.
        """
        rows = self._conn.execute(
            "SELECT cover_path FROM comics WHERE cover_path IS NOT NULL"
        ).fetchall()
        for r in rows:
            try:
                Path(r["cover_path"]).unlink(missing_ok=True)
            except OSError:
                pass
        count = self._conn.execute("SELECT COUNT(*) AS n FROM comics").fetchone()["n"]
        with self.transaction() as cur:
            # comic_id-referencing tables cascade off this delete.
            cur.execute("DELETE FROM comics")
            for table in (
                "folder_covers", "folder_reading_settings",
                "series_reading_settings", "display_orders",
            ):
                cur.execute(f"DELETE FROM {table}")
            cur.execute("DELETE FROM shelves WHERE kind = 'manual'")
        return count

    def delete_comic_from_disk(self, comic_id: int) -> str | None:
        """Delete the comic file from disk and remove its library row.

        Returns None on success, or a short error message if the file could
        not be deleted. Missing files are treated as already gone and the
        library row is still removed.
        """
        comic = self.get_comic_by_id(comic_id)
        if comic is None:
            return "Comic not found in library."

        path = Path(comic.file_path)
        if path.exists():
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except OSError as exc:
                return f"Could not delete “{path.name}”: {exc}"

        from thumbnails import comic_cover_override_path_for, thumbnail_path_for

        for thumb in (thumbnail_path_for(comic_id), comic_cover_override_path_for(comic_id)):
            try:
                thumb.unlink(missing_ok=True)
            except OSError:
                pass

        self.remove_comic(comic_id)
        return None

    def update_file_path(self, comic_id: int, new_path: str) -> None:
        """Move a library row to a new on-disk path after a safe batch operation."""
        new_parent = _parent_dir(new_path)
        with self.transaction() as cur:
            cur.execute(
                """
                UPDATE comics
                SET file_path = ?, parent_dir = ?, source_folder = ?
                WHERE id = ?
                """,
                (new_path, new_parent, new_parent, comic_id),
            )

    def follow_renamed_files(self) -> int:
        """Find files that got a new name in the same folder, so the comic keeps
        its tags and place. Only when size and folder leave a single candidate."""
        rows = self._conn.execute("SELECT id, file_path, file_size FROM comics").fetchall()
        known = {os.path.normcase(r["file_path"]) for r in rows}
        lost: dict[Path, list] = {}
        for r in rows:
            path = Path(r["file_path"])
            if not Path(on_disk(path)).exists() and Path(on_disk(path.parent)).is_dir():
                lost.setdefault(path.parent, []).append(r)
        moved = 0
        for folder, gone in lost.items():
            new: dict[int, list[Path]] = {}
            for p in Path(on_disk(folder, always=True)).iterdir():
                if (p.is_file() or is_picture_folder(p)) and os.path.normcase(shown(p)) not in known:
                    new.setdefault(comic_size(p), []).append(Path(shown(p)))
            for r in gone:
                same = [p for p in new.get(r["file_size"], ())
                        if Path(on_disk(p)).is_dir() or p.suffix.lower() == Path(r["file_path"]).suffix.lower()]
                if len(same) > 1:  # equal sizes: the one that shares most of the name
                    same.sort(key=lambda p: -len(os.path.commonprefix([p.name, Path(r["file_path"]).name])))
                    first, second = (len(os.path.commonprefix([p.name, Path(r["file_path"]).name])) for p in same[:2])
                    same = same[:1] if first > second else []
                if same:
                    new[r["file_size"]].remove(same[0])
                    with self.transaction() as cur:
                        cur.execute("UPDATE comics SET file_path = ? WHERE id = ?", (str(same[0]), r["id"]))
                    moved += 1
        return moved

    # ----- Hide / restore (remove from app without deleting from disk) -----

    def set_hidden(self, comic_id: int, hidden: bool = True) -> None:
        """Hide or restore a single comic. Hidden comics never touch the disk."""
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET hidden = ? WHERE id = ?",
                (1 if hidden else 0, comic_id),
            )

    def toggle_favorite(self, comic_id: int) -> bool:
        """Flip the favorite flag and return the new state."""
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET favorite = 1 - favorite WHERE id = ?", (comic_id,)
            )
            row = cur.execute(
                "SELECT favorite FROM comics WHERE id = ?", (comic_id,)
            ).fetchone()
            return bool(row["favorite"]) if row else False

    def set_favorites(self, comic_ids: list[int], favorite: bool) -> None:
        """Set the favorite flag on multiple comics."""
        val = 1 if favorite else 0
        with self.transaction() as cur:
            for comic_id in comic_ids:
                cur.execute(
                    "UPDATE comics SET favorite = ? WHERE id = ?", (val, comic_id)
                )

    @staticmethod
    def _row_to_display_order(row: sqlite3.Row) -> DisplayOrder:
        return DisplayOrder(
            id=row["id"],
            scope_key=row["scope_key"],
            name=row["name"],
            created_at=row["created_at"],
        )

    def get_display_orders(self, scope_key: str) -> list[DisplayOrder]:
        """Return all saved orders for a scope (alphabetical by name)."""
        rows = self._conn.execute(
            "SELECT * FROM display_orders WHERE scope_key = ?"
            " ORDER BY name COLLATE NOCASE",
            (scope_key,),
        ).fetchall()
        return [self._row_to_display_order(r) for r in rows]

    def get_display_order(self, order_id: int) -> DisplayOrder | None:
        row = self._conn.execute(
            "SELECT * FROM display_orders WHERE id = ?", (order_id,)
        ).fetchone()
        return self._row_to_display_order(row) if row else None

    def create_display_order(
        self, scope_key: str, name: str, item_keys: list[str]
    ) -> DisplayOrder:
        """Create a named saved order with the given item sequence."""
        name = name.strip()
        if not name:
            raise ValueError("Enter a name for this order.")
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self.transaction() as cur:
                cur.execute(
                    "INSERT INTO display_orders (scope_key, name, created_at)"
                    " VALUES (?, ?, ?)",
                    (scope_key, name, now),
                )
                order_id = cur.lastrowid
                for position, item_key in enumerate(item_keys):
                    cur.execute(
                        "INSERT INTO display_order_items (order_id, item_key, position)"
                        " VALUES (?, ?, ?)",
                        (order_id, item_key, position),
                    )
        except sqlite3.IntegrityError:
            raise ValueError(f"An order named “{name}” already exists here.") from None
        row = self._conn.execute(
            "SELECT * FROM display_orders WHERE id = ?", (order_id,)
        ).fetchone()
        return self._row_to_display_order(row)

    def get_display_order_keys(self, order_id: int) -> list[str]:
        """Return grid item keys in a saved manual order (may be empty)."""
        rows = self._conn.execute(
            "SELECT item_key FROM display_order_items"
            " WHERE order_id = ? ORDER BY position",
            (order_id,),
        ).fetchall()
        return [r["item_key"] for r in rows]

    def set_display_order_keys(self, order_id: int, item_keys: list[str]) -> None:
        """Replace the saved manual order for a display-order preset."""
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM display_order_items WHERE order_id = ?", (order_id,)
            )
            for position, item_key in enumerate(item_keys):
                cur.execute(
                    "INSERT INTO display_order_items (order_id, item_key, position)"
                    " VALUES (?, ?, ?)",
                    (order_id, item_key, position),
                )

    def clear_display_order(self, order_id: int) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM display_order_items WHERE order_id = ?", (order_id,)
            )

    def hide_folder(self, folder_path: str) -> None:
        """Hide every comic in a folder and its subfolders. Files are left on disk."""
        ids = [(c.id,) for c in self.get_all_comics() if is_inside(_parent_dir(c.file_path), folder_path)]
        with self.transaction() as cur:
            cur.executemany("UPDATE comics SET hidden = 1 WHERE id = ?", ids)

    def rename_folder(self, folder_path: str, new_name: str) -> str:
        """Rename a folder on disk and update every comic path in the library."""
        new_name = new_name.strip()
        if not new_name or new_name in (".", ".."):
            raise ValueError("Enter a valid folder name.")
        if new_name != Path(new_name).name:
            raise ValueError("Folder name cannot include / or \\.")
        invalid = '<>:"/\\|?*'
        if any(ch in new_name for ch in invalid):
            raise ValueError("Folder name contains invalid characters.")

        old = Path(folder_path)
        if not old.is_dir():
            raise FileNotFoundError("This folder was not found on disk.")

        new_path = str(old.parent / new_name)
        if new_path == folder_path:
            return folder_path
        if Path(new_path).exists():
            raise FileExistsError("A folder with that name already exists here.")

        rows = self._conn.execute(
            "SELECT id, file_path FROM comics WHERE parent_dir = ?", (folder_path,)
        ).fetchall()
        if not rows:
            raise ValueError("No comics in the library use this folder.")

        os.rename(old, new_path)
        try:
            with self.transaction() as cur:
                for row in rows:
                    new_file = str(Path(new_path) / Path(row["file_path"]).name)
                    cur.execute(
                        """
                        UPDATE comics
                        SET file_path = ?, parent_dir = ?
                        WHERE id = ?
                        """,
                        (new_file, new_path, row["id"]),
                    )
                cur.execute(
                    "UPDATE folder_covers SET folder_path = ? WHERE folder_path = ?",
                    (new_path, folder_path),
                )
                cur.execute(
                    "UPDATE folder_reading_settings SET folder_path = ?"
                    " WHERE folder_path = ?",
                    (new_path, folder_path),
                )
                cur.execute(
                    "UPDATE series_reading_settings SET folder_path = ?"
                    " WHERE folder_path = ?",
                    (new_path, folder_path),
                )
        except Exception:
            if Path(new_path).is_dir() and not Path(folder_path).is_dir():
                os.rename(new_path, folder_path)
            raise
        return new_path

    def get_hidden_comics(
        self, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Return all hidden comics, for the restore view."""
        rows = self._conn.execute(
            "SELECT * FROM comics WHERE hidden = 1"
        ).fetchall()
        return _sort_comics([_row_to_comic(r) for r in rows], sort_by, order)

    # ----- Folder cover overrides -----

    def _folder_cover_overrides(self) -> dict[str, str]:
        return self._keep("overrides", self._read_overrides)

    def _read_overrides(self) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT folder_path, cover_path FROM folder_covers"
        ).fetchall()
        return {r["folder_path"]: r["cover_path"] for r in rows if os.path.isfile(r["cover_path"])}

    def get_folder_cover(self, folder_path: str) -> str | None:
        row = self._conn.execute(
            "SELECT cover_path FROM folder_covers WHERE folder_path = ?",
            (folder_path,),
        ).fetchone()
        return row["cover_path"] if row else None

    def _kept_covers(self) -> set[str]:
        return self._keep("kept covers", lambda: {
            r[0] for r in self._conn.execute("SELECT folder_path FROM folder_covers WHERE kept = 1")})

    def set_folder_cover(self, folder_path: str, cover_path: str, kept: bool = True) -> None:
        """*kept*: chosen by hand, so it stays whichever folder is gone into."""
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO folder_covers (folder_path, cover_path, kept) VALUES (?, ?, ?)"
                " ON CONFLICT(folder_path) DO UPDATE SET cover_path = excluded.cover_path, kept = excluded.kept",
                (folder_path, cover_path, int(kept)),
            )

    def _picture_of(self, path: str, inside: list[Comic], overrides: dict[str, str]) -> str | None:
        """The cover *path* shows: the chosen one, else that of the first comic in it,
        or of the folder this comic lies in. *inside*: its comics, the nearest first."""
        if path in overrides:
            return overrides[path]
        first = next((c for c in inside if c.cover_path), None)
        if first is None:
            return None
        between, place = [], _parent_dir(first.file_path)
        while place != path and (not path or is_inside(place, path)) and place not in between:
            between.append(place)
            place = _parent_of(place)
        return next((overrides[p] for p in reversed(between) if p in overrides), first.cover_path)

    def _comic_tree(self) -> list[Comic]:
        """The comics on no shelf, those in the topmost folders first."""
        return self._keep("tree", lambda: sorted(self.get_unsorted_comics(), key=lambda c: _tree_key(c.file_path)))

    def folder_picture(self, folder_path: str | None = None) -> tuple[str | None, Comic | None]:
        """The cover a folder shows (None: the Library page) and the comic it is from.
        It is also the background inside that folder, as in Cover."""
        path = folder_path or self.home_folder() or ""
        overrides = self._folder_cover_overrides()
        inside = [] if path in overrides else [
            c for c in self._comic_tree() if not path or is_inside(_parent_dir(c.file_path), path)]
        cover = self._picture_of(path, inside, overrides)
        row = cover and self._conn.execute("SELECT * FROM comics WHERE cover_path = ? LIMIT 1", (cover,)).fetchone()
        return cover, _row_to_comic(row) if row else None

    def went_into(self, folder_path: str) -> None:
        """As in Cover: a folder of folders shows the one last gone into. One with a
        picture of its own (chosen by hand, a comic lying in it, an image) keeps that."""
        cover, _ = self.folder_picture(folder_path)
        overrides, home, place = self._folder_cover_overrides(), self.home_folder() or "", folder_path
        while cover and os.path.isfile(cover) and place and place != home:
            place = self.parent_in_tree(place) or home
            if place in self._kept_covers():
                cover = self.folder_picture(place)[0]
                continue
            if place in overrides:
                comic = self.folder_picture(place)[1]
                if comic is None or _parent_dir(comic.file_path) == place:
                    cover = overrides[place]
            if overrides.get(place) != cover:
                self.set_folder_cover(place, cover, kept=False)

    def clear_folder_cover(self, folder_path: str) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM folder_covers WHERE folder_path = ?", (folder_path,)
            )

    # ----- Comic updates -----

    def update_progress(
        self, comic_id: int, current_page: int, page_fraction: float = 0.0
    ) -> None:
        """Update current page, auto-derive read_status, and stamp last_read.

        `page_fraction` (0..1) is the webtoon scroll offset into `current_page`;
        paged readers leave it at 0.
        """
        comic = self.get_comic_by_id(comic_id)
        if comic is None:
            return
        status = _derive_status(current_page, comic.page_count)
        frac = max(0.0, min(1.0, page_fraction))
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction() as cur:
            cur.execute(
                """
                UPDATE comics
                SET current_page = ?, current_page_fraction = ?,
                    read_status = ?, last_read = ?
                WHERE id = ?
                """,
                (current_page, frac, status, now, comic_id),
            )

    def set_progress(self, rows: list[tuple[int, str, str, int]]) -> None:
        """Page, status, when it was read and comic id, for many comics at once."""
        with self.transaction() as cur:
            cur.executemany("UPDATE comics SET current_page = ?, current_page_fraction = 0, read_status = ?,"
                            " last_read = ? WHERE id = ?", rows)

    def set_read_status(self, comic_id: int, status: str) -> None:
        if status not in ("unread", "in_progress", "read"):
            raise ValueError(f"Invalid read_status: {status!r}")
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET read_status = ? WHERE id = ?",
                (status, comic_id),
            )

    def update_metadata(self, comic_id: int, **fields) -> None:
        """Update any subset of metadata columns (title, series, author, etc.)."""
        allowed = {
            "title", "series", "series_number", "author",
            "publisher", "year", "page_count",
        }
        filtered = {k: v for k, v in fields.items() if k in allowed}
        if not filtered:
            return
        set_clause = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [comic_id]
        with self.transaction() as cur:
            cur.execute(
                f"UPDATE comics SET {set_clause} WHERE id = ?", values
            )

    def group_comics_as_series(self, comic_ids: list[int], series_name: str) -> None:
        """Assign a shared series name for reading order; issues stay as separate tiles."""
        comics = [c for cid in comic_ids if (c := self.get_comic_by_id(cid)) is not None]
        comics = sorted(comics, key=_comic_series_sort_key)
        auto_number = not any(c.series_number is not None for c in comics)
        for i, comic in enumerate(comics, start=1):
            fields: dict = {"series": series_name}
            if auto_number:
                fields["series_number"] = i
            self.update_metadata(comic.id, **fields)

    def set_comics_chapter_order(self, comic_ids: list[int]) -> None:
        """Put comics in chapter order as separate tiles — no series grouping."""
        comics = [c for cid in comic_ids if (c := self.get_comic_by_id(cid)) is not None]
        comics = sorted(comics, key=_comic_series_sort_key)
        for i, comic in enumerate(comics, start=1):
            self.update_metadata(comic.id, series=None, series_number=i)

    def set_cover_path(self, comic_id: int, cover_path: str) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET cover_path = ? WHERE id = ?",
                (cover_path, comic_id),
            )

    def set_cover_override(self, comic_id: int, override: bool) -> None:
        """Flag (or clear) a comic's cover as a manual override.

        While set, the background scanner must not regenerate this comic's cover.
        """
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET cover_override = ? WHERE id = ?",
                (1 if override else 0, comic_id),
            )

    def set_content_hash(self, comic_id: int, content_hash: str) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET content_hash = ? WHERE id = ?",
                (content_hash, comic_id),
            )

    # ----- Duplicate detection -----

    def get_unhashed_comics(self) -> list[Comic]:
        """Visible comics that don't yet have a content signature."""
        rows = self._conn.execute(
            "SELECT * FROM comics WHERE content_hash IS NULL AND hidden = 0"
        ).fetchall()
        return [_row_to_comic(r) for r in rows]

    def find_duplicate_groups(self) -> list[list[Comic]]:
        """Return groups of visible comics that share a content signature.

        Only groups with 2+ members are returned. Each group is sorted by
        file path so the original (shortest/earliest) tends to come first.
        """
        rows = self._conn.execute(
            "SELECT * FROM comics"
            " WHERE content_hash IS NOT NULL AND hidden = 0"
            " ORDER BY content_hash, file_path"
        ).fetchall()
        groups: dict[str, list[Comic]] = {}
        for r in rows:
            groups.setdefault(r["content_hash"], []).append(_row_to_comic(r))
        return [g for g in groups.values() if len(g) > 1]

    # ----- Reading statistics -----

    def record_reading(self, comic_id: int, pages_read: int, seconds: int) -> None:
        """Accumulate reading activity into today's (UTC) event row for a comic.

        ``pages_read`` should be net forward pages; both values are clamped to
        be non-negative. A no-op when there's nothing to record.
        """
        pages_read = max(0, int(pages_read))
        seconds = max(0, int(seconds))
        if pages_read == 0 and seconds == 0:
            return
        today = datetime.now(timezone.utc).date().isoformat()
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO reading_events (comic_id, event_date, pages_read, seconds)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT(comic_id, event_date) DO UPDATE SET"
                " pages_read = pages_read + excluded.pages_read,"
                " seconds = seconds + excluded.seconds",
                (comic_id, today, pages_read, seconds),
            )

    def get_stats(self) -> dict:
        """Aggregate reading statistics for the stats view.

        Returns total pages, total hours, completion counts/rate, a
        pages-per-day series for the last 30 days, and the current daily streak.
        """
        totals = self._conn.execute(
            "SELECT COALESCE(SUM(pages_read), 0) AS pages,"
            " COALESCE(SUM(seconds), 0) AS seconds FROM reading_events"
        ).fetchone()
        total_pages = totals["pages"]
        total_seconds = totals["seconds"]

        total_comics = self._conn.execute(
            "SELECT COUNT(*) AS n FROM comics WHERE hidden = 0"
        ).fetchone()["n"]
        completed = self._conn.execute(
            "SELECT COUNT(*) AS n FROM comics WHERE hidden = 0 AND read_status = 'read'"
        ).fetchone()["n"]
        completion_rate = (completed / total_comics) if total_comics else 0.0

        # Pages per day for the last 30 calendar days (UTC), oldest first.
        from datetime import timedelta
        today = datetime.now(timezone.utc).date()
        per_day_rows = self._conn.execute(
            "SELECT event_date, SUM(pages_read) AS pages FROM reading_events"
            " GROUP BY event_date"
        ).fetchall()
        per_day_map = {r["event_date"]: r["pages"] for r in per_day_rows}
        pages_per_day = []
        for i in range(29, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            pages_per_day.append((d, per_day_map.get(d, 0)))

        # Current streak: consecutive days up to and including today with activity.
        active_days = set(per_day_map.keys())
        streak = 0
        d = today
        while d.isoformat() in active_days:
            streak += 1
            d = d - timedelta(days=1)

        return {
            "total_pages": total_pages,
            "total_hours": total_seconds / 3600.0,
            "total_comics": total_comics,
            "comics_completed": completed,
            "completion_rate": completion_rate,
            "pages_per_day": pages_per_day,
            "current_streak": streak,
        }

    # ----- Folder queries -----

    def get_folders(self) -> list[Folder]:
        """Return one Folder per unique parent directory, sorted alphabetically."""
        return list(self._keep("folders", self._read_folders))

    def _read_folders(self) -> list[Folder]:
        rows = self._conn.execute(
            "SELECT parent_dir, COUNT(*) AS cnt,"
            " SUM(CASE WHEN read_status = 'read' THEN 1 ELSE 0 END) AS read_cnt,"
            " MAX(cover_path) AS cover"
            " FROM comics WHERE hidden = 0 GROUP BY parent_dir"
        ).fetchall()
        overrides = self._folder_cover_overrides()
        folders = [
            Folder(
                path=row["parent_dir"],
                name=Path(row["parent_dir"]).name,
                comic_count=row["cnt"],
                cover_path=overrides.get(row["parent_dir"]) or row["cover"] or None,
                read_count=row["read_cnt"] or 0,
            )
            for row in rows
        ]
        return sorted(folders, key=lambda f: f.name.lower())

    def get_comics_in_folder(
        self, folder_path: str, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Return all comics whose file lives directly in folder_path."""
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        rows = self._conn.execute(
            "SELECT * FROM comics WHERE parent_dir = ? AND hidden = 0", (folder_path,)
        ).fetchall()
        return _sort_comics([_row_to_comic(r) for r in rows], sort_by, order)

    def scan_series_in_folder(self, folder_path: str) -> int:
        """Detect shared series in a folder from metadata and filenames.

        Comics with the same series name (2+ issues) are linked for reading order.
        Returns how many comics were newly linked.
        """
        comics = self.get_comics_in_folder(folder_path)
        if len(comics) < 2:
            return 0

        candidates: dict[str, list[Comic]] = {}
        for comic in comics:
            series = comic.series
            number = comic.series_number
            if not series:
                series, number = _infer_series_name_from_stem(names.stem(comic.file_path))
            if not series:
                continue
            candidates.setdefault(series, []).append((comic, number))

        def _scan_sort_key(item: tuple[Comic, float | None]) -> tuple:
            comic, inferred = item
            if comic.series_number is not None:
                return _comic_series_sort_key(comic)
            stem = names.stem(comic.file_path)
            nat = _natural_sort_key(stem)
            if inferred is not None:
                return (0, inferred, nat)
            return (1, nat)

        linked = 0
        for series_name, entries in candidates.items():
            if len(entries) < 2:
                continue
            sorted_entries = sorted(entries, key=_scan_sort_key)
            auto_number = not any(item[1] is not None for item in sorted_entries)
            for i, (comic, number) in enumerate(sorted_entries, start=1):
                fields: dict = {}
                if comic.series != series_name:
                    fields["series"] = series_name
                if comic.series_number is None:
                    fields["series_number"] = number if number is not None else (
                        i if auto_number else None
                    )
                if fields:
                    self.update_metadata(comic.id, **fields)
                    linked += 1
        return linked

    def get_comics_in_series(self, folder_path: str, series_name: str) -> list[Comic]:
        """Return comics for a specific series within a folder, sorted by issue number."""
        comics = self.get_comics_in_folder(folder_path)
        series_comics = [c for c in comics if c.series == series_name]
        return sorted(series_comics, key=_comic_series_sort_key)

    def get_next_in_series(self, comic_id: int) -> Comic | None:
        """Return the next issue in the same folder series, or None if not in a series."""
        comic = self.get_comic_by_id(comic_id)
        if comic is None or not comic.series:
            return None
        folder = _parent_dir(comic.file_path)
        series_comics = self.get_comics_in_series(folder, comic.series)
        ids = [c.id for c in series_comics]
        if comic_id not in ids:
            return None
        next_index = ids.index(comic_id) + 1
        if next_index >= len(series_comics):
            return None
        return series_comics[next_index]

    def get_comic_neighbors(
        self, comic_id: int
    ) -> tuple["Comic | None", "Comic | None"]:
        """Return (previous, next) comic in reading order around comic_id.

        Order is the comic's series (if it belongs to one), otherwise the order
        of its containing folder. Either side is None at the ends of the list.
        """
        comic = self.get_comic_by_id(comic_id)
        if comic is None:
            return (None, None)
        folder = _parent_dir(comic.file_path)
        if comic.series:
            siblings = self.get_comics_in_series(folder, comic.series)
        else:
            siblings = self.get_comics_in_folder(folder)
        ids = [c.id for c in siblings]
        if comic_id not in ids:
            return (None, None)
        i = ids.index(comic_id)
        prev_comic = siblings[i - 1] if i > 0 else None
        next_comic = siblings[i + 1] if i + 1 < len(siblings) else None
        return (prev_comic, next_comic)

    def search_library(
        self, query: str, sort_by: str = "title", order: str = "asc"
    ) -> tuple[list[Folder], list[Comic]]:
        """Search comics by title/series/author and folders by name.

        Returns (matching_folders, matching_comics) where matching_comics includes
        comics whose metadata matches plus all comics inside any matching folder.
        """
        if not query:
            return [], []
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        like = f"%{query}%"

        tree = self._keep("search", lambda: sorted(self.get_all_comics(), key=lambda c: _tree_key(c.file_path)))
        matching_folders = self._folders_named(query, tree)
        matching_folder_paths = {f.path for f in matching_folders}

        found = {row[0] for row in self._conn.execute(
            """
            SELECT id FROM comics
            WHERE hidden = 0 AND (
                   title LIKE ? COLLATE NOCASE
                OR series LIKE ? COLLATE NOCASE
                OR author LIKE ? COLLATE NOCASE
                OR file_path LIKE ? COLLATE NOCASE
            )
            UNION
            SELECT c.id FROM comics c
            JOIN comic_tags ct ON c.id = ct.comic_id
            JOIN tags t ON ct.tag_id = t.id
            WHERE t.name LIKE ? COLLATE NOCASE AND c.hidden = 0
            """,
            (like, like, like, like, like),
        )}
        comics = [c for c in tree if c.id in found or _parent_dir(c.file_path) in matching_folder_paths]
        return matching_folders, _sort_comics(comics, sort_by, order)

    # ----- Shelf CRUD -----

    def create_shelf(self, name: str) -> int:
        """Create a manual shelf and return its id."""
        now = datetime.now(timezone.utc).isoformat()
        new_id = None
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO shelves (name, kind, sort_order, created_at) VALUES (?, 'manual', 999, ?)",
                (name.strip(), now),
            )
            new_id = cur.lastrowid
        return new_id

    def rename_shelf(self, shelf_id: int, name: str) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE shelves SET name = ? WHERE id = ? AND kind = 'manual'",
                (name.strip(), shelf_id),
            )

    def delete_shelf(self, shelf_id: int) -> None:
        with self.transaction() as cur:
            cur.execute("DELETE FROM shelves WHERE id = ? AND kind = 'manual'", (shelf_id,))

    def get_shelves(self) -> list[Shelf]:
        """Return all shelves: smart shelves first (by sort_order), then manual alphabetically."""
        rows = self._conn.execute(
            "SELECT * FROM shelves ORDER BY"
            " CASE kind WHEN 'smart' THEN 0 ELSE 1 END,"
            " sort_order, name COLLATE NOCASE"
        ).fetchall()
        return [
            Shelf(
                id=row["id"],
                name=row["name"],
                kind=row["kind"],
                smart_key=row["smart_key"],
                sort_order=row["sort_order"],
            )
            for row in rows
        ]

    def add_comic_to_shelf(self, comic_id: int, shelf_id: int) -> None:
        with self.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO comic_shelves (comic_id, shelf_id) VALUES (?, ?)",
                (comic_id, shelf_id),
            )

    def add_folder_to_shelf(self, folder_path: str, shelf_id: int) -> int:
        """Add every comic in folder_path to a manual shelf. Returns comics linked."""
        row = self._conn.execute(
            "SELECT kind FROM shelves WHERE id = ?", (shelf_id,)
        ).fetchone()
        if row is None or row["kind"] != "manual":
            return 0
        comics = self.get_comics_below(folder_path)
        if not comics:
            return 0
        with self.transaction() as cur:
            for comic in comics:
                cur.execute(
                    "INSERT OR IGNORE INTO comic_shelves (comic_id, shelf_id) VALUES (?, ?)",
                    (comic.id, shelf_id),
                )
        return len(comics)

    def remove_comic_from_shelf(self, comic_id: int, shelf_id: int) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM comic_shelves WHERE comic_id = ? AND shelf_id = ?",
                (comic_id, shelf_id),
            )

    def get_comics_in_shelf(
        self, shelf_id: int, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        shelf_row = self._conn.execute(
            "SELECT * FROM shelves WHERE id = ?", (shelf_id,)
        ).fetchone()
        if shelf_row is None:
            return []
        if shelf_row["kind"] == "smart":
            return self._get_smart_shelf_comics(shelf_row["smart_key"], sort_by, order)
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        comic_rows = self._conn.execute(
            "SELECT c.* FROM comics c"
            " JOIN comic_shelves cs ON c.id = cs.comic_id"
            " WHERE cs.shelf_id = ? AND c.hidden = 0",
            (shelf_id,),
        ).fetchall()
        return _sort_comics([_row_to_comic(r) for r in comic_rows], sort_by, order)

    def get_shelf_folders(self, shelf_id: int) -> list[Folder]:
        """Return folders for comics on this shelf, with per-shelf counts.
        Folders with 0 comics on the shelf are excluded."""
        comics = self.get_comics_in_shelf(shelf_id)
        overrides = self._folder_cover_overrides()
        seen: dict[str, Folder] = {}
        for c in comics:
            parent = str(Path(c.file_path).parent)
            if parent not in seen:
                seen[parent] = Folder(
                    path=parent,
                    name=Path(parent).name,
                    comic_count=0,
                    cover_path=overrides.get(parent) or c.cover_path or None,
                    read_count=0,
                )
            seen[parent].comic_count += 1
            if c.read_status == "read":
                seen[parent].read_count += 1
            if seen[parent].cover_path is None and c.cover_path:
                seen[parent].cover_path = c.cover_path
        return sorted(
            [f for f in seen.values() if f.comic_count >= 1],
            key=lambda f: f.name.lower(),
        )

    def get_comics_in_shelf_for_folder(
        self, shelf_id: int, folder_path: str, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Return comics on a shelf that belong to a specific folder."""
        comics = self.get_comics_in_shelf(shelf_id, sort_by=sort_by, order=order)
        return [c for c in comics if str(Path(c.file_path).parent) == folder_path]

    def get_shelves_for_comic(self, comic_id: int) -> list[Shelf]:
        """Return manual shelves this comic belongs to."""
        rows = self._conn.execute(
            "SELECT s.* FROM shelves s"
            " JOIN comic_shelves cs ON s.id = cs.shelf_id"
            " WHERE cs.comic_id = ? AND s.kind = 'manual'",
            (comic_id,),
        ).fetchall()
        return [
            Shelf(id=r["id"], name=r["name"], kind=r["kind"],
                  smart_key=r["smart_key"], sort_order=r["sort_order"])
            for r in rows
        ]

    def get_unsorted_comics(
        self, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Return comics that are not filed in any manual shelf (and not hidden).

        These are the 'loose' comics shown on the home grid alongside the
        bookshelf tiles, waiting to be sorted into a shelf.
        """
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        return list(self._keep(("unsorted", sort_by, order), lambda: self._read_unsorted(sort_by, order)))

    def _read_unsorted(self, sort_by: str, order: str) -> list[Comic]:
        rows = self._conn.execute(
            "SELECT c.* FROM comics c"
            f" WHERE c.hidden <= {int(show_hidden)} AND c.id NOT IN ("
            "   SELECT cs.comic_id FROM comic_shelves cs"
            "   JOIN shelves s ON cs.shelf_id = s.id"
            "   WHERE s.kind = 'manual'"
            " )"
        ).fetchall()
        return _sort_comics([self._comic(r) for r in rows if r["id"] not in self.gone], sort_by, order)

    def get_unsorted_folders(self) -> list[Folder]:
        """Folders that still hold unsorted comics, counted by unsorted comics only.

        Once every comic in a folder is filed onto a manual shelf, the folder
        drops off the home grid — filed comics live only in their shelf.
        """
        comics = self.get_unsorted_comics()
        overrides = self._folder_cover_overrides()
        seen: dict[str, Folder] = {}
        for c in comics:
            parent = _parent_dir(c.file_path)
            if parent not in seen:
                seen[parent] = Folder(
                    path=parent,
                    name=Path(parent).name,
                    comic_count=0,
                    cover_path=overrides.get(parent) or c.cover_path or None,
                    read_count=0,
                )
            seen[parent].comic_count += 1
            if c.read_status == "read":
                seen[parent].read_count += 1
            if seen[parent].cover_path is None and c.cover_path:
                seen[parent].cover_path = c.cover_path
        return sorted(seen.values(), key=lambda f: f.name.lower())

    # ----- The folder tree, as it is on the disk -----

    def library_roots(self) -> list[str]:
        """The folders the library was made from, without those inside another one."""
        return list(self._keep("roots", self._read_roots))

    def _read_roots(self) -> list[str]:
        found = set()
        for row in self._conn.execute(
            "SELECT DISTINCT source_folder, parent_dir FROM comics WHERE hidden <= " + str(int(show_hidden))
        ):
            source = str(Path(row["source_folder"])) if row["source_folder"] else ""
            inside = source and is_inside(row["parent_dir"], source)
            found.add(source if inside else row["parent_dir"])
        roots: list[str] = []
        for path in sorted(found, key=len):
            if not any(is_inside(path, root) for root in roots):
                roots.append(path)
        return sorted(roots, key=natural_key)

    def home_folder(self) -> str | None:
        """The one folder whose contents the Library page shows, or None when
        there are several: then each of them is a tile of its own."""
        roots = self.library_roots()
        return roots[0] if len(roots) == 1 else None

    def parent_in_tree(self, folder_path: str) -> str | None:
        """The folder a step up, or None when that is the Library page."""
        roots = self.library_roots()
        parent = str(Path(folder_path).parent)
        if folder_path in roots or not any(is_inside(parent, root) for root in roots):
            return None
        return None if roots == [parent] else parent

    def get_subfolders(self, folder_path: str | None, comics: list[Comic] | None = None) -> list[Folder]:
        """The folders directly in *folder_path* (None: the Library page) that hold
        comics at any depth. Only *comics* count, by default all that are on no shelf."""
        if comics is None:
            return list(self._keep(("subfolders", folder_path), lambda: self._subfolders(folder_path, self._comic_tree())))
        return self._subfolders(folder_path, sorted(comics, key=lambda c: _tree_key(c.file_path)))

    def _subfolders(self, folder_path: str | None, comics: list[Comic]) -> list[Folder]:
        """*comics*: the topmost first."""
        roots = self.library_roots() if folder_path is None else []
        if len(roots) == 1:
            folder_path, roots = roots[0], []
        sep = "\\" if "\\" in (folder_path or "") else "/"
        held: dict[str, list[Comic]] = {}
        child_of: dict[str, str | None] = {}
        for comic in comics:
            parent = _parent_dir(comic.file_path)
            if parent not in child_of:
                child = None
                if folder_path is None:
                    child = next((root for root in roots if is_inside(parent, root)), None)
                elif parent != folder_path and is_inside(parent, folder_path):
                    child = folder_path.rstrip(sep) + sep + _steps_below(parent, folder_path)[0]
                child_of[parent] = child
            if child_of[parent] is not None:
                held.setdefault(child_of[parent], []).append(comic)
        return sorted(self._as_folders(held), key=lambda f: natural_key(f.name))

    def _as_folders(self, held: dict[str, list[Comic]]) -> list[Folder]:
        """*held*: the comics in each folder at any depth, the nearest first."""
        overrides = self._folder_cover_overrides()
        return [Folder(
            path=path, name=folder_name(path), comic_count=len(inside),
            cover_path=self._picture_of(path, inside, overrides),
            read_count=sum(c.read_status == "read" for c in inside),
        ) for path, inside in held.items()]

    def _folders_named(self, text: str, comics: list[Comic]) -> list[Folder]:
        """The folders at any depth with *text* in their name, level by level."""
        roots, text = self.library_roots(), text.lower()
        named: dict[str, list[str]] = {}        # folder -> itself and those above it that match
        held: dict[str, list[Comic]] = {}
        for comic in comics:
            parent = _parent_dir(comic.file_path)
            if parent not in named:
                root = next((r for r in roots if is_inside(parent, r)), None)
                named[parent], path = [], parent
                while root is not None and is_inside(path, root) and (path != root or len(roots) > 1):
                    if text in folder_name(path).lower():
                        named[parent].append(path)
                    if path == root:
                        break
                    path = _parent_of(path)
            for path in named[parent]:
                held.setdefault(path, []).append(comic)

        def place(folder: Folder) -> tuple:
            root = next(r for r in roots if is_inside(folder.path, r))
            steps = ([folder_name(root)] if len(roots) > 1 else []) + _steps_below(folder.path, root)
            return len(steps), [natural_key(step) for step in steps]

        return sorted(self._as_folders(held), key=place)

    def get_comics_below(self, folder_path: str) -> list[Comic]:
        """Every comic in a folder and its subfolders that is on no shelf."""
        return [c for c in self.get_unsorted_comics() if is_inside(_parent_dir(c.file_path), folder_path)]

    def get_all_comics_below(self, folder_path: str) -> list[Comic]:
        """Every comic in a folder and its subfolders, also those on a shelf."""
        return [c for c in self.get_all_comics() if is_inside(_parent_dir(c.file_path), folder_path)]

    def get_unsorted_comics_in_folder(
        self, folder_path: str, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Unsorted comics (not on any manual shelf) directly inside folder_path."""
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        inside = [c for c in self._comic_tree() if _parent_dir(c.file_path) == folder_path]
        return _sort_comics(inside, sort_by, order)

    def last_read_comic(self) -> Comic | None:
        """The comic opened most recently: its cover is the library's background."""
        row = self._conn.execute(
            "SELECT * FROM comics WHERE hidden = 0 AND last_read IS NOT NULL"
            " ORDER BY last_read DESC LIMIT 1"
        ).fetchone()
        return _row_to_comic(row) if row else None

    def get_currently_reading(
        self, *, sort_by: str = "last_read", order: str = "desc"
    ) -> list[Comic]:
        """Comics currently in progress — backs the sidebar 'Currently Reading' view."""
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "last_read"
        rows = self._conn.execute(
            "SELECT * FROM comics WHERE hidden = 0 AND read_status = 'in_progress'"
        ).fetchall()
        return _sort_comics([_row_to_comic(r) for r in rows], sort_by, order)

    def export_shelf(self, shelf_id: int, output_path: str | Path) -> dict:
        """Export one manual shelf as a shareable list, not the comic files."""
        shelf = self._conn.execute(
            "SELECT * FROM shelves WHERE id = ? AND kind = 'manual'", (shelf_id,)
        ).fetchone()
        if shelf is None:
            raise ValueError("Shelf not found or is not a manual shelf.")
        comics = self.get_comics_in_shelf(shelf_id)
        payload = {
            "format": "comic-reader-shelf",
            "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "shelf_name": shelf["name"],
            "comics": [
                {
                    "title": c.title,
                    "series": c.series,
                    "series_number": c.series_number,
                    "author": c.author,
                    "content_hash": c.content_hash,
                    "file_path": c.file_path,
                }
                for c in comics
            ],
        }
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return {"shelf_name": shelf["name"], "comics": len(comics)}

    def import_shelf(self, input_path: str | Path) -> dict:
        """Import a shared shelf by matching comics already in this library."""
        payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if payload.get("format") != "comic-reader-shelf":
            raise ValueError("This is not a Comic Reader shelf export.")
        name = str(payload.get("shelf_name") or "Imported Shelf").strip()
        shelf_id = self.create_shelf(name)
        matched = 0
        unmatched = 0
        with self.transaction() as cur:
            for item in payload.get("comics", []):
                comic_id = self._match_shared_shelf_comic(cur, item)
                if comic_id is None:
                    unmatched += 1
                    continue
                cur.execute(
                    "INSERT OR IGNORE INTO comic_shelves (comic_id, shelf_id)"
                    " VALUES (?, ?)",
                    (comic_id, shelf_id),
                )
                matched += 1
        return {
            "shelf_id": shelf_id,
            "shelf_name": name,
            "matched": matched,
            "unmatched": unmatched,
        }

    def _match_shared_shelf_comic(self, cur, item: dict) -> int | None:
        content_hash = item.get("content_hash")
        if content_hash:
            row = cur.execute(
                "SELECT id FROM comics WHERE hidden = 0 AND content_hash = ? LIMIT 1",
                (content_hash,),
            ).fetchone()
            if row:
                return row["id"]
        title = item.get("title")
        series = item.get("series")
        series_number = item.get("series_number")
        if not (title and series):
            return None
        row = cur.execute(
            """
            SELECT id FROM comics
            WHERE hidden = 0
              AND title = ?
              AND series = ?
              AND (
                    (? IS NULL AND series_number IS NULL)
                    OR series_number = ?
                  )
            LIMIT 1
            """,
            (title, series, series_number, series_number),
        ).fetchone()
        return row["id"] if row else None

    # ----- Tag CRUD -----

    def get_all_tags(self) -> list[str]:
        """Return all tag names sorted alphabetically."""
        rows = self._conn.execute(
            "SELECT name FROM tags ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [r["name"] for r in rows]

    def data_version(self) -> int:
        """Changes whenever another program writes to the library."""
        with self._one_reader:      # two threads in the same statement get each other's answer
            return self._conn.execute("PRAGMA data_version").fetchone()[0]

    def get_tag_counts(self) -> list[tuple[str, int]]:
        """Every tag with how many visible comics have it, alphabetically."""
        rows = self._conn.execute(
            "SELECT t.name, COUNT(*) AS n FROM tags t"
            " JOIN comic_tags ct ON ct.tag_id = t.id"
            " JOIN comics c ON c.id = ct.comic_id AND c.hidden = 0"
            " GROUP BY t.id ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
        return [(r["name"], r["n"]) for r in rows]

    def get_tagged_comic_ids(self) -> set[int]:
        return {r[0] for r in self._conn.execute("SELECT DISTINCT comic_id FROM comic_tags")}

    def get_comics_with_tags(
        self, tags: list[str], *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Comics that have every one of these tags."""
        if not tags:
            return []
        found = self.get_comics_with_tag(tags[0], sort_by=sort_by, order=order)
        for tag in tags[1:]:
            ids = {c.id for c in self.get_comics_with_tag(tag)}
            found = [c for c in found if c.id in ids]
        return found

    def rename_tag(self, old: str, new: str) -> None:
        """Rename a tag everywhere. If the new name exists, the two are merged."""
        new = " ".join(new.split())
        if not new:
            return
        ids = [r["comic_id"] for r in self._conn.execute(
            "SELECT ct.comic_id FROM comic_tags ct JOIN tags t ON t.id = ct.tag_id"
            " WHERE t.name = ? COLLATE NOCASE", (old,)).fetchall()]
        with self.transaction() as cur:
            other = cur.execute(
                "SELECT id FROM tags WHERE name = ? COLLATE NOCASE"
                " AND name != ? COLLATE NOCASE", (new, old)).fetchone()
            if other is None:
                cur.execute("UPDATE tags SET name = ? WHERE name = ? COLLATE NOCASE", (new, old))
                return
            for comic_id in ids:
                cur.execute("INSERT OR IGNORE INTO comic_tags (comic_id, tag_id) VALUES (?, ?)",
                            (comic_id, other["id"]))
            cur.execute("DELETE FROM comic_tags WHERE tag_id IN"
                        " (SELECT id FROM tags WHERE name = ? COLLATE NOCASE)", (old,))
        self._prune_unused_tags()

    def delete_tag(self, name: str) -> None:
        """Take a tag off every comic."""
        with self.transaction() as cur:
            cur.execute("DELETE FROM comic_tags WHERE tag_id IN"
                        " (SELECT id FROM tags WHERE name = ? COLLATE NOCASE)", (name,))
        self._prune_unused_tags()

    def get_tags_for_comic(self, comic_id: int) -> list[str]:
        """Return tags for a comic, sorted alphabetically."""
        rows = self._conn.execute(
            "SELECT t.name FROM tags t"
            " JOIN comic_tags ct ON t.id = ct.tag_id"
            " WHERE ct.comic_id = ? ORDER BY t.name COLLATE NOCASE",
            (comic_id,),
        ).fetchall()
        return [r["name"] for r in rows]

    def set_tags_for_comic(self, comic_id: int, tag_names: list[str]) -> None:
        """Replace all tags for a comic. Creates new tags as needed; prunes orphans."""
        normalized = [n.strip() for n in tag_names if n.strip()]
        with self.transaction() as cur:
            cur.execute("DELETE FROM comic_tags WHERE comic_id = ?", (comic_id,))
            for name in normalized:
                cur.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
                row = cur.execute(
                    "SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)
                ).fetchone()
                cur.execute(
                    "INSERT OR IGNORE INTO comic_tags (comic_id, tag_id) VALUES (?, ?)",
                    (comic_id, row["id"]),
                )
        self._prune_unused_tags()

    def add_tags_to_comics(self, comic_ids: list[int], tag_names: list[str]) -> None:
        """Add tags to comics without removing their existing tags."""
        normalized = [n.strip() for n in tag_names if n.strip()]
        if not normalized:
            return
        with self.transaction() as cur:         # one write for all: a folder can hold hundreds
            for name in normalized:
                cur.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
                tag_id = cur.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()["id"]
                cur.executemany("INSERT OR IGNORE INTO comic_tags (comic_id, tag_id)"
                                " SELECT id, ? FROM comics WHERE id = ?",
                                [(tag_id, comic_id) for comic_id in comic_ids])

    def remove_tags_from_comics(self, comic_ids: list[int], tag_names: list[str]) -> None:
        """Remove specific tags from comics; other tags stay."""
        normalized = {n.strip().lower() for n in tag_names if n.strip()}
        if not normalized:
            return
        with self.transaction() as cur:
            for name in normalized:
                cur.executemany("DELETE FROM comic_tags WHERE comic_id = ? AND tag_id IN"
                                " (SELECT id FROM tags WHERE name = ? COLLATE NOCASE)",
                                [(comic_id, name) for comic_id in comic_ids])
        self._prune_unused_tags()

    def _prune_unused_tags(self) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM tags WHERE id NOT IN"
                " (SELECT DISTINCT tag_id FROM comic_tags)"
            )

    # ----- Bookmark CRUD -----

    def toggle_bookmark(self, comic_id: int, page_index: int, label: str | None = None) -> bool:
        """Toggle a bookmark on a page. Returns True if added, False if removed."""
        existing = self._conn.execute(
            "SELECT id FROM bookmarks WHERE comic_id = ? AND page_index = ?",
            (comic_id, page_index),
        ).fetchone()
        if existing:
            with self.transaction() as cur:
                cur.execute("DELETE FROM bookmarks WHERE id = ?", (existing["id"],))
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO bookmarks (comic_id, page_index, label, created_at)"
                " VALUES (?, ?, ?, ?)",
                (comic_id, page_index, label, now),
            )
        return True

    def get_bookmarks(self, comic_id: int) -> list[Bookmark]:
        rows = self._conn.execute(
            "SELECT * FROM bookmarks WHERE comic_id = ? ORDER BY page_index",
            (comic_id,),
        ).fetchall()
        return [
            Bookmark(
                id=r["id"],
                comic_id=r["comic_id"],
                page_index=r["page_index"],
                label=r["label"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_all_bookmarks(self) -> list[BookmarkEntry]:
        rows = self._conn.execute(
            "SELECT b.id, b.comic_id, b.page_index, b.label, b.created_at,"
            " c.file_path, c.title, c.series, c.series_number, c.page_count,"
            " c.cover_path"
            " FROM bookmarks b"
            " JOIN comics c ON c.id = b.comic_id"
            " WHERE c.hidden = 0"
            " ORDER BY b.created_at DESC, c.title COLLATE NOCASE, b.page_index"
        ).fetchall()
        return [
            BookmarkEntry(
                id=r["id"],
                comic_id=r["comic_id"],
                page_index=r["page_index"],
                label=r["label"],
                created_at=r["created_at"],
                file_path=r["file_path"],
                title=r["title"],
                series=r["series"],
                series_number=r["series_number"],
                page_count=r["page_count"],
                cover_path=r["cover_path"],
            )
            for r in rows
        ]

    def is_bookmarked(self, comic_id: int, page_index: int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM bookmarks WHERE comic_id = ? AND page_index = ?",
            (comic_id, page_index),
        ).fetchone()
        return row is not None

    # ----- Annotation CRUD -----

    def add_annotation(self, comic_id: int, page_index: int, body: str) -> int:
        body = body.strip()
        if not body:
            raise ValueError("Annotation body cannot be empty.")
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO annotations"
                " (comic_id, page_index, body, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (comic_id, page_index, body, now, now),
            )
            return int(cur.lastrowid)

    def update_annotation(self, annotation_id: int, body: str) -> None:
        body = body.strip()
        if not body:
            raise ValueError("Annotation body cannot be empty.")
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction() as cur:
            cur.execute(
                "UPDATE annotations SET body = ?, updated_at = ? WHERE id = ?",
                (body, now, annotation_id),
            )

    def delete_annotation(self, annotation_id: int) -> None:
        with self.transaction() as cur:
            cur.execute("DELETE FROM annotations WHERE id = ?", (annotation_id,))

    def get_annotations(self, comic_id: int) -> list[Annotation]:
        rows = self._conn.execute(
            "SELECT * FROM annotations WHERE comic_id = ? ORDER BY page_index, id",
            (comic_id,),
        ).fetchall()
        return [
            Annotation(
                id=r["id"],
                comic_id=r["comic_id"],
                page_index=r["page_index"],
                body=r["body"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def get_annotation_for_page(
        self, comic_id: int, page_index: int
    ) -> Annotation | None:
        row = self._conn.execute(
            "SELECT * FROM annotations"
            " WHERE comic_id = ? AND page_index = ?"
            " ORDER BY updated_at DESC, id DESC LIMIT 1",
            (comic_id, page_index),
        ).fetchone()
        if row is None:
            return None
        return Annotation(
            id=row["id"],
            comic_id=row["comic_id"],
            page_index=row["page_index"],
            body=row["body"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ----- Per-comic reading settings -----

    def use_full_width(self) -> None:
        """Show every comic that still has the old standard fit at full width."""
        with self.transaction() as cur:
            cur.execute("UPDATE comics SET fit_mode = 'width' WHERE fit_mode = 'page'")

    def set_reading_mode(self, comic_id: int, mode: str) -> None:
        if mode not in ("single", "webtoon"):
            raise ValueError(f"Invalid reading_mode: {mode!r}")
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET reading_mode = ? WHERE id = ?", (mode, comic_id)
            )

    def set_is_manga(self, comic_id: int, is_manga: bool) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET is_manga = ? WHERE id = ?",
                (1 if is_manga else 0, comic_id),
            )

    def set_folder_is_manga(self, folder_path: str, is_manga: bool) -> int:
        """Apply the manga (right-to-left) flag to every comic in a folder.

        Returns the number of comics updated.
        """
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET is_manga = ? WHERE parent_dir = ?",
                (1 if is_manga else 0, folder_path),
            )
            return cur.rowcount

    def set_series_is_manga(self, series_name: str, is_manga: bool) -> int:
        """Apply the manga (right-to-left) flag to every comic in a series.

        Returns the number of comics updated.
        """
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET is_manga = ? WHERE series = ?",
                (1 if is_manga else 0, series_name),
            )
            return cur.rowcount

    def set_fit_mode(self, comic_id: int, fit_mode: str) -> None:
        if fit_mode not in ("actual", "width", "height", "page"):
            raise ValueError(f"Invalid fit_mode: {fit_mode!r}")
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET fit_mode = ? WHERE id = ?", (fit_mode, comic_id)
            )

    def set_zoom(self, comic_id: int, zoom: float) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE comics SET zoom = ? WHERE id = ?", (float(zoom), comic_id)
            )

    def set_spread(self, comic_id: int, spread: bool | None) -> None:
        with self.transaction() as cur:
            cur.execute("UPDATE comics SET spread = ? WHERE id = ?", (spread, comic_id))

    # ----- Per-series / per-folder reading settings -----

    @staticmethod
    def _row_to_reading_settings(row) -> ReadingSettings:
        if row is None:
            return ReadingSettings()
        spread = row["spread"]
        return ReadingSettings(
            reading_mode=row["reading_mode"],
            spread=None if spread is None else bool(spread),
            fit_mode=row["fit_mode"],
            zoom=None if row["zoom"] is None else float(row["zoom"]),
        )

    @staticmethod
    def _validated_settings_values(s: ReadingSettings) -> tuple:
        if s.reading_mode is not None and s.reading_mode not in ("single", "webtoon"):
            raise ValueError(f"Invalid reading_mode: {s.reading_mode!r}")
        if s.fit_mode is not None and s.fit_mode not in ("actual", "width", "height", "page"):
            raise ValueError(f"Invalid fit_mode: {s.fit_mode!r}")
        return (
            s.reading_mode,
            None if s.spread is None else (1 if s.spread else 0),
            s.fit_mode,
            None if s.zoom is None else float(s.zoom),
        )

    def get_folder_reading_settings(self, folder_path: str) -> ReadingSettings:
        row = self._conn.execute(
            "SELECT * FROM folder_reading_settings WHERE folder_path = ?",
            (folder_path,),
        ).fetchone()
        return self._row_to_reading_settings(row)

    def set_folder_reading_settings(
        self, folder_path: str, settings: ReadingSettings
    ) -> None:
        mode, spread, fit, zoom = self._validated_settings_values(settings)
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO folder_reading_settings"
                " (folder_path, reading_mode, spread, fit_mode, zoom)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(folder_path) DO UPDATE SET"
                " reading_mode = excluded.reading_mode, spread = excluded.spread,"
                " fit_mode = excluded.fit_mode, zoom = excluded.zoom",
                (folder_path, mode, spread, fit, zoom),
            )

    def clear_folder_reading_settings(self, folder_path: str) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM folder_reading_settings WHERE folder_path = ?",
                (folder_path,),
            )

    def get_series_reading_settings(
        self, folder_path: str, series_name: str
    ) -> ReadingSettings:
        row = self._conn.execute(
            "SELECT * FROM series_reading_settings"
            " WHERE folder_path = ? AND series_name = ?",
            (folder_path, series_name),
        ).fetchone()
        return self._row_to_reading_settings(row)

    def set_series_reading_settings(
        self, folder_path: str, series_name: str, settings: ReadingSettings
    ) -> None:
        mode, spread, fit, zoom = self._validated_settings_values(settings)
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO series_reading_settings"
                " (folder_path, series_name, reading_mode, spread, fit_mode, zoom)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(folder_path, series_name) DO UPDATE SET"
                " reading_mode = excluded.reading_mode, spread = excluded.spread,"
                " fit_mode = excluded.fit_mode, zoom = excluded.zoom",
                (folder_path, series_name, mode, spread, fit, zoom),
            )

    def clear_series_reading_settings(
        self, folder_path: str, series_name: str
    ) -> None:
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM series_reading_settings"
                " WHERE folder_path = ? AND series_name = ?",
                (folder_path, series_name),
            )

    def clear_series_reading_settings_for_folder(self, folder_path: str) -> None:
        """Remove every per-series override in a folder so folder defaults apply."""
        with self.transaction() as cur:
            cur.execute(
                "DELETE FROM series_reading_settings WHERE folder_path = ?",
                (folder_path,),
            )

    def apply_folder_reading_settings(
        self, folder_path: str, settings: ReadingSettings
    ) -> None:
        """Save folder-wide reading settings and drop stale per-series overrides."""
        self.set_folder_reading_settings(folder_path, settings)
        self.clear_series_reading_settings_for_folder(folder_path)

    def resolve_reading_settings(
        self, comic: Comic, defaults: ReadingSettings | None = None
    ) -> ReadingSettings:
        """Effective viewer settings for a comic.

        Precedence (most specific wins): series → folder → the comic's own
        stored columns → global ``defaults`` (QSettings, passed in) → hardcoded
        constants. Always fully populated.

        ``spread`` is stored for a comic only once chosen there; the comic's own fit/zoom/mode override
        the global defaults when set.
        """
        folder = _parent_dir(comic.file_path)
        resolved = ReadingSettings(
            reading_mode=comic.reading_mode,
            spread=comic.spread if comic.spread is not None else defaults.spread if defaults else None,
            fit_mode=comic.fit_mode,
            zoom=comic.zoom,
        )

        def _overlay(src: ReadingSettings) -> None:
            for field in ("reading_mode", "spread", "fit_mode", "zoom"):
                val = getattr(src, field)
                if val is not None:
                    setattr(resolved, field, val)

        _overlay(self.get_folder_reading_settings(folder))
        if comic.series:
            _overlay(self.get_series_reading_settings(folder, comic.series))

        if resolved.reading_mode is None:
            resolved.reading_mode = (
                defaults.reading_mode if defaults and defaults.reading_mode else "single"
            )
        if resolved.fit_mode is None:
            resolved.fit_mode = (
                defaults.fit_mode if defaults and defaults.fit_mode else "page"
            )
        if resolved.zoom is None:
            resolved.zoom = defaults.zoom if defaults and defaults.zoom else 1.0
        if resolved.spread is None:
            resolved.spread = resolved.reading_mode != "webtoon"
        return resolved

    def get_comics_with_tag(
        self, tag_name: str, *, sort_by: str = "title", order: str = "asc"
    ) -> list[Comic]:
        """Return all comics that have the given tag."""
        if sort_by not in _CLIENT_SORT_MODES:
            sort_by = "title"
        rows = self._conn.execute(
            "SELECT c.* FROM comics c"
            " JOIN comic_tags ct ON c.id = ct.comic_id"
            " JOIN tags t ON ct.tag_id = t.id"
            " WHERE t.name = ? COLLATE NOCASE AND c.hidden = 0",
            (tag_name,),
        ).fetchall()
        return _sort_comics([_row_to_comic(r) for r in rows], sort_by, order)

    # ----- Library export / import -----

    def get_source_folders(self) -> list[str]:
        """Return distinct library roots that were added through the scanner."""
        rows = self._conn.execute(
            "SELECT DISTINCT source_folder FROM comics"
            " WHERE source_folder IS NOT NULL AND source_folder != ''"
            " ORDER BY source_folder COLLATE NOCASE"
        ).fetchall()
        return [r["source_folder"] for r in rows]

    def export_to_json(self, output_path: str | Path) -> dict:
        """Write a portable JSON snapshot of library metadata."""
        payload = {
            "format": "comic-reader-library",
            "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "source_folders": self.get_source_folders(),
            "comics": [],
            "shelves": [],
            "folder_covers": [],
        }

        comics = self._conn.execute("SELECT * FROM comics ORDER BY file_path").fetchall()
        for row in comics:
            comic_id = row["id"]
            payload["comics"].append({
                "file_path": row["file_path"],
                "content_hash": row["content_hash"],
                "title": row["title"],
                "series": row["series"],
                "series_number": row["series_number"],
                "author": row["author"],
                "publisher": row["publisher"],
                "year": row["year"],
                "page_count": row["page_count"],
                "file_size": row["file_size"],
                "cover_path": row["cover_path"],
                "date_added": row["date_added"],
                "last_read": row["last_read"],
                "current_page": row["current_page"],
                "read_status": row["read_status"],
                "source_folder": row["source_folder"],
                "parent_dir": row["parent_dir"],
                "is_manga": bool(row["is_manga"]),
                "reading_mode": row["reading_mode"],
                "hidden": bool(row["hidden"]),
                "fit_mode": row["fit_mode"],
                "zoom": float(row["zoom"]),
                "cover_override": bool(row["cover_override"]),
                "tags": self.get_tags_for_comic(comic_id),
                "bookmarks": [
                    {
                        "page_index": b.page_index,
                        "label": b.label,
                        "created_at": b.created_at,
                    }
                    for b in self.get_bookmarks(comic_id)
                ],
                "annotations": [
                    {
                        "page_index": a.page_index,
                        "body": a.body,
                        "created_at": a.created_at,
                        "updated_at": a.updated_at,
                    }
                    for a in self.get_annotations(comic_id)
                ],
            })

        shelves = self._conn.execute(
            "SELECT * FROM shelves WHERE kind = 'manual' ORDER BY name COLLATE NOCASE"
        ).fetchall()
        for shelf in shelves:
            members = self._conn.execute(
                "SELECT c.file_path FROM comics c"
                " JOIN comic_shelves cs ON c.id = cs.comic_id"
                " WHERE cs.shelf_id = ? ORDER BY cs.position, c.file_path",
                (shelf["id"],),
            ).fetchall()
            payload["shelves"].append({
                "name": shelf["name"],
                "sort_order": shelf["sort_order"],
                "created_at": shelf["created_at"],
                "comic_paths": [m["file_path"] for m in members],
            })

        folder_covers = self._conn.execute(
            "SELECT folder_path, cover_path, kept FROM folder_covers ORDER BY folder_path"
        ).fetchall()
        payload["folder_covers"] = [
            {"folder_path": r["folder_path"], "cover_path": r["cover_path"], "kept": bool(r["kept"])}
            for r in folder_covers
        ]

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return {
            "comics": len(payload["comics"]),
            "shelves": len(payload["shelves"]),
            "folder_covers": len(payload["folder_covers"]),
        }

    def import_from_json(self, input_path: str | Path) -> dict:
        """Merge a library JSON export into the current database by file path."""
        payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if payload.get("format") != "comic-reader-library":
            raise ValueError("This is not a Comic Reader library export.")

        stats = {
            "comics_added": 0,
            "comics_updated": 0,
            "shelves": 0,
            "folder_covers": 0,
        }
        path_to_id: dict[str, int] = {}

        with self.transaction() as cur:
            for item in payload.get("comics", []):
                file_path = item.get("file_path")
                if not file_path:
                    continue
                existing = cur.execute(
                    "SELECT id FROM comics WHERE file_path = ?", (file_path,)
                ).fetchone()
                values = (
                    item.get("content_hash"),
                    item.get("title"),
                    item.get("series"),
                    item.get("series_number"),
                    item.get("author"),
                    item.get("publisher"),
                    item.get("year"),
                    item.get("page_count") or 0,
                    item.get("file_size") or 0,
                    item.get("cover_path"),
                    item.get("date_added") or datetime.now(timezone.utc).isoformat(),
                    item.get("last_read"),
                    item.get("current_page") or 0,
                    item.get("read_status") or "unread",
                    item.get("source_folder"),
                    item.get("parent_dir") or _parent_dir(file_path),
                    1 if item.get("is_manga") else 0,
                    item.get("reading_mode") or "single",
                    1 if item.get("hidden") else 0,
                    item.get("fit_mode") or "page",
                    float(item.get("zoom") or 1.0),
                    1 if item.get("cover_override") else 0,
                )
                if existing:
                    comic_id = existing["id"]
                    cur.execute(
                        """
                        UPDATE comics
                        SET content_hash = ?, title = ?, series = ?, series_number = ?,
                            author = ?, publisher = ?, year = ?, page_count = ?,
                            file_size = ?, cover_path = ?, date_added = ?, last_read = ?,
                            current_page = ?, read_status = ?, source_folder = ?,
                            parent_dir = ?, is_manga = ?, reading_mode = ?, hidden = ?,
                            fit_mode = ?, zoom = ?, cover_override = ?
                        WHERE id = ?
                        """,
                        values + (comic_id,),
                    )
                    stats["comics_updated"] += 1
                else:
                    cur.execute(
                        """
                        INSERT INTO comics
                            (content_hash, title, series, series_number, author,
                             publisher, year, page_count, file_size, cover_path,
                             date_added, last_read, current_page, read_status,
                             source_folder, parent_dir, is_manga, reading_mode,
                             hidden, fit_mode, zoom, cover_override, file_path)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        values + (file_path,),
                    )
                    comic_id = cur.lastrowid
                    stats["comics_added"] += 1
                path_to_id[file_path] = comic_id

                cur.execute("DELETE FROM comic_tags WHERE comic_id = ?", (comic_id,))
                for tag in item.get("tags", []):
                    name = str(tag).strip()
                    if not name:
                        continue
                    cur.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
                    tag_row = cur.execute(
                        "SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)
                    ).fetchone()
                    cur.execute(
                        "INSERT OR IGNORE INTO comic_tags (comic_id, tag_id) VALUES (?, ?)",
                        (comic_id, tag_row["id"]),
                    )

                cur.execute("DELETE FROM bookmarks WHERE comic_id = ?", (comic_id,))
                for bm in item.get("bookmarks", []):
                    cur.execute(
                        "INSERT OR IGNORE INTO bookmarks"
                        " (comic_id, page_index, label, created_at) VALUES (?, ?, ?, ?)",
                        (
                            comic_id,
                            bm.get("page_index") or 0,
                            bm.get("label"),
                            bm.get("created_at") or datetime.now(timezone.utc).isoformat(),
                        ),
                    )

                cur.execute("DELETE FROM annotations WHERE comic_id = ?", (comic_id,))
                for note in item.get("annotations", []):
                    body = str(note.get("body") or "").strip()
                    if not body:
                        continue
                    created = note.get("created_at") or datetime.now(timezone.utc).isoformat()
                    updated = note.get("updated_at") or created
                    cur.execute(
                        "INSERT INTO annotations"
                        " (comic_id, page_index, body, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (
                            comic_id,
                            note.get("page_index") or 0,
                            body,
                            created,
                            updated,
                        ),
                    )

            for shelf in payload.get("shelves", []):
                name = str(shelf.get("name", "")).strip()
                if not name:
                    continue
                row = cur.execute(
                    "SELECT id FROM shelves WHERE name = ? AND kind = 'manual'",
                    (name,),
                ).fetchone()
                if row:
                    shelf_id = row["id"]
                else:
                    cur.execute(
                        "INSERT INTO shelves (name, kind, sort_order, created_at)"
                        " VALUES (?, 'manual', ?, ?)",
                        (
                            name,
                            shelf.get("sort_order") or 999,
                            shelf.get("created_at") or datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    shelf_id = cur.lastrowid
                stats["shelves"] += 1
                for position, comic_path in enumerate(shelf.get("comic_paths", [])):
                    comic_id = path_to_id.get(comic_path)
                    if comic_id is None:
                        row = cur.execute(
                            "SELECT id FROM comics WHERE file_path = ?", (comic_path,)
                        ).fetchone()
                        comic_id = row["id"] if row else None
                    if comic_id is None:
                        continue
                    cur.execute(
                        "INSERT OR REPLACE INTO comic_shelves (comic_id, shelf_id, position)"
                        " VALUES (?, ?, ?)",
                        (comic_id, shelf_id, position),
                    )

            for cover in payload.get("folder_covers", []):
                folder_path = cover.get("folder_path")
                cover_path = cover.get("cover_path")
                if not folder_path or not cover_path:
                    continue
                cur.execute(
                    "INSERT INTO folder_covers (folder_path, cover_path, kept) VALUES (?, ?, ?)"
                    " ON CONFLICT(folder_path) DO UPDATE SET cover_path = excluded.cover_path, kept = excluded.kept",
                    (folder_path, cover_path, int(bool(cover.get("kept")))),
                )
                stats["folder_covers"] += 1

        self._prune_unused_tags()
        return stats


if __name__ == "__main__":
    import tempfile

    # Smoke test — in-memory DB, no real comic files needed.
    lib = Library(db_path=":memory:")

    id1 = lib.add_comic("/comics/batman.cbz", page_count=24, file_size=10_000_000, title="Batman #1", series="Batman", source_folder="/comics")
    id2 = lib.add_comic("/comics/xmen.cbz",   page_count=22, file_size=8_000_000,  title="X-Men #1",  series="X-Men",   source_folder="/comics")

    assert lib.comic_exists("/comics/batman.cbz")
    assert not lib.comic_exists("/comics/missing.cbz")
    lib.update_file_path(id2, "/renamed/xmen-renamed.cbz")
    assert not lib.comic_exists("/comics/xmen.cbz")
    assert lib.comic_exists("/renamed/xmen-renamed.cbz")
    assert lib._conn.execute(
        "SELECT parent_dir FROM comics WHERE id = ?", (id2,)
    ).fetchone()["parent_dir"] == "/renamed"
    lib.update_file_path(id2, "/comics/xmen.cbz")

    comics = lib.get_all_comics(sort_by="title", order="asc")
    assert len(comics) == 2
    assert comics[0].title == "Batman #1"
    assert comics[1].title == "X-Men #1"

    assert comics[0].read_status == "unread"
    lib.update_progress(id1, current_page=5)
    assert lib.get_comic_by_id(id1).read_status == "in_progress"

    lib.update_progress(id1, current_page=23)
    assert lib.get_comic_by_id(id1).read_status == "read"

    lib.set_read_status(id1, "unread")
    assert lib.get_comic_by_id(id1).read_status == "unread"

    lib.update_metadata(id2, author="Stan Lee", year=1963)
    assert lib.get_comic_by_id(id2).author == "Stan Lee"
    assert lib.get_comic_by_id(id1).source_folder == "/comics"

    # Duplicate add returns existing id
    same_id = lib.add_comic("/comics/batman.cbz", page_count=24, file_size=10_000_000)
    assert same_id == id1

    lib.remove_comic(id2)
    assert len(lib.get_all_comics()) == 1

    # Shelf tests
    shelves = lib.get_shelves()
    assert any(s.kind == "smart" and s.smart_key == "recently_added" for s in shelves)

    shelf_id = lib.create_shelf("Favorites")
    assert lib.get_shelves()[-1].name == "Favorites"

    lib.add_comic_to_shelf(id1, shelf_id)
    shelf_comics = lib.get_comics_in_shelf(shelf_id)
    assert len(shelf_comics) == 1 and shelf_comics[0].id == id1

    comic_shelves = lib.get_shelves_for_comic(id1)
    assert any(s.id == shelf_id for s in comic_shelves)

    lib.remove_comic_from_shelf(id1, shelf_id)
    assert len(lib.get_comics_in_shelf(shelf_id)) == 0

    lib.rename_shelf(shelf_id, "Classics")
    assert lib.get_shelves()[-1].name == "Classics"

    lib.delete_shelf(shelf_id)
    assert all(s.kind == "smart" for s in lib.get_shelves())

    # Tag tests
    lib.set_tags_for_comic(id1, ["Action", "classic", "superhero"])
    tags = lib.get_tags_for_comic(id1)
    assert tags == ["Action", "classic", "superhero"]
    assert lib.get_all_tags() == ["Action", "classic", "superhero"]

    lib.set_tags_for_comic(id1, ["classic", "superhero"])  # remove Action
    assert lib.get_all_tags() == ["classic", "superhero"]  # Action pruned

    tagged = lib.get_comics_with_tag("superhero")
    assert len(tagged) == 1 and tagged[0].id == id1

    lib.set_tags_for_comic(id1, [])  # clear all
    assert lib.get_tags_for_comic(id1) == []
    assert lib.get_all_tags() == []

    # Bookmark tests
    assert not lib.is_bookmarked(id1, 5)
    added = lib.toggle_bookmark(id1, 5, "Fight scene")
    assert added is True
    assert lib.is_bookmarked(id1, 5)
    bms = lib.get_bookmarks(id1)
    assert len(bms) == 1 and bms[0].page_index == 5 and bms[0].label == "Fight scene"
    removed = lib.toggle_bookmark(id1, 5)
    assert removed is False
    assert not lib.is_bookmarked(id1, 5)

    # Reading mode and manga tests
    lib.set_reading_mode(id1, "webtoon")
    assert lib.get_comic_by_id(id1).reading_mode == "webtoon"
    lib.set_reading_mode(id1, "single")
    assert lib.get_comic_by_id(id1).reading_mode == "single"

    lib.set_is_manga(id1, True)
    assert lib.get_comic_by_id(id1).is_manga is True
    lib.set_is_manga(id1, False)
    assert lib.get_comic_by_id(id1).is_manga is False

    # Fit mode and zoom tests
    assert lib.get_comic_by_id(id1).fit_mode == "page"
    assert lib.get_comic_by_id(id1).zoom == 1.0
    lib.set_fit_mode(id1, "width")
    assert lib.get_comic_by_id(id1).fit_mode == "width"
    lib.set_zoom(id1, 1.5)
    assert lib.get_comic_by_id(id1).zoom == 1.5
    lib.set_fit_mode(id1, "page")
    lib.set_zoom(id1, 1.0)

    # Cover override flag
    assert lib.get_comic_by_id(id1).cover_override is False
    lib.set_cover_override(id1, True)
    assert lib.get_comic_by_id(id1).cover_override is True
    lib.set_cover_override(id1, False)
    assert lib.get_comic_by_id(id1).cover_override is False

    # Duplicate detection
    assert lib.find_duplicate_groups() == []
    dup_a = lib.add_comic("/comics/dupe-a.cbz", page_count=10, file_size=100)
    dup_b = lib.add_comic("/comics/dupe-b.cbz", page_count=10, file_size=100)
    lonely = lib.add_comic("/comics/unique.cbz", page_count=10, file_size=100)
    assert any(c.id == dup_a for c in lib.get_unhashed_comics())
    lib.set_content_hash(dup_a, "SAMEHASH")
    lib.set_content_hash(dup_b, "SAMEHASH")
    lib.set_content_hash(lonely, "OTHERHASH")
    groups = lib.find_duplicate_groups()
    assert len(groups) == 1
    assert {c.id for c in groups[0]} == {dup_a, dup_b}
    lib.set_hidden(dup_b, True)  # hiding one copy removes the group
    assert lib.find_duplicate_groups() == []
    for cid in (dup_a, dup_b, lonely):
        lib.set_hidden(cid, False)
        lib.remove_comic(cid)

    # Reading statistics
    stats = lib.get_stats()
    assert stats["total_pages"] == 0 and stats["current_streak"] == 0
    lib.record_reading(id1, pages_read=5, seconds=120)
    lib.record_reading(id1, pages_read=3, seconds=60)  # accumulates into same day
    lib.record_reading(id1, pages_read=0, seconds=0)   # no-op
    stats = lib.get_stats()
    assert stats["total_pages"] == 8
    assert abs(stats["total_hours"] - 180 / 3600) < 1e-9
    assert stats["current_streak"] == 1
    # Add an event for yesterday to exercise streak + per-day series
    _yday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    lib._conn.execute(
        "INSERT INTO reading_events (comic_id, event_date, pages_read, seconds)"
        " VALUES (?, ?, ?, ?)",
        (id1, _yday, 4, 30),
    )
    lib._conn.commit()
    stats = lib.get_stats()
    assert stats["total_pages"] == 12
    assert stats["current_streak"] == 2
    assert len(stats["pages_per_day"]) == 30
    assert stats["pages_per_day"][-1][1] == 8   # today
    assert stats["pages_per_day"][-2][1] == 4   # yesterday

    # Hide / restore tests
    id3 = lib.add_comic("/comics/spawn.cbz", page_count=20, file_size=5_000_000, title="Spawn #1")
    assert len(lib.get_all_comics()) == 2  # id1 + id3 (id2 removed earlier)
    lib.set_hidden(id3, True)
    assert lib.get_comic_by_id(id3).hidden is True
    assert all(c.id != id3 for c in lib.get_all_comics())          # hidden out of library
    assert any(c.id == id3 for c in lib.get_hidden_comics())        # but in restore view
    lib.set_hidden(id3, False)
    assert any(c.id == id3 for c in lib.get_all_comics())           # restored

    # Hiding a whole folder hides every comic in it
    lib.hide_folder("/comics")
    assert lib.get_all_comics() == []
    assert len(lib.get_hidden_comics()) == 2
    for c in lib.get_hidden_comics():
        lib.set_hidden(c.id, False)
    assert len(lib.get_all_comics()) == 2

    # Folder cover override
    assert lib.get_folder_cover("/comics") is None
    lib.set_folder_cover("/comics", "/cache/custom.jpg")
    assert lib.get_folder_cover("/comics") == "/cache/custom.jpg"
    assert next(f for f in lib.get_folders() if f.path == "/comics").cover_path == "/cache/custom.jpg"
    lib.clear_folder_cover("/comics")
    assert lib.get_folder_cover("/comics") is None

    # Export / import merge test
    lib.set_folder_cover("/comics", "/cache/custom.jpg")
    lib.set_tags_for_comic(id1, ["classic"])
    lib.toggle_bookmark(id1, 3, "Opening")
    note_id = lib.add_annotation(id1, 4, "Check this panel")
    assert lib.get_annotation_for_page(id1, 4).body == "Check this panel"
    lib.update_annotation(note_id, "Updated note")
    assert lib.get_annotation_for_page(id1, 4).body == "Updated note"
    assert len(lib.get_annotations(id1)) == 1
    lib.set_fit_mode(id1, "width")
    lib.set_zoom(id1, 1.5)
    lib.set_cover_override(id1, True)
    shelf_id = lib.create_shelf("Export Shelf")
    lib.add_comic_to_shelf(id1, shelf_id)
    with tempfile.TemporaryDirectory() as tmp:
        export_path = Path(tmp) / "library.json"
        stats = lib.export_to_json(export_path)
        assert stats["comics"] == 2

        imported = Library(db_path=":memory:")
        import_stats = imported.import_from_json(export_path)
        assert import_stats["comics_added"] == 2
        imported_comic = imported.get_comic("/comics/batman.cbz")
        assert imported_comic is not None
        assert imported.get_tags_for_comic(imported_comic.id) == ["classic"]
        assert len(imported.get_bookmarks(imported_comic.id)) == 1
        imported_notes = imported.get_annotations(imported_comic.id)
        assert len(imported_notes) == 1
        assert imported_notes[0].page_index == 4
        assert imported_notes[0].body == "Updated note"
        assert any(s.name == "Export Shelf" for s in imported.get_shelves())
        assert imported.get_folder_cover("/comics") == "/cache/custom.jpg"
        assert imported_comic.fit_mode == "width"
        assert imported_comic.zoom == 1.5
        assert imported_comic.cover_override is True
        import_stats = imported.import_from_json(export_path)
        assert import_stats["comics_added"] == 0
        assert import_stats["comics_updated"] == 2
        imported.close()

    # Shared shelf export/import (Item 43)
    lib.set_content_hash(id1, "hash-batman")
    shared_shelf = lib.create_shelf("Shared Picks")
    lib.add_comic_to_shelf(id1, shared_shelf)
    with tempfile.TemporaryDirectory() as tmp:
        shelf_path = Path(tmp) / "shared-shelf.json"
        shelf_stats = lib.export_shelf(shared_shelf, shelf_path)
        assert shelf_stats["comics"] == 1
        payload = json.loads(shelf_path.read_text(encoding="utf-8"))
        payload["comics"].append({
            "title": "Missing Book",
            "series": "Missing",
            "series_number": 1,
            "author": None,
            "content_hash": "not-present",
            "file_path": "/elsewhere/missing.cbz",
        })
        shelf_path.write_text(json.dumps(payload), encoding="utf-8")

        recipient = Library(db_path=":memory:")
        rid = recipient.add_comic(
            "/recipient/batman-copy.cbz",
            page_count=24,
            file_size=10_000_000,
            title="Different local title",
        )
        recipient.set_content_hash(rid, "hash-batman")
        result = recipient.import_shelf(shelf_path)
        assert result["matched"] == 1
        assert result["unmatched"] == 1
        imported_shelf = next(s for s in recipient.get_shelves() if s.name == "Shared Picks")
        assert [c.id for c in recipient.get_comics_in_shelf(imported_shelf.id)] == [rid]
        recipient.close()

    lib.delete_annotation(note_id)
    assert lib.get_annotation_for_page(id1, 4) is None

    s1 = lib.add_comic(
        "/comics/series/a1.cbz", page_count=10, file_size=1_000,
        title="Alpha #1", series="Alpha", series_number=1,
    )
    s2 = lib.add_comic(
        "/comics/series/a2.cbz", page_count=10, file_size=2_000,
        title="Alpha #2", series="Alpha", series_number=2,
    )
    s3 = lib.add_comic(
        "/comics/series/a3.cbz", page_count=10, file_size=3_000,
        title="Alpha #3", series="Alpha", series_number=3,
    )
    assert lib.get_next_in_series(s1).id == s2
    assert lib.get_next_in_series(s2).id == s3
    assert lib.get_next_in_series(s3) is None
    assert lib.get_next_in_series(id1) is None

    folder = "/comics/ungrouped"
    u1 = lib.add_comic(
        f"{folder}/Saga 10.cbz", page_count=10, file_size=1_000,
        title="Saga Ten", series="Saga",
    )
    u2 = lib.add_comic(
        f"{folder}/Saga 02.cbz", page_count=10, file_size=2_000,
        title="Saga Two", series="Saga",
    )
    u3 = lib.add_comic(
        f"{folder}/Saga 01.cbz", page_count=10, file_size=3_000,
        title="Saga One", series="Saga",
    )
    saga_order = [c.id for c in lib.get_comics_in_series(folder, "Saga")]
    assert saga_order == [u3, u2, u1]

    g1 = lib.add_comic(f"{folder}/Beta 01.cbz", page_count=1, file_size=100)
    g2 = lib.add_comic(f"{folder}/Beta 03.cbz", page_count=1, file_size=100)
    g3 = lib.add_comic(f"{folder}/Beta 02.cbz", page_count=1, file_size=100)
    lib.group_comics_as_series([g3, g1, g2], "Beta")
    beta_order = [c.id for c in lib.get_comics_in_series(folder, "Beta")]
    assert beta_order == [g1, g3, g2]
    assert lib.get_comic_by_id(g1).series_number == 1
    assert lib.get_comic_by_id(g3).series_number == 2
    assert lib.get_comic_by_id(g2).series_number == 3

    ch1 = lib.add_comic(
        f"{folder}/Line 10.cbz", page_count=1, file_size=100,
        title="Line Ten", series="Line",
    )
    ch2 = lib.add_comic(
        f"{folder}/Line 02.cbz", page_count=1, file_size=100,
        title="Line Two", series="Line",
    )
    lib.set_comics_chapter_order([ch1, ch2])
    assert lib.get_comic_by_id(ch1).series is None
    assert lib.get_comic_by_id(ch2).series is None
    line_order = [c.id for c in _sort_comics(
        [lib.get_comic_by_id(ch1), lib.get_comic_by_id(ch2)], "chapter", "asc"
    )]
    assert line_order == [ch2, ch1]

    saga_chapter_sort = [c.id for c in lib.get_comics_in_folder(folder, sort_by="chapter", order="asc")
                         if c.series == "Saga"]
    assert saga_chapter_sort == [u3, u2, u1]

    # Folder listing is flat — series issues and any loose comics come back together.
    folder_comics = lib.get_comics_in_folder(folder)
    assert u1 in {c.id for c in folder_comics}
    # Series membership (set in the DB) drives end-of-issue auto-advance, no hub needed.
    assert lib.get_next_in_series(u3).id == u2

    solo = "/comics/solo"
    s1 = lib.add_comic(
        f"{solo}/Only 01.cbz", page_count=1, file_size=100,
        title="Only One", series="Only",
    )
    s2 = lib.add_comic(
        f"{solo}/Only 02.cbz", page_count=1, file_size=100,
        title="Only Two", series="Only",
    )
    assert len(lib.get_comics_in_folder(solo)) == 2
    assert lib.get_next_in_series(s1).id == s2

    # Detection links 2+ same-name issues; a lone stray stays out of any chain.
    scan_dir = "/comics/scan"
    sc1 = lib.add_comic(f"{scan_dir}/Bleach 001.cbz", page_count=1, file_size=100)
    sc2 = lib.add_comic(f"{scan_dir}/Bleach 002.cbz", page_count=1, file_size=100)
    stray = lib.add_comic(f"{scan_dir}/Notes.cbz", page_count=1, file_size=100)
    lib.scan_series_in_folder(scan_dir)
    assert lib.get_comic_by_id(sc1).series == "Bleach"
    assert lib.get_next_in_series(sc1).id == sc2
    assert lib.get_comic_by_id(stray).series is None
    assert lib.get_next_in_series(stray) is None

    # Reading settings: series wins over folder wins over comic columns.
    rset_dir = "/comics/rset"
    rs1 = lib.add_comic(
        f"{rset_dir}/Naruto 01.cbz", page_count=1, file_size=100, series="Naruto",
    )
    rs2 = lib.add_comic(
        f"{rset_dir}/Naruto 02.cbz", page_count=1, file_size=100, series="Naruto",
    )
    loose = lib.add_comic(f"{rset_dir}/Extra.cbz", page_count=1, file_size=100)
    # Default resolution: single/page/1.0, spread on (not webtoon).
    base = lib.resolve_reading_settings(lib.get_comic_by_id(rs1))
    assert (base.reading_mode, base.fit_mode, base.zoom, base.spread) == (
        "single", "page", 1.0, True,
    )
    # Folder setting applies to every comic in the folder, including loose ones.
    lib.set_folder_reading_settings(rset_dir, ReadingSettings(fit_mode="width"))
    assert lib.resolve_reading_settings(lib.get_comic_by_id(loose)).fit_mode == "width"
    # Series setting overrides the folder for that series only.
    lib.set_series_reading_settings(
        rset_dir, "Naruto", ReadingSettings(reading_mode="webtoon", fit_mode="actual"),
    )
    res = lib.resolve_reading_settings(lib.get_comic_by_id(rs2))
    assert res.reading_mode == "webtoon"
    assert res.fit_mode == "actual"        # series over folder
    assert res.spread is False             # webtoon forces spread off via default
    # Loose comic still follows the folder, not the series.
    assert lib.resolve_reading_settings(lib.get_comic_by_id(loose)).reading_mode == "single"
    lib.clear_series_reading_settings(rset_dir, "Naruto")
    assert lib.resolve_reading_settings(lib.get_comic_by_id(rs2)).fit_mode == "width"
    # Apply-to-folder must override stale per-series rows.
    lib.set_series_reading_settings(
        rset_dir, "Naruto", ReadingSettings(reading_mode="single", fit_mode="page"),
    )
    lib.apply_folder_reading_settings(
        rset_dir, ReadingSettings(reading_mode="webtoon", fit_mode="width"),
    )
    res = lib.resolve_reading_settings(lib.get_comic_by_id(rs2))
    assert res.reading_mode == "webtoon"
    assert res.fit_mode == "width"
    defaults_id = lib.add_comic(
        f"{rset_dir}/Defaults.cbz",
        page_count=1,
        file_size=100,
        reading_defaults=ReadingSettings(
            reading_mode="webtoon", fit_mode="width", zoom=1.25
        ),
    )
    defaults_comic = lib.get_comic_by_id(defaults_id)
    assert (
        defaults_comic.reading_mode,
        defaults_comic.fit_mode,
        defaults_comic.zoom,
    ) == ("webtoon", "width", 1.25)

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        comic_file = Path(tmp) / "delete-me.cbz"
        comic_file.write_bytes(b"fake")
        del_id = lib.add_comic(str(comic_file), page_count=1, file_size=4)
        assert comic_file.exists()
        assert lib.delete_comic_from_disk(del_id) is None
        assert not comic_file.exists()
        assert lib.get_comic_by_id(del_id) is None

    lib.close()
    print("library.py smoke test: OK")
