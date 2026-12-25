"""MCP server exposing the Dokusha / Comic Reader library as callable tools.

Run with ``--simple`` for a local model: a short set of tools with short
answers, which only uses tags that exist unless told to make a new one, and
cannot delete anything.

This is a thin wrapper over `src/library.py` — every tool maps to an existing
`Library` method, so it can only do what the app's own UI can do. It opens the
SAME SQLite database the app uses (resolved via the app's org/app names, not a
hardcoded path), so changes here show up in the app after a refresh/relaunch.

Run by Claude via .mcp.json; not part of the shipped PyInstaller app.

The app can stay open: it notices changes made here within a few seconds and
shows them.
"""

from __future__ import annotations

import difflib
import os
import subprocess
import sys
from pathlib import Path

# Make `src/` importable so we reuse the app's own library code verbatim.
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / "src"))

# Resolve the DB to the exact location the app uses. _default_db_path() in
# library.py asks Qt for the AppDataLocation, which only points at
# ".../ComicReader/Comic Reader/" when the org + app names are set first.
from PyQt6.QtCore import QCoreApplication  # noqa: E402
from app_info import APP_INTERNAL_NAME, APP_ORGANIZATION  # noqa: E402

QCoreApplication.setOrganizationName(APP_ORGANIZATION)
QCoreApplication.setApplicationName(APP_INTERNAL_NAME)

import names  # noqa: E402
from archive_handler import open_comic  # noqa: E402
from library import Library, _default_db_path  # noqa: E402
from mcp.server.fastmcp import FastMCP, Image  # noqa: E402

mcp = FastMCP("comic-library")

_DB_PATH = _default_db_path()


def _lib() -> Library:
    """Open the library with a generous busy timeout so a momentarily-locked
    DB (app writing) retries instead of erroring."""
    lib = Library(_DB_PATH)
    lib._conn.execute("PRAGMA busy_timeout = 4000")
    return lib


def _app_is_running() -> bool:
    try:
        if sys.platform == "win32":
            # The app holds this named mutex while it is open (see main.py).
            import ctypes
            handle = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, "DokushaIsRunning")
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
            return bool(handle)
        out = subprocess.run(
            ["pgrep", "-f", "src/main.py|Dokusha.app"],
            capture_output=True, text=True, timeout=5,
        )
        return bool(out.stdout.strip())
    except Exception:
        return False


def _title(c) -> str:
    return c.title or names.stem(c.file_path)


def _brief(c) -> dict:
    """Compact comic summary — used in list results to keep responses small."""
    return {
        "id": c.id,
        "title": _title(c),
        "series": c.series,
        "series_number": c.series_number,
        "read_status": c.read_status,
        "page_count": c.page_count,
        "current_page": c.current_page,
        "file_path": c.file_path,
    }


def _full(c) -> dict:
    return {
        **_brief(c),
        "author": c.author,
        "publisher": c.publisher,
        "year": c.year,
        "folder": str(Path(c.file_path).parent),
        "date_added": c.date_added,
        "last_read": c.last_read,
        "cover_path": c.cover_path,
        "cover_override": c.cover_override,
        "is_manga": c.is_manga,
        "reading_mode": c.reading_mode,
        "hidden": c.hidden,
    }


# --------------------------------------------------------------------------- #
# Status                                                                       #
# --------------------------------------------------------------------------- #

@mcp.tool()
def app_status() -> dict:
    """Report the database path, how many comics there are, and whether the
    Dokusha app is open. Changes show up in the open app within seconds."""
    with _lib() as lib:
        comics = lib.get_all_comics()
        folders = lib.get_folders()
    return {
        "db_path": str(_DB_PATH),
        "app_running": _app_is_running(),
        "comic_count": len(comics),
        "folder_count": len(folders),
    }


# --------------------------------------------------------------------------- #
# Browsing (read-only)                                                         #
# --------------------------------------------------------------------------- #

@mcp.tool()
def list_folders() -> list[dict]:
    """List every folder (library shelf row) with its comic count and cover."""
    with _lib() as lib:
        return [
            {"path": f.path, "name": f.name, "comic_count": f.comic_count,
             "cover_path": f.cover_path}
            for f in lib.get_folders()
        ]


@mcp.tool()
def list_comics_in_folder(folder_path: str) -> list[dict]:
    """List comics whose files live directly in the given folder path."""
    with _lib() as lib:
        return [_brief(c) for c in lib.get_comics_in_folder(folder_path)]


