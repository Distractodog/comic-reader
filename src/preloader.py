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


trim = False        # cut off empty margins, as chosen in Settings
_EDGE = 14          # how much an empty margin may differ from its colour, of 255
_MOST = 0.25        # never take more than this from one side


def trim_borders(image: QImage) -> QImage:
    """The page without margins of a single colour around it."""
    small = image.scaled(200, 300).convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, step = small.width(), small.height(), small.bytesPerLine()
    bits = small.constBits()
    bits.setsize(step * h)
    data = bytes(bits)
    ground = sorted((data[0], data[w - 1], data[step * (h - 1)], data[step * (h - 1) + w - 1]))[1]

    def empty(line: bytes) -> bool:
        return min(line) >= ground - _EDGE and max(line) <= ground + _EDGE

    if all(empty(data[y * step:y * step + w]) for y in range(h)):
        return image            # an empty page has no margins
    rows = [data[y * step:y * step + w] for y in range(h)]
    columns = [data[x:step * h:step] for x in range(w)]

    def margin(lines) -> float:
        most = int(len(lines) * _MOST)
        n = 0
        while n < most and empty(lines[n]):
            n += 1
        return max(0, n - 1) / len(lines)       # a line of the margin stays

    left, right, top, bottom = margin(columns), margin(columns[::-1]), margin(rows), margin(rows[::-1])
    if max(left, right, top, bottom) < 0.01:
        return image
    x, y = round(left * image.width()), round(top * image.height())
    return image.copy(x, y, round((1 - right) * image.width()) - x, round((1 - bottom) * image.height()) - y)


def decode_page(data: bytes) -> QImage:
    """A page for reading, as Settings wants it."""
    image = decode(data)
    return trim_borders(image) if trim and not image.isNull() else image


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

    def drop(self, indices) -> None:
        """Forget pages that have changed."""
        with self._lock:
            for index in indices:
                self._data.pop(index, None)
                self.broken.discard(index)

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
                    english = self._in_english(idx)
                    try:
                        data = self._reader.get_page_bytes(idx)
                        img = decode_page(data)
                    except Exception:
                        img = QImage()
                    did_work = True
                    if english != self._in_english(idx):
                        continue        # its translation came in just now: read it again
                    if img.isNull():
                        self._cache.broken.add(idx)
                    else:
                        self._cache.put(idx, img)

            if not did_work and not self._moved.is_set():
                if self._sizes_wanted:
                    self._learn_sizes(page_count)
                else:
                    self._moved.wait(0.2)

    def _in_english(self, index: int) -> bool:
        live = getattr(self._reader, "live", None)
        return live is not None and index in live.done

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
