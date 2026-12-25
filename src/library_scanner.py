"""Background worker that scans a folder for comic files and adds them to the library."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import time

from PyQt6.QtCore import QObject, QThread, pyqtSignal

import cover_choices
from app_info import app_settings
from archive_handler import comic_size, comics_in, is_picture_folder, open_comic, pictures_in
from comicinfo import parse_comicinfo
from epub_book import EpubBook, is_text_epub
from library import Library, ReadingSettings, enrich_series_metadata
from long_paths import on_disk, shown
from names import COMIC_FILES
from thumbnails import (
    generate_thumbnail,
    generate_thumbnail_from_bytes,
    thumbnail_path_for,
)

SCANNABLE_EXTENSIONS = COMIC_FILES


def _cloud_only(path: Path) -> bool:
    """True for OneDrive files whose contents are not on this computer.
    Reading one would download it, so the scan leaves them alone."""
    if Path(on_disk(path)).is_dir():
        path = path / pictures_in(path)[0]
    flags = getattr(Path(on_disk(path)).stat(), "st_file_attributes", 0)
    return bool(flags & (0x400000 | 0x1000))  # RECALL_ON_DATA_ACCESS, OFFLINE


def _probe(path: Path) -> tuple[int, dict, bytes | None]:
    """Inspect a file → (page/chapter count, metadata dict, cover bytes or None).

    Text/novel EPUBs report their chapter count and OPF cover; everything else
    (comics, image EPUBs) reports image page count and ComicInfo metadata.
    """
    if path.suffix.lower() == ".epub" and is_text_epub(str(path)):
        with EpubBook(str(path)) as book:
            meta: dict = {}
            if book.title:
                meta["title"] = book.title
            if book.author:
                meta["author"] = book.author
            return book.chapter_count(), meta, book.cover_image_bytes()
    with open_comic(str(path)) as reader:
        page_count = reader.page_count()
    return page_count, parse_comicinfo(str(path)) or {}, None


def _write_cover(path: Path, comic_id: int, cover_bytes: bytes | None) -> str | None:
    """Write a cover thumbnail (from bytes if given, else page 0). Returns its path."""
    thumb = thumbnail_path_for(comic_id)
    if cover_bytes is not None:
        ok = generate_thumbnail_from_bytes(cover_bytes, thumb)
    else:
        ok = generate_thumbnail(str(path), thumb)
    return str(thumb) if ok else None


@dataclass
class ScanResult:
    added: int = 0
    skipped: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


class CoverMender(QThread):
    """Makes covers again whose picture is gone, so tiles never stay empty."""
    mended = pyqtSignal()

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self._library = library
        self.everything = False     # also covers that are there, except chosen ones

    def run(self) -> None:
        everything, self.everything = self.everything, False
        shown_at, made = time.monotonic(), 0
        for comic in self._library.get_all_comics():
            if self.isInterruptionRequested():
                return
            if comic.cover_path and Path(comic.cover_path).is_file():
                if not everything or comic.cover_override:
                    continue
            path = Path(comic.file_path)
            try:
                if not Path(on_disk(path)).exists() or _cloud_only(path):
                    continue
                book = path.suffix.lower() == ".epub"
                cover = _write_cover(path, comic.id, _probe(path)[2] if book else None)
            except Exception:
                continue
            if cover:
                self._library.set_cover_path(comic.id, cover)
                made += 1
            if made and time.monotonic() - shown_at > 2:
                shown_at, made = time.monotonic(), 0
                self.mended.emit()
        if made:
            self.mended.emit()


class LibraryRefresher(QThread):
    """Keeps the library like the folders on the disk, without a word: new comics
    come in, renamed ones keep their tags, and those whose file is gone are not shown."""
    changed = pyqtSignal()

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self._library = library
        self.reading_defaults: ReadingSettings | None = None
        self._scanner: LibraryScanner | None = None
        self.last = 0.0             # when it last ran

    def stop(self) -> None:
        self.requestInterruption()
        if self._scanner is not None:
            self._scanner.cancel()
        self.wait()

    def run(self) -> None:
        self.last = time.monotonic()
        moved = self._library.follow_renamed_files()
        if self._find_gone() or moved:
            self.changed.emit()
        for folder in self._library.library_roots():
            if self.isInterruptionRequested():
                return
            if not Path(on_disk(folder)).is_dir():
                continue
            self._scanner = scanner = LibraryScanner(
                self._library, folder=Path(folder), reading_defaults=self.reading_defaults)
            scanner.only_new = True
            told = [time.monotonic(), 0]

            def one_more(_comic_id: int) -> None:
                told[1] += 1
                if time.monotonic() - told[0] > 4:
                    told[:] = [time.monotonic(), 0]
                    self.changed.emit()

            scanner.comic_added.connect(one_more)
            scanner.run()
            if told[1]:
                self.changed.emit()
        for flag, take in (("took_covers_from_cover", cover_choices.take_over),
                           ("took_progress_from_cover_2", cover_choices.take_over_progress),      # 2: folders of pictures too
                           ("took_favorites_from_cover", cover_choices.take_over_favorites)):
            if not app_settings().value(flag, False, type=bool):
                try:
                    if take(self._library):
                        app_settings().setValue(flag, True)
                        self.changed.emit()
                except Exception:
                    pass        # Cover's files are not as expected: Dokusha keeps what it has

    def _find_gone(self) -> bool:
        there: dict[str, bool] = {}
        gone = set()
        for comic in self._library.get_all_comics():
            source = comic.source_folder or str(Path(comic.file_path).parent)
            if source not in there:         # a drive that is not plugged in is not a deleted comic
                there[source] = Path(on_disk(source)).is_dir()
            if there[source] and not Path(on_disk(comic.file_path)).exists():
                gone.add(comic.id)
        before, self._library.gone = self._library.gone, gone
        return gone != before


class LibraryScanner(QObject):
    progress = pyqtSignal(int, int, str)  # current, total, filename
    comic_added = pyqtSignal(int)         # comic_id
    finished = pyqtSignal(object)         # ScanResult

    def __init__(
        self,
        library: Library,
        folder: Path | None = None,
        paths: list[Path] | None = None,
        reading_defaults: ReadingSettings | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._library = library
        self._folder = folder
        self._paths = [Path(p) for p in paths] if paths else None
        self._reading_defaults = reading_defaults
        if self._folder is None and not self._paths:
            raise ValueError("LibraryScanner requires folder or paths")
        self._cancelled = False
        self.only_new = False       # leave the comics that are known alone

    def cancel(self) -> None:
        self._cancelled = True

    @staticmethod
    def _unchanged(comic, path: Path, size: int) -> bool:
        """Known, complete and the same size: no need to open the file again."""
        return bool(
            comic.cover_path and Path(comic.cover_path).is_file()
            and comic.page_count > 0 and comic.file_size == size
            and path.suffix.lower() != ".epub"
        )

    def run(self) -> None:
        result = ScanResult()

        if self._paths is not None:
            comic_paths = [
                Path(shown(p.resolve()))
                for p in self._paths
                if Path(on_disk(p)).is_file() and p.suffix.lower() in SCANNABLE_EXTENSIONS or is_picture_folder(p)
            ]
        else:
            comic_paths = [Path(p) for p in comics_in(self._folder)]
        total = len(comic_paths)

        for i, path in enumerate(comic_paths):
            if self._cancelled:
                result.cancelled = True
                break

            self.progress.emit(i, total, path.name)

            try:
                if _cloud_only(path):
                    result.errors.append((
                        str(path),
                        "Only in OneDrive. Right-click it in File Explorer, choose "
                        "Always keep on this device, then scan again.",
                    ))
                    continue
                size = comic_size(path)
            except OSError as e:
                result.errors.append((str(path), str(e)))
                continue

            if self._library.comic_exists(str(path)):
                result.skipped += 1
                if self.only_new:
                    continue
                existing = self._library.get_comic(str(path))
                if existing and not self._unchanged(existing, path, size):
                    try:
                        page_count, meta, cover_bytes = _probe(path)
                        meta = enrich_series_metadata(str(path), meta)
                    except Exception:
                        continue
                    if not (existing.cover_path and Path(existing.cover_path).is_file()):
                        cover = _write_cover(path, existing.id, cover_bytes)
                        if cover:
                            self._library.set_cover_path(existing.id, cover)
                    # Backfill metadata if not yet populated
                    if existing.title is None and existing.author is None and meta:
                        self._library.update_metadata(existing.id, **meta)
                    elif existing.series is None and meta.get("series"):
                        fields = {"series": meta["series"]}
                        if meta.get("series_number") is not None:
                            fields["series_number"] = meta["series_number"]
                        self._library.update_metadata(existing.id, **fields)
                    # Older scans stored text-EPUB page_count as image count (0/1);
                    # correct it to the real chapter count.
                    if page_count and existing.page_count != page_count:
                        self._library.update_metadata(existing.id, page_count=page_count)
                continue

            try:
                page_count, meta, cover_bytes = _probe(path)
                meta = enrich_series_metadata(str(path), meta)
                file_size = comic_size(path)
                source_folder = (
                    str(path.parent)
                    if self._paths is not None
                    else str(self._folder)
                )
                comic_id = self._library.add_comic(
                    str(path),
                    page_count=page_count,
                    file_size=file_size,
                    source_folder=source_folder,
                    reading_defaults=self._reading_defaults,
                    **meta,
                )
                result.added += 1
                self.comic_added.emit(comic_id)

                cover = _write_cover(path, comic_id, cover_bytes)
                if cover:
                    self._library.set_cover_path(comic_id, cover)
            except Exception as e:
                result.errors.append((str(path), str(e)))

        if not self._cancelled:
            if self._folder is not None:
                self._library.scan_series_in_folder(str(self._folder))
            elif self._paths:
                for parent in {str(p.parent) for p in self._paths}:
                    self._library.scan_series_in_folder(parent)

        self.finished.emit(result)