@mcp.tool()
def get_comic(comic_id: int) -> dict:
    """Full metadata for one comic by id."""
    with _lib() as lib:
        c = lib.get_comic_by_id(comic_id)
        if c is None:
            return {"error": f"No comic with id {comic_id}"}
        return {**_full(c), "tags": lib.get_tags_for_comic(comic_id)}


@mcp.tool()
def search(query: str) -> dict:
    """Search the library by title, series, author, filename, or tag. Returns
    matching folders and comics."""
    with _lib() as lib:
        folders, comics = lib.search_library(query)
    return {
        "folders": [{"path": f.path, "name": f.name,
                     "comic_count": f.comic_count} for f in folders],
        "comics": [_brief(c) for c in comics],
    }


@mcp.tool()
def list_shelves() -> list[dict]:
    """List all shelves (smart + manual) with their ids."""
    with _lib() as lib:
        return [
            {"id": s.id, "name": s.name, "kind": s.kind, "smart_key": s.smart_key}
            for s in lib.get_shelves()
        ]


@mcp.tool()
def list_comics_in_shelf(shelf_id: int) -> list[dict]:
    """List comics on a shelf (works for smart and manual shelves)."""
    with _lib() as lib:
        return [_brief(c) for c in lib.get_comics_in_shelf(shelf_id)]


@mcp.tool()
def list_tags() -> list[str]:
    """All tag names in the library, alphabetical."""
    with _lib() as lib:
        return lib.get_all_tags()


@mcp.tool()
def get_tags_for_comic(comic_id: int) -> list[str]:
    """Tags assigned to one comic."""
    with _lib() as lib:
        return lib.get_tags_for_comic(comic_id)


@mcp.tool()
def get_bookmarks(comic_id: int) -> list[dict]:
    """Bookmarks for one comic."""
    with _lib() as lib:
        return [
            {"id": b.id, "page_index": b.page_index, "label": b.label,
             "created_at": b.created_at}
            for b in lib.get_bookmarks(comic_id)
        ]


# --------------------------------------------------------------------------- #
# Metadata editing                                                             #
# --------------------------------------------------------------------------- #

@mcp.tool()
def update_metadata(
    comic_id: int,
    title: str | None = None,
    series: str | None = None,
    series_number: float | None = None,
    author: str | None = None,
    publisher: str | None = None,
    year: int | None = None,
) -> dict:
    """Update one or more metadata fields on a comic. Only provided fields
    change. Pass an empty string to clear a text field."""
    fields = {
        k: v for k, v in {
            "title": title, "series": series, "series_number": series_number,
            "author": author, "publisher": publisher, "year": year,
        }.items() if v is not None
    }
    if not fields:
        return {"error": "No fields provided to update."}
    with _lib() as lib:
        if lib.get_comic_by_id(comic_id) is None:
            return {"error": f"No comic with id {comic_id}"}
        lib.update_metadata(comic_id, **fields)
        return {"ok": True, "comic": _full(lib.get_comic_by_id(comic_id))}


@mcp.tool()
def set_read_status(comic_id: int, status: str) -> dict:
    """Set read status: one of 'unread', 'in_progress', 'read'."""
    if status not in ("unread", "in_progress", "read"):
        return {"error": "status must be 'unread', 'in_progress', or 'read'"}
    with _lib() as lib:
        if lib.get_comic_by_id(comic_id) is None:
            return {"error": f"No comic with id {comic_id}"}
        lib.set_read_status(comic_id, status)
        return {"ok": True, "comic_id": comic_id, "read_status": status}


@mcp.tool()
def group_comics_as_series(comic_ids: list[int], series_name: str) -> dict:
    """Assign a shared series name to several comics (sets reading order; issues
    stay as separate tiles)."""
    with _lib() as lib:
        lib.group_comics_as_series(comic_ids, series_name)
        return {"ok": True, "series": series_name, "count": len(comic_ids)}


# --------------------------------------------------------------------------- #
# Shelves                                                                      #
# --------------------------------------------------------------------------- #

@mcp.tool()
def create_shelf(name: str) -> dict:
    """Create a new manual shelf. Returns its id."""
    with _lib() as lib:
        shelf_id = lib.create_shelf(name)
        return {"ok": True, "shelf_id": shelf_id, "name": name}


@mcp.tool()
def rename_shelf(shelf_id: int, name: str) -> dict:
    """Rename a manual shelf."""
    with _lib() as lib:
        lib.rename_shelf(shelf_id, name)
        return {"ok": True, "shelf_id": shelf_id, "name": name}


