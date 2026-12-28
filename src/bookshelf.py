"""Bookshelf library view — two-level browser: folder grid → comic grid."""

from __future__ import annotations

import json
import math
import random
import sys
import time
from collections import OrderedDict
from contextlib import closing
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import (
    Qt,
    QEasingCurve,
    QEvent,
    QMargins,
    QMimeData,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QSettings,
    QRect,
    QRectF,
    QSize,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QDrag,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextLayout,
)
from PyQt6.QtWidgets import (
    QApplication,
    QStackedWidget,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyleOption,
    QVBoxLayout,
    QWidget,
)

from batch_tools import BatchPlan, BatchWorker, plan_convert_to_cbz, plan_rename_from_metadata
from app_info import app_settings
from library import (
    BookmarkEntry,
    Comic,
    DisplayOrder,
    Folder,
    Library,
    ReadingSettings,
    Shelf,
    apply_custom_display_order_items,
    comic_name,
    folder_name,
    is_inside,
    natural_key,
)
import controls
import icons
import names
import motion
import prefs
from archive_handler import open_comic
from preloader import decode
import themes
from tags_view import ChipFlow, TagDialog, TagsPage
from helper_client import Helper, tag_list
from translating import TranslateBar, TranslationsPage, Translator, can_translate
from long_paths import on_disk
from scroll_bar import OverlayScrollBar
from smooth_scroll import SmoothWheelScroller


def _hex_to_rgba(hex_color: str, alpha: int) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"


# Tile sizes in pixels, measured from Cover. Tiles keep their size; what is left
# of the width stays empty at the right.
TILE_W = 160
COVER_H = 230
OVERLAY = False  # Currently Reading: big covers with the title on the cover
_BASE_W = 160
_TILE_SCALES = {"small": 132, "medium": 160, "large": 212}
_RATIO = 230 / 160
_TITLE_FONT_SIZE = 12
_TITLE_LINE = 18
_TEXT_TOP = 10       # gap between cover and title
TILE_PAD = 8         # from the edge of a tile to its cover
TILE_SPACING = 4     # between tiles
ROW_SPACING = 4
GRID_MARGIN = 32
_PRESSED_SCALE = 0.9725
PROGRESS_H = 2       # line along the bottom of the cover
STACK_H = 12         # the edges of more comics, above a folder's cover


# The dark and the bright side of an edge and how far it is set in from the sides, top to
# bottom. Three rows each: dark, white between two dark ends, bright.
_STACK_EDGES = (
    ("#00387e", "#004fd3", 8), ("#754a00", "#e08e00", 6), ("#005407", "#008d10", 4), ("#880000", "#d30000", 2),
)


def set_tile_scale(name: str) -> None:
    """Choose small, medium or large covers. Rebuild tiles after calling."""
    global _BASE_W
    _BASE_W = _TILE_SCALES.get(name, 160)


