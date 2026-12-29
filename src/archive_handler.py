"""Reads comic book files of various formats and exposes pages as image bytes."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from abc import ABC, abstractmethod
from pathlib import Path
from posixpath import dirname, normpath
import re
import xml.etree.ElementTree as ET

import rarfile
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

from long_paths import on_disk, shown
from names import COMIC_FILES

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".tif"}


# Stops Windows flashing a console window for every page.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _configure_rar_tool() -> None:
    """Prefer a bundled unrar binary when running from PyInstaller."""
    bundled_dir = Path(getattr(sys, "_MEIPASS", ""))
    candidates = [
        bundled_dir / "unrar.exe",
        bundled_dir / "UnRAR.exe",
        bundled_dir / "unrar",
    ]
    for candidate in candidates:
        if candidate.exists():
            rarfile.UNRAR_TOOL = str(candidate)
            return


_configure_rar_tool()


def _resolve_rar_extractor() -> tuple[str, str]:
    """Return (executable path, backend id) for reading compressed RAR members."""
    bundled_dir = Path(getattr(sys, "_MEIPASS", ""))
    for name in ("unrar.exe", "UnRAR.exe", "unrar"):
        candidate = bundled_dir / name
        if candidate.exists():
            return str(candidate), "unrar"

    # Windows 10 and later include a tar that reads RAR files.
    windows_tar = Path(os.environ.get("SystemRoot", ""), "System32", "tar.exe")
    for tool, backend in (
        (rarfile.UNRAR_TOOL, "unrar"),
        ("unrar", "unrar"),
        ("unar", "unar"),
        ("7zz", "7z"),
        ("7z", "7z"),
        (rarfile.BSDTAR_TOOL, "bsdtar"),
        ("bsdtar", "bsdtar"),
        (str(windows_tar) if sys.platform == "win32" else "", "bsdtar"),
    ):
        if not tool:
            continue
        path = tool if Path(str(tool)).exists() else shutil.which(str(tool))
        if path:
            return path, backend

    raise RuntimeError(
        "CBR/RAR files need an unrar-compatible tool. Install unrar, "
        "or use CBZ/ZIP files instead."
    )


def _run_on_archive(cmd: list[str], archive: str) -> subprocess.CompletedProcess:
    """Run an unpacker. Windows' tar cannot open an archive with, say, a Japanese
    file name or a very long path, so it gets the contents of such a file instead of the name."""
    if sys.platform == "win32" and "-f" in cmd and not (archive.isascii() and archive == shown(archive)):
        cmd = ["-" if part == archive else part for part in cmd]
        with open(archive, "rb") as f:
            return subprocess.run(cmd, stdin=f, capture_output=True, creationflags=_NO_WINDOW)
    return subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)


def _extract_rar_member(
    tool: str, backend: str, archive: str, member: str
) -> bytes:
    """Extract one archive member to memory using the given backend."""
    if backend == "unrar":
        cmd = [tool, "p", "-inul", "-p-", archive, member.replace("/", os.sep)]
    elif backend == "unar":
        cmd = [tool, "-q", "-o", "-", "-p", "", archive, member]
    elif backend == "bsdtar":
        # rarfile's bsdtar command line is broken on macOS (-f ends up bound to "--").
        # Names are patterns to bsdtar, so page names like "[Group] 01.jpg" need escaping.
        pattern = "".join("\\" + ch if ch in "\\*?[]" else ch for ch in member)
        cmd = [tool, "-x", "--to-stdout", "-f", archive, pattern]
    elif backend == "7z":
        cmd = [tool, "e", "-so", "-bb0", "-p", archive, member]
    else:
        raise RuntimeError(f"Unsupported RAR backend: {backend}")

    proc = _run_on_archive(cmd, archive)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        if not err:
            err = f"exit code {proc.returncode}"
        raise RuntimeError(f"Could not extract page from RAR archive: {err}")
    if not proc.stdout:
        raise RuntimeError("Could not extract page from RAR archive: no data returned")
    return proc.stdout


def _natural_sort_key(name: str):
    """Sort filenames so page2.jpg comes before page10.jpg."""
    import re
    parts = re.split(r"(\d+)", name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


class ComicReader(ABC):
    """Base interface for all comic file readers.

    A single reader instance is shared between the UI thread and background
    loader/preloader threads. The underlying archive/document handles
    (zipfile, rarfile, fitz, …) are NOT thread-safe, so all access to a page
    goes through a lock here. ``get_page_bytes`` / ``close`` are the locked
    public entry points; subclasses implement the unlocked ``_read_page`` /
    ``_close`` internals.
    """

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.pages: list = []
        self._lock = threading.Lock()
        self.live = None    # translating.LivePages, while an English copy is being made

    def page_count(self) -> int:
        return len(self.pages)

    def get_page_bytes(self, index: int) -> bytes:
        """Return raw image bytes for the page at the given index (thread-safe)."""
        if self.live is not None and (english := self.live.page(index)):
            return english
        with self._lock:
            return self._read_page(index)

    @abstractmethod
    def _read_page(self, index: int) -> bytes:
        """Return raw image bytes for the page at the given index (no locking)."""

    def close(self):
        """Close the underlying handle (thread-safe — waits for any in-flight read)."""
        with self._lock:
            self._close()

    def _close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class _ArchiveReader(ComicReader):
    """Shared logic for ZIP/RAR/7z/TAR style comic archives."""

    def _filter_and_sort(self, names: list[str]):
        images = [n for n in names if Path(n).suffix.lower() in IMAGE_EXTENSIONS]
        images.sort(key=_natural_sort_key)
        return images


class CBZReader(_ArchiveReader):
    def __init__(self, file_path: str):
        super().__init__(file_path)
        self._zip = zipfile.ZipFile(file_path, "r")
        self.pages = self._filter_and_sort(self._zip.namelist())

    def _read_page(self, index: int) -> bytes:
        return self._zip.read(self.pages[index])

    def _close(self):
        self._zip.close()


class CBRReader(_ArchiveReader):
    def __init__(self, file_path: str):
        super().__init__(file_path)
        self._tool, self._backend = _resolve_rar_extractor()
        self._rar = rarfile.RarFile(file_path)
        self.pages = self._filter_and_sort(self._rar.namelist())
        self._unpacked: tempfile.TemporaryDirectory | None = None

    def _read_page(self, index: int) -> bytes:
        member = self.pages[index]
        if self._unpacked is None:
            try:
                return _extract_rar_member(self._tool, self._backend, self.file_path, member)
            except RuntimeError:
                if self._backend != "bsdtar":
                    raise
            # Windows' tar cannot be asked for some page names (Japanese ones,
            # for example), but unpacks them fine.
            folder = tempfile.TemporaryDirectory(prefix="dokusha-")
            _run_on_archive(
                [self._tool, "-x", "-f", self.file_path, "-C", folder.name], self.file_path
            )
            self._unpacked = folder
        page = Path(self._unpacked.name, member)
        if not page.is_file():
            raise RuntimeError(f"Could not extract page from RAR archive: {member}")
        return page.read_bytes()

    def _close(self):
        self._rar.close()
        if self._unpacked is not None:
            self._unpacked.cleanup()


class CB7Reader(_ArchiveReader):
    def __init__(self, file_path: str):
        super().__init__(file_path)
        self._tmpdir = tempfile.TemporaryDirectory()
        import py7zr        # slow to load, so only when needed
        with py7zr.SevenZipFile(file_path, mode="r") as sz:
            all_names = sz.getnames()
            self.pages = self._filter_and_sort(all_names)
            sz.extractall(path=self._tmpdir.name)

    def _read_page(self, index: int) -> bytes:
        return (Path(self._tmpdir.name) / self.pages[index]).read_bytes()

    def _close(self):
        self._tmpdir.cleanup()


class CBTReader(_ArchiveReader):
    def __init__(self, file_path: str):
        super().__init__(file_path)
        self._tar = tarfile.open(file_path, "r")
        members = [m.name for m in self._tar.getmembers() if m.isfile()]
        self.pages = self._filter_and_sort(members)

    def _read_page(self, index: int) -> bytes:
        f = self._tar.extractfile(self.pages[index])
        if f is None:
            raise IOError(f"Could not extract {self.pages[index]}")
        return f.read()

    def _close(self):
        self._tar.close()


def _pdf_render_matrix(page: fitz.Page, doc: fitz.Document) -> fitz.Matrix:
    """Pick a render scale that preserves embedded raster quality.

    Many comic PDFs store a small page box (~120×180 pt) with a full-resolution
    JPEG/JPX image drawn on top. A fixed 2× matrix only yields ~240×360 px,
    which the viewer then upscales and looks soft. Scale to the largest
    embedded image instead; fall back to 2× for vector-only pages.
    """
    import pymupdf as fitz
    _BASE_SCALE = 2.0
    _MAX_LONG_SIDE = 8192

    rect = page.rect
    scale = _BASE_SCALE
    if rect.width > 0 and rect.height > 0:
        for img in page.get_images():
            try:
                info = doc.extract_image(img[0])
            except Exception:
                continue
            scale = max(
                scale,
                info["width"] / rect.width,
                info["height"] / rect.height,
            )
        longest_pt = max(rect.width, rect.height)
        scale = min(scale, _MAX_LONG_SIDE / longest_pt)
    return fitz.Matrix(scale, scale)


def _pdf_matrix_for_min_long_side(
    page: fitz.Page, matrix: fitz.Matrix, min_long_side: int
) -> fitz.Matrix:
    """Ensure a PDF page renders at least ``min_long_side`` pixels on its long edge."""
    import pymupdf as fitz
    _MAX_LONG_SIDE = 8192
    if min_long_side <= 0:
        return matrix
    rect = page.rect
    longest_pt = max(rect.width, rect.height)
    if longest_pt <= 0:
        return matrix
    current_long = longest_pt * matrix.a
    if current_long >= min_long_side:
        return matrix
    scale = min(min_long_side / longest_pt, _MAX_LONG_SIDE / longest_pt)
    return fitz.Matrix(scale, scale)


def _scale_qimage_min_long_side(image: QImage, min_long_side: int) -> QImage:
    """Upscale an image so its long edge reaches ``min_long_side`` (smooth, last resort)."""
    w, h = image.width(), image.height()
    if w <= 0 or h <= 0 or min_long_side <= 0:
        return image
    if max(w, h) >= min_long_side:
        return image
    if w >= h:
        new_w = min_long_side
        new_h = max(1, int(h * min_long_side / w))
    else:
        new_h = min_long_side
        new_w = max(1, int(w * min_long_side / h))
    return image.scaled(
        new_w,
        new_h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def render_page_qimage(
    file_path: str, page_index: int, min_long_side: int = 0
) -> QImage | None:
    """Load one comic page as a QImage, optionally scaling up for large displays."""
    try:
        with open_comic(file_path) as reader:
            total = reader.page_count()
            if total <= 0:
                return None
            page_index = max(0, min(page_index, total - 1))
            if isinstance(reader, PDFReader):
                img = reader.render_page_qimage(page_index, min_long_side)
            else:
                img = QImage.fromData(reader.get_page_bytes(page_index))
                if img.isNull():
                    return None
                if min_long_side > 0:
                    img = _scale_qimage_min_long_side(img, min_long_side)
            return img if img is not None and not img.isNull() else None
    except Exception:
        return None


class PDFReader(ComicReader):
    def __init__(self, file_path: str):
        super().__init__(file_path)
        import pymupdf as fitz      # slow to load, so only when needed
        self._doc = fitz.open(file_path)
        self.pages = list(range(self._doc.page_count))

    def render_page_qimage(self, index: int, min_long_side: int = 0) -> QImage | None:
        """Render a PDF page to QImage, optionally targeting a minimum long-edge size."""
        with self._lock:
            page = self._doc.load_page(index)
            matrix = _pdf_render_matrix(page, self._doc)
            matrix = _pdf_matrix_for_min_long_side(page, matrix, min_long_side)
            pix = page.get_pixmap(matrix=matrix)
            data = pix.tobytes("ppm")
        img = QImage.fromData(data)
        return img if not img.isNull() else None

    def _read_page(self, index: int) -> bytes:
        page = self._doc.load_page(index)
        pix = page.get_pixmap(matrix=_pdf_render_matrix(page, self._doc))
        # Return uncompressed PPM rather than PNG: PNG-compressing a ~6-megapixel
        # raster (and decoding it again in Qt) is the single most expensive thing
        # we can do per page. PPM is a trivial header + raw RGB, so Qt loads it
        # near-instantly — a large speedup for multi-hundred-page PDFs.
        return pix.tobytes("ppm")

    def _close(self):
        self._doc.close()


class EPUBReader(_ArchiveReader):
    """Image-only EPUB reader.

    This intentionally treats EPUB as a comic/image container, not as a text
    ebook renderer. It prefers OPF spine order and falls back to natural image
    filename order when the package metadata is sparse.
    """

    def __init__(self, file_path: str):
        super().__init__(file_path)
        self._zip = zipfile.ZipFile(file_path, "r")
        self.pages = self._epub_image_order()

    def _read_page(self, index: int) -> bytes:
        return self._zip.read(self.pages[index])

    def _close(self):
        self._zip.close()

    def _epub_image_order(self) -> list[str]:
        names = self._zip.namelist()
        all_images = self._filter_and_sort(names)
        ordered: list[str] = []

        try:
            container = ET.fromstring(self._zip.read("META-INF/container.xml"))
            rootfile = container.find(".//{*}rootfile")
            if rootfile is None:
                return all_images
            opf_path = rootfile.attrib.get("full-path")
            if not opf_path:
                return all_images
            opf = ET.fromstring(self._zip.read(opf_path))
            opf_dir = dirname(opf_path)

            manifest = {}
            media_types = {}
            for item in opf.findall(".//{*}manifest/{*}item"):
                item_id = item.attrib.get("id")
                href = item.attrib.get("href")
                if not item_id or not href:
                    continue
                full = normpath(f"{opf_dir}/{href}" if opf_dir else href)
                manifest[item_id] = full
                media_types[item_id] = item.attrib.get("media-type", "")

            for itemref in opf.findall(".//{*}spine/{*}itemref"):
                item_id = itemref.attrib.get("idref")
                if not item_id or item_id not in manifest:
                    continue
                path = manifest[item_id]
                if Path(path).suffix.lower() in IMAGE_EXTENSIONS:
                    ordered.append(path)
                    continue
                if "html" in media_types.get(item_id, "") or Path(path).suffix.lower() in {".xhtml", ".html", ".htm"}:
                    ordered.extend(self._images_referenced_by_xhtml(path))
        except Exception:
            return all_images

        seen = set()
        result = []
        for page in ordered + all_images:
            if page in all_images and page not in seen:
                seen.add(page)
                result.append(page)
        return result

    def _images_referenced_by_xhtml(self, path: str) -> list[str]:
        try:
            text = self._zip.read(path).decode("utf-8", errors="ignore")
        except Exception:
            return []
        base = dirname(path)
        refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", text, flags=re.IGNORECASE)
        images = []
        for ref in refs:
            ref = ref.split("#", 1)[0].split("?", 1)[0]
            full = normpath(f"{base}/{ref}" if base else ref)
            if Path(full).suffix.lower() in IMAGE_EXTENSIONS:
                images.append(full)
        return images


def pictures_in(folder) -> list[str]:
    """The names of the pictures lying in a folder, in reading order."""
    return sorted((f for f in os.listdir(on_disk(folder))
                   if Path(f).suffix.lower() in IMAGE_EXTENSIONS and not f.startswith("._")), key=_natural_sort_key)


def comics_in(folder) -> list[str]:
    """Every comic below a folder: files, and folders of loose pictures. Fewer than three
    pictures, or pictures beside comic files, are only cover art."""
    root, found, holds = on_disk(folder, always=True), [], set()
    for where, folders, files in os.walk(root, topdown=False):
        own = [os.path.join(where, f) for f in files if os.path.splitext(f)[1].lower() in COMIC_FILES]
        found += own
        if own or any(os.path.join(where, f) in holds for f in folders):
            holds.add(where)
        elif (where != root and sum(os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS and not f.startswith("._") for f in files) >= 3
              and not any(p.lower().startswith(("$", "__macosx")) for p in Path(os.path.relpath(where, root)).parts)):
            found.append(where)
    return sorted(map(shown, found))


def is_picture_folder(path) -> bool:
    path = on_disk(path)
    return os.path.isdir(path) and len(pictures_in(path)) >= 3 and not any(
        os.path.splitext(f)[1].lower() in COMIC_FILES for _, _, files in os.walk(path) for f in files)


def comic_size(path) -> int:
    """Bytes of a comic file, or of all pictures in a folder."""
    path = on_disk(path)
    if os.path.isdir(path):
        return sum(os.path.getsize(os.path.join(path, f)) for f in pictures_in(path))
    return os.path.getsize(path)


class ImageFolderReader(_ArchiveReader):
    """For loose image files in a folder."""

    def __init__(self, folder_path: str):
        super().__init__(folder_path)
        self.pages = pictures_in(folder_path)

    def _read_page(self, index: int) -> bytes:
        with open(os.path.join(self.file_path, self.pages[index]), "rb") as f:
            return f.read()


def archive_suffix(path: str) -> str:
    """The file's real kind, as a suffix: many .cbr files are zips with another name."""
    path = on_disk(path)
    suffix = Path(path).suffix.lower()
    if suffix in (".cbz", ".zip", ".cbr", ".rar", ".cb7", ".7z"):
        with open(path, "rb") as f:
            start = f.read(6)
        for mark, real in ((b"PK", ".cbz"), (b"Rar!", ".cbr"), (b"7z\xbc\xaf", ".cb7")):
            if start.startswith(mark):
                return real
    return suffix


def open_comic(path: str) -> ComicReader:
    """Factory: pick the right reader for a given file/folder path."""
    path = on_disk(path)
    p = Path(path)

    if p.is_dir():
        return ImageFolderReader(str(p))

    suffix = archive_suffix(path)
    readers = {
        ".cbz": CBZReader,
        ".zip": CBZReader,
        ".cbr": CBRReader,
        ".rar": CBRReader,
        ".cb7": CB7Reader,
        ".7z": CB7Reader,
        ".cbt": CBTReader,
        ".tar": CBTReader,
        ".pdf": PDFReader,
        ".epub": EPUBReader,
    }
    reader_cls = readers.get(suffix)
    if reader_cls is None:
        raise ValueError(f"Unsupported file type: {suffix}")
    return reader_cls(str(p))