@mcp.tool()
def delete_shelf(shelf_id: int) -> dict:
    """Delete a manual shelf (does not delete the comics)."""
    with _lib() as lib:
        lib.delete_shelf(shelf_id)
        return {"ok": True, "deleted_shelf_id": shelf_id}


@mcp.tool()
def add_comic_to_shelf(comic_id: int, shelf_id: int) -> dict:
    """Add one comic to a manual shelf."""
    with _lib() as lib:
        if lib.get_comic_by_id(comic_id) is None:
            return {"error": f"No comic with id {comic_id}"}
        lib.add_comic_to_shelf(comic_id, shelf_id)
        return {"ok": True, "comic_id": comic_id, "shelf_id": shelf_id}


@mcp.tool()
def add_folder_to_shelf(folder_path: str, shelf_id: int) -> dict:
    """Add every comic in a folder to a manual shelf. Returns how many were
    linked."""
    with _lib() as lib:
        n = lib.add_folder_to_shelf(folder_path, shelf_id)
        return {"ok": True, "folder_path": folder_path, "shelf_id": shelf_id,
                "comics_added": n}


@mcp.tool()
def remove_comic_from_shelf(comic_id: int, shelf_id: int) -> dict:
    """Remove one comic from a manual shelf."""
    with _lib() as lib:
        lib.remove_comic_from_shelf(comic_id, shelf_id)
        return {"ok": True, "comic_id": comic_id, "shelf_id": shelf_id}


# --------------------------------------------------------------------------- #
# Tags                                                                         #
# --------------------------------------------------------------------------- #

@mcp.tool()
def set_tags_for_comic(comic_id: int, tags: list[str]) -> dict:
    """Replace ALL tags on a comic with the given list (creates tags as needed,
    prunes orphans). Pass [] to clear all tags."""
    with _lib() as lib:
        if lib.get_comic_by_id(comic_id) is None:
            return {"error": f"No comic with id {comic_id}"}
        lib.set_tags_for_comic(comic_id, tags)
        return {"ok": True, "comic_id": comic_id,
                "tags": lib.get_tags_for_comic(comic_id)}


def _same_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _match_tags(lib: Library, names: list[str]) -> tuple[list[str], dict]:
    """Existing spellings of these tags, and suggestions for the unknown ones."""
    known = {t.lower(): t for t in lib.get_all_tags()}
    found, unknown = [], {}
    for name in names:
        name = " ".join(name.split())
        if name.lower() in known:
            found.append(known[name.lower()])
        elif name:
            near = difflib.get_close_matches(name.lower(), known, n=3, cutoff=0.6)
            unknown[name] = [known[n] for n in near]
    return found, unknown


@mcp.tool()
def find_comics(
    text: str = "", tags: list[str] | None = None, without_tags: list[str] | None = None,
    status: str = "", untagged: bool = False, files: list[str] | None = None,
    limit: int = 25, skip: int = 0,
) -> dict:
    """Find comics. text matches title, series, author, file name or tag.
    tags: only comics that have ALL of these. without_tags: leave out comics
    with ANY of these. status: 'unread', 'in_progress', 'read' or 'favorite'.
    untagged: only comics without tags. files: only comics with these full file
    paths. Returns the total and up to `limit`
    comics with id, title, status and tags; use `skip` for the next ones."""
    if status not in ("", "unread", "in_progress", "read", "favorite"):
        return {"error": "status must be 'unread', 'in_progress', 'read' or 'favorite'"}
    with _lib() as lib:
        want, unknown = _match_tags(lib, tags or [])
        avoid, unknown_not = _match_tags(lib, without_tags or [])
        if unknown or unknown_not:
            return {"error": "These tags do not exist.", "did_you_mean": {**unknown, **unknown_not}}
        comics = lib.search_library(text)[1] if text.strip() else lib.get_all_comics()
        if files is not None:
            paths = {_same_path(f) for f in files}
            comics = [c for c in comics if _same_path(c.file_path) in paths]
        for tag in want:
            ids = {c.id for c in lib.get_comics_with_tag(tag)}
            comics = [c for c in comics if c.id in ids]
        for tag in avoid:
            ids = {c.id for c in lib.get_comics_with_tag(tag)}
            comics = [c for c in comics if c.id not in ids]
        if status == "favorite":
            comics = [c for c in comics if c.favorite]
        elif status:
            comics = [c for c in comics if c.read_status == status]
        if untagged:
            tagged = lib.get_tagged_comic_ids()
            comics = [c for c in comics if c.id not in tagged]
        skip, limit = max(0, skip), max(1, min(limit, 100))
        page = comics[skip:skip + limit]
        return {
            "total": len(comics),
            "comics": [
                {"id": c.id, "title": _title(c), "status": c.read_status,
                 "folder": Path(c.file_path).parent.name, "tags": lib.get_tags_for_comic(c.id)}
                for c in page
            ],
        }