def fit_tiles(viewport_w: int, overlay: bool = False) -> tuple[int, bool]:
    """Choose the tile size for the view. Returns (columns, size changed)."""
    global TILE_W, COVER_H, OVERLAY
    width = 400 if overlay else _BASE_W
    pitch = width + 2 * TILE_PAD + TILE_SPACING
    cols = max(1, (viewport_w - 2 * GRID_MARGIN) // pitch)
    changed = (width, overlay) != (TILE_W, OVERLAY)
    TILE_W, OVERLAY = width, overlay
    COVER_H = int(width * _RATIO)
    return cols, changed


def tile_height() -> int:
    return 2 * TILE_PAD + COVER_H + (0 if OVERLAY else 66)


def tile_width() -> int:
    return TILE_W + 2 * TILE_PAD


_BG = QColor("#f0e8e8")
_COVER_BG = QColor("#d8cccc")
_TITLE_FG = QColor("#2a1818")
_STATUS_FG = QColor("#7a5858")
_HOVER_OVERLAY = QColor(100, 30, 30, 22)
_HOVER_OUTLINE = QColor("#8b2a2a")
_PROGRESS_TRACK = QColor("#c4aeae")
_PROGRESS_FILL = QColor("#8b2a2a")
_PLACEHOLDER_FG = QColor("#b0a0a0")
_REORDER_HINT = QColor("#ababab")
_REORDER_REFLOW_MS = 220
_DRAG_THRESHOLD = 8
DRAWN_TILES = 150
KEPT_VIEWS = 4          # so many screens above and below, a page keeps its tiles
_COMIC_FILE_MIME = "application/x-comic-reader-file-id"  # dragging a loose comic onto a shelf
_GRID_REORDER_MIME = "application/x-comic-reader-reorder-key"


def _grid_reorder_mime_key(event) -> str | None:
    if not event.mimeData().hasFormat(_GRID_REORDER_MIME):
        return None
    try:
        return bytes(event.mimeData().data(_GRID_REORDER_MIME)).decode()
    except (TypeError, ValueError):
        return None


def _grid_item_key(item) -> str:
    if isinstance(item, Comic):
        return f"comic:{item.id}"
    if isinstance(item, Shelf):
        return f"shelf:{item.id}"
    if isinstance(item, Folder):
        return f"folder:{item.path}"
    if isinstance(item, BookmarkEntry):
        return f"bookmark:{item.id}"
    raise TypeError(f"Unsupported grid item: {type(item)!r}")


def _grid_item_label(item) -> str:
    if isinstance(item, Comic):
        return comic_name(item)
    if isinstance(item, Shelf):
        return item.name or ""
    if isinstance(item, Folder):
        return item.name or ""
    if isinstance(item, BookmarkEntry):
        return comic_name(item)
    return ""


def _reorder_insert_after(event, tile_width: int) -> bool:
    """True when the cursor is in the right zone — edge bands reduce flip-flop."""
    x = event.position().x()
    edge = tile_width * 0.36
    if x <= edge:
        return False
    if x >= tile_width - edge:
        return True
    return x >= tile_width * 0.5


def _set_reorder_drop_hint(tile: QWidget, side: str | None) -> None:
    if getattr(tile, "_reorder_drop_hint", None) != side:
        tile._reorder_drop_hint = side
        tile.update()


def _paint_reorder_drop_hint(painter: QPainter, tile_w: int, tile_h: int, side: str | None) -> None:
    if side not in ("left", "right"):
        return
    pen = QPen(_REORDER_HINT, 3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    x = 3 if side == "left" else tile_w - 4
    painter.drawLine(x, 8, x, tile_h - 8)


def _make_reorder_ghost(source: QPixmap, scale: float = 0.94) -> QPixmap:
    """Semi-transparent drag image — slightly smaller than the source tile."""
    if source.isNull():
        return source
    w = max(1, int(source.width() * scale))
    h = max(1, int(source.height() * scale))
    scaled = source.scaled(
        w, h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    ghost = QPixmap(scaled.size())
    ghost.fill(Qt.GlobalColor.transparent)
    painter = QPainter(ghost)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setOpacity(0.88)
    painter.drawPixmap(0, 0, scaled)
    painter.end()
    return ghost


def _start_grid_reorder_drag(tile: QWidget, reorder_key: str) -> None:
    """Begin a reorder drag with a soft ghost and dimmed source tile."""
    tile._drag_started = True
    opacity = QGraphicsOpacityEffect(tile)
    opacity.setOpacity(0.5)
    tile.setGraphicsEffect(opacity)
    drag = QDrag(tile)
    mime = QMimeData()
    mime.setData(_GRID_REORDER_MIME, reorder_key.encode())
    drag.setMimeData(mime)
    ghost = _make_reorder_ghost(tile.grab())
    if not ghost.isNull():
        drag.setPixmap(ghost)
        drag.setHotSpot(QPoint(ghost.width() // 2, ghost.height() // 2))
    try:
        drag.exec(Qt.DropAction.MoveAction)
    finally:
        tile.setGraphicsEffect(None)
        tile._drag_started = False
        tile._press_pos = None

# Per-view bookshelf backgrounds — stored as one JSON map (paths must not be QSettings keys).
_BG_MAP_KEY = "bookshelf/background_map"
_BG_LEGACY_KEY = "bookshelf/background"
_BG_OLD_GROUP = "bookshelf/backgrounds"  # prior broken per-key storage — removed on migrate
_BG_DIM_ALPHA = 198  # theme tile-bg painted over the cover at this alpha to mute it


def _title_font() -> QFont:
    return themes.ui_font(20 if OVERLAY else _TITLE_FONT_SIZE)


def _transparent(widget: QWidget) -> None:
    """Let a QWidget show whatever is painted behind it (e.g. the bookshelf bg)."""
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    widget.setAutoFillBackground(False)
    widget.setStyleSheet("background: transparent;")


@lru_cache(maxsize=4096)
def _title_lines(text: str, width: int, px: int) -> tuple[str, ...]:
    """Break a title into at most two lines, the second one cut with an ellipsis."""
    font = themes.ui_font(px)
    fm = QFontMetrics(font)
    if fm.horizontalAdvance(text) <= width:
        return (text,)
    layout = QTextLayout(text, font)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(width)
    cut = line.textLength()
    layout.endLayout()
    rest = fm.elidedText(text[cut:].strip(), Qt.TextElideMode.ElideRight, width)
    return (text[:cut].strip(), rest) if rest else (text[:cut].strip(),)


def _crop_to(img: QImage, w: int, h: int) -> QImage:
    """Scale to fill w x h and crop what sticks out, keeping the top of the cover."""
    scaled = img.scaled(
        w, h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    return scaled.copy((scaled.width() - w) // 2, 0, w, h)


class _CoverLoader(QThread):
    """Decodes and scales cover images off the UI thread, emitting each as it's ready.

    QPixmap can't be created off the GUI thread, so the worker emits a QImage and
    the main thread converts it. A generation counter lets stale results (from a
    grid that's already been rebuilt) be dropped cheaply.
    """

    cover_ready = pyqtSignal(int, int, QImage)  # gen, tile_index, scaled image

    def __init__(self, jobs: list[tuple[int, str]], gen: int, dpr: float, parent=None):
        super().__init__(parent)
        self._jobs = jobs
        self._size = (round(TILE_W * dpr), round(COVER_H * dpr))
        self._gen = gen
        self._abort = False

    def abort(self) -> None:
        self._abort = True

    def run(self):
        for index, path in self._jobs:
            if self._abort:
                return
            img = QImage(path)
            if img.isNull():
                continue
            self.cover_ready.emit(self._gen, index, _crop_to(img, *self._size))


class _BackdropLoader(QThread):
    """Makes the page behind the library: a cover, filling the view, fading to black."""

    ready = pyqtSignal(object, QImage)  # key, picture

    def __init__(self, key: tuple, path: str, w: int, h: int, ground: QColor, parent=None):
        super().__init__(parent)
        self._job = (key, path, w, h, ground)

    def run(self):
        key, path, w, h, ground = self._job
        try:
            if Path(path).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):     # a chosen image
                page = QImage(on_disk(path))
            else:
                with closing(open_comic(on_disk(path))) as reader:
                    page = decode(reader.get_page_bytes(0))
        except Exception:
            page = QImage()     # the file is gone or damaged: no picture
        if page.isNull():
            self.ready.emit(key, QImage())
            return
        big = page.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
        out = QImage(w, h, QImage.Format.Format_RGB32)
        out.fill(ground)
        painter = QPainter(out)
        painter.drawImage((w - big.width()) // 2, (h - big.height()) // 2, big)
        glow = QLinearGradient(0, 0, 0, h)
        top = QColor(ground)
        top.setAlphaF(0.72 if ground.lightness() < 128 else 0.86)
        glow.setColorAt(0, top)
        glow.setColorAt(0.98, ground)
        painter.fillRect(0, 0, w, h, glow)
        painter.end()
        self.ready.emit(key, out)


class _Backdrop(QWidget):
    """The picture behind a page. It goes when the page does, and fades in once the new
    page is there and the new picture is ready."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._shown = self._next = QPixmap()
        self._share, self._away, self._pending = 0.0, False, False
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(self._set_share)
        self._fade.finished.connect(self._turn)

    def expect(self) -> None:
        """Another picture is being made."""
        self._pending = True

    def setPixmap(self, pix: QPixmap) -> None:
        self._next = pix
        self.keep()

    def keep(self) -> None:
        """The picture that is there is the right one."""
        self._pending = False
        self._turn()

    def leave(self) -> None:
        self._away = True
        self._run(0.0, motion.PAGE_FADE_MS)

    def arrive(self) -> None:
        self._away = False
        self._turn()

    def _turn(self) -> None:
        """Whatever is due now."""
        running = self._fade.state() == QVariantAnimation.State.Running
        if self._away or self._pending or running and self._fade.endValue() == 0.0:
            return
        if self._shown.cacheKey() != self._next.cacheKey():
            self._shown = self._next
            self.update()
        if self._share < 1.0 and not running and not self._shown.isNull():
            self._run(1.0, motion.BACKDROP_MS)

    def _run(self, to: float, ms: int) -> None:
        self._fade.stop()
        if self._share == to:
            return
        self._fade.setStartValue(self._share)
        self._fade.setEndValue(to)
        self._fade.setDuration(ms if prefs.get_bool(prefs.ANIMATIONS) else 1)
        self._fade.start()

    def _set_share(self, share: float) -> None:
        self._share = share
        self.update()

    def paintEvent(self, event):
        if self._share and not self._shown.isNull():
            painter = QPainter(self)
            painter.setOpacity(self._share)
            painter.drawPixmap(0, 0, self._shown)


class _FocusFrame(QWidget):
    """Where the keyboard is: a white line around the tile, a faint one inside it."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        w, h, ink = self.width(), self.height(), QColor(_HOVER_OUTLINE)
        for inset, size, level in ((0, 2, 1.0), (2, 1, 0.3)):
            ink.setAlphaF(level)
            x, dw, dh = inset, w - 2 * inset, h - 2 * inset
            for rect in ((x, x, dw, size), (x, h - x - size, dw, size), (x, x, size, dh), (w - x - size, x, size, dh)):
                painter.fillRect(*rect, ink)


class _MenuFrame(QWidget):
    """Which tile the open right-click menu belongs to."""

    def __init__(self, tile: QWidget):
        super().__init__(tile)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(tile.rect())
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor(controls.ON), 2))
        painter.drawRect(self.rect().adjusted(1, 1, -1, -1))


_drawn_tiles: OrderedDict = OrderedDict()       # those painted last


def _keep_drawn(tile: "_Tile") -> None:
    """Only the tiles seen last keep their picture, or a long page would fill the memory."""
    _drawn_tiles[tile] = None
    _drawn_tiles.move_to_end(tile)
    while len(_drawn_tiles) > DRAWN_TILES:
        _drawn_tiles.popitem(last=False)[0].forget_drawn()


class _Tile(QWidget):
    """Shared base for FolderTile and ComicTile."""

    opened = pyqtSignal(str)
    pressed_at = pyqtSignal(object)     # the tile, for the keyboard to go on from

    stacked = False  # folders and shelves show the edges of more comics on top

    def __init__(self, title_text: str = "", parent=None):
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self.cover_path: str | None = None
        self._hovered = False
        self._selected = False
        self._selection_mode = False
        self._reorder_enabled = False
        self._reorder_drop_hint: str | None = None
        self._pressed = False
        self._press_pos: QPoint | None = None
        self._drag_started = False
        self._scale = 1.0
        self._cover_opacity = 1.0
        self._shrink: QTimer | None = None      # made at the first press: a page has many tiles
        self._cover_drawn: QPixmap | None = None
        self._rest_drawn: QPixmap | None = None
        self._cover_fade: QVariantAnimation | None = None
        self.refit()

    def _make_press(self) -> None:
        self._shrink = QTimer(self, singleShot=True, interval=16)
        self._shrink.timeout.connect(lambda: self._set_scale(_PRESSED_SCALE))
        self._grow_wait = QTimer(self, singleShot=True, interval=180)
        self._grow = QVariantAnimation(self)
        self._grow.setDuration(215)
        self._grow.setStartValue(_PRESSED_SCALE)
        self._grow.setEndValue(1.0)
        self._grow.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._grow.valueChanged.connect(self._set_scale)
        self._grow_wait.timeout.connect(self._grow.start)

    def ask_for_menu(self, signal, what, event) -> None:
        """The menu is closed again when this returns; the tile may be gone by then."""
        frame = _MenuFrame(self)
        signal.emit(what, event.globalPos().x(), event.globalPos().y())
        if not sip.isdeleted(frame):
            frame.hide()
            frame.deleteLater()

    def refit(self) -> None:
        """Take on the current tile size (after the window was resized)."""
        self._tile_h = tile_height()
        self.setFixedSize(tile_width(), self._tile_h)
        self.update()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected

    def _cover_rect(self) -> QRect:
        top = STACK_H if self.stacked else 0
        return QRect(0, top, TILE_W, COVER_H - top)

    def _draw_selection(self, painter: QPainter) -> None:
        painter.fillRect(self._cover_rect(), QColor(0, 0, 0, 90))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_PROGRESS_FILL, 3))
        painter.drawRect(self._cover_rect().adjusted(1, 1, -2, -2))
        badge = QRect(TILE_W - 28, self._cover_rect().top(), 28, 28)
        painter.fillRect(badge, _PROGRESS_FILL)
        icons.draw(painter, "done", badge.center().x() + 1, badge.center().y() + 1, "#ffffff", 16)

    def apply_cover(self, pixmap: QPixmap) -> None:
        """Set the (already-scaled) cover pixmap — called from the cover loader slot."""
        self._pixmap = pixmap
        self._cover_drawn = None        # what is on it stays as it was drawn
        super().update()

    def fade_cover_in(self, delay_ms: int = 0) -> None:
        self._set_cover_opacity(0.0)
        fade = self._cover_fade = QVariantAnimation(self)
        length = delay_ms + motion.COVER_FADE_MS
        fade.setDuration(length)
        fade.setStartValue(0.0)
        fade.setKeyValueAt(delay_ms / length, 0.0)
        fade.setEndValue(1.0)
        fade.valueChanged.connect(self._set_cover_opacity)
        fade.start()

    def _set_cover_opacity(self, value) -> None:
        self._cover_opacity = 1.0 if value is None else value
        super().update()

    def _set_scale(self, value) -> None:
        self._scale = value or 1.0
        super().update()

    def update(self) -> None:
        """Something about the tile is different: draw it again."""
        self._cover_drawn = self._rest_drawn = None
        super().update()

    def forget_drawn(self) -> None:
        self._cover_drawn = self._rest_drawn = None

    def _drawn(self, paint, dpr: float) -> QPixmap:
        pix = QPixmap(math.ceil(self.width() * dpr), math.ceil(self.height() * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(TILE_PAD, TILE_PAD)
        paint(painter)
        painter.end()
        return pix

    def paintEvent(self, event):
        """The cover and what is on it are each drawn once and then only copied: while a
        page moves or its background fades, every tile is painted for every frame."""
        dpr = self.devicePixelRatioF()
        if self._cover_drawn is None or self._cover_drawn.devicePixelRatio() != dpr:
            self._cover_drawn = self._drawn(self._draw_cover, dpr)
        if self._rest_drawn is None or self._rest_drawn.devicePixelRatio() != dpr:
            self._rest_drawn = self._drawn(self._paint, dpr)
        _keep_drawn(self)
        painter = QPainter(self)
        painter.save()
        if self._scale != 1.0:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(self._scale, self._scale)
            painter.translate(-self.width() / 2, -self.height() / 2)
        else:       # on whole pixels of the screen, at any scaling
            m = painter.deviceTransform()
            painter.translate((round(m.dx()) - m.dx()) / dpr, (round(m.dy()) - m.dy()) / dpr)
        painter.setOpacity(self._cover_opacity)
        painter.drawPixmap(0, 0, self._cover_drawn)
        painter.setOpacity(1.0)
        painter.drawPixmap(0, 0, self._rest_drawn)
        painter.restore()
        self._draw_hover_outline(painter)

    def _paint(self, painter: QPainter) -> None:
        """Draw all but the cover, whose top left corner is at (0, 0)."""
        raise NotImplementedError

    def _pixel_rows(self, painter: QPainter):
        """Whole screen pixels, so the lines are equally thick at any scaling."""
        m = painter.deviceTransform()
        px, py, x0, y0 = m.m11() or 1.0, m.m22() or 1.0, m.dx(), m.dy()

        def row(y: float, inset: float, color, high: int = 1) -> None:
            left, right = round(x0 + inset * px), round(x0 + (TILE_W - inset) * px)
            painter.fillRect(QRectF((left - x0) / px, (y - y0) / py, (right - left) / px, high / py),
                             QColor(color))

        return row, max(1, round(py)), y0, py

    def _draw_stack(self, painter: QPainter) -> None:
        if not self.stacked:
            return
        row, line, y0, py = self._pixel_rows(painter)
        top = round(y0 + self._cover_rect().top() * py) - 3 * line * len(_STACK_EDGES)
        for i, (dark, bright, inset) in enumerate(_STACK_EDGES):
            y = top + 3 * line * i
            row(y, inset, dark, 2 * line)
            row(y + line, inset + 1, "#ffffff", line)
            row(y + 2 * line, inset, bright, line)

    def _draw_cover(self, painter: QPainter) -> None:
        r = self._cover_rect()
        if self._pixmap:        # it fades in over the bare ground, as in Cover
            src = QRectF(self._pixmap.rect())
            if self.stacked:
                src.setHeight(src.height() * r.height() / COVER_H)
            painter.drawPixmap(QRectF(r), self._pixmap, src)
        elif self.cover_path:
            return              # nothing until the cover is loaded
        else:
            painter.fillRect(r, _COVER_BG)
        if self.stacked:
            row, line, y0, py = self._pixel_rows(painter)
            self._draw_cover_edge(row, r, line, y0, py)
        if not self._pixmap:
            icons.draw(painter, "book", r.center().x(), r.center().y(), _PLACEHOLDER_FG, 28)
        # Fade the foot of the cover so the progress line and titles read clearly.
        fade_h = int(r.height() * (0.45 if OVERLAY else 0.3))
        fade = QLinearGradient(0, r.bottom() - fade_h, 0, r.bottom())
        fade.setColorAt(0, QColor(0, 0, 0, 0))
        fade.setColorAt(1, QColor(0, 0, 0, 235 if OVERLAY else 120))
        painter.fillRect(QRect(0, r.bottom() - fade_h, TILE_W, fade_h + 1), fade)

    @staticmethod
    def _draw_cover_edge(row, r: QRect, line: int, y0: float, py: float) -> None:
        """The top of a folder's own cover: a darkened row, then a white one."""
        y = round(y0 + r.top() * py)
        row(y, 0, QColor(0, 0, 0, 128), 2 * line)
        row(y + line, 1, "#ffffff", line)

    def _draw_hover_outline(self, painter: QPainter) -> None:
        """Two pixels just inside the tile, clearer while pressed. Never scaled."""
        if not self._hovered:
            return
        color = QColor(_HOVER_OUTLINE)
        color.setAlphaF(0.2 if self._pressed else 0.1)
        w, h = self.width(), self.height()
        for x, y, dw, dh in ((0, 0, w, 2), (0, h - 2, w, 2), (0, 2, 2, h - 4), (w - 2, 2, 2, h - 4)):
            painter.fillRect(x, y, dw, dh, color)

    def _draw_title(self, painter: QPainter, text: str) -> int:
        """Draw the title; return the Y coordinate for the status line below it."""
        painter.setFont(_title_font())
        painter.setPen(QColor("#ffffff") if OVERLAY else _TITLE_FG)
        inset = 24 if OVERLAY else 0
        line_h = 26 if OVERLAY else _TITLE_LINE
        lines = _title_lines(text, TILE_W - 2 * inset, 20 if OVERLAY else _TITLE_FONT_SIZE)
        y = COVER_H - 50 - line_h * len(lines) if OVERLAY else COVER_H + _TEXT_TOP
        for line in lines:
            painter.drawText(
                QRect(inset, y, TILE_W - 2 * inset, line_h),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), line,
            )
            y += line_h
        return y

    def _draw_status(self, painter: QPainter, text: str, y: int) -> None:
        painter.setPen(QColor("#b0b0b0") if OVERLAY else _STATUS_FG)
        painter.setFont(themes.ui_font(14 if OVERLAY else 12))
        inset = 24 if OVERLAY else 0
        painter.drawText(
            QRect(inset, y, TILE_W - 2 * inset, 24 if OVERLAY else _TITLE_LINE),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text,
        )

    def _draw_read_ratio_progress(
        self, painter: QPainter, read_count: int, total: int
    ) -> None:
        """Aggregate progress bar — completed comics out of total."""
        if total > 0 and read_count > 0:
            self._draw_line(painter, read_count / total)

    def _draw_line(self, painter: QPainter, ratio: float) -> None:
        y = COVER_H - PROGRESS_H
        painter.fillRect(0, y, TILE_W, PROGRESS_H, _PROGRESS_TRACK)
        painter.fillRect(0, y, int(TILE_W * min(1.0, ratio)), PROGRESS_H, _PROGRESS_FILL)

    def enterEvent(self, event):
        self._hovered = True
        super().update()

    def leaveEvent(self, event):
        self._hovered = False
        super().update()

    # ----- pressing: a tile opens when it is let go, like Cover -----

    def set_selection_mode(self, enabled: bool) -> None:
        self._selection_mode = enabled

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._pressed = self._hovered = True
        self._press_pos = event.position().toPoint()
        self._drag_started = False
        if self._shrink is None:
            self._make_press()
        self._grow_wait.stop()
        self._grow.stop()
        self._shrink.start()
        self.update()
        self.pressed_at.emit(self)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def _let_go(self) -> None:
        if not self._pressed:
            return
        self._pressed = False
        if self._shrink.isActive():
            self._shrink.stop()
        else:
            self._grow_wait.start()
        self.update()

    def mouseMoveEvent(self, event):
        if self._press_pos is None:
            return
        pos = event.position().toPoint()
        if self._pressed and self._can_drag() and not self._drag_started:
            if (pos - self._press_pos).manhattanLength() >= _DRAG_THRESHOLD:
                self._let_go()
                self._start_drag()
                return
        if self._pressed and not self.rect().contains(pos):
            self._hovered = False
            self._let_go()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pressed = self._pressed
        self._let_go()
        self._press_pos = None
        if not pressed:
            return
        if self._selection_mode or event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
        ):
            self._toggle_selected()
        else:
            self._on_click()

    def _can_drag(self) -> bool:
        return self._reorder_enabled

    def _start_drag(self) -> None:
        _start_grid_reorder_drag(self, self._reorder_key)

    def _toggle_selected(self) -> None:
        raise NotImplementedError

    def _on_click(self):
        raise NotImplementedError


class FolderTile(_Tile):
    stacked = True
    menu_requested = pyqtSignal(str, int, int)  # folder_path, global_x, global_y
    folder_select_toggled = pyqtSignal(str)     # folder_path
    reorder_requested = pyqtSignal(str, str, bool)    # dragged_key, target_key, insert_after

    def __init__(self, folder: Folder, selected: bool = False, parent=None):
        super().__init__(folder.name, parent)
        self._folder = folder
        self.cover_path = folder.cover_path
        self._selection_mode = False
        self._reorder_enabled = False
        self._reorder_key = f"folder:{folder.path}"
        self.set_selected(selected)

    def set_reorder_enabled(self, enabled: bool) -> None:
        self._reorder_enabled = enabled
        self.setAcceptDrops(enabled)

    def _paint(self, painter: QPainter) -> None:
        self._draw_stack(painter)
        self._draw_read_ratio_progress(
            painter, self._folder.read_count, self._folder.comic_count
        )
        if self._selected:
            self._draw_selection(painter)
        status_y = self._draw_title(painter, self._folder.name)
        n = self._folder.comic_count
        self._draw_status(painter, f"{n} comic{'s' if n != 1 else ''}", status_y)
        _paint_reorder_drop_hint(painter, TILE_W, self._tile_h - 2 * TILE_PAD, self._reorder_drop_hint)

    def contextMenuEvent(self, event):
        self.ask_for_menu(self.menu_requested, self._folder.path, event)

    def _toggle_selected(self) -> None:
        self.folder_select_toggled.emit(self._folder.path)

    def dragEnterEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            side = "right" if _reorder_insert_after(event, self.width()) else "left"
            _set_reorder_drop_hint(self, side)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        _set_reorder_drop_hint(self, None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            insert_after = _reorder_insert_after(event, self.width())
            _set_reorder_drop_hint(self, None)
            self.reorder_requested.emit(key, self._reorder_key, insert_after)
            event.acceptProposedAction()

    def _on_click(self):
        self.opened.emit(self._folder.path)


class ComicTile(_Tile):
    shelf_action_requested = pyqtSignal(int, int, int)  # comic_id, global_x, global_y
    select_toggled = pyqtSignal(int)                    # comic_id
    reorder_requested = pyqtSignal(str, str, bool)      # dragged_key, target_key, insert_after

    def __init__(self, comic: Comic, selected: bool = False, parent=None):
        title = comic_name(comic)
        super().__init__(title, parent)
        self._comic = comic
        self.set_selected(selected)
        self.cover_path = comic.cover_path
        self._file_drag_enabled = False
        self._reorder_enabled = False
        self._reorder_key = f"comic:{comic.id}"
        self._note = ""
        self._reorder_drop_hint: str | None = None
        self._selection_mode = False
        self.setAcceptDrops(False)

    def set_file_drag_enabled(self, enabled: bool) -> None:
        """Let a loose comic be dragged onto a shelf tile to file it (home grid)."""
        self._file_drag_enabled = enabled

    def set_reorder_enabled(self, enabled: bool) -> None:
        """Allow drag-and-drop reordering among comic tiles in a folder view."""
        self._reorder_enabled = enabled
        self.setAcceptDrops(enabled)

    def contextMenuEvent(self, event):
        self.ask_for_menu(self.shelf_action_requested, self._comic.id, event)

    def _toggle_selected(self) -> None:
        self.select_toggled.emit(self._comic.id)

    def _can_drag(self) -> bool:
        return self._reorder_enabled or self._file_drag_enabled

    def _start_drag(self) -> None:
        if self._reorder_enabled:
            super()._start_drag()
        else:
            self._start_file_drag()

    def _start_file_drag(self) -> None:
        self._drag_started = True
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(_COMIC_FILE_MIME, str(self._comic.id).encode())
        drag.setMimeData(mime)
        if self._pixmap and not self._pixmap.isNull():
            thumb = self._pixmap.scaled(
                100, 150,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            drag.setPixmap(thumb)
            drag.setHotSpot(QPoint(thumb.width() // 2, thumb.height() // 2))
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            side = "right" if _reorder_insert_after(event, self.width()) else "left"
            _set_reorder_drop_hint(self, side)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        _set_reorder_drop_hint(self, None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        key = _grid_reorder_mime_key(event)
        if key is not None and key != self._reorder_key:
            insert_after = _reorder_insert_after(event, self.width())
            _set_reorder_drop_hint(self, None)
            self.reorder_requested.emit(key, self._reorder_key, insert_after)
            event.acceptProposedAction()

    @staticmethod
    def _is_deleted(widget: QWidget) -> bool:
        try:
            return sip.isdeleted(widget)
        except Exception:
            return False

    def _paint(self, painter: QPainter) -> None:
        self._draw_stack(painter)
        if self._comic.hidden:
            painter.fillRect(self._cover_rect(), QColor(0, 0, 0, 160))
        self._draw_progress(painter)
        if self._selected:
            self._draw_selection(painter)
        title = comic_name(self._comic)
        status_y = self._draw_title(painter, title)
        self._draw_status(painter, self._status_text(), status_y)
        _paint_reorder_drop_hint(painter, TILE_W, self._tile_h - 2 * TILE_PAD, self._reorder_drop_hint)

    def set_note(self, text: str) -> None:
        """Shown in place of the reading status, for example while translating."""
        if text != self._note:
            self._note = text
            self.update()

    def _status_text(self) -> str:
        if self._note:
            return self._note
        if self._comic.read_status == "read":
            return "Read"
        if self._comic.read_status == "in_progress" and self._comic.page_count > 0:
            return f"Page {self._comic.current_page + 1} of {self._comic.page_count}"
        return "Not read"

    def _draw_progress(self, painter: QPainter) -> None:
        if self._comic.read_status == "unread" or self._comic.page_count <= 0:
            return
        read = self._comic.read_status == "read"
        self._draw_line(painter, 1.0 if read else (self._comic.current_page + 1) / self._comic.page_count)

    def _on_click(self):
        self.opened.emit(self._comic.file_path)


class BookmarkRow(QPushButton):
    opened = pyqtSignal(str, int)

    def __init__(self, entry: BookmarkEntry, parent=None):
        super().__init__(parent)
        self._entry = entry
        self.setFixedHeight(96)
        self.setFlat(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)

        cover = QLabel()
        cover.setFixedSize(52, 76)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover.setStyleSheet(f"background: {_COVER_BG.name()}; border: none;")
        if entry.cover_path and Path(entry.cover_path).exists():
            pix = QPixmap(entry.cover_path)
            if not pix.isNull():
                cover.setPixmap(
                    pix.scaled(
                        cover.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        layout.addWidget(cover)

        text_col = QVBoxLayout()
        text_col.setSpacing(5)
        title = comic_name(entry)
        bookmark_label = entry.label or f"Page {entry.page_index + 1}"
        series_bits = []
        if entry.series:
            series_bits.append(entry.series)
        if entry.series_number is not None:
            series_bits.append(f"#{entry.series_number:g}")
        page_total = f"Page {entry.page_index + 1}"
        if entry.page_count > 0:
            page_total += f" of {entry.page_count}"
        meta = " ".join(series_bits)

        self._title = QLabel(title)
        self._title.setFont(themes.ui_font(15, QFont.Weight.DemiBold))
        self._label = QLabel(bookmark_label)
        self._page = QLabel(page_total if not meta else f"{page_total}  ·  {meta}")
        for lbl in (self._title, self._label, self._page):
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_col.addWidget(self._title)
        text_col.addWidget(self._label)
        text_col.addWidget(self._page)
        layout.addLayout(text_col, 1)
        self._apply_colors()

    def _apply_colors(self) -> None:
        self.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.045);"
            f" border: 1px solid {_PROGRESS_TRACK.name()};"
            " border-radius: 0; text-align: left; }"
            "QPushButton:hover { background: rgba(255,255,255,0.08); }"
        )
        self._title.setStyleSheet(f"color: {_TITLE_FG.name()}; background: transparent;")
        self._label.setStyleSheet(f"color: {_TITLE_FG.name()}; background: transparent;")
        self._page.setStyleSheet(f"color: {_STATUS_FG.name()}; background: transparent;")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(self._entry.file_path, self._entry.page_index)
        super().mousePressEvent(event)


def _bookmark_group_title(entry: BookmarkEntry) -> str:
    series = (entry.series or "").strip()
    return series if series else "Other Bookmarks"


def _bookmark_sort_key(entry: BookmarkEntry) -> tuple:
    return (
        entry.series_number is None,
        entry.series_number if entry.series_number is not None else 0,
        (comic_name(entry)).lower(),
        entry.page_index,
    )


class ShelfTile(_Tile):
    """A bookshelf shown as a tile on the home grid.

    The cover is the shelf's saved background image (falling back to the cover of
    the first comic on the shelf). Clicking it opens the shelf.
    """

    stacked = True

    shelf_opened = pyqtSignal(int, str)             # shelf_id, shelf_name
    menu_requested = pyqtSignal(int, int, int)      # shelf_id, global_x, global_y
    shelf_select_toggled = pyqtSignal(int)        # shelf_id
    reorder_requested = pyqtSignal(str, str, bool)  # dragged_key, target_key, insert_after
    file_comic_requested = pyqtSignal(int, int)  # comic_id, shelf_id

    def __init__(
        self,
        shelf: Shelf,
        cover_path: str | None,
        comic_count: int,
        read_count: int = 0,
        selected: bool = False,
        parent=None,
    ):
        super().__init__(shelf.name, parent)
        self._shelf = shelf
        self.cover_path = cover_path
        self._comic_count = comic_count
        self._read_count = read_count
        self._selection_mode = False
        self._reorder_enabled = False
        self._file_drop_enabled = True
        self._reorder_key = f"shelf:{shelf.id}"
        self.set_selected(selected)
        self.setAcceptDrops(True)
        self._drop_highlight = False

    def set_reorder_enabled(self, enabled: bool) -> None:
        self._reorder_enabled = enabled

    def set_file_drop_enabled(self, enabled: bool) -> None:
        self._file_drop_enabled = enabled

    def set_selection_mode(self, enabled: bool) -> None:
        self._selection_mode = enabled
        self.setAcceptDrops(not enabled)

    def _paint(self, painter: QPainter) -> None:
        self._draw_stack(painter)
        self._draw_read_ratio_progress(
            painter, self._read_count, self._comic_count
        )
        if self._drop_highlight:
            pen = QPen(_PROGRESS_FILL, 3)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(1, 1, TILE_W - 3, COVER_H - 3)
        if self._selected:
            self._draw_selection(painter)
        status_y = self._draw_title(painter, self._shelf.name)
        n = self._comic_count
        self._draw_status(painter, f"{n} comic{'s' if n != 1 else ''}", status_y)
        _paint_reorder_drop_hint(painter, TILE_W, self._tile_h - 2 * TILE_PAD, self._reorder_drop_hint)

    def contextMenuEvent(self, event):
        self.ask_for_menu(self.menu_requested, self._shelf.id, event)

    def _toggle_selected(self) -> None:
        self.shelf_select_toggled.emit(self._shelf.id)

    # --- accept a loose comic dropped onto the shelf to file it there ---
    def _dropped_comic_id(self, event) -> int | None:
        if not event.mimeData().hasFormat(_COMIC_FILE_MIME):
            return None
        try:
            return int(bytes(event.mimeData().data(_COMIC_FILE_MIME)).decode())
        except (TypeError, ValueError):
            return None

    def dragEnterEvent(self, event):
        if _grid_reorder_mime_key(event) is not None:
            event.acceptProposedAction()
            return
        if self._file_drop_enabled and self._dropped_comic_id(event) is not None:
            event.acceptProposedAction()
            self._drop_highlight = True
            self.update()

    def dragMoveEvent(self, event):
        reorder_key = _grid_reorder_mime_key(event)
        if reorder_key is not None:
            if reorder_key != self._reorder_key:
                side = "right" if _reorder_insert_after(event, self.width()) else "left"
                _set_reorder_drop_hint(self, side)
            event.acceptProposedAction()
            return
        if self._file_drop_enabled and self._dropped_comic_id(event) is not None:
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        _set_reorder_drop_hint(self, None)
        if self._drop_highlight:
            self._drop_highlight = False
            self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        reorder_key = _grid_reorder_mime_key(event)
        if reorder_key is not None and reorder_key != self._reorder_key:
            insert_after = _reorder_insert_after(event, self.width())
            _set_reorder_drop_hint(self, None)
            self.reorder_requested.emit(reorder_key, self._reorder_key, insert_after)
            event.acceptProposedAction()
            return
        cid = self._dropped_comic_id(event)
        self._drop_highlight = False
        self.update()
        if cid is not None and self._file_drop_enabled:
            self.file_comic_requested.emit(cid, self._shelf.id)
            event.acceptProposedAction()

    def _on_click(self):
        self.shelf_opened.emit(self._shelf.id, self._shelf.name)


HEADER_TITLE_PX = 16


def header_title_font() -> QFont:
    return themes.ui_font(HEADER_TITLE_PX, QFont.Weight.Bold)


def button_colors() -> str:
    """Clear, a little lighter under the pointer, lighter still while pressed."""
    ink = QColor(themes.active()["text"])
    rgb = f"{ink.red()}, {ink.green()}, {ink.blue()}"
    return (
        "QPushButton { background: transparent; border: none; border-radius: 0; margin: 0; padding: 0; }"
        f"QPushButton:hover {{ background: rgba({rgb}, 26); }}"
        f"QPushButton:hover:pressed {{ background: rgba({rgb}, 51); }}"
        "QPushButton:disabled { background: transparent; }"
    )


class _HeaderBackButton(QPushButton):
    """Back button painted in the same slot as the sidebar rail icons."""

    WIDTH = 48
    HEIGHT = 48

    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor("#ffffff")
        self._hover_color = QColor("#ffffff")
        self.setFlat(True)
        self.setText("")
        self.setToolTip("Back")
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setStyleSheet(button_colors())

    def set_colors(self, color: str, hover: str | None = None) -> None:
        self._color = QColor(color)
        self._hover_color = QColor(hover or color)
        self.setStyleSheet(button_colors())
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        icons.draw(QPainter(self), "back", self.width() / 2, self.height() / 2, self._color, 18)


class _HeaderIconButton(QPushButton):
    """Small painted icon for the library header bar (matches rail / back style)."""

    SIZE = 48

    WIDE = 68

    def __init__(self, kind: str, tooltip: str, parent=None, wide: bool = False):
        super().__init__(parent)
        self._kind = kind
        self._color = QColor("#ffffff")
        self._hover_color = QColor("#ffffff")
        self._disabled_color = QColor(255, 255, 255, 90)
        self.setFlat(True)
        self.setText("")
        self.setToolTip(tooltip)
        self.setFixedSize(self.WIDE if wide else self.SIZE, self.SIZE)
        self.setCheckable(kind == "select")     # blue all over while selecting
        self.setStyleSheet(button_colors())

    def set_colors(self, color: str, hover: str | None = None) -> None:
        self._color = QColor(color)
        self._hover_color = QColor(hover or color)
        self.setStyleSheet(button_colors())
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        color = self._color if self.isEnabled() else self._disabled_color
        if self.isCheckable() and self.isChecked():
            QPainter(self).fillRect(self.rect(), QColor("#0078d4"))
            color = QColor("#ffffff")
        icons.draw(QPainter(self), self._kind, self.width() / 2, self.height() / 2, color, 18)


class SearchBox(QLineEdit):
    """Nothing is looked for until Enter, or the arrow at its end, as in Cover."""

    asked = pyqtSignal(str)

    def __init__(self, left: int, grounds: tuple[int, int, int], arrow: bool = False, parent=None):
        super().__init__(parent)
        self._left, self._grounds = left, grounds       # white, of 255: at rest, under the pointer, in use
        self.setPlaceholderText("Search in Dokusha")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.returnPressed.connect(self._ask)
        self.arrow = QPushButton(self) if arrow else None
        if arrow:
            self.arrow.setFixedSize(40, 48)
            self.arrow.setCursor(Qt.CursorShape.ArrowCursor)
            self.arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.arrow.setToolTip("Search")
            self.arrow.clicked.connect(self._ask)
            self.arrow.paintEvent = self._paint_arrow
        self.look()

    def _ask(self) -> None:
        if self.text().strip():
            self.asked.emit(self.text().strip())

    def look(self) -> None:
        ink = QColor(themes.active()["text"])
        rgb = f"{ink.red()}, {ink.green()}, {ink.blue()}"
        rest, over, used = self._grounds
        ground = used if self.hasFocus() else over if self.underMouse() else rest
        self.setStyleSheet(
            f"QLineEdit {{ border: none; border-radius: 0; margin: 0; background: rgba({rgb}, {ground});"
            f" color: rgb({rgb}); placeholder-text-color: rgba({rgb}, {210 if self.hasFocus() else 135});"
            f" padding: 0 {44 if self.arrow else 4}px 0 {self._left - 2}px; }}")

    def _paint_arrow(self, event) -> None:
        painter, ink = QPainter(self.arrow), QColor(themes.active()["text"])
        ground = QColor(ink)
        ground.setAlpha(102 if self.arrow.isDown() else 51 if self.arrow.underMouse() else 0)
        painter.fillRect(self.arrow.rect(), ground)
        ink.setAlpha(255 if self.hasFocus() else 135)
        icons.draw(painter, "go", 20, 24, ink, 18)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.arrow:
            self.arrow.move(self.width() - 40, 0)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.look()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.look()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.look()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.look()


class _HeaderTitle(QLabel):
    """Header title painted with explicit vertical centering in the header slot."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._color = QColor("#2a1818")
        self._shown = text      # on screen now; follows text() with a fade
        self._level = 1.0
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(self._set_level)
        self._fade.finished.connect(self._next_text)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background: transparent;")

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def setText(self, text: str) -> None:
        super().setText(text)
        if not self.isVisible():
            self._fade.stop()
            self._shown, self._level = text, 1.0
        elif text != self._shown:
            self._run(0.0, motion.PAGE_FADE_MS, motion.PAGE_LEAVE_MS)

    def _run(self, to: float, ms: int, wait: int) -> None:
        self._fade.stop()
        self._fade.setKeyValues([(0.0, self._level), (wait / (wait + ms), self._level), (1.0, to)])
        self._fade.setDuration(wait + ms)
        self._fade.start()

    def _set_level(self, value) -> None:
        self._level = value or 0.0
        self.update()

    def _next_text(self) -> None:
        if self._shown != self.text():
            self._shown = self.text()
            self._run(1.0, motion.TITLE_FADE_MS, motion.TITLE_WAIT_MS)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self._level)
        painter.setFont(self.font())
        painter.setPen(self._color)
        r = self.contentsRect()
        text = QFontMetrics(self.font()).elidedText(
            self._shown, Qt.TextElideMode.ElideRight, r.width()
        )
        painter.drawText(r, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)

    def minimumSizeHint(self):
        return QSize(60, super().minimumSizeHint().height())


class _ChoiceButton(QPushButton):
    """The current sort or filter by name, with its icon after it."""

    def __init__(self, icon: str, text: str, tip: str, parent=None):
        super().__init__(text, parent)
        self._icon = icon
        self.setFixedHeight(48)
        self.setToolTip(tip)
        self.setFont(themes.ui_font(14))
        self.setStyleSheet(button_colors())

    def sizeHint(self):
        return QSize(QFontMetrics(self.font()).horizontalAdvance(self.text()) + 56, 48)

    def paintEvent(self, event):
        option = QStyleOption()
        option.initFrom(self)
        if self.isDown():
            option.state |= QStyle.StateFlag.State_Sunken
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        color = QColor(themes.active()["text"])
        painter.setPen(color)
        painter.setFont(self.font())
        painter.drawText(
            self.rect().adjusted(12, 0, -40, 0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text(),
        )
        icons.draw(painter, self._icon, self.width() - 22, 24, color, 16)


class _MoreApron(QWidget):
    """While the "…" menu is open the right end of the header is a little taller
    and names its buttons."""

    MORE = 13

    def __init__(self, page: QWidget, header: "_HeaderBar"):
        super().__init__(page)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        buttons = [b for b in header.icon_buttons() if b.isVisible()]
        spot = buttons[0].mapTo(page, QPoint(0, 0))
        self.setGeometry(spot.x() - 10, spot.y(), page.width() - spot.x() + 10, header.height() + self.MORE)
        self._buttons = [(b.mapTo(page, QPoint(b.width() // 2, 0)).x() - self.x(), b) for b in buttons]
        self.show()
        self.raise_()

    def paintEvent(self, event):
        look = themes._menu_look()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(look["ground"]))
        painter.setPen(QColor(look["text"]))
        painter.setFont(themes.ui_font(12))
        for x, button in self._buttons:
            icons.draw(painter, button._kind, x, button.height() / 2, QColor(look["text"]), 18)
            if button._kind != "more":
                name = painter.fontMetrics().elidedText(
                    button.toolTip(), Qt.TextElideMode.ElideRight, _HeaderIconButton.WIDE)
                painter.drawText(QRect(x - 60, self.height() - 23, 120, 16),
                                 int(Qt.AlignmentFlag.AlignCenter), name)


class _HeaderBar(QWidget):
    back_changed = pyqtSignal()                        # whether there is something to go back to
    back_clicked = pyqtSignal()                        # ← back button (only shown off-root)
    sort_changed = pyqtSignal(str, str)                # sort_by, order
    filter_changed = pyqtSignal(str)                   # '' | recently_read | unread | finished
    options_menu_requested = pyqtSignal()
    select_mode_toggled = pyqtSignal()                 # enter/leave multi-select mode
    select_all_requested = pyqtSignal(bool)            # all, or none
    batch_favorite_requested = pyqtSignal()
    batch_status_requested = pyqtSignal(str)           # read | unread
    batch_hide_requested = pyqtSignal()
    search_requested = pyqtSignal(str)

    _SORT_OPTIONS = [
        ("Title (A-Z)", "title", "asc"),
        ("Title (Z-A)", "title", "desc"),
        ("Date added (recent last)", "date_added", "asc"),
        ("Date added (recent first)", "date_added", "desc"),
    ]

    _FILTER_OPTIONS = [
        ("Everything",        ""),
        ("To read",           "unread"),
        ("Recently read",     "recently_read"),
        ("Currently reading", "in_progress"),
        ("Recently added",    "recently_added"),
        ("Favorites",         "favorite"),
        ("Finished",          "finished"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(_HeaderBackButton.HEIGHT)
        self.setStyleSheet(
            "#HeaderBar { background: transparent; border: none; }"
        )
        self.setAutoFillBackground(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Back button — hidden on the root folder view, shown once you drill in.
        self._back_btn = _HeaderBackButton()
        self._back_btn.clicked.connect(self.back_clicked)
        self._back_btn.hide()
        layout.addWidget(self._back_btn)
        self.has_back = False
        self._back_outside = False      # the arrow is in the window's title bar instead

        self._title = _HeaderTitle("Library")
        self._title.setFont(header_title_font())
        self._title.setContentsMargins(24, 0, 0, 0)
        self._title.setFixedHeight(_HeaderBackButton.HEIGHT)
        self._title.set_color("#2a1818")
        layout.addWidget(self._title, 1)
        self._search_box = SearchBox(23, (25, 25, 38))
        self._search_box.setFont(header_title_font())
        self._search_box.setFixedSize(360, _HeaderBackButton.HEIGHT)
        self._search_box.asked.connect(self.search_requested)
        self._search_box.hide()
        layout.addWidget(self._search_box)
        self._search_room = QWidget()
        self._search_room.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._search_room.hide()
        layout.addWidget(self._search_room, 1)

        self._sort_idx = 0
        self._custom_sort_active = False
        self._custom_sort_menu_builder = None  # callable(menu) populated by BookshelfView
        self._filter_idx = 0
        self._sort_btn = _ChoiceButton("sort", self._SORT_OPTIONS[0][0], "Sort")
        self._sort_btn.clicked.connect(self._show_sort_menu)
        layout.addWidget(self._sort_btn)
        self._filter_btn = _ChoiceButton("filter", self._FILTER_OPTIONS[0][0], "Filter")
        self._filter_btn.clicked.connect(self._show_filter_menu)
        layout.addWidget(self._filter_btn)

        # Cover's order; what needs something chosen comes with the first choice.
        self._selection_bar = QWidget()
        sel_layout = QHBoxLayout(self._selection_bar)
        sel_layout.setContentsMargins(0, 0, 0, 0)
        sel_layout.setSpacing(0)

        def button(kind: str, name: str, clicked) -> _HeaderIconButton:
            made = _HeaderIconButton(kind, name, wide=True)
            made.clicked.connect(clicked)
            return made

        self._all_btn = button("select_all", "Select all", lambda: self.select_all_requested.emit(True))
        self._none_btn = button("select_none", "Select none", lambda: self.select_all_requested.emit(False))
        self._read_btn = button("read", "Mark as read", lambda: self.batch_status_requested.emit("read"))
        self._unread_btn = button("unread", "Mark as unread", lambda: self.batch_status_requested.emit("unread"))
        self._fav_btn = button("favorite", "Favorite", lambda: self.batch_favorite_requested.emit())
        self._hide_btn = button("hide", "Hide", lambda: self.batch_hide_requested.emit())
        sel_layout.addWidget(self._all_btn)
        sel_layout.addWidget(self._none_btn)
        self._with_choice = QWidget()
        choice = QHBoxLayout(self._with_choice)
        choice.setContentsMargins(0, 0, 0, 0)
        choice.setSpacing(0)
        for group in ((self._read_btn, self._unread_btn), (self._fav_btn,), (self._hide_btn,)):
            choice.addSpacing(32)
            for btn in group:
                choice.addWidget(btn)
        sel_layout.addWidget(self._with_choice)
        self._selection_bar.hide()
        layout.addWidget(self._selection_bar)

        self._select_btn = _HeaderIconButton("select", "Selection", wide=True)
        self._select_btn.clicked.connect(self.select_mode_toggled)
        layout.addWidget(self._select_btn)

        self._options_btn = _HeaderIconButton("more", "More")
        self._options_btn.clicked.connect(self._emit_options)
        layout.addWidget(self._options_btn)

        self._apply_btn_styles({})

    def set_select_enabled(self, enabled: bool) -> None:
        """Show or hide the Select button (library / shelf / folder grids)."""
        self._select_btn.setVisible(enabled or not self._selection_bar.isHidden())

    def set_selection_mode(self, active: bool, chosen: bool = False, all_favorites: bool = False) -> None:
        """Toggle the header between normal chrome and batch-selection actions."""
        self._with_choice.setVisible(chosen)
        self._selection_bar.setVisible(active)
        searching = not self._search_box.isHidden()
        self._sort_btn.setVisible(not active and not searching)
        self._filter_btn.setVisible(not active and not searching)
        self._select_btn.setVisible(True)
        self._select_btn.setChecked(active)
        self._fav_btn._kind = "favorite_on" if all_favorites else "favorite"
        self._fav_btn.setToolTip("Remove from favorites" if all_favorites else "Favorite")
        self._fav_btn.update()

    def icon_buttons(self) -> list[_HeaderIconButton]:
        return [self._all_btn, self._none_btn, self._read_btn, self._unread_btn, self._fav_btn,
                self._hide_btn, self._select_btn, self._options_btn]

    def set_list_tools_visible(self, on: bool) -> None:
        """Filter and select mean nothing on the list of tags."""
        for btn in (self._sort_btn, self._filter_btn, self._select_btn):
            btn.setVisible(on)

    def set_custom_sort_menu_builder(self, builder) -> None:
        """BookshelfView supplies the Custom order submenu contents."""
        self._custom_sort_menu_builder = builder

    def set_custom_sort_label(self, label: str, active: bool) -> None:
        """Name the custom order in use on the button."""
        self._custom_sort_active = active
        self._name_sort(label if active and label else self._SORT_OPTIONS[self._sort_idx][0])

    def _name_sort(self, text: str) -> None:
        self._sort_btn.setText(text)
        self._sort_btn.updateGeometry()

    def _show_sort_menu(self) -> None:
        menu = themes.make_menu(self)
        for idx, (label, _, _) in enumerate(self._SORT_OPTIONS):
            action = QAction(label, menu)
            action.triggered.connect(lambda checked, i=idx: self._select_sort(i))
            menu.addAction(action)
        if self._custom_sort_menu_builder is not None:
            custom_menu = menu.addMenu("Custom order")
            self._custom_sort_menu_builder(custom_menu)
        menu.drop_from(self._sort_btn)

    def _select_sort(self, idx: int):
        self._custom_sort_active = False
        self._sort_idx = idx
        label, sort_by, order = self._SORT_OPTIONS[idx]
        self._name_sort(label)
        self.sort_changed.emit(sort_by, order)

    def set_sort_index(self, idx: int):
        self._custom_sort_active = False
        self._sort_idx = idx
        self._name_sort(self._SORT_OPTIONS[idx][0])

    def _show_filter_menu(self):
        menu = themes.make_menu(self)
        for idx, (label, _) in enumerate(self._FILTER_OPTIONS):
            action = QAction(label, menu)
            action.triggered.connect(lambda checked, i=idx: self._select_filter(i))
            menu.addAction(action)
        menu.drop_from(self._filter_btn)

    def _select_filter(self, idx: int):
        self._filter_idx = idx
        label, key = self._FILTER_OPTIONS[idx]
        self._filter_btn.setText(label)
        self._filter_btn.updateGeometry()
        self.filter_changed.emit(key)

    def _emit_options(self):
        self.options_menu_requested.emit()

    def current_filter_key(self) -> str:
        return self._FILTER_OPTIONS[self._filter_idx][1]

    def set_filter_key(self, key: str) -> None:
        for idx, (label, k) in enumerate(self._FILTER_OPTIONS):
            if k == key:
                self._filter_idx = idx
                self._filter_btn.setText(label)
                self._filter_btn.updateGeometry()
                break

    def set_back(self, on: bool) -> None:
        self.has_back = on
        self._place_back()

    def put_back_outside(self, outside: bool) -> None:
        self._back_outside = outside
        self._place_back()

    def _place_back(self) -> None:
        here = self.has_back and not self._back_outside
        self._back_btn.setVisible(here)
        self._title.setContentsMargins(4 if here else 24, 0, 0, 0)
        self.back_changed.emit()

    # The title just reflects the current view; sort + filter are always available.
    def set_folder_mode(self):
        self._title.setText("Library")
        self.set_back(False)

    def set_comic_mode(self, folder_name: str):
        self._title.setText(folder_name)
        self.set_back(True)

    def set_shelf_mode(self, shelf_name: str):
        self._title.setText(shelf_name)
        self.set_back(True)

    def set_search(self, text: str) -> None:
        """While a search is shown its words are in a box in place of the title."""
        on = bool(text)
        if on:
            self._search_box.setText(text)
            self.set_back(True)
        self._title.setVisible(not on)
        self._search_box.setVisible(on)
        self._search_room.setVisible(on)

    def _apply_btn_styles(self, c: dict) -> None:
        color = c.get("text", "#ffffff")
        for btn in (*self.icon_buttons(), self._back_btn):
            btn.set_colors(color, color)
        self._search_box.look()

    def apply_theme(self, c: dict):
        self.setStyleSheet(
            f"#HeaderBar {{ background: {_hex_to_rgba(c['header_bg'], 190)}; border: none; }}"
        )
        self._title.set_color(c["text"])
        self._apply_btn_styles(c)


class FoldersPage(QWidget):
    """The folders the comics come from: add one, or take one out."""

    add_requested = pyqtSignal()
    remove_requested = pyqtSignal(str)

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        _transparent(self)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        add = QPushButton("Add a folder")
        add.setFont(themes.ui_font(14))
        add.setFixedHeight(32)
        add.clicked.connect(self.add_requested)
        column.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        column.addSpacing(16)
        folders = library.get_source_folders()
        if not folders:
            empty = QLabel("No folders yet. Dokusha shows the comics in the folders you add here.")
            empty.setFont(themes.ui_font(14))
            empty.setStyleSheet(f"color: {_STATUS_FG.name()}; background: transparent;")
            column.addWidget(empty)
        for path in folders:
            column.addWidget(self._row(path))
        column.addStretch(1)

    def _row(self, path: str) -> QWidget:
        row = QWidget()
        row.setObjectName("FolderRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row.setStyleSheet("#FolderRow { background: rgba(128, 128, 128, 26); }")
        row.setFixedHeight(64)
        line = QHBoxLayout(row)
        line.setContentsMargins(16, 0, 0, 0)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        for text, size, color in ((Path(path).name or path, 14, _TITLE_FG), (path, 12, _STATUS_FG)):
            label = QLabel(text)
            label.setFont(themes.ui_font(size))
            label.setStyleSheet(f"color: {color.name()}; background: transparent;")
            words.addWidget(label)
        words.addStretch(1)
        line.addLayout(words, 1)
        remove = _HeaderIconButton("close", "Take this folder out of the library")
        remove.set_colors(_TITLE_FG.name())
        remove.setFixedSize(48, 64)
        remove.clicked.connect(lambda: self.remove_requested.emit(path))
        line.addWidget(remove)
        return row


class BookshelfView(QWidget):
    comic_opened = pyqtSignal(str)
    bookmark_opened = pyqtSignal(str, int)
    folder_entered = pyqtSignal(bool)
    shelf_changed = pyqtSignal()            # emitted when shelf membership changes
    folder_rescan_requested = pyqtSignal(str)  # folder_path
    comics_delete_requested = pyqtSignal(list)  # comic ids — close reader before delete
    sidebar_toggle_requested = pyqtSignal()    # hamburger — expand/collapse sidebar
    add_folder_requested = pyqtSignal()
    remove_folder_requested = pyqtSignal(str)  # a folder that was added
    rescan_all_requested = pyqtSignal()        # 3-dot menu — refresh whole library
    export_shelf_requested = pyqtSignal(int, str)  # shelf_id, shelf_name

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self._library = library
        self._current_folder: str | None = None
        self._current_shelf_id: int | None = None
        self._current_shelf_name: str = ""
        self._show_hidden_mode: bool = False
        self._currently_reading_mode: bool = False
        self._bookmarks_mode: bool = False
        self._tags_mode: bool = False
        self._page: str = ""  # a page of its own in place of the covers, see helper_pages.PAGES
        self._active_tags: list[str] = []  # comics must have all of these
        self._found: tuple[str, list[int], tuple] = ("", [], ())  # name, comics and the sort they came with
        self.open_a_file = None  # callable(), set by the main window
        self.fill_more_menu = None  # callable(menu), set by the main window
        self._status_filter: str = ""   # '' | favorite | recently_read | recently_added | unread | finished
        self._last_n_cols = 0
        self._top_row_color = QColor("#171212")

        self._selected_ids: set[int] = set()
        self._fresh_shelves: set[int] = set()    # made since Dokusha was opened
        self._selected_folder_paths: set[str] = set()
        self._selected_shelf_ids: set[int] = set()
        self._selection_mode: bool = False
        self._comic_tiles: dict[int, ComicTile] = {}
        self._folder_tiles: dict[str, FolderTile] = {}
        self._shelf_tiles: dict[int, ShelfTile] = {}
        self._folder_comic_ids: list[int] = []
        self._grid_item_keys: list[str] = []

        # Async cover loading — tiles render placeholders, covers fill in off-thread.
        self._tiles: dict[int, _Tile] = {}  # place in the page -> its tile, for those that have one
        self._tile_box: QWidget | None = None       # as high as all rows, holds the tiles near the view
        self._grid_items: list = []         # what the page shows
        self._grid_widget: QWidget | None = None
        self._reflow_anims: list[QPropertyAnimation] = []
        self._cover_loader: _CoverLoader | None = None
        self._cover_gen: int = 0
        self._batch_thread: QThread | None = None
        self._batch_worker: BatchWorker | None = None
        self._batch_progress: QProgressDialog | None = None

        self._sort_by = "title"
        self._sort_order = "asc"
        self._active_display_order_id: int | None = None
        self._order_editing = False
        self._edit_order_id: int | None = None
        self._draft_order_keys: list[str] | None = None
        self._last_order_scope: str | None = None
        self._search_query = ""
        self._in_search = False
        self._pre_search_folder: str | None = None
        self._pre_search_shelf_id: int | None = None
        self._pre_search_shelf_name: str = ""

        self.setAutoFillBackground(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Solid chrome row — same colour as the sidebar rail — so tile_bg / background
        # art never tints the library header (that caused the seam mismatch).
        self._header_chrome = QWidget()
        self._header_chrome.setObjectName("HeaderChrome")
        self._header_chrome.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._header_chrome.setFixedHeight(_HeaderBackButton.HEIGHT)
        chrome_layout = QHBoxLayout(self._header_chrome)
        chrome_layout.setContentsMargins(0, 0, 0, 0)
        chrome_layout.setSpacing(0)

        self._header = _HeaderBar()
        self._header.back_clicked.connect(self._on_back_clicked)
        self._header.sort_changed.connect(self._on_sort_changed)
        self._header.filter_changed.connect(self._on_filter_changed)
        self._header.options_menu_requested.connect(self._on_options_menu)
        self._header.select_mode_toggled.connect(self._toggle_selection_mode)
        self._header.select_all_requested.connect(self._select_all)
        self._header.batch_favorite_requested.connect(self._batch_favorite)
        self._header.batch_status_requested.connect(self._batch_status)
        self._header.batch_hide_requested.connect(self._batch_hide)
        self._header.search_requested.connect(self.search)
        self._header.set_custom_sort_menu_builder(self._populate_custom_sort_menu)
        self._header.customContextMenuRequested.connect(self._on_header_folder_menu)
        chrome_layout.addWidget(self._header)
        root.addWidget(self._header_chrome)


        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setAutoFillBackground(False)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Transparent so the global background (and the view's tile_bg) shows through.
        self._scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self._scroll.viewport().setAutoFillBackground(False)
        # Re-fit the background whenever the viewport resizes — this also catches
        # the scrollbar appearing/disappearing, which doesn't resize the view itself.
        self._scroll.viewport().installEventFilter(self)
        self._cover_timer = QTimer(self)
        self._cover_timer.setSingleShot(True)
        self._cover_timer.setInterval(30)
        self._cover_timer.timeout.connect(self._load_visible_covers)
        self._covers_asked = set()
        self._scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self._scroll.verticalScrollBar().rangeChanged.connect(self._ask_for_covers)
        self._wheel = SmoothWheelScroller(self._scroll)
        self._scroll_line = OverlayScrollBar(self._scroll)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._scroll.installEventFilter(self)
        self._focus_at = 0              # tile the keyboard is on
        self._focus_shown = False       # only after a key, not after a click
        self._focus_frame = _FocusFrame()
        self._scroll.viewport().setAcceptDrops(True)
        root.addWidget(self._scroll)

        self.helper = Helper(library, self)
        self._tabs: QWidget | None = None  # these two are made the first time they are needed
        self._desk: QStackedWidget | None = None
        self._desk_pages: dict[str, QWidget] = {}

        self.translator = Translator(library, self)
        self.translator.library_changed.connect(self._after_translation)
        self.translator.changed.connect(self._grid_statuses)
        self._translate_bar = TranslateBar(self.translator)
        self._translate_bar.read_requested.connect(self.comic_opened)
        self._translate_bar.drop_requested.connect(self._drop_originals)
        self._translate_bar.queue_requested.connect(self.show_translations)
        root.addWidget(self._translate_bar)

        # Fixed background image — content area only (never under the header row).
        self._random_backdrop: str | None = None     # behind the pages that are not a folder
        self._no_picture: set[str] = set()           # files that gave no backdrop
        self._folder_backdrop: str | None = None     # the comic or image a folder shows
        self._bg_key: tuple | None = None
        self._bg_loader: _BackdropLoader | None = None
        self._bg_spec: dict | None = None  # v2 source spec — rendered at display resolution
        self._bg_want: tuple | None = None
        self._bg_other: _BackdropLoader | None = None      # for Settings
        self._bg_label = _Backdrop(self)
        self._bg_label.hide()
        self._bg_come = QTimer(self, singleShot=True)
        self._bg_come.timeout.connect(self._picture_in)

        self._nav_overlay = QLabel(self._scroll)
        self._nav_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._nav_overlay.hide()
        self._nav_opacity = QGraphicsOpacityEffect(self._nav_overlay)
        self._nav_overlay.setGraphicsEffect(self._nav_opacity)
        self._nav_anim = QPropertyAnimation(self._nav_opacity, b"opacity", self)
        self._nav_anim.setDuration(300)
        self._nav_anim.setStartValue(1.0)
        self._nav_anim.setEndValue(0.0)
        self._nav_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._nav_anim.finished.connect(self._nav_overlay.hide)
        self._scroll_to: int | None = None      # goal while the new page gets its height
        self._scroll_kept = QTimer(self, singleShot=True, interval=300)
        self._scroll_kept.timeout.connect(lambda: setattr(self, "_scroll_to", None))
        self._scroll.verticalScrollBar().rangeChanged.connect(self._keep_scroll_place)
        self._scrolled: dict = {}       # page -> how far it was scrolled when it was left
        self._shown_place: tuple | None = None
        self._page_back = False
        self._page_gone = False         # the old page was taken away already
        self.from_rail = False          # set while the rail changes the page
        self._page_y = 0                # how far below its place the page is while coming in
        self._page_at = 0.0             # when the page on screen came in
        self._going_back = False
        self._page_wait = QTimer(self, singleShot=True)
        self._page_wait.setTimerType(Qt.TimerType.PreciseTimer)
        self._page_wait.timeout.connect(self._page_in)
        self._page_anim = QVariantAnimation(self)
        self._page_anim.setEasingCurve(motion.settle())
        self._page_anim.setEndValue(0.0)
        self._page_anim.valueChanged.connect(lambda v: self._set_page_y(round(v or 0)))

        self._grid_widget = QWidget()
        _transparent(self._grid_widget)
        self._scroll.setWidget(self._grid_widget)
        self._bg_label.lower()

        self._migrate_background_cover_paths()
        self._maybe_migrate_background_storage()
        self._migrate_all_background_entries()
        # Defer first paint — grab() during __init__ (before the event loop runs) can
        # stall the Dock bounce on macOS when launched as Dokusha.app.
        self.first_show = QTimer(self, singleShot=True, interval=0)
        self.first_show.timeout.connect(self._show_folders)
        self.first_show.start()
        self.shelf_changed.connect(self._on_shelf_membership_changed)

    def _on_shelf_membership_changed(self) -> None:
        # Refresh on any filing change: a comic added to a shelf must vanish
        # from the home grid / its home folder, and a removal must reappear.
        self._nav_transition(self._repopulate)

    def hide_covers(self, on: bool) -> None:
        self._set_page_y(self._scroll.viewport().height() if on else 0)

    def refresh(self):
        """Reload from library — call after scanning or returning from reader."""
        self._last_n_cols = 0
        self._repopulate()

    def _on_back_clicked(self):
        self._going_back = True
        try:
            self._go_back()
        finally:
            self._going_back = False

    def _go_back(self):
        if self._search_query:
            self.clear_search()
            return
        if self._tags_mode and self._active_tags:
            self.show_tags()
            return
        if self._page == "found":
            self.show_page(self._found_from)
            return
        if self._current_shelf_id is not None and self._current_folder is not None:
            # A shelf that skipped its one-folder grid goes straight back home.
            if self._sole_shelf_folder(self._current_shelf_id) != self._current_folder:
                self._show_shelf_folders()
                return
        self._search_query = ""
        self._in_search = False
        self._pre_search_folder = None
        self._pre_search_shelf_id = None
        self._pre_search_shelf_name = ""
        folder = self._current_folder
        up = self._library.parent_in_tree(folder) if folder is not None and self._current_shelf_id is None else None
        if up is not None:
            self._show_comics(up)
        else:
            self._show_folders()

    # ----- Search (driven from the sidebar) -----

    def search(self, text: str) -> None:
        """Look through the library and show what is found as a page of its own."""
        query = text.strip()
        if not query:
            return
        if not self._in_search:
            self._in_search = True
            self._pre_search_folder = self._current_folder
            self._pre_search_shelf_id = self._current_shelf_id
            self._pre_search_shelf_name = self._current_shelf_name
        self._search_query = query
        self._nav_transition(self._apply_search)

    def clear_search(self) -> None:
        """Close search and return to the view that was active before searching."""
        self._search_query = ""
        if self._in_search:
            self._apply_search()

    def _leave_search(self) -> None:
        self._search_query = ""
        self._in_search = False

    def _apply_search(self):
        if self._search_query:
            # A search always goes through the whole library, wherever it began.
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._show_hidden_mode = False
            if self._selection_mode:
                self._exit_selection_mode()
            self._repopulate()
            self.folder_entered.emit(False)
            self._header._search_box.setFocus()
        else:
            self._in_search = False
            folder = self._pre_search_folder
            shelf_id = self._pre_search_shelf_id
            shelf_name = self._pre_search_shelf_name
            self._pre_search_folder = None
            self._pre_search_shelf_id = None
            self._pre_search_shelf_name = ""
            if folder is not None:
                self._show_comics(folder)
            elif shelf_id is not None:
                self.show_shelf(shelf_id, shelf_name)
            else:
                self._show_folders()

    def _open_folder_from_search(self, folder_path: str):
        self._search_query = ""
        self._in_search = False
        self._pre_search_folder = None
        self._show_comics(folder_path)

    def _on_sort_changed(self, sort_by: str, order: str):
        if self._order_editing and sort_by != "custom":
            self._cancel_order_edit(silent=True, repopulate=False)
        self._sort_by = sort_by
        self._sort_order = order
        if sort_by != "custom":
            self._active_display_order_id = None
        self._persist_sort()
        self._sync_custom_sort_header()
        self._nav_transition(self._repopulate)

    def _on_filter_changed(self, key: str):
        self._status_filter = key
        self._nav_transition(self._repopulate)

    def _on_options_menu(self):
        """The "…" menu: the entries of Cover, then our own."""
        menu = themes.make_menu(self)
        is_home = (
            not self._show_hidden_mode
            and not self._currently_reading_mode
            and not self._bookmarks_mode
            and not self._tags_mode
            and not self._page
            and not self._search_query
            and self._current_shelf_id is None and self._current_folder is None
        )
        if self.open_a_file is not None:
            menu.addAction("Open a standalone file").triggered.connect(lambda: self.open_a_file())
        if self._current_folder is not None:
            folder = self._current_folder
            menu.addAction("Refresh this folder").triggered.connect(
                lambda: self.folder_rescan_requested.emit(folder)
            )
        else:
            menu.addAction("Refresh library").triggered.connect(
                self.rescan_all_requested.emit
            )
        if self._scope_has_own_background():
            menu.addAction("Unset background").triggered.connect(lambda: self._clear_background())
        if self._current_folder is not None:
            menu.addAction("Open the folder in Finder" if sys.platform == "darwin"
                           else "Open the folder in Explorer").triggered.connect(
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
        if is_home:
            menu.addAction("New bookshelf…").triggered.connect(self._create_shelf)
        if self._selection_mode and self._has_any_selection():
            menu.addAction("Tags…").triggered.connect(self._batch_add_tags)
            if shelves := list(self._selected_shelf_ids):
                self._add_series_entries(menu, sorted(self._known_folder_paths(shelves)), shelves)
            elif self._selected_folder_paths:
                self._add_series_entries(menu, sorted(self._selected_folder_paths))
        menu.addAction("Hidden comics").triggered.connect(self.show_hidden)
        if self.fill_more_menu is not None:
            self.fill_more_menu(menu)
        apron = _MoreApron(self, self._header)
        menu.drop_from(self._header._options_btn, gap=_MoreApron.MORE, to_the_right=True)
        apron.hide()
        apron.deleteLater()

    # ----- Bookshelf tile helpers -----

    def _shelf_tile_cover(self, shelf: Shelf, comics: list[Comic]) -> str | None:
        """The image a shelf tile shows: custom cover, else background source, else first comic cover."""
        from thumbnails import shelf_cover_path_for
        custom = shelf_cover_path_for(shelf.id)
        if custom.exists():
            return str(custom)
        spec = self._read_background_spec_for_parts(["shelf", shelf.id])
        if spec:
            cid = spec.get("comic_id")
            if cid is not None:
                c = self._library.get_comic_by_id(cid)
                if c and c.cover_path and Path(c.cover_path).exists():
                    return c.cover_path
            path = spec.get("path")
            if path and Path(path).exists():
                return path
        for c in comics:
            if c.cover_path and Path(c.cover_path).exists():
                return c.cover_path
        return None

    def _file_comic_into_shelf(self, comic_id: int, shelf_id: int) -> None:
        self._library.add_comic_to_shelf(comic_id, shelf_id)
        comic = self._library.get_comic_by_id(comic_id)
        shelf = next((s for s in self._library.get_shelves() if s.id == shelf_id), None)
        if comic and shelf:
            self.window().statusBar().showMessage(
                f"Filed “{comic_name(comic)}” into “{shelf.name}”",
                3500,
            )
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()

    def _on_shelf_context_menu(self, shelf_id: int, gx: int, gy: int) -> None:
        if (
            self._selection_mode
            and shelf_id in self._selected_shelf_ids
        ):
            self._show_multi_shelf_series_menu(list(self._selected_shelf_ids), gx, gy)
            return
        shelf = next((s for s in self._library.get_shelves() if s.id == shelf_id), None)
        if shelf is None:
            return
        menu = themes.TileMenu(parent=self)
        menu.addAction("Rename bookshelf…").triggered.connect(
            lambda: self._rename_shelf(shelf_id, shelf.name)
        )
        menu.addSeparator()
        menu.addAction("Choose cover image…").triggered.connect(
            lambda: self._set_shelf_cover_from_image(shelf_id)
        )
        from thumbnails import shelf_cover_path_for
        if shelf_cover_path_for(shelf_id).exists():
            menu.addAction("Clear cover image").triggered.connect(
                lambda: self._clear_shelf_cover(shelf_id)
            )
        shelf_comics = self._library.get_comics_in_shelf(shelf_id)
        cover_path = self._shelf_tile_cover(shelf, shelf_comics)
        if cover_path:
            menu.addAction("Set as Library background").triggered.connect(
                lambda checked=False, c=cover_path: self._set_background(c, ["library"])
            )
        menu.addSeparator()
        menu.addAction("Delete bookshelf").triggered.connect(
            lambda: self._delete_shelf(shelf_id, shelf.name)
        )
        menu.pop_up(gx, gy)

    def _create_shelf(self) -> None:
        name, ok = QInputDialog.getText(self, "New Bookshelf", "Bookshelf name:")
        if ok and name.strip():
            self._fresh_shelves.add(self._library.create_shelf(name.strip()))
            self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    def _rename_shelf(self, shelf_id: int, current_name: str) -> None:
        name, ok = QInputDialog.getText(
            self, "Rename Bookshelf", "New name:", text=current_name
        )
        if ok and name.strip():
            self._library.rename_shelf(shelf_id, name.strip())
            self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    def _delete_shelf(self, shelf_id: int, name: str) -> None:
        reply = QMessageBox.question(
            self, "Delete Bookshelf",
            f"Delete the bookshelf “{name}”?\n\n"
            "The comics on it are NOT deleted — they return to the home grid as "
            "unsorted comics.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._library.delete_shelf(shelf_id)
            if self._current_shelf_id == shelf_id:
                self._show_folders()
            else:
                self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    # ----- Read-status filter (applies on the home grid and inside shelves) -----

    def _sort_tile_items(self, items: list) -> list:
        """Sort shelf or folder tiles by the current sort setting.

        Tile items only have a name, so date-based sorts fall back to A–Z.
        """
        reverse = self._sort_by == "title" and self._sort_order == "desc"
        return sorted(items, key=lambda x: natural_key(x.name or ""), reverse=reverse)

    def _passes_filter(self, comic: Comic) -> bool:
        f = self._status_filter
        if not f:
            return True
        if f == "unread":
            return comic.read_status == "unread"
        if f == "in_progress":
            return comic.read_status == "in_progress"
        if f == "finished":
            return comic.read_status == "read"
        if f == "recently_read":
            return comic.read_status in ("in_progress", "read") and bool(comic.last_read)
        if f == "recently_added":
            if not comic.date_added:
                return False
            try:
                added = datetime.fromisoformat(comic.date_added.replace("Z", "+00:00"))
                cutoff = datetime.now(timezone.utc) - timedelta(days=30)
                return added >= cutoff
            except Exception:
                return False
        if f == "favorite":
            return comic.favorite
        return True

    def _filter_comics(self, comics: list[Comic]) -> list[Comic]:
        if not self._status_filter:
            return comics
        return [c for c in comics if isinstance(c, Folder) or self._passes_filter(c)]

    def _shelf_matches_filter(self, shelf_id: int) -> bool:
        """True when a shelf has at least one comic passing the current filter."""
        if not self._status_filter:
            return True
        for c in self._library.get_comics_in_shelf(shelf_id):
            if self._passes_filter(c):
                return True
        return False

    def _home_folder_items(self) -> list[Folder]:
        """Folder tiles for the Library page: the topmost folders that hold comics
        not yet filed onto any manual shelf, themselves or further down."""
        return self._subfolders(None)

    def _subfolders(self, folder_path: str | None) -> list[Folder]:
        folders = self._library.get_subfolders(folder_path)
        if not self._status_filter:
            return folders
        passing = self._filter_comics(self._library.get_unsorted_comics())
        keep = {f.path for f in self._library.get_subfolders(folder_path, passing)}
        return [f for f in folders if f.path in keep]

    def _with_folders(self, folders: list[Folder], comics: list[Comic]) -> list:
        """Folders and comics of one page together: in one order as in Cover, or
        the folders first if Settings says so."""
        folders = self._sort_tile_items(folders)
        if prefs.get_bool(prefs.FOLDERS_FIRST) or self._sort_by != "title" or not folders:
            return folders + comics
        return sorted(folders + comics, reverse=self._sort_order == "desc",
                      key=lambda x: natural_key(x.name if isinstance(x, Folder) else comic_name(x)))

    def _home_items(self, shelves: list[Shelf]) -> list:
        """The Library page: the bookshelves, then the folders and the comics that
        lie loose beside them, as they are on the disk. An empty bookshelf is
        shown only until Dokusha closes, if it was made just now (it comes last)."""
        home = self._library.home_folder()
        loose = [] if home is None else self._filter_comics(
            self._library.get_unsorted_comics_in_folder(home, sort_by=self._sort_by, order=self._sort_order))
        filled = [s for s in shelves if self._library.get_comics_in_shelf(s.id)]
        fresh = [s for s in shelves if s.id in self._fresh_shelves and s not in filled]
        items = (self._sort_tile_items(filled) + self._with_folders(self._home_folder_items(), loose)
                 + self._sort_tile_items(fresh))
        return self._apply_custom_sort_items(items) if self._sort_by == "custom" else items

    def _folder_sort_settings_key(self, folder_path: str) -> str:
        return f"folder_sort/{folder_path}"

    _GLOBAL_SORT_KEY = "sort/last"
    _ACTIVE_ORDER_KEY_PREFIX = "display_order/active/"

    def _active_order_settings_key(self, scope: str) -> str:
        return f"{self._ACTIVE_ORDER_KEY_PREFIX}{scope}"

    def _load_active_display_order_id(self, scope: str) -> int | None:
        val = app_settings().value(self._active_order_settings_key(scope))
        if val is None or val == "":
            return None
        try:
            order_id = int(val)
        except (TypeError, ValueError):
            return None
        order = self._library.get_display_order(order_id)
        if order is None or order.scope_key != scope:
            return None
        return order_id

    def _save_active_display_order_id(self, scope: str, order_id: int | None) -> None:
        key = self._active_order_settings_key(scope)
        if order_id is None:
            app_settings().remove(key)
        else:
            app_settings().setValue(key, order_id)

    def _resolve_active_display_order(self) -> DisplayOrder | None:
        scope = self._display_order_scope()
        if not scope:
            return None
        if self._active_display_order_id is not None:
            order = self._library.get_display_order(self._active_display_order_id)
            if order is not None and order.scope_key == scope:
                return order
        stored_id = self._load_active_display_order_id(scope)
        if stored_id is not None:
            order = self._library.get_display_order(stored_id)
            if order is not None:
                self._active_display_order_id = order.id
                return order
        return None

    def _is_editing_order(self) -> bool:
        return self._order_editing

    def _sync_custom_sort_header(self) -> None:
        if self._order_editing:
            if self._edit_order_id is not None:
                order = self._library.get_display_order(self._edit_order_id)
                name = order.name if order else "Order"
                label = f"Editing: {name}"
            else:
                label = "Creating order…"
            self._header.set_custom_sort_label(label, active=True)
            return
        if self._sort_by != "custom":
            self._header.set_custom_sort_label("", active=False)
            return
        order = self._resolve_active_display_order()
        if order is None:
            self._header.set_custom_sort_label("Custom order", active=True)
            return
        self._header.set_custom_sort_label(order.name, active=True)

    def _populate_custom_sort_menu(self, menu) -> None:
        scope = self._display_order_scope()
        applied = self._resolve_active_display_order()
        applied_id = applied.id if applied else None
        orders = self._library.get_display_orders(scope)

        use_menu = menu.addMenu("Use order")
        if orders:
            for order in orders:
                action = QAction(themes.menu_text(order.name), use_menu)
                action.setCheckable(True)
                action.setChecked(
                    not self._order_editing
                    and self._sort_by == "custom"
                    and applied_id == order.id
                )
                action.triggered.connect(
                    lambda checked, oid=order.id: self._use_display_order(oid)
                )
                use_menu.addAction(action)
        else:
            empty = use_menu.addAction("No saved orders")
            empty.setEnabled(False)

        menu.addAction("Create order…").triggered.connect(self._start_create_order)

        edit_menu = menu.addMenu("Edit order")
        if orders:
            for order in orders:
                edit_menu.addAction(themes.menu_text(order.name)).triggered.connect(
                    lambda checked, oid=order.id: self._start_edit_order(oid)
                )
        else:
            empty = edit_menu.addAction("No saved orders")
            empty.setEnabled(False)

        if self._order_editing:
            menu.addSeparator()
            menu.addAction("Save order").triggered.connect(self._save_order_edit)
            menu.addAction("Cancel editing").triggered.connect(
                lambda: self._cancel_order_edit()
            )

    def _use_display_order(self, order_id: int) -> None:
        if self._order_editing:
            self._cancel_order_edit(silent=True, repopulate=False)
        scope = self._display_order_scope()
        order = self._library.get_display_order(order_id)
        if order is None or order.scope_key != scope:
            return
        self._active_display_order_id = order_id
        self._save_active_display_order_id(scope, order_id)
        self._apply_sort("custom", "asc")
        self._persist_sort()
        self._sync_custom_sort_header()
        self._nav_transition(self._repopulate)

    def _start_create_order(self) -> None:
        if self._order_editing:
            self._cancel_order_edit(silent=True, repopulate=False)
        keys = list(self._grid_item_keys)
        if not keys:
            keys = self._current_view_item_keys()
        self._order_editing = True
        self._edit_order_id = None
        self._draft_order_keys = keys
        self._apply_sort("custom", "asc")
        self._sync_custom_sort_header()
        self._nav_transition(self._repopulate)

    def _start_edit_order(self, order_id: int) -> None:
        scope = self._display_order_scope()
        order = self._library.get_display_order(order_id)
        if order is None or order.scope_key != scope:
            return
        if self._order_editing:
            self._cancel_order_edit(silent=True, repopulate=False)
        keys = self._library.get_display_order_keys(order_id)
        if not keys:
            keys = self._current_view_item_keys()
        self._order_editing = True
        self._edit_order_id = order_id
        self._draft_order_keys = keys
        self._apply_sort("custom", "asc")
        self._sync_custom_sort_header()
        self._nav_transition(self._repopulate)

    def _save_order_edit(self) -> None:
        if not self._order_editing or not self._draft_order_keys:
            return
        scope = self._display_order_scope()
        if self._edit_order_id is None:
            name, ok = QInputDialog.getText(
                self,
                "Save Order",
                "Name for this order:",
                QLineEdit.EchoMode.Normal,
                "",
            )
            if not ok or not name.strip():
                return
            try:
                order = self._library.create_display_order(
                    scope, name.strip(), self._draft_order_keys
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Save Order", str(exc))
                return
        else:
            try:
                self._library.set_display_order_keys(
                    self._edit_order_id, self._draft_order_keys
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Save Order", str(exc))
                return
            order = self._library.get_display_order(self._edit_order_id)
            if order is None:
                self._cancel_order_edit(silent=True)
                return
        self._order_editing = False
        self._edit_order_id = None
        self._draft_order_keys = None
        self._use_display_order(order.id)
        self.window().statusBar().showMessage(
            f"Saved order “{order.name}”",
            3500,
        )

    def _cancel_order_edit(self, silent: bool = False, repopulate: bool = True) -> None:
        if not self._order_editing:
            return
        self._order_editing = False
        self._edit_order_id = None
        self._draft_order_keys = None
        self._sync_custom_sort_header()
        if repopulate:
            self._nav_transition(self._repopulate)
        if not silent:
            self.window().statusBar().showMessage("Cancelled editing", 2500)

    def _view_sort_settings_key(self) -> str:
        return f"sort/{self._display_order_scope()}"

    def _restore_view_sort(self) -> None:
        """Apply this view's saved sort, else folder/global fallbacks."""
        valid = {(key, ord_) for _, key, ord_ in self._header._SORT_OPTIONS}
        # "Set chapter order" / series linking persist chapter/asc — not a dropdown option.
        valid.add(("chapter", "asc"))
        valid.add(("custom", "asc"))

        def _try(val) -> bool:
            if not isinstance(val, str) or "/" not in val:
                return False
            sort_by, order = val.split("/", 1)
            if (sort_by, order) in valid:
                self._apply_sort(sort_by, order)
                return True
            return False

        if _try(app_settings().value(self._view_sort_settings_key())):
            self._restore_active_display_order()
            return
        if self._current_folder:
            if _try(app_settings().value(self._folder_sort_settings_key(self._current_folder))):
                self._restore_active_display_order()
                return
        if _try(app_settings().value(self._GLOBAL_SORT_KEY)):
            self._restore_active_display_order()
            return
        self._sync_custom_sort_header()

    def _restore_active_display_order(self) -> None:
        if self._sort_by == "custom":
            scope = self._display_order_scope()
            self._active_display_order_id = self._load_active_display_order_id(scope)
        self._sync_custom_sort_header()

    def _restore_folder_sort(self, folder_path: str) -> None:
        """Legacy wrapper — folder drill-down restores sort for the current view."""
        self._restore_view_sort()

    def _save_folder_sort(self, folder_path: str) -> None:
        app_settings().setValue(
            self._folder_sort_settings_key(folder_path),
            f"{self._sort_by}/{self._sort_order}",
        )

    def _persist_sort(self) -> None:
        """Remember the chosen sort for this view, globally, and per-folder."""
        val = f"{self._sort_by}/{self._sort_order}"
        app_settings().setValue(self._view_sort_settings_key(), val)
        app_settings().setValue(self._GLOBAL_SORT_KEY, val)
        if self._current_folder and not self._show_hidden_mode:
            self._save_folder_sort(self._current_folder)

    def _place(self) -> tuple:
        return (self._display_order_scope(), tuple(self._active_tags) if self._tags_mode else ())

    def _nav_transition(self, switch_fn):
        """Run switch_fn, then change pages like Cover: the old one stays a moment,
        is gone at once, and the new one comes up from below. A page that only
        changed in itself, say in its order, fades over."""
        started = time.perf_counter()
        vp = self._scroll.viewport()
        can_animate = self._scroll.isVisible() and vp.width() > 0 and vp.height() > 0
        self._page_wait.stop()
        self._page_anim.stop()
        self._set_page_y(0)
        self._nav_anim.stop()
        self._nav_overlay.hide()
        grab = self._scroll.grab() if can_animate else None
        before = self._shown_place
        self._wheel.stop()
        self._scrolled[self._place()] = self._scroll.verticalScrollBar().value()
        switch_fn()
        moved = self._shown_place = self._place()
        moved = moved != before
        if moved:
            self._random_backdrop = self._pick_folder(self._random_backdrop)
            self._bg_label.leave()
            self._bg_come.start(motion.PAGE_FADE_MS)
        self._switch_background()
        if moved:
            # Back at the place in the page where it was left, as in Cover.
            self._scroll_to = self._scrolled.pop(self._shown_place, 0) if self._going_back else 0
            self._keep_scroll_place()
            self._scroll_kept.start()
            self._page_at = started
            self._focus_at, self._focus_shown = 0, False
        if grab is None or grab.isNull():
            return
        self._nav_overlay.setPixmap(grab)
        self._nav_overlay.setGeometry(0, 0, vp.width(), vp.height())
        self._nav_overlay.show()
        self._nav_overlay.raise_()
        self._nav_opacity.setOpacity(1.0)
        if not moved:
            self._nav_anim.start()
            return
        leave, empty = ((motion.RAIL_LEAVE_MS, motion.RAIL_EMPTY_MS) if self.from_rail
                        else (motion.PAGE_LEAVE_MS, motion.PAGE_EMPTY_MS))
        self._bg_come.start(leave + empty + (motion.PAGE_BACK_MS if self._going_back else motion.PAGE_IN_MS))
        self._page_gone = False
        self._come_in(started + (leave + empty) / 1000, self._going_back)
        self._page_wait.start(max(0, round((started + leave / 1000 - time.perf_counter()) * 1000)))

    def _keep_scroll_place(self, *_) -> None:
        if self._scroll_to is not None:
            self._scroll.verticalScrollBar().setValue(self._scroll_to)

    def _come_in(self, at: float, back: bool) -> None:
        self._page_at, self._page_back = at, back
        self._set_page_y(self._scroll.viewport().height())      # out of sight until its turn

    def come_back(self, at: float) -> None:
        """Back from a comic: the page comes in at the time *at*."""
        self._page_anim.stop()
        self._page_gone = True
        self._come_in(at, back=True)
        self._page_wait.start(max(0, round((at - time.perf_counter()) * 1000)))

    def _page_in(self) -> None:
        if not self._page_gone:
            self._page_gone = True
            self._nav_overlay.hide()
            self._nav_overlay.setPixmap(QPixmap())
            self._page_wait.start(max(0, round((self._page_at - time.perf_counter()) * 1000)))
            return
        way = motion.PAGE_BACK_WAY if self._page_back else motion.PAGE_IN_WAY
        self._page_anim.setDuration(motion.PAGE_BACK_MS if self._page_back else motion.PAGE_IN_MS)
        self._page_anim.setStartValue(float(way))
        self._set_page_y(way)
        self._page_anim.start()

    def _picture_in(self) -> None:
        """The page should be there now. A slow one is waited for."""
        if self._page_wait.isActive() or self._page_anim.state() == QVariantAnimation.State.Running:
            self._bg_come.start(20)
        else:
            self._bg_label.arrive()

    def _set_page_y(self, y: int) -> None:
        self._page_y = y
        self._hold_page()

    def _hold_page(self) -> None:
        """The scroll area puts the page back in its place on every layout."""
        grid = self._scroll.widget()
        if grid is not None:
            y = self._page_y - self._scroll.verticalScrollBar().value()
            if grid.y() != y:
                grid.move(grid.x(), y)

    def go_to_root(self):
        self._search_query = ""
        self._in_search = False
        self._pre_search_folder = None
        self._pre_search_shelf_id = None
        self._pre_search_shelf_name = ""
        self._show_folders()

    def apply_theme(self, c: dict):
        global _BG, _COVER_BG, _TITLE_FG, _STATUS_FG, _HOVER_OVERLAY, _HOVER_OUTLINE
        global _PROGRESS_TRACK, _PROGRESS_FILL, _PLACEHOLDER_FG
        _BG = QColor(c["tile_bg"])
        _COVER_BG = QColor(c["cover_bg"])
        _TITLE_FG = QColor(c["text"])
        _STATUS_FG = QColor(c["text_secondary"])
        r, g, b, a = c["hover_overlay"]
        _HOVER_OVERLAY = QColor(r, g, b, a)
        _HOVER_OUTLINE = QColor(c["text"])
        _PROGRESS_TRACK = QColor(c["progress_track"])
        _PROGRESS_FILL = QColor(c["progress_fill"])
        _PLACEHOLDER_FG = QColor(c["placeholder_fg"])
        self._scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self._header.apply_theme(c)
        self._header_chrome.setStyleSheet(
            "#HeaderChrome { background: transparent; border: none; }"
        )
        self._top_row_color = QColor(c["sidebar_bg"])
        self._translate_bar.apply_theme()
        for page in self._desk_pages.values():  # made again in the new colours
            page.deleteLater()
        again, self._desk_pages = self._page in self._desk_pages, {}
        self.update()
        self._apply_background()
        self.refresh()
        if again:
            self._desk_pages[self._page].enter()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), _BG)
        p.end()

    def _show_folders(self):
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._header.set_folder_mode()
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def _show_comics(self, folder_path: str):
        def do():
            self._library.went_into(folder_path)
            self._current_folder = folder_path
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_comic_mode(folder_name(folder_path))
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(True)
        self._nav_transition(do)

    def _sole_shelf_folder(self, shelf_id: int) -> str | None:
        """The shelf's only folder when the skip-single-folder pref is on, else None."""
        if not prefs.get_bool(prefs.SKIP_SINGLE_FOLDER):
            return None
        folders = self._library.get_shelf_folders(shelf_id)
        return folders[0].path if len(folders) == 1 else None

    def show_shelf(self, shelf_id: int, shelf_name: str):
        def do():
            sole_folder = self._sole_shelf_folder(shelf_id)
            self._current_folder = sole_folder
            self._current_shelf_id = shelf_id
            self._current_shelf_name = shelf_name
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            if sole_folder is not None:
                self._header.set_comic_mode(shelf_name)
            else:
                self._header.set_shelf_mode(shelf_name)
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(sole_folder is not None)
        self._nav_transition(do)

    def _show_shelf_folders(self):
        """Return to the shelf's folder-tile grid from a folder drill-down."""
        def do():
            self._current_folder = None
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._header.set_shelf_mode(self._current_shelf_name)
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def _show_shelf_folder(self, folder_path: str):
        """Drill into a specific folder's comics within the current shelf."""
        def do():
            self._current_folder = folder_path
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_comic_mode(folder_name(folder_path))
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(True)
        self._nav_transition(do)

    def show_hidden(self):
        """Show the Hidden view — comics removed from the library, for restoring."""
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = True
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_shelf_mode("Hidden")
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def show_currently_reading(self):
        """Show in-progress comics — backs the sidebar 'Currently Reading' icon."""
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = False
            self._currently_reading_mode = True
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_shelf_mode("Currently reading")
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def show_bookmarks(self):
        """Show every bookmarked page across the library."""
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = True
            self._tags_mode = False
            self._page = ""
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_shelf_mode("Bookmarks")
            self._restore_view_sort()
            self._last_n_cols = 0
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def _clear_selection(self):
        old_comics = set(self._selected_ids)
        self._selected_ids.clear()
        self._selected_folder_paths.clear()
        self._selected_shelf_ids.clear()
        for cid in old_comics:
            if cid in self._comic_tiles:
                self._comic_tiles[cid].set_selected(False)
                self._comic_tiles[cid].update()
        for path, tile in self._folder_tiles.items():
            tile.set_selected(False)
            tile.update()
        for sid, tile in self._shelf_tiles.items():
            tile.set_selected(False)
            tile.update()
        self._sync_selection_header()

    def show_tags(self, tags: list[str] | None = None):
        """The list of all tags, or the comics that have every given tag."""
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = True
            self._page = ""
            self._active_tags = list(tags or [])
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            if self._active_tags:
                self._header.set_shelf_mode(", ".join(self._active_tags))
            else:
                self._header.set_shelf_mode("Tags")
                self._header.set_back(False)
            self._restore_view_sort()
            self._repopulate()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def show_translations(self):
        """What is being translated, what waits, and what is ready."""
        self._enter_page("translations", "Translations")

    def show_source_folders(self):
        """The folders Dokusha reads comics from."""
        self._enter_page("folders", "Manage your folders")

    def show_page(self, key: str) -> None:
        """One of the pages in helper_pages, or the list of all tags."""
        if key == "tags":
            self.show_tags()
            return
        from helper_pages import TITLES
        self._enter_page(key, TITLES[key])

    def show_found(self, title: str, comic_ids: list[int]) -> None:
        """Some comics as a normal page of covers, with the page they came from behind the back arrow."""
        self._found_from = self._page
        self._found = (title, list(comic_ids), (self._sort_by, self._sort_order))
        self._enter_page("found", title, back=True)

    def _enter_page(self, key: str, title: str, back: bool = False) -> None:
        def do():
            self._current_folder = None
            self._current_shelf_id = None
            self._current_shelf_name = ""
            self._show_hidden_mode = False
            self._currently_reading_mode = False
            self._bookmarks_mode = False
            self._tags_mode = False
            self._page = key
            self._active_tags = []
            self._leave_search()
            self._exit_selection_mode()
            self._comic_tiles.clear()
            self._header.set_shelf_mode(title)
            if not back:
                self._header.set_back(False)
            self._repopulate()
            if key in self._desk_pages:
                self._desk_pages[key].enter()
            self.folder_entered.emit(False)
        self._nav_transition(do)

    def _show_desk(self) -> bool:
        """Put a page of helper_pages in place of the covers, if that is what is open."""
        page = "" if self._search_query else self._page
        tabs = page or ("tags" if self._tags_mode and not self._active_tags and not self._search_query else "")
        if not self.helper.available or not (tabs or self._tabs):
            return False
        import helper_pages
        if self._tabs is None:
            self._tabs = helper_pages.Tabs()
            self._tabs.picked.connect(self.show_page)
            self._desk = QStackedWidget()
            at = self.layout().indexOf(self._scroll)
            self.layout().insertWidget(at, self._desk, 1)
            self.layout().insertWidget(at, self._tabs)
        self._tabs.show_for(tabs)
        on = page in helper_pages.PAGES
        if on and page not in self._desk_pages:
            made = self._desk_pages[page] = helper_pages.PAGES[page](self.helper, self)
            if page == "ask":
                made.opened.connect(self.show_page)
            self._desk.addWidget(made)
        if on:
            self._desk.setCurrentWidget(self._desk_pages[page])
        self._desk.setVisible(on)
        self._scroll.setVisible(not on)
        return on

    def tags_changed(self) -> None:
        """Reading is finished, so covers and tags may look different."""
        self.refresh_in_place()

    def files_renamed(self) -> None:
        self._library.follow_renamed_files()
        self.refresh_in_place()

    def _narrow_tags(self, tag: str) -> None:
        """Click a tag above the results: add it, or take it off again."""
        low = tag.lower()
        if low in (t.lower() for t in self._active_tags):
            self.show_tags([t for t in self._active_tags if t.lower() != low])
        else:
            self.show_tags([*self._active_tags, tag])

    def _tag_bar(self, comics: list[Comic]) -> ChipFlow:
        """The chosen tags, then the tags these comics have most often."""
        chosen = {t.lower() for t in self._active_tags}
        counts: dict[str, int] = {}
        for comic in comics:
            for tag in self._library.get_tags_for_comic(comic.id):
                if tag.lower() not in chosen:
                    counts[tag] = counts.get(tag, 0) + 1
        others = sorted(
            ((t, n) for t, n in counts.items() if n < len(comics)),
            key=lambda x: (-x[1], x[0].lower()),
        )[:14]
        flow = ChipFlow()
        flow.set_tags([(t, None) for t in self._active_tags] + others, self._active_tags)
        flow.clicked.connect(self._narrow_tags)
        return flow

    def _on_tag_menu(self, tag: str, pos) -> None:
        menu = themes.make_menu(self)
        menu.addAction("Rename tag…").triggered.connect(lambda: self._rename_tag(tag))
        menu.addAction("Remove tag from all comics…").triggered.connect(lambda: self._delete_tag(tag))
        menu.exec(pos)

    def _rename_tag(self, tag: str) -> None:
        name, ok = QInputDialog.getText(
            self, "Rename tag", "New name:", QLineEdit.EchoMode.Normal, tag)
        if ok and name.strip() and name.strip() != tag:
            self._library.rename_tag(tag, name)
            self.refresh_in_place()

    def _delete_tag(self, tag: str) -> None:
        answer = QMessageBox.question(
            self, "Remove tag", f'Take "{tag}" off every comic?\n\nThe comics stay as they are.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self._library.delete_tag(tag)
            self.refresh_in_place()

    def _edit_tags(self, comic_ids: list[int]) -> None:
        """Tick tags on or off for one comic, or for several at once."""
        if not comic_ids:
            return
        have = [set(self._library.get_tags_for_comic(cid)) for cid in comic_ids]
        shared = sorted(set.intersection(*have), key=str.lower)
        if len(comic_ids) == 1:
            comic = self._library.get_comic_by_id(comic_ids[0])
            title = (comic_name(comic)) if comic else "Tags"
        else:
            title = f"{len(comic_ids)} comics"
        known = tag_list()                      # the whole list, also the tags no comic has yet
        used = self._library.get_tag_counts()
        mine = {name.lower() for name, _ in used}
        dlg = TagDialog(title, used + [(name, 0) for name, _ in known if name.lower() not in mine], shared, self,
                        words=dict(known))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.added():
            self._library.add_tags_to_comics(comic_ids, dlg.added())
        if dlg.removed():
            self._library.remove_tags_from_comics(comic_ids, dlg.removed())
        if self._selection_mode:
            self._exit_selection_mode()
        self.refresh_in_place()

    def _explain_tags(self, comic_id: int) -> None:
        from helper_pages import WhyDialog
        if comic := self._library.get_comic_by_id(comic_id):
            WhyDialog(self.helper, comic.file_path, self).exec()

    def _translate(self, comic_ids: list[int]) -> None:
        self.translator.start(comic_ids)
        if self._selection_mode:
            self._exit_selection_mode()

    def _after_translation(self) -> None:
        if not self.is_busy() and self._page in ("", "found"):
            self.refresh_in_place()

    def _grid_statuses(self) -> None:
        for comic_id, tile in self._comic_tiles.items():
            tile.set_note(self.translator.short(comic_id))

    def _drop_originals(self, jobs: list[dict]) -> None:
        self.comics_delete_requested.emit([j["comic"] for j in jobs])  # closes it in the reader
        for loader in filter(None, (self._bg_loader, self._bg_other)):
            loader.wait(3000)       # it may be reading that very file: Windows would not let it go
        problems = [p for j in jobs if (p := self.translator.drop_original(j))]
        if done := len(jobs) - len(problems):
            self.translator.say(f"The original of {jobs[0]['title']} is in the Recycle Bin. The English one stays." if len(jobs) == 1
                                else f"{done} originals are in the Recycle Bin. The English ones stay.")
        if problems:
            QMessageBox.warning(self, "Original kept", "\n".join(dict.fromkeys(problems)))

    def is_busy(self) -> bool:
        return self._selection_mode or self._order_editing

    def refresh_in_place(self) -> None:
        """Rebuild the view and stay at the same place in it."""
        bar = self._scroll.verticalScrollBar()
        at = bar.value()
        self._repopulate()
        QTimer.singleShot(0, lambda: None if sip.isdeleted(bar) else bar.setValue(at))

    def _exit_selection_mode(self):
        self._selection_mode = False
        self._clear_selection()
        self._sync_selection_header()

    def _has_any_selection(self) -> bool:
        return (
            self._selected_ids
            or self._selected_folder_paths
            or self._selected_shelf_ids
        )

    def _is_selectable_view(self) -> bool:
        return self._page == "found" or (
            not self._show_hidden_mode
            and not self._currently_reading_mode
            and not self._bookmarks_mode
            and not self._tags_mode
            and not self._page
        )

    def _can_reorder_grid(self) -> bool:
        return (
            not self._selection_mode
            and self._order_editing
            and not self._reflow_anims
        )

    def _display_order_scope(self) -> str:
        if self._page:
            return f"view:{self._page}"
        if self._tags_mode:
            return "view:tags"
        if self._bookmarks_mode:
            return "view:bookmarks"
        if self._show_hidden_mode:
            return "view:hidden"
        if self._currently_reading_mode:
            return "view:currently_reading"
        if self._search_query:
            return "view:search"
        if self._current_shelf_id is not None and self._current_folder is not None:
            return f"shelf:{self._current_shelf_id}/folder:{self._current_folder}"
        if self._current_folder is not None:
            return f"folder:{self._current_folder}"
        if self._current_shelf_id is not None:
            return f"shelf:{self._current_shelf_id}"
        return "library:home"

    def _apply_custom_sort_items(self, items: list) -> list:
        if self._order_editing and self._draft_order_keys:
            order_keys = self._draft_order_keys
        elif self._sort_by != "custom":
            return items
        else:
            order = self._resolve_active_display_order()
            if order is None:
                return items
            order_keys = self._library.get_display_order_keys(order.id)
        if not order_keys:
            return items
        return apply_custom_display_order_items(
            items,
            order_keys,
            key_fn=_grid_item_key,
            label_fn=_grid_item_label,
        )

    def _current_view_item_keys(self) -> list[str]:
        """Fallback item keys for create-new-order when the grid hasn't populated yet."""
        if self._show_hidden_mode:
            comics = self._filter_comics(
                self._library.get_hidden_comics(
                    sort_by=self._sort_by, order=self._sort_order
                )
            )
            return [_grid_item_key(c) for c in comics]
        if self._currently_reading_mode:
            comics = self._filter_comics(
                self._library.get_currently_reading(
                    sort_by=self._sort_by, order=self._sort_order
                )
            )
            return [_grid_item_key(c) for c in comics]
        if self._bookmarks_mode:
            return [_grid_item_key(e) for e in self._library.get_all_bookmarks()]
        if self._search_query:
            folders, comics = self._library.search_library(
                self._search_query, self._sort_by, self._sort_order
            )
            items = folders + self._filter_comics(comics)
            return [_grid_item_key(i) for i in items]
        if self._current_shelf_id is not None and self._current_folder is None:
            folders = self._library.get_shelf_folders(self._current_shelf_id)
            return [_grid_item_key(f) for f in folders]
        if self._current_folder is not None:
            items, _ = self._folder_grid_items()
            return [_grid_item_key(c) for c in self._filter_comics(items)]
        shelves = [s for s in self._library.get_shelves() if s.kind == "manual"]
        return [_grid_item_key(i) for i in self._home_items(shelves)]

    def _resolve_batch_comic_ids(self) -> list[int]:
        """Expand comic, folder, and bookshelf selections into comic ids."""
        ids: set[int] = set(self._selected_ids)
        for shelf_id in self._selected_shelf_ids:
            for comic in self._library.get_comics_in_shelf(shelf_id):
                ids.add(comic.id)
        for folder_path in self._selected_folder_paths:
            if self._current_shelf_id is not None:
                comics = self._library.get_comics_in_shelf_for_folder(
                    self._current_shelf_id, folder_path
                )
            else:
                comics = self._library.get_comics_below(folder_path)
            for comic in comics:
                ids.add(comic.id)
        return list(ids)

    def _sync_selection_header(self) -> None:
        selectable = self._is_selectable_view()
        self._header.set_select_enabled(selectable and not self._selection_mode)
        if self._selection_mode:
            comic_ids = self._resolve_batch_comic_ids()
            self._header.set_selection_mode(True, bool(comic_ids), self._all_favorites(comic_ids))
        else:
            self._header.set_selection_mode(False)
            if self._page not in ("", "found") or (self._tags_mode and not self._active_tags):
                self._header.set_list_tools_visible(False)

    def _toggle_selection_mode(self):
        if self._selection_mode:
            self._exit_selection_mode()
            self._repopulate()
            return
        if not self._is_selectable_view():
            return
        self._selection_mode = True
        self._sync_selection_header()
        for tile in self._comic_tiles.values():
            tile.set_selection_mode(True)
        for tile in self._folder_tiles.values():
            tile.set_selection_mode(True)
        for tile in self._shelf_tiles.values():
            tile.set_selection_mode(True)

    def _select_all(self, on: bool) -> None:
        for chosen, tiles, kind, name in (
            (self._selected_ids, self._comic_tiles, Comic, "id"),
            (self._selected_folder_paths, self._folder_tiles, Folder, "path"),
            (self._selected_shelf_ids, self._shelf_tiles, Shelf, "id"),
        ):
            chosen.clear()
            chosen.update(getattr(i, name) for i in self._grid_items if on and isinstance(i, kind))
            for tile in tiles.values():
                tile.set_selected(on)
                tile.update()
        self._sync_selection_header()

    def _toggle_folder_selection(self, folder_path: str):
        if folder_path in self._selected_folder_paths:
            self._selected_folder_paths.discard(folder_path)
        else:
            self._selected_folder_paths.add(folder_path)
        if folder_path in self._folder_tiles:
            selected = folder_path in self._selected_folder_paths
            self._folder_tiles[folder_path].set_selected(selected)
            self._folder_tiles[folder_path].update()
        if self._selection_mode:
            self._sync_selection_header()

    def _toggle_shelf_selection(self, shelf_id: int):
        if shelf_id in self._selected_shelf_ids:
            self._selected_shelf_ids.discard(shelf_id)
        else:
            self._selected_shelf_ids.add(shelf_id)
        if shelf_id in self._shelf_tiles:
            selected = shelf_id in self._selected_shelf_ids
            self._shelf_tiles[shelf_id].set_selected(selected)
            self._shelf_tiles[shelf_id].update()
        if self._selection_mode:
            self._sync_selection_header()

    def _batch_add_tags(self):
        self._edit_tags(self._resolve_batch_comic_ids())

    def _all_favorites(self, comic_ids: list[int]) -> bool:
        comics = [self._library.get_comic_by_id(cid) for cid in comic_ids]
        return bool(comics) and all(c is not None and c.favorite for c in comics)

    def _batch_favorite(self):
        """Favorite, or no longer if all of them are already."""
        target_ids = self._resolve_batch_comic_ids()
        if not target_ids:
            return
        on = not self._all_favorites(target_ids)
        self._library.set_favorites(target_ids, on)
        self._exit_selection_mode()
        self._nav_transition(self._repopulate)
        n = len(target_ids)
        comics = f"{n} comic{'s' if n != 1 else ''}"
        self.window().statusBar().showMessage(
            f"Added {comics} to favorites" if on else f"Removed {comics} from favorites", 4000)

    def _batch_status(self, status: str) -> None:
        for cid in self._resolve_batch_comic_ids():
            self._library.set_read_status(cid, status)
        self._exit_selection_mode()
        self.refresh_in_place()

    def _batch_hide(self) -> None:
        if ids := self._resolve_batch_comic_ids():
            self._remove_comics_from_library(ids)

    def _reorder_grid_items(self, dragged_key: str, target_key: str, insert_after: bool):
        keys = list(self._grid_item_keys)
        if dragged_key not in keys or target_key not in keys:
            return
        from_idx = keys.index(dragged_key)
        target_idx = keys.index(target_key)
        insert_idx = target_idx + (1 if insert_after else 0)
        keys.pop(from_idx)
        if from_idx < insert_idx:
            insert_idx -= 1
        insert_idx = max(0, min(insert_idx, len(keys)))
        keys.insert(insert_idx, dragged_key)
        self._commit_grid_reorder(keys)

    def _commit_grid_reorder(self, keys: list[str]) -> None:
        if not self._order_editing:
            return
        self._draft_order_keys = keys
        self._grid_item_keys = keys
        self._folder_comic_ids = [
            int(k.split(":", 1)[1]) for k in keys if k.startswith("comic:")
        ]
        self._clear_reorder_drop_hints()
        self._reflow_grid_tiles(keys)

    def _clear_reorder_drop_hints(self) -> None:
        for tile in self._ordered_tiles:
            _set_reorder_drop_hint(tile, None)

    def _tile_for_key(self, key: str) -> _Tile | None:
        if key.startswith("comic:"):
            try:
                return self._comic_tiles.get(int(key.split(":", 1)[1]))
            except ValueError:
                return None
        if key.startswith("shelf:"):
            try:
                return self._shelf_tiles.get(int(key.split(":", 1)[1]))
            except ValueError:
                return None
        if key.startswith("folder:"):
            return self._folder_tiles.get(key.split(":", 1)[1])
        return None

    def _cancel_reflow_anims(self) -> None:
        for anim in self._reflow_anims:
            anim.stop()
        self._reflow_anims.clear()

    def _detach_grid_tile(self, tile: QWidget) -> None:
        parent = tile.parentWidget()
        if parent is not None:
            layout = parent.layout()
            if layout is not None:
                layout.removeWidget(tile)
        tile.setParent(self._grid_widget)

    def _layout_grid_rows(self, keys: list[str], tiles: list[_Tile]) -> None:
        """Place tiles into row layouts (no animation)."""
        n_cols = self._n_cols()
        layout = self._grid_widget.layout()
        if layout is None:
            return

        for tile in self._ordered_tiles:
            tile.setParent(self._grid_widget)

        while layout.count():
            item = layout.takeAt(0)
            row = item.widget()
            if row is not None:
                row.deleteLater()

        self._tiles, self._tile_box = dict(enumerate(tiles)), None
        row_layout: QHBoxLayout | None = None
        for i, tile in enumerate(tiles):
            if i % n_cols == 0:
                if row_layout is not None:
                    row_layout.addStretch()
                row_widget = QWidget()
                _transparent(row_widget)
                row_layout = QHBoxLayout(row_widget)
                row_layout.setContentsMargins(0, 0, 0, ROW_SPACING)
                row_layout.setSpacing(TILE_SPACING)
                layout.addWidget(row_widget)
            tile.show()
            row_layout.addWidget(tile)
        if row_layout is not None:
            row_layout.addStretch()
        layout.addStretch()

    def _reflow_grid_tiles(self, keys: list[str]) -> None:
        """Repack tiles into rows, sliding moved tiles into place."""
        tiles = [t for k in keys if (t := self._tile_for_key(k)) is not None]
        if not tiles:
            return

        old_positions = {
            tile: tile.mapTo(self._grid_widget, QPoint(0, 0))
            for tile in self._ordered_tiles
        }
        self._cancel_reflow_anims()
        self._layout_grid_rows(keys, tiles)
        self._grid_widget.layout().activate()

        movers: list[tuple[_Tile, QPoint, QPoint]] = []
        for tile in tiles:
            new_p = tile.mapTo(self._grid_widget, QPoint(0, 0))
            old_p = old_positions.get(tile)
            if old_p is None:
                continue
            if (old_p - new_p).manhattanLength() < 4:
                continue
            movers.append((tile, old_p, new_p))

        if not movers:
            return

        for tile, old_p, _ in movers:
            self._detach_grid_tile(tile)
            tile.move(old_p)
            tile.raise_()

        finished = [0]

        def on_tile_done():
            finished[0] += 1
            if finished[0] >= len(movers):
                self._reflow_anims.clear()
                self._layout_grid_rows(keys, tiles)

        for tile, old_p, new_p in movers:
            anim = QPropertyAnimation(tile, b"pos", self)
            anim.setStartValue(old_p)
            anim.setEndValue(new_p)
            anim.setDuration(_REORDER_REFLOW_MS)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(on_tile_done)
            self._reflow_anims.append(anim)
            anim.start()

    def _hit_test_reorder_insert(self, global_pos: QPoint) -> tuple[int, bool] | None:
        """Map a screen position to (target_tile_index, insert_after)."""
        if not self._ordered_tiles:
            return None
        pad_x = TILE_SPACING // 2 + 4
        pad_y = TILE_SPACING // 2
        for i, tile in enumerate(self._ordered_tiles):
            top_left = tile.mapToGlobal(QPoint(0, 0))
            gr = QRect(top_left, tile.size())
            hit = gr.adjusted(-pad_x, -pad_y, pad_x, pad_y)
            if not hit.contains(global_pos):
                continue
            mid_x = gr.center().x()
            edge = gr.width() * 0.36
            if global_pos.x() <= gr.left() + edge:
                return i, False
            if global_pos.x() >= gr.right() - edge:
                return i, True
            return i, global_pos.x() >= mid_x
        last = self._ordered_tiles[-1]
        last_rect = QRect(last.mapToGlobal(QPoint(0, 0)), last.size())
        if global_pos.y() >= last_rect.top() - pad_y:
            return len(self._ordered_tiles) - 1, True
        return None

    def _reorder_at_global_pos(self, dragged_key: str, global_pos: QPoint) -> None:
        hit = self._hit_test_reorder_insert(global_pos)
        if hit is None:
            return
        target_idx, insert_after = hit
        keys = list(self._grid_item_keys)
        if dragged_key not in keys:
            return
        from_idx = keys.index(dragged_key)
        insert_idx = target_idx + (1 if insert_after else 0)
        keys.pop(from_idx)
        if from_idx < insert_idx:
            insert_idx -= 1
        insert_idx = max(0, min(insert_idx, len(keys)))
        keys.insert(insert_idx, dragged_key)
        self._commit_grid_reorder(keys)

    @property
    def _ordered_tiles(self) -> list[_Tile]:
        """The tiles there are, in the order of the page."""
        return [self._tiles[i] for i in sorted(self._tiles)]

    def _n_cols(self) -> int:
        """Columns that fit now; also sizes the tiles so each row fills the view."""
        cols, changed = fit_tiles(self._scroll.viewport().width(), self._currently_reading_mode)
        if changed:
            for tile in self._ordered_tiles:
                tile.refit()
        return cols

    def _folder_grid_items(self) -> tuple[list, str]:
        """The tiles of the current folder: its subfolders, then its own comics.

        A 'chapter' sort keeps each detected series contiguous and in issue order.
        """
        folder_path = self._current_folder
        assert folder_path is not None

        if self._current_shelf_id is not None:
            comics = self._library.get_comics_in_shelf_for_folder(
                self._current_shelf_id, folder_path,
                sort_by=self._sort_by, order=self._sort_order,
            )
        else:
            # Home folder view shows only unsorted comics — filed comics live
            # solely in their shelf and are gone from the main library.
            comics = self._library.get_unsorted_comics_in_folder(
                folder_path, sort_by=self._sort_by, order=self._sort_order
            )

        folders = [] if self._current_shelf_id is not None else self._sort_tile_items(self._subfolders(folder_path))
        items = self._with_folders(folders, comics)
        if self._sort_by == "custom":
            items = self._apply_custom_sort_items(items)

        self._folder_comic_ids = [c.id for c in items if not isinstance(c, Folder)]
        return items, "No comics found in this folder."

    def displayed_comic_order(self) -> list[int]:
        """Comic IDs in the exact order currently shown in the grid.

        Lets the reader make "next/previous comic" follow the order the user
        actually sees — their chosen sort or manual drag order — instead of a
        hardcoded default. Folder, shelf, search and currently-reading views all
        populate ``_grid_item_keys``; non-comic tiles (folders/shelves) are
        skipped, and an empty list (e.g. the bookmarks view) means "no opinion,
        fall back to the library's ordering".
        """
        return [
            int(k.split(":", 1)[1])
            for k in self._grid_item_keys
            if k.startswith("comic:")
        ]

    def _sync_header_folder_menu(self) -> None:
        """Allow header right-click folder actions when inside a folder view."""
        enabled = (
            self._current_folder is not None
            and not self._show_hidden_mode
        )
        self._header.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
            if enabled
            else Qt.ContextMenuPolicy.DefaultContextMenu
        )

    def _repopulate(self):
        scope = self._display_order_scope()
        if self._last_order_scope is not None and scope != self._last_order_scope:
            self._cancel_order_edit(silent=True, repopulate=False)
        self._last_order_scope = scope
        self._sync_header_folder_menu()
        self._sync_selection_header()
        self._translate_bar.set_off(self._page == "translations")
        n_cols = self._n_cols()
        self._last_n_cols = n_cols

        self._grid_items = []       # first: the scroll bar moves while the pages are exchanged
        self._tiles, self._tile_box = {}, None
        _drawn_tiles.clear()
        old = self._grid_widget
        old.hide()
        old.deleteLater()

        self._grid_widget = QWidget()
        _transparent(self._grid_widget)
        self._focus_frame.setParent(None)
        self._scroll.setWidget(self._grid_widget)
        self._grid_widget.installEventFilter(self)
        self._bg_label.lower()
        self._apply_background()

        layout = QVBoxLayout(self._grid_widget)
        layout.setContentsMargins(GRID_MARGIN, GRID_MARGIN, GRID_MARGIN, GRID_MARGIN)
        layout.setSpacing(0)

        self._comic_tiles.clear()
        self._folder_tiles.clear()
        self._shelf_tiles.clear()
        self._folder_comic_ids = []
        self._grid_item_keys = []
        self._stop_cover_loader()
        self._header.set_search(self._search_query)
        self._sync_selection_header()
        if self._show_desk():
            return

        if self._show_hidden_mode:
            items = self._filter_comics(self._library.get_hidden_comics(
                sort_by=self._sort_by, order=self._sort_order
            ))
            if self._sort_by == "custom":
                items = self._apply_custom_sort_items(items)
            empty_msg = ("Nothing hidden.\n"
                         "Comics you remove from the library appear here.")
        elif self._currently_reading_mode:
            items = self._filter_comics(self._library.get_currently_reading(
                sort_by=self._sort_by, order=self._sort_order
            ))
            if self._sort_by == "custom":
                items = self._apply_custom_sort_items(items)
            empty_msg = ("Nothing in progress.\n"
                         "Comics you're partway through show up here.")
        elif self._page == "found" and not self._search_query:
            _, ids, order = self._found
            comics = {c.id: c for c in self._library.get_all_comics(sort_by=self._sort_by, order=self._sort_order)}
            if (self._sort_by, self._sort_order) == order:  # until another sort is chosen, as they were listed
                items = [comics[i] for i in ids if i in comics]
            else:
                wanted = set(ids)
                items = [c for c in comics.values() if c.id in wanted]
            items = self._filter_comics(items)
            empty_msg = "Nothing matches this filter." if self._status_filter else "These comics are no longer in the library."
        elif self._page == "folders" and not self._search_query:
            page = FoldersPage(self._library)
            page.add_requested.connect(self.add_folder_requested)
            page.remove_requested.connect(self.remove_folder_requested)
            layout.setContentsMargins(24, 24, 24, 24)
            layout.addWidget(page, 1)
            self._apply_background()
            return
        elif self._page and not self._search_query:
            page = TranslationsPage(self.translator, self._library)
            page.read_requested.connect(self.comic_opened)
            page.drop_requested.connect(self._drop_originals)
            layout.addWidget(page, 1)
            self._apply_background()
            return
        elif self._tags_mode and not self._active_tags and not self._search_query:
            counts = self._library.get_tag_counts()
            if counts:
                page = TagsPage(counts)
                if self.helper.available:  # in line with the tabs above it
                    layout.setContentsMargins(24, 20, 24, 24)
                page.tag_opened.connect(lambda t: self.show_tags([t]))
                page.menu_requested.connect(self._on_tag_menu)
                layout.addWidget(page, 1)
                self._apply_background()
                return
            items = []
            empty_msg = ("No tags yet.\n"
                         "Right-click a comic and choose Tags to add some.")
        elif self._tags_mode and not self._search_query:
            items = self._filter_comics(self._library.get_comics_with_tags(
                self._active_tags, sort_by=self._sort_by, order=self._sort_order
            ))
            if self._sort_by == "custom":
                items = self._apply_custom_sort_items(items)
            empty_msg = "No comics have all of these tags."
            layout.addWidget(self._tag_bar(items))
            layout.addSpacing(28)
        elif self._bookmarks_mode:
            items = self._library.get_all_bookmarks()
            if self._sort_by == "custom":
                items = self._apply_custom_sort_items(items)
            empty_msg = ("No bookmarks yet.\n"
                         "Use the reader bookmark button to save pages here.")
        elif self._search_query:
            folders, comics = self._library.search_library(
                self._search_query, self._sort_by, self._sort_order
            )
            items = folders + self._filter_comics(comics)
            if self._sort_by == "custom":
                items = self._apply_custom_sort_items(items)
            empty_msg = "No result"
        elif self._current_shelf_id is not None and self._current_folder is None:
            # Shelf top level — show folder tiles for folders with comics on this shelf.
            shelf_folders = self._library.get_shelf_folders(self._current_shelf_id)
            if self._status_filter:
                passing = {
                    str(Path(c.file_path).parent)
                    for c in self._filter_comics(
                        self._library.get_comics_in_shelf(self._current_shelf_id)
                    )
                }
                shelf_folders = [f for f in shelf_folders if f.path in passing]
            items = (
                self._apply_custom_sort_items(shelf_folders)
                if self._sort_by == "custom"
                else self._sort_tile_items(shelf_folders)
            )
            empty_msg = "This shelf is empty."
        elif self._current_folder is not None:
            items, empty_msg = self._folder_grid_items()
            items = self._filter_comics(items)
        else:
            # Home grid: bookshelf tiles + folder tiles for unsorted comics.
            shelves = [s for s in self._library.get_shelves() if s.kind == "manual"]
            if self._status_filter:
                shelves = [s for s in shelves if self._shelf_matches_filter(s.id)]
            items = self._home_items(shelves)
            empty_msg = "No comics here yet." if not self._status_filter else "Nothing matches this filter."

        self._grid_item_keys = [_grid_item_key(item) for item in items]

        if not items and self._search_query:
            lbl = QLabel(empty_msg)
            lbl.setStyleSheet(f"color: {_STATUS_FG.name()};")
            lbl.setFont(themes.ui_font(14))
            layout.addWidget(lbl, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addStretch(1)
            self._apply_background()
            return
        if not items:
            lbl = QLabel(empty_msg)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(f"color: {_STATUS_FG.name()};")
            lbl.setFont(themes.ui_font(15))
            layout.addStretch(2)
            layout.addWidget(lbl)
            if self._display_order_scope() == "library:home" and not self._status_filter:
                layout.addSpacing(16)
                add = QPushButton("Add a folder of comics")
                add.setFixedHeight(40)
                add.setStyleSheet(
                    f"QPushButton {{ background: {_PROGRESS_FILL.name()}; color: #ffffff;"
                    f" border: none; padding: 0 24px; }}"
                )
                add.clicked.connect(self.add_folder_requested)
                layout.addWidget(add, 0, Qt.AlignmentFlag.AlignHCenter)
            layout.addStretch(3)
            self._apply_background()
            return

        if self._bookmarks_mode:
            if self._sort_by == "custom":
                for entry in items:
                    row = BookmarkRow(entry)
                    row.opened.connect(self.bookmark_opened)
                    layout.addWidget(row)
                layout.addStretch()
                return
            groups: dict[str, list[BookmarkEntry]] = {}
            for entry in items:
                groups.setdefault(_bookmark_group_title(entry), []).append(entry)
            for group_title in sorted(
                groups, key=lambda name: (name == "Other Bookmarks", name.lower())
            ):
                entries = sorted(groups[group_title], key=_bookmark_sort_key)
                header = QLabel(f"{group_title} ({len(entries)})")
                header_font = themes.ui_font(16, QFont.Weight.DemiBold)
                header.setFont(header_font)
                header.setStyleSheet(
                    f"color: {_TITLE_FG.name()}; background: transparent;"
                )
                layout.addWidget(header)
                for entry in entries:
                    row = BookmarkRow(entry)
                    row.opened.connect(self.bookmark_opened)
                    layout.addWidget(row)
                layout.addSpacing(TILE_SPACING)
            layout.addStretch()
            return

        self._grid_items = items
        self._tile_box = QWidget()
        _transparent(self._tile_box)
        self._tile_box.setFixedHeight(math.ceil(len(items) / n_cols) * (tile_height() + ROW_SPACING))
        layout.addWidget(self._tile_box)
        layout.addStretch()
        layout.activate()
        # The other rows are made when the page gets there. In an order that can be
        # changed by dragging, every tile has to be there.
        self._make_rows(0, None if self._can_reorder_grid() else self._scroll.viewport().height())

        self._start_cover_loader()
        self._apply_background()

    def _make_rows(self, top: int, end: int | None) -> None:
        """Make the tiles of the rows between *top* and *end* (None: the last) on the page."""
        box, items, cols = self._tile_box, self._grid_items, max(1, self._last_n_cols)
        if box is None:
            return
        pitch = tile_height() + ROW_SPACING
        first = max(0, (top - box.y()) // pitch) * cols
        last = len(items) if end is None else max(cols, math.ceil((end - box.y()) / pitch) * cols)
        for i in range(first, min(last, len(items))):
            if i not in self._tiles:
                tile = self._tiles[i] = self._make_tile(items[i])
                tile.setParent(box)
                tile.move(i % cols * (tile_width() + TILE_SPACING), i // cols * pitch)
                tile.show()

    def _drop_rows(self, top: int, end: int) -> None:
        """Let go of the tiles outside of *top* and *end*, or a long page would get slow.
        Not while a button is held: a tile may be being dragged."""
        if self._tile_box is None or self._can_reorder_grid() or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return
        for i, tile in list(self._tiles.items()):
            if self._tile_top(i) + tile.height() < top or self._tile_top(i) > end:
                del self._tiles[i]
                self._covers_asked.discard(i)
                item = self._grid_items[i]
                held, key = ((self._comic_tiles, item.id) if isinstance(tile, ComicTile) else
                             (self._folder_tiles, item.path) if isinstance(tile, FolderTile) else
                             (self._shelf_tiles, item.id))
                if held.get(key) is tile:
                    del held[key]
                _drawn_tiles.pop(tile, None)
                tile.hide()
                tile.deleteLater()

    def _make_tile(self, item) -> _Tile:
        is_home = (
            not self._show_hidden_mode
            and not self._currently_reading_mode
            and not self._bookmarks_mode
            and not self._tags_mode
            and not self._page
            and not self._search_query
            and self._current_shelf_id is None and self._current_folder is None
        )
        reorder_ok = self._can_reorder_grid()
        if isinstance(item, Shelf):
            shelf_comics = self._library.get_comics_in_shelf(item.id)
            if self._status_filter:
                shelf_comics = [c for c in shelf_comics if self._passes_filter(c)]
            cover = self._shelf_tile_cover(item, shelf_comics)
            read_count = sum(1 for c in shelf_comics if c.read_status == "read")
            tile = ShelfTile(
                item, cover, len(shelf_comics), read_count,
                selected=item.id in self._selected_shelf_ids,
            )
            tile.shelf_opened.connect(self.show_shelf)
            tile.menu_requested.connect(self._on_shelf_context_menu)
            tile.file_comic_requested.connect(self._file_comic_into_shelf)
            tile.set_selection_mode(self._selection_mode)
            tile.shelf_select_toggled.connect(self._toggle_shelf_selection)
            tile.set_file_drop_enabled(is_home and not self._selection_mode)
            self._shelf_tiles[item.id] = tile
        elif isinstance(item, Folder):
            tile = FolderTile(item, selected=item.path in self._selected_folder_paths)
            if self._search_query:
                tile.opened.connect(self._open_folder_from_search)
            elif self._current_shelf_id is not None:
                tile.opened.connect(self._show_shelf_folder)
            else:
                tile.opened.connect(self._show_comics)
            tile.menu_requested.connect(self._on_folder_context_menu)
            tile.set_selection_mode(self._selection_mode)
            tile.folder_select_toggled.connect(self._toggle_folder_selection)
            self._folder_tiles[item.path] = tile
        else:
            tile = ComicTile(item, selected=item.id in self._selected_ids)
            tile.opened.connect(self.comic_opened)
            tile.select_toggled.connect(self._toggle_selection)
            tile.shelf_action_requested.connect(self._on_comic_context_menu)
            tile.set_selection_mode(self._selection_mode)
            if is_home:
                # Loose comic on the home grid — drag it onto a shelf to file it.
                tile.set_file_drag_enabled(not reorder_ok)
            self._comic_tiles[item.id] = tile
            tile.set_note(self.translator.short(item.id))
        tile.set_reorder_enabled(reorder_ok)
        if reorder_ok:
            tile.reorder_requested.connect(self._reorder_grid_items)
        tile.pressed_at.connect(self._on_tile_pressed)
        return tile

    def _on_scrolled(self, top: int) -> None:
        self._make_rows(top, top + self._scroll.viewport().height())
        self._ask_for_covers()

    def _start_cover_loader(self):
        """A new grid is up: load the covers near the visible part."""
        self._cover_gen += 1
        self._covers_asked: set[int] = set()
        self._cover_timer.start()

    def _ask_for_covers(self, *_):
        if not self._cover_timer.isActive():
            self._cover_timer.start()

    def _load_visible_covers(self):
        """Load covers on screen and one screen around it, not thousands at once."""
        view_h = self._scroll.viewport().height()
        top = self._scroll.verticalScrollBar().value()
        self._drop_rows(top - KEPT_VIEWS * view_h, top + KEPT_VIEWS * view_h)
        if self._cover_loader is not None and self._cover_loader.isRunning():
            self._cover_timer.start()
            return
        self._make_rows(top - view_h, top + 2 * view_h)
        jobs = []
        for i, tile in sorted(self._tiles.items()):
            if i in self._covers_asked or not tile.cover_path:
                continue
            y = self._tile_top(i)
            if y > top + 2 * view_h:
                break
            if y + tile.height() >= top - view_h:
                jobs.append((abs(y - top) if y >= top - tile.height() else view_h * 9, i, tile.cover_path))
        if not jobs:
            return
        jobs.sort()
        self._covers_asked.update(i for _, i, _ in jobs)
        self._cover_loader = _CoverLoader(
            [(i, path) for _, i, path in jobs], self._cover_gen,
            self.devicePixelRatioF(), self,
        )
        self._cover_loader.cover_ready.connect(self._on_cover_ready)
        self._cover_loader.start()

    def _on_cover_ready(self, gen: int, index: int, image: QImage):
        if gen != self._cover_gen:
            return  # stale — grid was rebuilt
        if tile := self._tiles.get(index):
            tile.apply_cover(QPixmap.fromImage(image))
            wait = self._page_at - time.perf_counter()
            if wait > -1.0:     # a page that just came in: its covers fade in, one after another
                tile.fade_cover_in(round(max(0, wait) * 1000) + min(index, 30) * motion.COVER_FADE_STEP_MS)

    def _stop_cover_loader(self):
        if self._cover_loader and self._cover_loader.isRunning():
            self._cover_loader.abort()
            self._cover_loader.wait()
        self._cover_loader = None

    def _add_reading_entries(self, menu, comic_ids: list[int]) -> None:
        """The first entries of a tile's menu, in Cover's order."""
        def mark(status: str) -> None:
            for cid in comic_ids:
                self._library.set_read_status(cid, status)
            self.refresh_in_place()

        def favorite(on: bool) -> None:
            self._library.set_favorites(comic_ids, on)
            self.refresh_in_place()

        comics = [self._library.get_comic_by_id(cid) for cid in comic_ids]
        liked = bool(comics) and all(c is not None and c.favorite for c in comics)
        menu.addAction("Mark as read").triggered.connect(lambda: mark("read"))
        menu.addAction("Mark as unread").triggered.connect(lambda: mark("unread"))
        menu.addAction("Remove from favorites" if liked else "Add to favorites").triggered.connect(
            lambda: favorite(not liked))

    def _on_comic_context_menu(self, comic_id: int, gx: int, gy: int):
        is_multi = comic_id in self._selected_ids and len(self._selected_ids) > 1
        target_ids = list(self._selected_ids) if is_multi else [comic_id]
        n = len(target_ids)

        menu = themes.TileMenu(parent=self)

        # Hidden view — restore or permanently delete
        if self._show_hidden_mode:
            restore_label = f"Restore {n} to library" if is_multi else "Restore to library"
            menu.addAction(restore_label).triggered.connect(
                lambda: self._restore_comics(target_ids)
            )
            menu.addSeparator()
            delete_label = (
                f"Delete {n} from disk…" if is_multi else "Delete from disk…"
            )
            menu.addAction(delete_label).triggered.connect(
                lambda: self._delete_comics_from_disk(target_ids)
            )
            menu.pop_up(gx, gy)
            return

        self._add_reading_entries(menu, target_ids)
        comic = self._library.get_comic_by_id(comic_id)
        if comic and comic.hidden:
            menu.addAction("Show again").triggered.connect(lambda: self._restore_comics(target_ids))
        if not is_multi and comic and comic.cover_path:
            menu.addAction("Set as background").triggered.connect(
                lambda: self._set_background(comic.cover_path, comic_id=comic_id)
            )
        if self.translator.available:
            sendable = [
                i for i in target_ids
                if not self.translator.job_for(i)
                and (c := self._library.get_comic_by_id(i)) and can_translate(c.file_path)
            ]
            if sendable:
                menu.addAction(
                    f"Translate to English ({len(sendable)} selected)" if is_multi
                    else "Translate to English"
                ).triggered.connect(lambda: self._translate(sendable))
        menu.addAction(f"Tags… ({n} selected)" if is_multi else "Tags…").triggered.connect(
            lambda: self._edit_tags(target_ids)
        )
        tile_menu, menu = menu, menu.addMenu("More")
        if self.helper.available and not is_multi:
            menu.addAction("Why these tags…").triggered.connect(lambda: self._explain_tags(comic_id))
        # Metadata / grouping
        meta_label = f"Edit metadata… ({n} selected)" if is_multi else "Edit metadata…"
        menu.addAction(meta_label).triggered.connect(
            lambda: self._edit_metadata(target_ids)
        )
        if is_multi and self._current_folder:
            menu.addAction("Set chapter order").triggered.connect(
                lambda: self._set_chapter_order(target_ids)
            )
            menu.addAction("Link as reading series…").triggered.connect(
                lambda: self._group_as_series(target_ids)
            )
        if self._current_folder:
            selected = [
                c for cid in target_ids
                if (c := self._library.get_comic_by_id(cid)) is not None and c.series
            ]
            series_names = {c.series for c in selected}
            if len(series_names) == 1 and len(selected) == len(target_ids):
                series_name = next(iter(series_names))
                menu.addAction("Remove series link").triggered.connect(
                    lambda: self._remove_series_link(self._current_folder, series_name)
                )
            elif len(series_names) > 1:
                menu.addAction("Remove series link").triggered.connect(
                    lambda: self._remove_comics_from_series(target_ids)
                )

        menu.addSeparator()
        batch_menu = menu.addMenu("Batch")
        batch_menu.addAction("Convert to CBZ…").triggered.connect(
            lambda: self._plan_batch_convert(target_ids)
        )
        batch_menu.addAction("Rename from metadata…").triggered.connect(
            lambda: self._plan_batch_rename(target_ids)
        )

        # Cover & background (single comic only)
        if not is_multi:
            comic = self._library.get_comic_by_id(comic_id)
            bg_noun = self._background_noun(self._current_scope_parts())
            cover_menu = menu.addMenu("Cover && Background")
            cover_menu.addAction("Set cover from page…").triggered.connect(
                lambda: self._set_comic_cover_from_page(comic_id)
            )
            cover_menu.addAction("Choose cover image…").triggered.connect(
                lambda: self._set_comic_cover_from_image(comic_id)
            )
            if comic and comic.cover_override:
                cover_menu.addAction("Reset cover to default").triggered.connect(
                    lambda: self._reset_comic_cover(comic_id)
                )
            if comic and comic.cover_path:
                cover_menu.addSeparator()
                cover_menu.addAction("Set as folder cover").triggered.connect(
                    lambda: self._use_comic_as_folder_cover(comic_id)
                )
            if self._scope_has_own_background():
                cover_menu.addAction(f"Clear {bg_noun} background").triggered.connect(
                    lambda: self._clear_background()
                )

        menu.addSeparator()
        remove_label = f"Remove {n} from library…" if is_multi else "Remove from library…"
        menu.addAction(remove_label).triggered.connect(
            lambda: self._remove_comics_from_library(target_ids)
        )
        delete_label = f"Delete {n} from disk…" if is_multi else "Delete from disk…"
        menu.addAction(delete_label).triggered.connect(
            lambda: self._delete_comics_from_disk(target_ids)
        )

        tile_menu.pop_up(gx, gy)

    def _toggle_favorite(self, comic_id: int):
        self._library.toggle_favorite(comic_id)
        self._repopulate()

    def _set_favorite(self, comic_id: int, state: bool):
        comic = self._library.get_comic_by_id(comic_id)
        if comic and comic.favorite != state:
            self._library.toggle_favorite(comic_id)
        self._repopulate()

    def _toggle_selection(self, comic_id: int):
        if comic_id in self._selected_ids:
            self._selected_ids.discard(comic_id)
        else:
            self._selected_ids.add(comic_id)
        if comic_id in self._comic_tiles:
            self._comic_tiles[comic_id].set_selected(comic_id in self._selected_ids)
            self._comic_tiles[comic_id].update()
        if self._selection_mode:
            self._sync_selection_header()

    def _add_comics_to_shelf(self, comic_ids: list[int], shelf_id: int) -> None:
        for cid in comic_ids:
            self._library.add_comic_to_shelf(cid, shelf_id)
        self.shelf_changed.emit()

    def _toggle_comic_in_shelf(self, comic_id: int, shelf_id: int, add: bool):
        if add:
            self._library.add_comic_to_shelf(comic_id, shelf_id)
        else:
            self._library.remove_comic_from_shelf(comic_id, shelf_id)
        self.shelf_changed.emit()

    def _add_folder_to_shelf(self, folder_path: str, shelf_id: int) -> None:
        n = self._library.add_folder_to_shelf(folder_path, shelf_id)
        shelf = next((s for s in self._library.get_shelves() if s.id == shelf_id), None)
        shelf_name = shelf.name if shelf else "shelf"
        folder_name = Path(folder_path).name
        self.window().statusBar().showMessage(
            f"Added {n} comic{'s' if n != 1 else ''} from “{folder_name}” to “{shelf_name}”",
            4000,
        )
        self.shelf_changed.emit()

    def _remove_comics_from_current_shelf(self, comic_ids: list[int]):
        if self._current_shelf_id is not None:
            for cid in comic_ids:
                self._library.remove_comic_from_shelf(cid, self._current_shelf_id)
            self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    # ----- Batch tools -----

    def _selected_comics_for_batch(self, comic_ids: list[int]) -> list[Comic]:
        comics: list[Comic] = []
        for cid in comic_ids:
            comic = self._library.get_comic_by_id(cid)
            if comic:
                comics.append(comic)
        return comics

    def _plan_batch_convert(self, comic_ids: list[int]) -> None:
        plan = plan_convert_to_cbz(self._selected_comics_for_batch(comic_ids))
        self._confirm_and_run_batch(plan, "Convert to CBZ")

    def _plan_batch_rename(self, comic_ids: list[int]) -> None:
        plan = plan_rename_from_metadata(self._selected_comics_for_batch(comic_ids))
        self._confirm_and_run_batch(plan, "Rename from Metadata")

    def _confirm_and_run_batch(self, plan: BatchPlan, title: str) -> None:
        if not plan.tasks:
            skipped = "\n".join(f"- {Path(p).name}: {why}" for p, why in plan.skipped[:8])
            QMessageBox.information(
                self,
                title,
                "No files can be processed."
                + (f"\n\nSkipped:\n{skipped}" if skipped else ""),
            )
            return

        preview = "\n".join(
            f"- {Path(t.source).name} → {Path(t.target).name}"
            for t in plan.tasks[:8]
        )
        if len(plan.tasks) > 8:
            preview += f"\n- ...and {len(plan.tasks) - 8} more"
        skipped = ""
        if plan.skipped:
            skipped = "\n\nSkipped:\n" + "\n".join(
                f"- {Path(p).name}: {why}" for p, why in plan.skipped[:6]
            )
            if len(plan.skipped) > 6:
                skipped += f"\n- ...and {len(plan.skipped) - 6} more"
        reply = QMessageBox.question(
            self,
            title,
            f"Process {len(plan.tasks)} file(s)?\n\n{preview}{skipped}\n\n"
            "Original files are not deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run_batch(plan, title)

    def _run_batch(self, plan: BatchPlan, title: str) -> None:
        self._batch_thread = QThread(self)
        self._batch_worker = BatchWorker(self._library, plan)
        self._batch_worker.moveToThread(self._batch_thread)

        self._batch_progress = QProgressDialog(title, "Cancel", 0, len(plan.tasks), self)
        self._batch_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._batch_progress.canceled.connect(self._batch_worker.cancel)

        self._batch_thread.started.connect(self._batch_worker.run)
        self._batch_worker.progress.connect(self._on_batch_progress)
        self._batch_worker.finished.connect(self._on_batch_finished)
        self._batch_worker.finished.connect(self._batch_thread.quit)
        self._batch_thread.finished.connect(self._batch_worker.deleteLater)
        self._batch_thread.finished.connect(self._batch_thread.deleteLater)
        self._batch_thread.start()

    def _on_batch_progress(self, current: int, total: int, name: str) -> None:
        if not self._batch_progress:
            return
        self._batch_progress.setMaximum(total)
        self._batch_progress.setValue(current)
        self._batch_progress.setLabelText(name)

    def _on_batch_finished(self, result) -> None:
        if self._batch_progress:
            self._batch_progress.close()
        self._batch_thread = None
        self._batch_worker = None
        self._batch_progress = None

        self._clear_selection()
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()

        pieces = [f"Completed: {result.completed}"]
        if result.skipped:
            pieces.append(f"Skipped: {len(result.skipped)}")
        if result.errors:
            pieces.append(f"Errors: {len(result.errors)}")
        detail = "\n".join(pieces)
        if result.errors:
            detail += "\n\n" + "\n".join(
                f"- {Path(p).name}: {err}" for p, err in result.errors[:8]
            )
        QMessageBox.information(self, "Batch Complete", detail)

    # ----- Hide / restore -----

    def _remove_comics_from_library(self, comic_ids: list[int]):
        n = len(comic_ids)
        what = "this comic" if n == 1 else f"these {n} comics"
        reply = QMessageBox.question(
            self, "Remove from Library",
            f"Hide {what} from the app?\n\n"
            "This does not delete anything from your computer — the files stay on "
            "disk. You can bring them back any time from the Hidden view.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            for cid in comic_ids:
                self._library.set_hidden(cid, True)
            self._exit_selection_mode()
            self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    def _restore_comics(self, comic_ids: list[int]):
        for cid in comic_ids:
            self._library.set_hidden(cid, False)
        self._clear_selection()
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()

    def _delete_comics_from_disk(self, comic_ids: list[int]):
        comics = [
            c for cid in comic_ids if (c := self._library.get_comic_by_id(cid)) is not None
        ]
        if not comics:
            return

        n = len(comics)
        what = "this comic" if n == 1 else f"these {n} comics"
        if n == 1:
            detail = f"“{Path(comics[0].file_path).name}”"
        else:
            names = "\n".join(f"• {Path(c.file_path).name}" for c in comics[:6])
            if n > 6:
                names += f"\n• …and {n - 6} more"
            detail = names

        reply = QMessageBox.warning(
            self,
            "Delete from Disk",
            f"Permanently delete {what}?\n\n{detail}\n\n"
            "The file(s) will be removed from your computer. Reading progress, "
            "bookmarks and notes for these comics will also be "
            "removed from Comic Reader.\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.comics_delete_requested.emit(comic_ids)

        errors: list[str] = []
        for cid in comic_ids:
            err = self._library.delete_comic_from_disk(cid)
            if err:
                errors.append(err)

        if errors:
            QMessageBox.warning(
                self,
                "Delete Failed",
                "Some files could not be deleted:\n\n" + "\n".join(errors[:8]),
            )

        self._clear_selection()
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()
        if not errors:
            msg = "Deleted 1 comic" if n == 1 else f"Deleted {n} comics"
            self.window().statusBar().showMessage(msg, 4000)

    # ----- Folder context menu (rescan / cover / hide) -----

    def _on_header_folder_menu(self, pos) -> None:
        if not self._current_folder:
            return
        gp = self._header.mapToGlobal(pos)
        self._show_folder_menu(self._current_folder, gp.x(), gp.y())

    def _on_folder_context_menu(self, folder_path: str, gx: int, gy: int):
        if (
            self._selection_mode
            and folder_path in self._selected_folder_paths
        ):
            self._show_multi_folder_series_menu(list(self._selected_folder_paths), gx, gy)
            return
        self._show_folder_menu(folder_path, gx, gy)

    def _comics_for_folder_menu(self, folder_path: str) -> list[Comic]:
        """Comics in a folder tile — shelf-filtered on shelf grids, unsorted on home."""
        if self._show_hidden_mode:
            return []
        if self._current_shelf_id is not None:
            return self._library.get_comics_in_shelf_for_folder(
                self._current_shelf_id, folder_path
            )
        return self._library.get_comics_below(folder_path)

    def _known_folder_paths(self, shelf_ids: list[int] | None = None) -> set[str]:
        """Distinct parent_dir paths visible for the current batch context."""
        if shelf_ids:
            paths: set[str] = set()
            for shelf_id in shelf_ids:
                for comic in self._library.get_comics_in_shelf(shelf_id):
                    paths.add(str(Path(comic.file_path).parent))
            return paths
        if self._current_shelf_id is not None:
            return {
                str(Path(c.file_path).parent)
                for c in self._library.get_comics_in_shelf(self._current_shelf_id)
            }
        return {
            str(Path(c.file_path).parent)
            for c in self._library.get_unsorted_comics()
        }

    def _expand_folder_paths_to_subfolders(
        self, root_paths: list[str], shelf_ids: list[int] | None = None
    ) -> list[str]:
        """Include every nested subfolder under the selected folder roots."""
        known = self._known_folder_paths(shelf_ids)
        expanded: set[str] = set()
        for root in root_paths:
            for path in known:
                if is_inside(path, root):
                    expanded.add(path)
        return sorted(expanded)

    def _comics_for_batch_folder(
        self, folder_path: str, shelf_ids: list[int] | None = None
    ) -> list[Comic]:
        if shelf_ids:
            by_id: dict[int, Comic] = {}
            for shelf_id in shelf_ids:
                for comic in self._library.get_comics_in_shelf_for_folder(
                    shelf_id, folder_path
                ):
                    by_id[comic.id] = comic
            return list(by_id.values())
        if self._current_shelf_id is not None or self._show_hidden_mode:
            return self._comics_for_folder_menu(folder_path)
        return self._library.get_comics_in_folder(folder_path)

    def _show_multi_shelf_series_menu(
        self, shelf_ids: list[int], gx: int, gy: int
    ) -> None:
        folder_paths = sorted(self._known_folder_paths(shelf_ids))
        n = len(shelf_ids)
        label = f"{n} bookshelf" if n == 1 else f"{n} bookshelves"
        self._show_multi_folder_series_menu(
            folder_paths, gx, gy, shelf_ids=shelf_ids, selection_label=label
        )

    def _show_multi_folder_series_menu(
        self,
        folder_paths: list[str],
        gx: int,
        gy: int,
        *,
        shelf_ids: list[int] | None = None,
        selection_label: str | None = None,
    ) -> None:
        menu = themes.make_menu(self)
        self._add_series_entries(menu, folder_paths, shelf_ids, selection_label)
        menu.exec(QPoint(gx, gy))

    def _add_series_entries(self, menu, folder_paths: list[str], shelf_ids: list[int] | None = None,
                            selection_label: str | None = None) -> None:
        expanded = self._expand_folder_paths_to_subfolders(folder_paths, shelf_ids)
        series_menu = menu.addMenu("Series")
        eligible = [
            fp
            for fp in expanded
            if len(self._comics_for_batch_folder(fp, shelf_ids)) >= 2
        ]
        if eligible:
            if selection_label:
                scope = selection_label
            else:
                n_roots = len(folder_paths)
                n_all = len(expanded)
                scope = f"{n_roots} folder{'s' if n_roots != 1 else ''}"
                if n_all > n_roots:
                    scope += f", {n_all} subfolders"
            series_menu.addAction(
                themes.menu_text(f"Set chapter order ({scope})")
            ).triggered.connect(
                lambda: self._set_chapter_order_for_folders(
                    folder_paths, shelf_ids=shelf_ids
                )
            )
            series_menu.addAction(
                themes.menu_text(f"Link as reading series… ({scope})")
            ).triggered.connect(
                lambda: self._group_as_series_for_folders(
                    folder_paths, shelf_ids=shelf_ids
                )
            )
        else:
            empty = series_menu.addAction("Need 2+ comics per folder")
            empty.setEnabled(False)

    def _persist_folder_chapter_sort(self, folder_paths: list[str]) -> None:
        val = "chapter/asc"
        for folder_path in folder_paths:
            app_settings().setValue(self._folder_sort_settings_key(folder_path), val)

    def _set_chapter_order_for_folders(
        self, folder_paths: list[str], *, shelf_ids: list[int] | None = None
    ) -> None:
        folder_paths = self._expand_folder_paths_to_subfolders(
            folder_paths, shelf_ids
        )
        affected: list[str] = []
        comic_count = 0
        for folder_path in folder_paths:
            comics = self._comics_for_batch_folder(folder_path, shelf_ids)
            if len(comics) < 2:
                continue
            self._library.set_comics_chapter_order([c.id for c in comics])
            affected.append(folder_path)
            comic_count += len(comics)
        if not affected:
            QMessageBox.information(
                self,
                "Set Chapter Order",
                "Each folder needs at least 2 comics.",
            )
            return
        self._persist_folder_chapter_sort(affected)
        self._clear_selection()
        if self._current_folder in affected:
            self._apply_sort("chapter", "asc")
            self._persist_sort()
        self._nav_transition(self._repopulate)
        n = len(affected)
        self.window().statusBar().showMessage(
            f"Set chapter order in {n} folder{'s' if n != 1 else ''}"
            f" ({comic_count} comics)",
            4000,
        )

    def _group_as_series_for_folders(
        self, folder_paths: list[str], *, shelf_ids: list[int] | None = None
    ) -> None:
        from PyQt6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self,
            "Link as Reading Series",
            "Series name (applied separately in each folder):",
        )
        if not ok or not name.strip():
            return
        folder_paths = self._expand_folder_paths_to_subfolders(
            folder_paths, shelf_ids
        )
        affected: list[str] = []
        comic_count = 0
        for folder_path in folder_paths:
            comics = self._comics_for_batch_folder(folder_path, shelf_ids)
            if len(comics) < 2:
                continue
            self._library.group_comics_as_series(
                [c.id for c in comics], name.strip()
            )
            affected.append(folder_path)
            comic_count += len(comics)
        if not affected:
            QMessageBox.information(
                self,
                "Link as Reading Series",
                "Each folder needs at least 2 comics.",
            )
            return
        self._persist_folder_chapter_sort(affected)
        self._clear_selection()
        if self._current_folder in affected:
            self._apply_sort("chapter", "asc")
            self._persist_sort()
        self._nav_transition(self._repopulate)
        n = len(affected)
        self.window().statusBar().showMessage(
            f"Linked {comic_count} comics in {n} folder{'s' if n != 1 else ''}"
            f" as “{name.strip()}”",
            4000,
        )

    def _comics_for_folder_grouping(self, folder_path: str) -> list[Comic]:
        return self._comics_for_folder_menu(folder_path)

    def _show_folder_menu(self, folder_path: str, gx: int, gy: int) -> None:
        menu = themes.TileMenu(parent=self)
        folder_comics = (
            [] if self._show_hidden_mode
            else self._comics_for_folder_grouping(folder_path)
        )

        if folder_comics:
            self._add_reading_entries(menu, [c.id for c in folder_comics])
            folder_scope = self._folder_menu_background_scope(folder_path)
            menu.addAction("Set as background").triggered.connect(
                lambda: self._set_background(
                    self._effective_folder_cover(folder_path), folder_scope, folder_path=folder_path)
            )
            above, place = [], folder_path
            while place := self._library.parent_in_tree(place):
                above.append(place)
            if above:
                cover_menu = menu.addMenu("Use as cover for")
                for place in above:
                    cover_menu.addAction(themes.menu_text(Path(place).name)).triggered.connect(
                        lambda checked=False, p=place: self._use_folder_as_cover(folder_path, p))

        tile_menu, menu = menu, menu.addMenu("More")
        series_menu = menu.addMenu("Series")
        series_menu.addAction("Scan for series").triggered.connect(
            lambda: self._scan_series_in_folder(folder_path)
        )
        subfolders = self._expand_folder_paths_to_subfolders([folder_path])
        batch_eligible = [
            fp
            for fp in subfolders
            if len(self._comics_for_batch_folder(fp)) >= 2
        ]
        if batch_eligible:
            series_menu.addAction("Set chapter order").triggered.connect(
                lambda: self._set_chapter_order_for_folders([folder_path])
            )
            series_names = {c.series for c in folder_comics if c.series}
            if len(series_names) == 1 and folder_comics and all(c.series for c in folder_comics):
                series_name = next(iter(series_names))
                series_menu.addAction("Ungroup series").triggered.connect(
                    lambda: self._remove_series_link(folder_path, series_name)
                )
            else:
                series_menu.addAction("Link as reading series…").triggered.connect(
                    lambda: self._group_as_series_for_folders([folder_path])
                )
        series_menu.addSeparator()
        series_menu.addAction("Series reading settings…").triggered.connect(
            lambda: self._show_series_reading_settings(folder_path, folder_comics)
        )

        if self._show_hidden_mode:
            tile_menu.pop_up(gx, gy)
            return

        manual_shelves = [s for s in self._library.get_shelves() if s.kind == "manual"]
        if manual_shelves:
            move_menu = menu.addMenu("Move folder to shelf")
            for shelf in manual_shelves:
                sid = shelf.id
                move_menu.addAction(themes.menu_text(shelf.name)).triggered.connect(
                    lambda checked=False, fp=folder_path, s=sid: self._add_folder_to_shelf(fp, s)
                )

        menu.addSeparator()
        menu.addAction("Choose cover image…").triggered.connect(
            lambda: self._set_folder_cover_from_image(folder_path)
        )
        if self._library.get_folder_cover(folder_path):
            menu.addAction("Reset cover to default").triggered.connect(
                lambda: self._reset_folder_cover(folder_path)
            )
        folder_scope = self._folder_menu_background_scope(folder_path)
        bg_noun = self._background_noun(folder_scope)
        if self._scope_has_own_background(folder_scope):
            menu.addAction(f"Clear {bg_noun} background").triggered.connect(
                lambda: self._clear_background(folder_scope)
            )
        menu.addSeparator()
        menu.addAction("Hide this folder").triggered.connect(
            lambda: self._hide_folder(folder_path)
        )
        tile_menu.pop_up(gx, gy)

    def _show_series_reading_settings(self, folder_path: str, folder_comics: list) -> None:
        series_names = sorted({c.series for c in folder_comics if c.series})
        if not series_names:
            QMessageBox.information(
                self, "Series Settings",
                "No series found in this folder. Use Series → Scan for series first."
            )
            return
        if len(series_names) == 1:
            series_name = series_names[0]
        else:
            series_name, ok = QInputDialog.getItem(
                self,
                "Series Settings",
                "Choose a series:",
                series_names,
                0,
                False,
            )
            if not ok:
                return
        current = self._library.get_series_reading_settings(folder_path, series_name)

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Series settings — {series_name}")
        layout = QFormLayout(dlg)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        fit_options = [("Inherit", None), ("Fit page", "page"), ("Fit width", "width"),
                       ("Fit height", "height"), ("Actual size", "actual")]
        fit_combo = QComboBox()
        for label, _ in fit_options:
            fit_combo.addItem(label)
        fit_combo.setCurrentIndex(
            next((i for i, (_, v) in enumerate(fit_options) if v == current.fit_mode), 0)
        )
        layout.addRow("Fit mode:", fit_combo)

        mode_options = [("Inherit", None), ("Single page", "single"), ("Webtoon scroll", "webtoon")]
        mode_combo = QComboBox()
        for label, _ in mode_options:
            mode_combo.addItem(label)
        mode_combo.setCurrentIndex(
            next((i for i, (_, v) in enumerate(mode_options) if v == current.reading_mode), 0)
        )
        layout.addRow("Reading mode:", mode_combo)

        spread_options = [("Inherit", None), ("On", True), ("Off", False)]
        spread_combo = QComboBox()
        for label, _ in spread_options:
            spread_combo.addItem(label)
        spread_combo.setCurrentIndex(
            next((i for i, (_, v) in enumerate(spread_options) if v == current.spread), 0)
        )
        layout.addRow("Spread mode:", spread_combo)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        layout.addRow(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        self._library.set_series_reading_settings(
            folder_path,
            series_name,
            ReadingSettings(
                fit_mode=fit_options[fit_combo.currentIndex()][1],
                reading_mode=mode_options[mode_combo.currentIndex()][1],
                spread=spread_options[spread_combo.currentIndex()][1],
            ),
        )
        self.window().statusBar().showMessage(
            f"Series settings saved for “{series_name}”", 4000
        )

    def _rename_folder(self, folder_path: str) -> None:
        current_name = Path(folder_path).name
        new_name, ok = QInputDialog.getText(
            self,
            "Rename Folder",
            "New folder name:",
            text=current_name,
        )
        if not ok or not new_name.strip():
            return
        try:
            new_path = self._library.rename_folder(folder_path, new_name.strip())
        except FileExistsError:
            QMessageBox.warning(
                self,
                "Rename Folder",
                "A folder with that name already exists in this location.",
            )
            return
        except FileNotFoundError:
            QMessageBox.warning(
                self,
                "Rename Folder",
                "This folder was not found on disk. Try rescanning the library folder.",
            )
            return
        except ValueError as exc:
            QMessageBox.warning(self, "Rename Folder", str(exc))
            return
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Rename Folder",
                f"Could not rename the folder:\n{exc}",
            )
            return

        if self._current_folder == folder_path:
            self._current_folder = new_path
        self._migrate_folder_backgrounds(folder_path, new_path)
        self._nav_transition(self._repopulate)
        self.window().statusBar().showMessage(
            f"Folder renamed to “{Path(new_path).name}”",
            4000,
        )

    def _use_comic_as_folder_cover(self, comic_id: int) -> None:
        comic = self._library.get_comic_by_id(comic_id)
        if comic is None or not comic.cover_path:
            QMessageBox.information(
                self,
                "Set Folder Cover",
                "This comic does not have a cover image yet.",
            )
            return
        folder_path = str(Path(comic.file_path).parent)
        self._library.set_folder_cover(folder_path, comic.cover_path)
        self._library.went_into(folder_path)
        self._nav_transition(self._repopulate)
        folder_name = Path(folder_path).name
        shown = comic_name(comic)
        self.window().statusBar().showMessage(
            f"Folder “{folder_name}” now uses the cover from “{shown}”",
            4000,
        )

    def _use_folder_as_cover(self, folder_path: str, place: str) -> None:
        """Give *place*, a folder above, the cover of *folder_path*. It stays until another is chosen."""
        cover = self._effective_folder_cover(folder_path)
        if not cover:
            self.window().statusBar().showMessage("This folder has no cover yet", 4000)
            return
        self._library.set_folder_cover(place, cover)
        self._library.went_into(place)
        self._nav_transition(self._repopulate)
        self.window().statusBar().showMessage(
            f"Folder “{Path(place).name}” now keeps the cover of “{Path(folder_path).name}”", 4000)

    def _set_folder_cover_from_image(self, folder_path: str):
        from thumbnails import folder_cover_path_for, generate_thumbnail_from_image
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Cover Image", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)",
        )
        if not path:
            return
        out = folder_cover_path_for(folder_path)
        if generate_thumbnail_from_image(path, out):
            self._library.set_folder_cover(folder_path, str(out))
            self._nav_transition(self._repopulate)
        else:
            QMessageBox.warning(
                self, "Choose Cover Image", "Could not load that image file."
            )

    def _reset_folder_cover(self, folder_path: str):
        self._library.clear_folder_cover(folder_path)
        self._nav_transition(self._repopulate)

    # ----- Per-bookshelf (shelf) cover -----

    def _set_shelf_cover_from_image(self, shelf_id: int):
        from thumbnails import copy_image_as_cover, shelf_cover_path_for
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Cover Image", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)",
        )
        if not path:
            return
        out = shelf_cover_path_for(shelf_id)
        if not copy_image_as_cover(path, out):
            QMessageBox.warning(
                self, "Choose Cover Image", "Could not load that image file."
            )
            return
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()

    def _clear_shelf_cover(self, shelf_id: int):
        from thumbnails import shelf_cover_path_for
        try:
            shelf_cover_path_for(shelf_id).unlink(missing_ok=True)
        except OSError:
            pass
        self._nav_transition(self._repopulate)
        self.shelf_changed.emit()

    # ----- Per-comic cover override -----

    def _set_comic_cover_from_page(self, comic_id: int):
        from archive_handler import open_comic
        from thumbnails import (
            comic_cover_override_path_for,
            generate_thumbnail_from_bytes,
        )
        comic = self._library.get_comic_by_id(comic_id)
        if comic is None:
            return
        if not Path(on_disk(comic.file_path)).exists():
            QMessageBox.warning(
                self, "Set Cover",
                "This comic's file is no longer on your computer:\n"
                f"{comic.file_path}\n\n"
                "You can still use “Choose cover image…”, or remove the comic from "
                "your library.",
            )
            return
        try:
            with open_comic(comic.file_path) as reader:
                total = reader.page_count()
                if total <= 0:
                    QMessageBox.warning(self, "Set Cover", "This comic has no pages.")
                    return
                page, ok = QInputDialog.getInt(
                    self, "Set Cover from Page",
                    f"Page number (1–{total}):", 1, 1, total,
                )
                if not ok:
                    return
                page_bytes = reader.get_page_bytes(page - 1)
        except Exception as e:
            QMessageBox.warning(self, "Set Cover", f"Could not read that page:\n{e}")
            return
        out = comic_cover_override_path_for(comic_id)
        if generate_thumbnail_from_bytes(page_bytes, out):
            self._library.set_cover_path(comic_id, str(out))
            self._library.set_cover_override(comic_id, True)
            self._nav_transition(self._repopulate)
        else:
            QMessageBox.warning(self, "Set Cover", "Could not build a cover from that page.")

    def _set_comic_cover_from_image(self, comic_id: int):
        from thumbnails import (
            comic_cover_override_path_for,
            generate_thumbnail_from_image,
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Cover Image", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)",
        )
        if not path:
            return
        out = comic_cover_override_path_for(comic_id)
        if generate_thumbnail_from_image(path, out):
            self._library.set_cover_path(comic_id, str(out))
            self._library.set_cover_override(comic_id, True)
            self._nav_transition(self._repopulate)
        else:
            QMessageBox.warning(self, "Choose Cover Image", "Could not load that image file.")

    def _reset_comic_cover(self, comic_id: int):
        from thumbnails import generate_thumbnail, thumbnail_path_for
        comic = self._library.get_comic_by_id(comic_id)
        if comic is None:
            return
        out = thumbnail_path_for(comic_id)
        if generate_thumbnail(comic.file_path, out):
            self._library.set_cover_path(comic_id, str(out))
        self._library.set_cover_override(comic_id, False)
        self._nav_transition(self._repopulate)

    def _hide_folder(self, folder_path: str):
        name = Path(folder_path).name
        reply = QMessageBox.question(
            self, "Hide Folder",
            f"Hide “{name}” and its comics from the app?\n\n"
            "This does not delete anything from your computer — the files stay on "
            "disk. You can bring them back any time from the Hidden view.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._library.hide_folder(folder_path)
            self._nav_transition(self._repopulate)
            self.shelf_changed.emit()

    def _edit_metadata(self, comic_ids: list[int]):
        from metadata_editor import MetadataDialog
        comics = [c for cid in comic_ids if (c := self._library.get_comic_by_id(cid))]
        if not comics:
            return
        comic_tags = {c.id: self._library.get_tags_for_comic(c.id) for c in comics}
        dlg = MetadataDialog(comics, comic_tags=comic_tags, parent=self)
        if dlg.exec():
            changes = dlg.get_changes()
            if changes:
                tags = changes.pop("tags", None)
                is_manga = changes.pop("is_manga", None)
                if changes:
                    for comic in comics:
                        self._library.update_metadata(comic.id, **changes)
                if tags is not None:
                    for comic in comics:
                        self._library.set_tags_for_comic(comic.id, tags)
                if is_manga is not None:
                    for comic in comics:
                        self._library.set_is_manga(comic.id, is_manga)
                self._clear_selection()
                self._nav_transition(self._repopulate)

    def _group_as_series(self, comic_ids: list[int]):
        from PyQt6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(
            self,
            "Link as Reading Series",
            "Series name (issues stay as separate tiles; you'll be offered the "
            "next one when you finish each issue):",
        )
        if ok and name.strip():
            self._library.group_comics_as_series(comic_ids, name.strip())
            self._clear_selection()
            self._apply_sort("chapter", "asc")
            self._persist_sort()
            self._nav_transition(self._repopulate)
            n = len(comic_ids)
            self.window().statusBar().showMessage(
                f"Linked {n} comic{'s' if n != 1 else ''} as “{name.strip()}”",
                4000,
            )

    def _set_chapter_order(self, comic_ids: list[int]):
        if len(comic_ids) < 2:
            return
        self._library.set_comics_chapter_order(comic_ids)
        self._clear_selection()
        self._apply_sort("chapter", "asc")
        self._persist_sort()
        self._repopulate()
        n = len(comic_ids)
        self.window().statusBar().showMessage(
            f"Set {n} comic{'s' if n != 1 else ''} to chapter order",
            4000,
        )

    def _apply_sort(self, sort_by: str, order: str):
        self._sort_by = sort_by
        self._sort_order = order
        if sort_by == "custom":
            self._sync_custom_sort_header()
        elif sort_by == "chapter":
            self._active_display_order_id = None
            self._header.set_custom_sort_label("Chapter order", active=True)
        else:
            self._active_display_order_id = None
            for idx, (_, key, ord_) in enumerate(self._header._SORT_OPTIONS):
                if key == sort_by and ord_ == order:
                    self._header.set_sort_index(idx)
                    break
            self._header.set_custom_sort_label("", active=False)

    def _scan_series_in_folder(self, folder_path: str) -> None:
        linked = self._library.scan_series_in_folder(folder_path)
        self._nav_transition(self._repopulate)
        if linked:
            self.window().statusBar().showMessage(
                f"Linked {linked} comic{'s' if linked != 1 else ''} into series",
                4000,
            )
        else:
            self.window().statusBar().showMessage(
                "No new series links found in this folder",
                4000,
            )

    def _remove_series_link(self, folder_path: str, series_name: str) -> None:
        """Clear series metadata — stops continue-to-next at end of issue."""
        comics = self._library.get_comics_in_series(folder_path, series_name)
        for c in comics:
            self._library.update_metadata(c.id, series=None)
        self._nav_transition(self._repopulate)

    def _remove_comics_from_series(self, comic_ids: list[int]) -> None:
        for cid in comic_ids:
            self._library.update_metadata(cid, series=None)
        self._clear_selection()
        self._nav_transition(self._repopulate)

    # ----- Per-view bookshelf backgrounds -----

    def _comic_id_from_thumb_path(self, cover_path: str) -> int | None:
        """Parse a comic id from a cached cover thumbnail filename, if possible."""
        name = Path(cover_path).name
        if name.startswith("cover_override_") and name.endswith(".jpg"):
            stem = name[len("cover_override_") : -4]
        elif name.endswith(".jpg"):
            stem = name[:-4]
        else:
            return None
        try:
            return int(stem)
        except ValueError:
            return None

    @staticmethod
    def _thumb_jpeg_bytes(image: QImage) -> bytes:
        """Match the JPEG bytes ``generate_thumbnail_from_bytes`` would write."""
        from PyQt6.QtCore import QBuffer, QIODevice

        from thumbnails import THUMB_MAX_HEIGHT, THUMB_MAX_WIDTH, THUMB_QUALITY

        thumb = image.scaled(
            THUMB_MAX_WIDTH,
            THUMB_MAX_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        thumb.save(buf, "JPEG", THUMB_QUALITY)
        return bytes(buf.data())

    def _find_cover_override_page(self, comic_id: int, thumb_path: str) -> int:
        """Find which comic page produced a manual cover override thumbnail."""
        from archive_handler import open_comic

        try:
            ref = Path(thumb_path).read_bytes()
        except OSError:
            return 0

        comic = self._library.get_comic_by_id(comic_id)
        if comic is None or not Path(on_disk(comic.file_path)).exists():
            return 0

        try:
            with open_comic(comic.file_path) as reader:
                for i in range(reader.page_count()):
                    page = QImage.fromData(reader.get_page_bytes(i))
                    if page.isNull():
                        continue
                    if self._thumb_jpeg_bytes(page) == ref:
                        return i
        except Exception:
            pass
        return 0

    def _comic_page_image(
        self, comic_id: int, page: int = 0, min_long_side: int = 0
    ) -> QImage | None:
        from archive_handler import render_page_qimage

        comic = self._library.get_comic_by_id(comic_id)
        if comic is None or not Path(on_disk(comic.file_path)).exists():
            return None
        return render_page_qimage(comic.file_path, page, min_long_side)

    def _parse_bg_entry(self, raw: str) -> dict | None:
        """Parse a stored background entry — v2 JSON spec or legacy image path."""
        if not raw:
            return None
        if raw.startswith("{"):
            try:
                spec = json.loads(raw)
            except (json.JSONDecodeError, TypeError, ValueError):
                return None
            if isinstance(spec, dict) and spec.get("v") == 2:
                return spec
            return None
        if Path(raw).exists():
            return {"v": 1, "path": raw}
        return None

    @staticmethod
    def _encode_bg_entry(spec: dict) -> str:
        if spec.get("v") == 2:
            return json.dumps(spec, separators=(",", ":"))
        return spec.get("path", "")

    def _build_bg_spec(
        self,
        cover_path: str | None,
        *,
        comic_id: int | None = None,
        folder_path: str | None = None,
    ) -> dict | None:
        """Build a v2 background spec that keeps a link back to full-resolution source."""
        cid = comic_id
        if cid is None and cover_path:
            cid = self._comic_id_from_thumb_path(cover_path)
        if cid is None and folder_path and cover_path:
            for comic in self._library.get_comics_in_folder(folder_path):
                if comic.cover_path == cover_path:
                    cid = comic.id
                    break

        if cid is not None:
            page = 0
            if cover_path and Path(cover_path).name.startswith("cover_override_"):
                page = self._find_cover_override_page(cid, cover_path)
            elif cover_path:
                comic = self._library.get_comic_by_id(cid)
                if comic and comic.cover_override:
                    page = self._find_cover_override_page(cid, cover_path)
            return {"v": 2, "comic_id": cid, "page": page}

        if folder_path and cover_path:
            img = QImage(cover_path) if Path(cover_path).exists() else QImage()
            if img.isNull() or max(img.width(), img.height()) < 800:
                for comic in self._library.get_comics_in_folder(folder_path):
                    if comic.cover_path:
                        spec = self._build_bg_spec(
                            comic.cover_path, comic_id=comic.id, folder_path=folder_path
                        )
                        if spec:
                            return spec

        if cover_path and Path(cover_path).exists():
            img = QImage(cover_path)
            if not img.isNull():
                return {"v": 2, "path": cover_path}
        return None

    def _folder_path_from_scope_key(self, scope_key: str) -> str | None:
        if scope_key.startswith("folder:"):
            return scope_key[len("folder:"):]
        if "+folder:" in scope_key:
            return scope_key.split("+folder:", 1)[1]
        return None

    def _normalize_bg_entry(self, raw: str, scope_key: str = "") -> str | None:
        """Upgrade legacy thumbnail paths to v2 specs that render from full comic pages."""
        spec = self._parse_bg_entry(raw)
        if spec is None:
            return None
        if spec.get("v") == 2:
            if self._source_image_from_spec(spec) is not None:
                return self._encode_bg_entry(spec)
            return None

        path = spec.get("path", "")
        if not path:
            return None

        upgraded = self._build_bg_spec(
            path, folder_path=self._folder_path_from_scope_key(scope_key)
        )
        if upgraded and self._source_image_from_spec(upgraded) is not None:
            return self._encode_bg_entry(upgraded)
        if Path(path).exists():
            fallback = {"v": 2, "path": path}
            if self._source_image_from_spec(fallback) is not None:
                return self._encode_bg_entry(fallback)
        return None

    def _source_image_from_spec(
        self, spec: dict | None, min_long_side: int = 0
    ) -> QImage | None:
        """Load the full-resolution source image for a background spec."""
        if not spec:
            return None
        img: QImage | None = None
        if spec.get("v") == 2:
            if "comic_id" in spec:
                img = self._comic_page_image(
                    spec["comic_id"], spec.get("page", 0), min_long_side
                )
            else:
                path = spec.get("path")
                if path and Path(path).exists():
                    loaded = QImage(path)
                    img = loaded if not loaded.isNull() else None
                    if img is not None and min_long_side > 0:
                        from archive_handler import _scale_qimage_min_long_side
                        img = _scale_qimage_min_long_side(img, min_long_side)
        else:
            path = spec.get("path")
            if path and Path(path).exists():
                loaded = QImage(path)
                img = loaded if not loaded.isNull() else None
        if img is None or max(img.width(), img.height()) < 200:
            return None
        return img

    def _migrate_all_background_entries(self) -> None:
        """Upgrade every saved background from low-res thumbnails to v2 comic-linked specs."""
        data = self._load_background_map()
        if not data:
            return
        changed = False
        new_data: dict[str, str] = {}
        for key, raw in data.items():
            if isinstance(raw, str) and raw.startswith('{"v":2'):
                spec = self._parse_bg_entry(raw)
                if spec and "comic_id" in spec:
                    # Re-renders from the comic file, so it survives a cache purge.
                    # Keep it even if the page can't be decoded right now (the file
                    # may be temporarily unavailable) — never silently drop it.
                    new_data[key] = raw
                elif spec and self._source_image_from_spec(spec) is not None:
                    new_data[key] = raw
                else:
                    changed = True
                continue
            normalized = self._normalize_bg_entry(raw, key)
            if normalized:
                new_data[key] = normalized
                if normalized != raw:
                    changed = True
            else:
                changed = True
        if changed or len(new_data) != len(data):
            self._save_background_map(new_data)

    def _effective_folder_cover(self, folder_path: str) -> str | None:
        """The cover image a folder shows — the chosen one, else its first comic's."""
        return self._library.folder_picture(folder_path)[0]

    def _current_scope_parts(self) -> list:
        """Identify the bookshelf view the user is looking at right now."""
        if self._currently_reading_mode:
            return ["currently_reading"]
        if self._bookmarks_mode:
            return ["bookmarks"]
        if self._show_hidden_mode:
            return ["hidden"]
        if self._current_shelf_id is not None:
            if self._current_folder is not None:
                return ["shelf", self._current_shelf_id, "folder", self._current_folder]
            return ["shelf", self._current_shelf_id]
        if self._current_folder is not None:
            return ["folder", self._current_folder]
        return ["library"]

    def _folder_menu_background_scope(self, folder_path: str) -> list:
        """Background target for a folder/header menu — always the view on screen.

        From the library grid this is the library itself; from a shelf grid it's the
        shelf; from inside a folder it's that folder. The folder's cover art is used
        as the source image, but it sets the background of whatever you're looking at.
        """
        return self._current_scope_parts()

    def _scope_map_key(self, parts: list) -> str:
        """Flat map key — folder paths stay in the value, never in QSettings key names."""
        if parts[0] == "library":
            return "home"           # "library" is what versions before the random picture saved
        if parts[0] == "currently_reading":
            return "currently_reading"
        if parts[0] == "bookmarks":
            return "bookmarks"
        if parts[0] == "hidden":
            return "hidden"
        if parts[0] == "folder":
            return f"folder:{parts[1]}"
        if parts[0] == "shelf" and len(parts) == 2:
            return f"shelf:{parts[1]}"
        if parts[0] == "shelf" and len(parts) == 4 and parts[2] == "folder":
            return f"shelf:{parts[1]}+folder:{parts[3]}"
        return json.dumps(parts, separators=(",", ":"))

    def _background_noun(self, parts: list) -> str:
        """The word used in menu labels, e.g. 'Set as <noun> background'."""
        if "folder" in parts:
            return "folder"
        return {
            "library": "library",
            "shelf": "shelf",
            "currently_reading": "currently reading",
            "bookmarks": "bookmarks",
            "hidden": "hidden",
        }.get(parts[0], "view")

    def _scope_label(self, parts: list) -> str:
        if parts[0] == "library":
            return "Library"
        if parts[0] == "currently_reading":
            return "Currently Reading"
        if parts[0] == "bookmarks":
            return "Bookmarks"
        if parts[0] == "hidden":
            return "Hidden"
        if parts[0] == "folder":
            return Path(parts[1]).name
        if parts[0] == "shelf" and len(parts) == 2:
            for shelf in self._library.get_shelves():
                if shelf.id == parts[1]:
                    return shelf.name
            return "Shelf"
        if parts[0] == "shelf" and len(parts) == 4 and parts[2] == "folder":
            return Path(parts[3]).name
        return "view"

    def _load_background_map(self) -> dict[str, str]:
        try:
            settings = app_settings()
            raw = settings.value(_BG_MAP_KEY) or settings.value("bookshelf.background_map")
            if isinstance(raw, str) and raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return {
                        k: v for k, v in data.items()
                        if isinstance(k, str) and isinstance(v, str)
                    }
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        return {}

    def _save_background_map(self, data: dict[str, str]) -> None:
        settings = app_settings()
        settings.setValue(_BG_MAP_KEY, json.dumps(data, separators=(",", ":")))
        settings.sync()

    def _read_background_spec_for_parts(self, parts: list) -> dict | None:
        try:
            stored = self._load_background_map().get(self._scope_map_key(parts))
        except Exception:
            return None
        if not isinstance(stored, str) or not stored:
            return None
        spec = self._parse_bg_entry(stored)
        if spec is None or self._source_image_from_spec(spec) is None:
            return None
        return spec

    def _any_folder(self) -> str | None:
        """The picture behind the Library page and every page that is not a folder:
        another one each time such a page is opened."""
        if self._random_backdrop is None or self._random_backdrop in self._no_picture:
            self._random_backdrop = self._pick_folder()
        return self._random_backdrop

    def _pick_folder(self, last: str | None = None) -> str | None:
        """The comic on a folder picked at random, not the last one if there are others."""
        folders = [f.path for f in self._library.get_folders()]
        random.shuffle(folders)
        for path in folders:
            cover, comic = self._library.folder_picture(path)
            file = comic.file_path if comic else cover
            if file and file != last and file not in self._no_picture and Path(on_disk(file)).exists():
                return file
        return last

    def picture_for(self, page) -> None:
        """Make another random picture and give it to page.set_ground()."""
        path = self._pick_folder(self._random_backdrop)
        if path is None or self._bg_other is not None:
            return
        dpr = self._background_device_pixel_ratio(self)
        self._bg_other = loader = _BackdropLoader((path, 0, 0, dpr), path, max(1, int(self.width() * dpr)),
                                                  max(1, int(self.height() * dpr)), QColor(_BG), self)

        def ready(_key, image):
            pix = QPixmap.fromImage(image)
            pix.setDevicePixelRatio(dpr)
            page.set_ground(pix)

        def done():
            self._bg_other = None
            loader.deleteLater()

        loader.ready.connect(ready)
        loader.finished.connect(done)
        loader.start()

    def _cover_place(self, parts: list) -> str | None:
        """The folder whose cover is the background of this view; None for other views."""
        return parts[-1] if "folder" in parts else None

    def _scope_has_own_background(self, parts: list | None = None) -> bool:
        parts = parts if parts is not None else self._current_scope_parts()
        if (place := self._cover_place(parts)) is not None and self._library.get_folder_cover(place):
            return True
        return self._read_background_spec_for_parts(parts) is not None

    def _migrate_background_cover_paths(self) -> None:
        """Repoint any background image paths from the old cache dir to persistent storage.

        Mirrors the DB cover-path migration so a saved background whose source was a
        cached image keeps resolving after covers move out of the purgeable cache.
        """
        try:
            from thumbnails import legacy_cover_base, cover_store_base
        except Exception:
            return
        old = legacy_cover_base().rstrip("/") + "/"
        new = cover_store_base().rstrip("/") + "/"
        if old == new:
            return
        data = self._load_background_map()
        if not data:
            return
        changed = False
        for key, value in list(data.items()):
            if old in value:
                data[key] = value.replace(old, new)
                changed = True
        if changed:
            self._save_background_map(data)

    def _maybe_migrate_background_storage(self) -> None:
        """Move old background settings into the map and delete broken per-key entries."""
        settings = app_settings()
        data = self._load_background_map()
        changed = False

        legacy = settings.value(_BG_LEGACY_KEY)
        if isinstance(legacy, str) and legacy and "library" not in data:
            data["library"] = legacy
            settings.remove(_BG_LEGACY_KEY)
            changed = True

        # Prior per-scope format that was safe for library but broke once folder paths
        # were embedded in QSettings key names (slashes confuse macOS plist nesting).
        old_library = settings.value(f'{_BG_OLD_GROUP}/["library"]')
        if isinstance(old_library, str) and old_library and "library" not in data:
            data["library"] = old_library
            changed = True

        # Always delete the old storage shapes — folder paths in key names broke macOS plists.
        settings.remove(_BG_LEGACY_KEY)
        settings.remove(_BG_OLD_GROUP)

        if changed:
            self._save_background_map(data)

    def _migrate_folder_backgrounds(self, old_path: str, new_path: str) -> None:
        data = self._load_background_map()
        changed = False
        pairs = [(f"folder:{old_path}", f"folder:{new_path}")]
        for shelf in self._library.get_shelves():
            pairs.append((
                f"shelf:{shelf.id}+folder:{old_path}",
                f"shelf:{shelf.id}+folder:{new_path}",
            ))
        for old_key, new_key in pairs:
            if old_key in data:
                data[new_key] = data.pop(old_key)
                changed = True
        if changed:
            self._save_background_map(data)

    def _switch_background(self) -> None:
        """Load the background saved for the current shelf/folder/library view."""
        try:
            parts = self._current_scope_parts()
            place = self._cover_place(parts)
            self._bg_spec = self._folder_backdrop = None
            if self._page or self._tags_mode:
                pass                    # not a folder: the random one
            elif place is None:
                self._bg_spec = self._read_background_spec_for_parts(parts)
            else:
                if not self._library.get_folder_cover(place):
                    self._bg_spec = self._read_background_spec_for_parts(parts)
                cover, comic = self._library.folder_picture(place)
                self._folder_backdrop = comic.file_path if comic else cover
                self._no_picture.discard(self._folder_backdrop)     # it may be there again
        except Exception:
            self._bg_spec = None
        self._apply_background()

    def _set_background(
        self,
        cover_path: str | None,
        parts: list | None = None,
        *,
        comic_id: int | None = None,
        folder_path: str | None = None,
    ) -> None:
        parts = parts if parts is not None else self._current_scope_parts()
        if cover_path and (place := self._cover_place(parts)) is not None:
            self._library.set_folder_cover(place, cover_path)       # one picture for both, as in Cover
            if place == self._current_folder:
                self._library.went_into(place)
            self._switch_background()
            self.window().statusBar().showMessage(f"Background set for {self._scope_label(parts)}", 4000)
            return
        scope_key = self._scope_map_key(parts)
        spec = self._build_bg_spec(
            cover_path,
            comic_id=comic_id,
            folder_path=folder_path,
        )
        if spec is None or self._source_image_from_spec(spec) is None:
            QMessageBox.information(
                self, "Set Bookshelf Background",
                "There's no cover image available to use as a background yet.",
            )
            return

        data = self._load_background_map()
        data[scope_key] = self._encode_bg_entry(spec)
        self._save_background_map(data)
        label = self._scope_label(parts)
        if parts == self._current_scope_parts():
            self._bg_spec = spec
            self._apply_background()
        self.window().statusBar().showMessage(f"Background set for {label}", 4000)

    def _clear_background(self, parts: list | None = None) -> None:
        parts = parts if parts is not None else self._current_scope_parts()
        data = self._load_background_map()
        data.pop(self._scope_map_key(parts), None)
        self._save_background_map(data)
        label = self._scope_label(parts)
        if (place := self._cover_place(parts)) is not None:
            self._library.clear_folder_cover(place)
        self._switch_background()
        self.window().statusBar().showMessage(f"Background cleared for {label}", 4000)

    def _build_background_pixmap(self, w: int, h: int) -> QPixmap | None:
        """Cover w x h with the source at the exact minimum zoom, then tint it."""
        # Load the source at native resolution so we control the zoom ourselves.
        src = self._source_image_from_spec(self._bg_spec, 0)
        if src is None:
            return None
        sw, sh = src.width(), src.height()
        if sw <= 0 or sh <= 0:
            return None
        # Exact "cover" scale: fill both dimensions with no margins and no extra
        # zoom beyond what is needed. Overflow is cropped equally from the center.
        scale = max(w / sw, h / sh)
        new_w = max(1, int(round(sw * scale)))
        new_h = max(1, int(round(sh * scale)))
        scaled = src.scaled(
            new_w, new_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        # Compose onto a full-view canvas: center the cover, crop overflow, then
        # dim everything so it sits quietly behind the tiles.
        pix = QPixmap(w, h)
        pix.fill(_BG)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)
        overlay = QColor(_BG)
        overlay.setAlpha(_BG_DIM_ALPHA)
        painter.fillRect(pix.rect(), overlay)
        painter.end()
        return pix

    def _background_device_pixel_ratio(self, vp) -> float:
        dpr = max(vp.devicePixelRatioF(), self.devicePixelRatioF())
        window = self.window()
        if window is not None:
            dpr = max(dpr, window.devicePixelRatioF())
            handle = window.windowHandle()
            if handle is not None:
                dpr = max(dpr, handle.devicePixelRatio())
        return dpr if dpr > 0 else 1.0

    def _apply_background(self) -> None:
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        auto = None
        if not self._bg_spec:
            auto = self._folder_backdrop
            if auto is None or auto in self._no_picture:
                auto = self._any_folder()
            if auto is None:
                self._bg_label.hide()
                return
        dpr = self._background_device_pixel_ratio(self._scroll.viewport())
        key = (str(self._bg_spec or auto), w, h, dpr, _BG.name())
        self._bg_want = key
        if key == self._bg_key:
            self._bg_label.keep()
        else:
            pw, ph = max(1, int(w * dpr)), max(1, int(h * dpr))
            if auto:
                self._load_backdrop(key, auto, pw, ph)
                return
            pix = self._build_background_pixmap(pw, ph)
            if pix is None:
                self._bg_label.hide()
                return
            pix.setDevicePixelRatio(dpr)
            self._bg_key = key
            self._bg_label.setPixmap(pix)
        self._bg_label.setGeometry(0, 0, w, h)
        self._bg_label.lower()
        self._bg_label.show()

    def _load_backdrop(self, key: tuple, path: str, w: int, h: int) -> None:
        """Start making the picture; the one shown stays until it is ready."""
        self._bg_label.expect()
        if self._bg_loader is not None:
            return              # _apply_background runs again when it is done
        self._bg_loader = loader = _BackdropLoader(key, path, w, h, QColor(_BG), self)
        loader.ready.connect(self._on_backdrop)
        loader.finished.connect(self._on_backdrop_done)
        loader.start()

    def _on_backdrop(self, key: tuple, image: QImage) -> None:
        if image.isNull():
            self._no_picture.add(key[0])        # _on_backdrop_done goes on with another
            return
        if key != self._bg_want:
            return              # another page was opened meanwhile
        self._bg_key = key
        pix = QPixmap.fromImage(image)
        pix.setDevicePixelRatio(key[3])
        self._bg_label.setPixmap(pix)

    def _on_backdrop_done(self) -> None:
        self._bg_loader.deleteLater()
        self._bg_loader = None
        self._apply_background()

    def stop_backdrop(self) -> None:
        if self._bg_loader is not None:
            self._bg_loader.finished.disconnect()
            self._bg_loader.wait(3000)
        if self._bg_other is not None:
            self._bg_other.ready.disconnect()
            self._bg_other.wait(3000)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_background()

    # ----- the keyboard in the grid -----

    def _on_tile_pressed(self, tile) -> None:
        self._focus_at = next((i for i, one in self._tiles.items() if one is tile), self._focus_at)
        self._scroll.setFocus(Qt.FocusReason.MouseFocusReason)
        self._show_focus(False)

    def _show_focus(self, on: bool) -> None:
        self._focus_shown = on and bool(self._tiles)
        if not self._focus_shown:
            self._focus_frame.hide()
            return
        self._focus_at = max(0, min(self._focus_at, len(self._grid_items) - 1))
        tile = self._tile_at(self._focus_at)
        self._focus_frame.setParent(self._grid_widget)
        self._focus_frame.setGeometry(
            QRect(tile.mapTo(self._grid_widget, QPoint(0, 0)), tile.size()).adjusted(-2, -2, 2, 2))
        self._focus_frame.show()
        self._focus_frame.raise_()

    def _tile_at(self, index: int) -> _Tile:
        if index not in self._tiles:
            top = self._tile_box.y() + index // max(1, self._last_n_cols) * (tile_height() + ROW_SPACING)
            self._make_rows(top, top + 1)
        return self._tiles[index]

    def _tile_top(self, index: int) -> int:
        return self._tile_at(index).mapTo(self._grid_widget, QPoint(0, 0)).y()

    def _tiles_in_view(self) -> list[int]:
        """Tiles that can be seen from top to bottom."""
        top = self._scroll.verticalScrollBar().value()
        end = top + self._scroll.viewport().height()
        return [i for i, tile in sorted(self._tiles.items())
                if top <= self._tile_top(i) and self._tile_top(i) + tile.height() <= end]

    def _grid_key(self, key) -> bool:
        """Move between the tiles; the page jumps just far enough to show the row."""
        if not self._tiles:
            return False
        K, last, cols = Qt.Key, len(self._grid_items) - 1, max(1, self._last_n_cols)
        at = min(self._focus_at, last)
        if key in (K.Key_Return, K.Key_Enter, K.Key_Space):
            if self._focus_shown:
                tile = self._tile_at(at)
                tile._toggle_selected() if self._selection_mode else tile._on_click()
            return True
        if key in (K.Key_PageDown, K.Key_PageUp):
            down = key == K.Key_PageDown
            seen = self._tiles_in_view() or [at]
            edge = seen[-1] if down else seen[0]
            if at == edge or (at > edge) == down:
                rows = max(1, self._scroll.viewport().height() // (tile_height() + ROW_SPACING))
                edge = at + (rows if down else -rows) * cols
            goal = edge
        elif key in (K.Key_Home, K.Key_End):
            goal = 0 if key == K.Key_Home else last
        else:
            step = {K.Key_Left: -1, K.Key_Right: 1, K.Key_Up: -cols, K.Key_Down: cols}.get(key)
            if step is None:
                return False
            goal = at + step
            if goal < 0 or goal > last and at // cols == last // cols:
                goal = at
        self._focus_at = max(0, min(last, goal))
        self._wheel.stop()
        bar, view = self._scroll.verticalScrollBar(), self._scroll.viewport().height()
        top = self._tile_top(self._focus_at)
        if self._focus_at < cols:
            bar.setValue(0)
        elif top < bar.value():
            bar.setValue(top - ROW_SPACING)
        elif top + tile_height() > bar.value() + view:
            bar.setValue(top + tile_height() + ROW_SPACING - view)
        self._show_focus(True)
        return True

    _GRID_KEYS = {
        Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp,
        Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_Return, Qt.Key.Key_Enter,
        Qt.Key.Key_Space,
    }

    def eventFilter(self, obj, event):
        if obj is self._grid_widget and event.type() == QEvent.Type.Move:
            if self._page_y:
                self._hold_page()
            return False
        if obj is self._scroll:
            kind = event.type()
            if kind == QEvent.Type.ShortcutOverride and event.key() in self._GRID_KEYS and self._tiles:
                event.accept()
                return True
            if kind == QEvent.Type.KeyPress and event.key() in self._GRID_KEYS and self._tiles:
                return self._grid_key(event.key())
            if kind == QEvent.Type.FocusIn and event.reason() in (
                    Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
                self._show_focus(True)
            elif kind == QEvent.Type.FocusOut:
                self._show_focus(False)
        if obj is self._scroll.viewport():
            if event.type() == QEvent.Type.Resize:
                self._apply_background()
                self._on_scrolled(self._scroll.verticalScrollBar().value())
            elif self._can_reorder_grid():
                et = event.type()
                if et == QEvent.Type.DragMove:
                    mime = event.mimeData()
                    if mime.hasFormat(_GRID_REORDER_MIME):
                        global_pos = event.globalPosition().toPoint()
                        hit = self._hit_test_reorder_insert(global_pos)
                        self._clear_reorder_drop_hints()
                        if hit is not None:
                            idx, insert_after = hit
                            if 0 <= idx < len(self._ordered_tiles):
                                side = "right" if insert_after else "left"
                                _set_reorder_drop_hint(self._ordered_tiles[idx], side)
                        event.acceptProposedAction()
                        return True
                elif et in (QEvent.Type.DragLeave, QEvent.Type.Drop):
                    if et == QEvent.Type.Drop and event.mimeData().hasFormat(_GRID_REORDER_MIME):
                        dragged = bytes(
                            event.mimeData().data(_GRID_REORDER_MIME)
                        ).decode()
                        self._reorder_at_global_pos(
                            dragged, event.globalPosition().toPoint()
                        )
                        event.acceptProposedAction()
                        return True
                    self._clear_reorder_drop_hints()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_background()
        if self._n_cols() != self._last_n_cols:
            self._repopulate()
