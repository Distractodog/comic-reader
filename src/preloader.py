"""Background page preloader with thread-safe LRU image cache."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import time
from collections import OrderedDict

from PIL import Image
from PyQt6.QtCore import QThread
from PyQt6.QtGui import QImage

_PRELOAD_OFFSETS = [1, 2, -1, 3, 4, 5, -2]
_CACHE_MAX = 20


def _offsets_for_radius(radius: int) -> list[int]:
    """Prioritized preload offsets for a forward-biased window of ``radius``.

    Forward pages first (most likely next), then one page back for quick
    back-navigation, then the rest forward.
    """
    if radius <= 0:
        return []
    offsets = [1] if radius >= 1 else []
    if radius >= 2:
        offsets.append(2)
    offsets.append(-1)
    offsets.extend(range(3, radius + 1))
    return offsets


def decode(data: bytes) -> QImage:
    """Decode a page. In a background thread the window carries on meanwhile.

    That needs Qt to read a plain file. Qt lets other threads run while it decodes,
    and reading through a buffer made in Python can then lock both threads for good;
    QImage.fromData is safe but stops the window for as long as it takes."""
    if threading.current_thread() is threading.main_thread():
        image = QImage.fromData(data)
    else:
        handle, name = tempfile.mkstemp(prefix="dokusha-")
        try:
            with os.fdopen(handle, "wb") as page:
                page.write(data)
            image = QImage(name)
        finally:
            os.unlink(name)
    if not image.isNull() and not image.hasAlphaChannel():
        image = image.convertToFormat(QImage.Format.Format_RGB32)   # what the screen uses
    return image


def page_size(data: bytes) -> tuple[int, int]:
    """A page's width and height, from the start of the file."""
    with Image.open(io.BytesIO(data)) as page:
        return page.size


class PageCache:
    """Thread-safe LRU cache mapping page index → QImage."""

    def __init__(self, max_pages: int = _CACHE_MAX):
        self._max = max_pages
        self._data: OrderedDict[int, QImage] = OrderedDict()
        self._lock = threading.Lock()
        self.wide: dict[int, bool] = {}     # pages wider than tall, as far as known
        self.broken: set[int] = set()

    def ready(self, index: int) -> bool:
        with self._lock:
            return index in self._data or index in self.broken

    def get(self, index: int) -> QImage | None:
        with self._lock:
            if index not in self._data:
                return None
            self._data.move_to_end(index)
            return self._data[index]

    def put(self, index: int, image: QImage) -> None:
        with self._lock:
            self.wide[index] = image.width() > image.height()
            self._data[index] = image
            self._data.move_to_end(index)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.wide.clear()
            self.broken.clear()


class PagePreloader(QThread):
    """Preloads pages around the current reading position into a PageCache."""

    def __init__(self, reader, cache: PageCache, parent=None, radius: int | None = None):
        super().__init__(parent)
        self._reader = reader
        self._cache = cache
        self._center = 0
        self._lock = threading.Lock()
        self._abort = threading.Event()
        self._offsets = [0] + (_offsets_for_radius(radius) if radius is not None else _PRELOAD_OFFSETS)
        self._moved = threading.Event()
        self._sizes_wanted = True

    def set_center(self, page_index: int) -> None:
        with self._lock:
            self._center = page_index
        self._moved.set()

    def abort(self) -> None:
        self._abort.set()
        self._moved.set()

    def run(self):
        page_count = self._reader.page_count()
        while not self._abort.is_set():
            self._moved.clear()
            with self._lock:
                center = self._center

            did_work = False
            for offset in self._offsets:
                if self._abort.is_set():
                    return
                with self._lock:
                    if self._center != center:
                        break  # center moved — restart priority order
                idx = center + offset
                if 0 <= idx < page_count and not self._cache.ready(idx):
                    try:
                        data = self._reader.get_page_bytes(idx)
                        img = decode(data)
                    except Exception:
                        img = QImage()
                    did_work = True
                    if img.isNull():
                        self._cache.broken.add(idx)
                    else:
                        self._cache.put(idx, img)

            if not did_work and not self._moved.is_set():
                if self._sizes_wanted:
                    self._learn_sizes(page_count)
                else:
                    self._moved.wait(0.2)

    def _learn_sizes(self, page_count: int) -> None:
        """Find the wide pages of the whole comic, so pages pair up the same way
        going back as going forward. Gives up on files that are slow to read."""
        for idx in range(page_count):
            if self._moved.is_set():
                return
            if idx in self._cache.wide:
                continue
            began = time.monotonic()
            try:
                width, height = page_size(self._reader.get_page_bytes(idx))
                self._cache.wide[idx] = width > height
            except Exception:
                self._cache.wide[idx] = False
            if time.monotonic() - began > 0.1:
                break
        self._sizes_wanted = False