@mcp.tool()
def count_tags() -> dict[str, int]:
    """Every tag in the library with the number of comics that have it."""
    with _lib() as lib:
        return dict(lib.get_tag_counts())


@mcp.tool()
def add_tags(comic_ids: list[int], tags: list[str], allow_new: bool = False) -> dict:
    """Add tags to one or more comics and keep the tags they have. Tags that do
    not exist yet are refused, with suggestions, unless allow_new is true."""
    with _lib() as lib:
        missing = [i for i in comic_ids if lib.get_comic_by_id(i) is None]
        if missing:
            return {"error": f"No comic with id {missing}. Nothing was changed."}
        found, unknown = _match_tags(lib, tags)
        if unknown and not allow_new:
            return {"error": "These tags do not exist yet. Nothing was changed.",
                    "did_you_mean": unknown}
        lib.add_tags_to_comics(comic_ids, [*found, *unknown])
        return {"ok": True, "tags": {str(i): lib.get_tags_for_comic(i) for i in comic_ids}}


@mcp.tool()
def change_tags_by_file(
    add: dict[str, list[str]], remove: dict[str, list[str]] | None = None
) -> dict:
    """Add and take off tags for comics given by their full file path, for
    example {"C:/Comics/Title.cbz": ["Horror"]}. New tags are created. Files
    not in the library are listed under not_in_library and left alone."""
    remove = remove or {}
    changed, missing = 0, []
    with _lib() as lib:
        by_path = {_same_path(c.file_path): c.id for c in lib.get_all_comics()}
        for file in dict.fromkeys([*add, *remove]):
            comic_id = by_path.get(_same_path(file))
            if comic_id is None:
                missing.append(file)
                continue
            have = {t.lower() for t in lib.get_tags_for_comic(comic_id)}
            new = [t for t in add.get(file, []) if t.strip() and t.strip().lower() not in have]
            gone = [t for t in remove.get(file, []) if t.strip().lower() in have]
            if gone:
                lib.remove_tags_from_comics([comic_id], gone)
            if new:
                lib.add_tags_to_comics([comic_id], new)
            changed += bool(new or gone)
    return {"ok": True, "comics_changed": changed, "not_in_library": missing}


@mcp.tool()
def remove_tags(comic_ids: list[int], tags: list[str]) -> dict:
    """Take tags off one or more comics. Their other tags stay."""
    with _lib() as lib:
        missing = [i for i in comic_ids if lib.get_comic_by_id(i) is None]
        if missing:
            return {"error": f"No comic with id {missing}. Nothing was changed."}
        lib.remove_tags_from_comics(comic_ids, tags)
        return {"ok": True, "tags": {str(i): lib.get_tags_for_comic(i) for i in comic_ids}}


@mcp.tool()
def add_comics_to_shelf(comic_ids: list[int], shelf_name: str) -> dict:
    """Put comics on a shelf by its name. Makes the shelf if there is none."""
    name = " ".join(shelf_name.split())
    if not name:
        return {"error": "shelf_name is empty"}
    with _lib() as lib:
        missing = [i for i in comic_ids if lib.get_comic_by_id(i) is None]
        if missing:
            return {"error": f"No comic with id {missing}. Nothing was changed."}
        shelf = next((s for s in lib.get_shelves()
                      if s.kind == "manual" and s.name.lower() == name.lower()), None)
        shelf_id = shelf.id if shelf else lib.create_shelf(name)
        for comic_id in comic_ids:
            lib.add_comic_to_shelf(comic_id, shelf_id)
        return {"ok": True, "shelf": shelf.name if shelf else name, "new_shelf": shelf is None,
                "comics_on_shelf": len(lib.get_comics_in_shelf(shelf_id))}


# --------------------------------------------------------------------------- #
# Bookmarks                                                                    #
# --------------------------------------------------------------------------- #

@mcp.tool()
def toggle_bookmark(comic_id: int, page_index: int, label: str | None = None) -> dict:
    """Toggle a bookmark on a page (0-based index). Returns whether it is now
    added or removed."""
    with _lib() as lib:
        if lib.get_comic_by_id(comic_id) is None:
            return {"error": f"No comic with id {comic_id}"}
        added = lib.toggle_bookmark(comic_id, page_index, label)
        return {"ok": True, "comic_id": comic_id, "page_index": page_index,
                "bookmarked": added}


# --------------------------------------------------------------------------- #
# Folder covers                                                                #
# --------------------------------------------------------------------------- #

@mcp.tool()
def set_folder_cover(folder_path: str, cover_path: str) -> dict:
    """Set a folder's cover to an image file on disk (absolute path)."""
    if not Path(cover_path).is_file():
        return {"error": f"cover_path does not exist: {cover_path}"}
    with _lib() as lib:
        lib.set_folder_cover(folder_path, cover_path)
        return {"ok": True, "folder_path": folder_path, "cover_path": cover_path}


@mcp.tool()
def clear_folder_cover(folder_path: str) -> dict:
    """Clear a folder's cover override (revert to the auto cover)."""
    with _lib() as lib:
        lib.clear_folder_cover(folder_path)
        return {"ok": True, "folder_path": folder_path}


# --------------------------------------------------------------------------- #
# Page images (for visual tagging)                                             #
# --------------------------------------------------------------------------- #

# Pages are downscaled and re-encoded as JPEG before leaving this process. A
# raw comic page is often 2-10 MB of PNG; that is wasteful to ship through MCP
# and models don't read detail beyond ~1024px anyway.
_MAX_IMAGE_WIDTH = 1024


def _to_jpeg(raw: bytes, max_width: int) -> bytes:
    """Downscale to `max_width` (never upscale) and encode as JPEG."""
    from io import BytesIO
    from PIL import Image as PILImage

    img = PILImage.open(BytesIO(raw))
    # JPEG has no alpha and no palette; flatten anything else onto white.
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if img.width > max_width:
        height = round(img.height * max_width / img.width)
        img = img.resize((max_width, height), PILImage.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@mcp.tool()
def get_comic_cover(comic_id: int, max_width: int = _MAX_IMAGE_WIDTH) -> Image:
    """Return a comic's cover thumbnail as an image, for visual inspection.

    Cheaper than `get_comic_page` — reads the already-generated thumbnail from
    disk instead of opening the archive. Use this first when tagging by look;
    fall back to `get_comic_page` when the cover is missing or uninformative.
    """
    with _lib() as lib:
        comic = lib.get_comic_by_id(comic_id)
    if comic is None:
        raise ValueError(f"No comic with id {comic_id}")
    if not comic.cover_path or not Path(comic.cover_path).is_file():
        raise ValueError(
            f"No cover on disk for comic {comic_id}. Use get_comic_page instead."
        )
    raw = Path(comic.cover_path).read_bytes()
    return Image(data=_to_jpeg(raw, max_width), format="jpeg")


@mcp.tool()
def get_comic_page(
    comic_id: int, page_index: int = 0, max_width: int = _MAX_IMAGE_WIDTH
) -> Image:
    """Return one page of a comic as an image, for visual inspection.

    `page_index` is 0-based. Opens the archive directly, so it works for every
    supported format (cbz/cbr/cb7/cbt/pdf/image-epub/image folder). Text EPUBs
    have no page images and will error — read their metadata instead.

    Opening an archive is not free; prefer `get_comic_cover`, and sample a few
    pages rather than walking a whole book.
    """
    with _lib() as lib:
        comic = lib.get_comic_by_id(comic_id)
    if comic is None:
        raise ValueError(f"No comic with id {comic_id}")
    if not Path(comic.file_path).exists():
        raise ValueError(f"File is missing from disk: {comic.file_path}")

    with open_comic(comic.file_path) as reader:
        total = reader.page_count()
        if total == 0:
            raise ValueError(
                f"Comic {comic_id} has no page images "
                "(a text EPUB, or an unreadable archive)."
            )
        if not 0 <= page_index < total:
            raise ValueError(
                f"page_index {page_index} out of range; comic has {total} pages."
            )
        raw = reader.get_page_bytes(page_index)

    return Image(data=_to_jpeg(raw, max_width), format="jpeg")


_SIMPLE = {
    "find_comics", "get_comic", "count_tags", "add_tags", "remove_tags",
    "list_shelves", "add_comics_to_shelf", "set_read_status", "change_tags_by_file",
}


def _keep_simple_tools() -> None:
    for tool in list(mcp._tool_manager.list_tools()):
        if tool.name not in _SIMPLE:
            mcp._tool_manager._tools.pop(tool.name)


if __name__ == "__main__":
    if "--simple" in sys.argv:
        _keep_simple_tools()
    mcp.run()
