"""Widget that displays comic pages with zoom and fit modes."""

from __future__ import annotations

from enum import Enum
import math
import time

from PyQt6.QtCore import Qt, QEasingCurve, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QThread, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolTip, QWidget

import icons
import themes
from preloader import decode
import motion
from smooth_scroll import SmoothWheelScroller
from touchpad import PX, Swipe
from touchpad_fingers import fingers as real_fingers

BACK_ZONE, FORWARD_ZONE = 0.18, 0.26    # of the width; a click between them shows the bars


def click_zone(x: float, width: float, rtl: bool = False) -> int:
    """What a click at *x* does: -1 back, 1 forward, 0 neither."""
    left, right = (FORWARD_ZONE, BACK_ZONE) if rtl else (BACK_ZONE, FORWARD_ZONE)
    side = -1 if x < width * left else 1 if x > width * (1 - right) else 0
    return -side if rtl else side

_SLIDE_DURATION_MS = 120


def _hex_to_rgba(hex_color: str, alpha: int) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"


class FitMode(Enum):
    ACTUAL_SIZE = "actual"
    FIT_WIDTH = "width"
    FIT_HEIGHT = "height"
    FIT_PAGE = "page"


class ReadingMode(Enum):
    SINGLE = "single"
    WEBTOON = "webtoon"


def make_spread_pixmap_from_images(
    img1: QImage | None, img2: QImage | None, rtl: bool = False, stacked: bool = False,
    ground=Qt.GlobalColor.black,
) -> QPixmap:
    """Compose two pre-decoded pages — the slow decode already happened off-thread."""
    pix1 = QPixmap.fromImage(img1) if img1 is not None and not img1.isNull() else QPixmap()
    pix2 = QPixmap.fromImage(img2) if img2 is not None and not img2.isNull() else QPixmap()
    return _compose_spread(pix1, pix2, rtl, stacked, ground)


def _compose_spread(pix1: QPixmap, pix2: QPixmap, rtl: bool, stacked: bool, ground) -> QPixmap:
    if pix1.isNull():
        return pix2
    if pix2.isNull():
        return pix1

    w = pix1.width() + pix2.width()
    h = max(pix1.height(), pix2.height())
    if stacked:
        w, h = max(pix1.width(), pix2.width()), pix1.height() + pix2.height()

    combined = QPixmap(w, h)
    combined.fill(ground)

    painter = QPainter(combined)
    if stacked:
        painter.drawPixmap((w - pix1.width()) // 2, 0, pix1)
        painter.drawPixmap((w - pix2.width()) // 2, pix1.height(), pix2)
    elif rtl:
        painter.drawPixmap(0, (h - pix2.height()) // 2, pix2)
        painter.drawPixmap(pix2.width(), (h - pix1.height()) // 2, pix1)
    else:
        painter.drawPixmap(0, (h - pix1.height()) // 2, pix1)
        painter.drawPixmap(pix1.width(), (h - pix2.height()) // 2, pix2)
    painter.end()

    return combined


class WheelTurns:
    """Turns wheel and touchpad movement on Windows into page turns: +1, -1 or 0.

    Windows sends no start or end of a movement, so a short pause ends one.
    A notch of a mouse wheel is a page; a touchpad swipe is one page however long it is."""

    PAUSE = 0.25
    NOTCH = 120

    def __init__(self):
        self._last = self._turned = 0.0
        self._sum = QPointF()
        self._done = False

    def turn(self, angle: QPoint) -> int:
        now = time.perf_counter()
        if now - self._last > self.PAUSE:
            self._sum, self._done = QPointF(), False
        self._last = now
        x, y = angle.x(), angle.y()
        if self.is_notch(angle):
            if now - self._turned < motion.NOTCH_REST:
                return 0
            self._turned = now
            return 1 if y < 0 else -1
        self._sum += QPointF(x, y)
        far = max((self._sum.x(), self._sum.y()), key=abs)
        if self._done or abs(far) < self.NOTCH:
            return 0
        self._done = True
        return 1 if far < 0 else -1

    def hold(self) -> None:
        """The movement scrolled the page: it may not also turn it."""
        self._last, self._done = time.perf_counter(), True

    @classmethod
    def is_notch(cls, angle: QPoint) -> bool:
        return angle.x() == 0 and angle.y() != 0 and angle.y() % cls.NOTCH == 0


class PullAside(QWidget):
    """The page and the one beside it, going with two fingers on a touchpad."""

    def __init__(self, view: "ComicViewer"):
        super().__init__(view.viewport())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.hide()
        self._view = view
        self.fingers = Swipe()
        real_fingers().touched.connect(self.fingers_down)
        real_fingers().lifted.connect(self.fingers_up)
        self.active = False         # pulled, or on its way to rest
        self._settling = False
        self._x = 0.0
        self._step = 0              # the page that comes in at the end: 1, -1 or none
        self._page = QPixmap()
        self._beside: dict[int, QPixmap] = {}
        self._rest = QTimer(self, singleShot=True, interval=motion.SWIPE_REST_MS)
        self._rest.timeout.connect(self._settle)
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._move_to)
        self._anim.finished.connect(self.finish)

    def swipe(self, units: int) -> None:
        now = time.perf_counter()
        down = real_fingers().now()
        fresh = self.fingers.starts(now, down)
        way = self.fingers.turn(now, units, down)
        if fresh:
            self.finish()
            self._page = self._view.viewport().grab()
            self._beside = {}
            self._x, self.active = 0.0, True
            self.setGeometry(self._view.viewport().rect())
            self.show()
            self.raise_()
        if self._settling or not self.active:
            return                  # one page for a swipe
        if self.fingers.held:
            w = self.width()
            self._move_to(max(-w, min(w, self._x + way)))
            if down is None:
                self._rest.start()
        else:
            self._settle()

    def fingers_down(self) -> None:
        self.fingers.touch()

    def fingers_up(self) -> None:
        held = self.fingers.held
        self.fingers.lift(time.perf_counter())
        if held and self.active and not self._settling:
            self._settle()

    def _toward(self) -> int:
        """The page at the side that shows: with the fingers to the left the next one."""
        step = 1 if self._x < 0 else -1
        return -step if self._view._rtl else step

    def _settle(self) -> None:
        self._rest.stop()
        self._settling = True
        speed = 0.0 if self.fingers.held else self.fingers.speed
        self._step = 0
        if self._x and (abs(self._x) > self.width() / 2 or (abs(speed) > motion.SWIPE_FAST and speed * self._x > 0)):
            self._step = self._toward()
        there = self._step and self._beside.get(self._step) is not None
        self._anim.setStartValue(self._x)
        self._anim.setEndValue(math.copysign(self.width(), self._x) if there else 0.0)
        self._anim.setDuration(motion.SWIPE_NEXT_MS if there else motion.SWIPE_BACK_MS)
        self._anim.start()

    def _move_to(self, x) -> None:
        self._x = x or 0.0
        step = self._toward()
        if self._x and step not in self._beside:
            page = self._view.neighbour(step) if self._view.neighbour else None
            self._beside[step] = None if page is None else self._view.page_frame(page)
        self.update()

    def finish(self) -> None:
        """At rest: the real page takes over."""
        step, was = self._step, self.active
        self.drop()
        if was and step:
            self._view.turn_at_once(step)

    def drop(self) -> None:
        self._rest.stop()
        self.active = self._settling = False
        self._step = 0
        self._anim.stop()
        self.hide()
        self._page, self._beside = QPixmap(), {}

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._view.backgroundBrush())
        painter.drawPixmap(QPointF(self._x, 0), self._page)
        beside = self._beside.get(self._toward()) if self._x else None
        if beside is not None:
            painter.drawPixmap(QPointF(self._x + (self.width() if self._x < 0 else -self.width()), 0), beside)


class ComicViewer(QGraphicsView):
    """Image viewer using QGraphicsView for smooth scrolling and zoom."""

    page_forward = pyqtSignal()
    page_back = pyqtSignal()
    center_clicked = pyqtSignal()
    right_clicked = pyqtSignal()
    mouse_moved = pyqtSignal(int)  # viewport y — used for fullscreen bar reveal

    def __init__(self, parent=None):
        super().__init__(parent)

        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        self._pixmap_item = QGraphicsPixmapItem()
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._pixmap_item)

        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.set_ground(QColor("#000000"))

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._fit_mode = FitMode.FIT_PAGE
        self._zoom_factor = 1.0
        self._has_image = False
        # Full-resolution source kept for zoom; the scene shows a pixmap pre-scaled
        # to the viewport so the view never smooth-scales a huge image per repaint.
        self._source_pixmap: QPixmap | None = None
        self._display_key = None
        self._rtl = False
        self._animate = True
        self._quality = "best"
        self._click_nav = True
        self._defer_resize_fit = False
        self._resize_fit_pending = False
        self._swipe_x = 0
        self._swipe_y = 0
        self._swipe_fired = False
        self._base_fit = FitMode.FIT_PAGE   # what zooming started from, and goes back to
        self._shown_at = 0.0
        self._land_at_end = False           # going back with the wheel shows the end of the page
        self._press: QPointF | None = None
        self._dragging = False
        self._turns = WheelTurns()
        self._glide = SmoothWheelScroller(self)
        self.viewport().removeEventFilter(self._glide)      # wheelEvent decides when it may scroll
        self._glide.shift = lambda px: self._pixmap_item.setPos(0, px)
        self.neighbour = None       # callable(step) -> the page before or after this one, or None
        self._sideways = False      # the way of the present swipe
        self._aside = PullAside(self)
        self._zooming = False
        self._zoom_anim = QVariantAnimation(self)
        self._zoom_anim.setDuration(250)
        self._zoom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_anim.valueChanged.connect(lambda size: size and self._zoom_to(size))
        self._zoom_anim.finished.connect(self._on_zoomed)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(motion.POINTER_HIDE_MS)
        self._idle.timeout.connect(lambda: self.viewport().setCursor(Qt.CursorShape.BlankCursor))

        self.setMouseTracking(True)

        self._overlay = QLabel(self.viewport())
        self._overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._overlay.hide()
        self._overlay_new = QLabel(self.viewport())
        self._overlay_new.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._overlay_new.hide()

        self._slide_anim = QPropertyAnimation(self._overlay, b"geometry", self)
        self._slide_anim.setDuration(_SLIDE_DURATION_MS)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutQuad)

        self._slide_anim_new = QPropertyAnimation(self._overlay_new, b"geometry", self)
        self._slide_anim_new.setDuration(_SLIDE_DURATION_MS)
        self._slide_anim_new.setEasingCurve(QEasingCurve.Type.OutQuad)

        self._anim_group = QParallelAnimationGroup(self)
        self._anim_group.addAnimation(self._slide_anim)
        self._anim_group.addAnimation(self._slide_anim_new)
        self._anim_group.finished.connect(self._on_slide_done)

    def set_rtl(self, rtl: bool) -> None:
        self._rtl = rtl

    def set_animate(self, enabled: bool) -> None:
        self._animate = enabled

    def set_quality(self, quality: str) -> None:
        """'fast' and 'balanced' save work, 'best' uses every pixel of the screen."""
        if quality != self._quality:
            self._quality, self._display_key = quality, None
            self._apply_display_pixmap()
            self._apply_fit()

    def set_click_nav(self, enabled: bool) -> None:
        self._click_nav = enabled

    def set_defer_resize_fit(self, enabled: bool) -> None:
        """Temporarily defer fit recalculation during chrome height animations."""
        self._defer_resize_fit = enabled
        if not enabled and self._resize_fit_pending:
            self._resize_fit_pending = False
            if self._has_image and self._fit_mode != FitMode.ACTUAL_SIZE:
                self._apply_display_pixmap()
                self._apply_fit()

    def set_image(self, image_bytes: bytes, direction: int = 0):
        """Load a new page from raw bytes."""
        pixmap = QPixmap()
        pixmap.loadFromData(image_bytes)
        self.set_image_pixmap(pixmap, direction)

    def _slide_pixmap(self, scene_pixmap: QPixmap) -> QPixmap:
        """Snapshot exactly what the viewport is showing for a slide frame.

        Grabbing the live viewport (rather than recomposing a centred frame)
        keeps the slide aligned with the real view in every fit mode — in
        fit-width the page is taller than the viewport and scrolled to the top,
        so a centred frame would jump vertically mid-animation.
        """
        return self.viewport().grab()

    def set_image_pixmap(self, pixmap: QPixmap, direction: int = 0):
        """Load a pre-built pixmap (e.g. from the page cache or spread composer)."""
        self._anim_group.stop()
        self._overlay.hide()
        self._overlay_new.hide()
        self._aside.drop()

        # Pages turned in quick succession follow each other without the slide.
        quick, self._shown_at = time.perf_counter() - self._shown_at < 0.25, time.perf_counter()
        should_animate = direction != 0 and self._has_image and self._animate and not quick
        old_slide = (
            self._slide_pixmap(self._pixmap_item.pixmap()) if should_animate else None
        )

        self._glide.stop()
        self._stop_zooming()
        self._source_pixmap = pixmap
        self._display_key = None
        self._fit_mode = self._base_fit     # a new page starts unzoomed
        self._zoom_factor = 1.0
        self._has_image = True
        self._apply_display_pixmap()
        self._apply_fit()
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum() if self._land_at_end and direction <= 0 else bar.minimum())
        self._land_at_end = False

        if old_slide is not None:
            self._run_slide(old_slide, self._slide_pixmap(self._pixmap_item.pixmap()), direction)

    def swap_pixmap(self, pixmap: QPixmap) -> None:
        """The same page in another version: zoom and place stay as they are."""
        across, down = self.horizontalScrollBar(), self.verticalScrollBar()
        at = across.value(), down.value()
        self._source_pixmap = pixmap
        self._display_key = None
        self._apply_display_pixmap()
        self._apply_fit()
        across.setValue(at[0])
        down.setValue(at[1])

    def _apply_display_pixmap(self):
        """Put a viewport-sized pixmap in the scene for fit modes (cheap to paint),
        or the full-resolution source when zoomed. Skips work when nothing changed."""
        src = self._source_pixmap
        if src is None or src.isNull():
            return
        smooth = (Qt.TransformationMode.FastTransformation if self._quality == "fast"
                  else Qt.TransformationMode.SmoothTransformation)
        # Scaled to real screen pixels: at 125% a page made for the smaller logical
        # size would be stretched again on its way to the screen, and look soft.
        dpr = self.devicePixelRatioF() if self._quality == "best" else 1.0
        view, by_w, by_h = self.viewport().size(), 1.0, 1.0
        if src.width() and src.height():
            by_w = min(1.0, view.width() / src.width())
            by_h = min(1.0, view.height() / src.height())
        part = {FitMode.ACTUAL_SIZE: min(1.0 / dpr, self._zoom_factor), FitMode.FIT_WIDTH: by_w,
                FitMode.FIT_HEIGHT: by_h}.get(self._fit_mode, min(by_w, by_h))
        disp, key = src, ("src",)
        if part * dpr != 1.0 and not self._zooming:
            w, h = max(1, int(src.width() * part * dpr)), max(1, int(src.height() * part * dpr))
            key, disp = (w, h, dpr), src.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        if key == self._display_key:
            return
        self._display_key = key
        if disp is not src:
            disp.setDevicePixelRatio(dpr)
        self._pixmap_item.setPixmap(disp)
        self._scene.setSceneRect(QRectF(QPointF(0, 0), disp.deviceIndependentSize()))

    def _run_slide(self, old_pixmap: QPixmap, new_pixmap: QPixmap, direction: int):
        vp = self.viewport()
        w, h = vp.width(), vp.height()
        out_x = -w if direction > 0 else w
        in_x = w if direction > 0 else -w

        self._overlay.setPixmap(old_pixmap)
        self._overlay.setGeometry(0, 0, w, h)
        self._overlay.show()

        self._overlay_new.setPixmap(new_pixmap)
        self._overlay_new.setGeometry(in_x, 0, w, h)
        self._overlay_new.show()
        self._overlay_new.raise_()

        self._slide_anim.setStartValue(QRect(0, 0, w, h))
        self._slide_anim.setEndValue(QRect(out_x, 0, w, h))

        self._slide_anim_new.setStartValue(QRect(in_x, 0, w, h))
        self._slide_anim_new.setEndValue(QRect(0, 0, w, h))

        self._anim_group.start()

    def _on_slide_done(self):
        self._overlay.hide()
        self._overlay_new.hide()

    @property
    def fit_mode(self) -> FitMode:
        return self._fit_mode

    @property
    def zoom_factor(self) -> float:
        return self._zoom_factor

    def restore_view_state(self, fit_mode: FitMode, zoom: float) -> None:
        """Restore saved fit mode + zoom without the zoom-reset that set_fit_mode does."""
        self._stop_zooming()
        self._fit_mode = self._base_fit = fit_mode
        self._zoom_factor = float(zoom)
        if self._has_image:
            self._apply_display_pixmap()
            self._apply_fit()

    def set_fit_mode(self, mode: FitMode):
        self._stop_zooming()
        self._fit_mode = self._base_fit = mode
        self._zoom_factor = 1.0
        self._apply_display_pixmap()
        self._apply_fit()

    def zoom_in(self):
        self._zoom_by(1.25)

    def zoom_out(self):
        self._zoom_by(0.8)

    def _shown_scale(self) -> float:
        """How large the page is on screen now, 1.0 being its own size."""
        width = self._pixmap_item.pixmap().deviceIndependentSize().width() * self.transform().m11()
        return width / self._source_pixmap.width()

    @property
    def base_fit(self) -> FitMode:
        """The chosen fit, whatever the page is zoomed to right now."""
        return self._base_fit

    def _smallest_scale(self) -> float:
        """All the way out is the chosen fit again."""
        src, view = self._source_pixmap, self.viewport()
        by_w, by_h = view.width() / src.width(), view.height() / src.height()
        return {FitMode.FIT_WIDTH: by_w, FitMode.FIT_HEIGHT: by_h}.get(self._base_fit, min(by_w, by_h))

    def _zoom_by(self, factor: float, at: QPointF | None = None) -> None:
        """Zoom from what is on screen, keeping the point under the pointer in place."""
        src = self._source_pixmap
        if not self._has_image or src is None or src.isNull():
            return
        self._glide.stop()
        running = self._zoom_anim.state() == QVariantAnimation.State.Running
        aim = self._zoom_anim.endValue() if running else self._shown_scale()
        self._zoom_anim.stop()
        view = self.viewport()
        self._zoom_at = at or QPointF(view.width() / 2, view.height() / 2)
        rect = self._scene.sceneRect()
        point = self.mapToScene(self._zoom_at.toPoint())
        self._zoom_spot = point.x() / rect.width(), point.y() / rect.height()
        least = self._smallest_scale()
        self._zooming = True
        self._zoom_anim.setStartValue(float(self._shown_scale()))
        self._zoom_anim.setEndValue(float(max(least, min(aim * factor, max(4.0, least * 8)))))
        self._zoom_anim.start()

    def _zoom_to(self, size: float) -> None:
        self._fit_mode, self._zoom_factor = FitMode.ACTUAL_SIZE, size
        self._apply_display_pixmap()
        self._apply_fit()
        rect, (x, y), at = self._scene.sceneRect(), self._zoom_spot, self._zoom_at
        now = self.mapFromScene(QPointF(x * rect.width(), y * rect.height()))
        for bar, move in ((self.horizontalScrollBar(), now.x() - at.x()), (self.verticalScrollBar(), now.y() - at.y())):
            bar.setValue(round(bar.value() + move))

    def _on_zoomed(self) -> None:
        self._zooming = False       # sharp again: scaled once, for the size reached
        size = self._zoom_anim.endValue()
        self._zoom_to(size)
        if size <= self._smallest_scale() * 1.005 and self._base_fit != FitMode.ACTUAL_SIZE:
            at = self.verticalScrollBar().value()
            self._fit_mode, self._zoom_factor = self._base_fit, 1.0
            self._apply_display_pixmap()
            self._apply_fit()
            self.verticalScrollBar().setValue(at)

    def _stop_zooming(self) -> None:
        self._zoom_anim.stop()
        self._zooming = False

    def step(self, direction: int) -> bool:
        """Show the next part of a page taller than the screen. False at its end."""
        return self._has_image and self._glide.step(direction)

    def is_gliding(self) -> bool:
        return self._glide.is_gliding()

    def reset_zoom(self):
        self._fit_mode = FitMode.ACTUAL_SIZE
        self._zoom_factor = 1.0
        self._apply_display_pixmap()
        self._apply_fit()

    def _can_pan(self) -> bool:
        return self.verticalScrollBar().maximum() > 0 or self.horizontalScrollBar().maximum() > 0

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._has_image:
            self._press, self._dragging = event.position(), False
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)         # fast clicking turns a page each time

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            press, self._press = self._press, None
            if self._dragging:
                self._dragging = False
                self._show_pointer()
                return
            zone = click_zone(press.x(), self.viewport().width(), self._rtl)
            if zone == 0:
                self.center_clicked.emit()
            elif self._click_nav and not self.step(zone):
                self.turn(zone, at_end=zone < 0)
            return
        super().mouseReleaseEvent(event)

    def _show_pointer(self) -> None:
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self._idle.start()

    def leaveEvent(self, event):
        self._idle.stop()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        self.mouse_moved.emit(int(pos.y()))
        if self._press is not None and self._can_pan():
            if not self._dragging and (pos - self._press).manhattanLength() > 6:
                self._dragging, self._drag_from = True, self._press
                self._glide.stop()
                self._idle.stop()
            if self._dragging:
                step, self._drag_from = pos - self._drag_from, pos
                for bar, move in ((self.horizontalScrollBar(), step.x()), (self.verticalScrollBar(), step.y())):
                    bar.setValue(round(bar.value() - move))
                return
        if self._has_image:
            self._show_pointer()
        super().mouseMoveEvent(event)

    def set_ground(self, colour: QColor) -> None:
        """The colour around the page."""
        self.setBackgroundBrush(colour)
        self.setStyleSheet(f"background-color: {colour.name()}; border: none;")

    def turn(self, step: int, at_end: bool = False) -> None:
        self._land_at_end = at_end
        (self.page_forward if step > 0 else self.page_back).emit()

    def turn_at_once(self, step: int) -> None:
        """The page is already seen: no slide."""
        self._shown_at = time.perf_counter()
        self.turn(step)

    def _wheel(self, event) -> None:
        """Mouse wheel, or a Windows touchpad: scrolls the page and stops at its end.
        A page that is shown whole is turned by a notch, or pulled aside with two fingers."""
        angle = event.angleDelta()
        fingers = self._glide.is_swipe(angle)
        if fingers:
            now, down = time.perf_counter(), real_fingers().now()
            if self._glide.fingers.starts(now, down) and self._aside.fingers.starts(now, down):
                self._sideways = abs(angle.x()) > abs(angle.y())
            if self._sideways and self.horizontalScrollBar().maximum() == 0:
                self._aside.swipe(angle.x())
                self._glide.fingers.follow(now)     # the same swipe, for is_swipe
                return
        elif self._aside.active:
            self._aside.finish()
        bars = self.verticalScrollBar(), self.horizontalScrollBar()
        if fingers and self._sideways:
            bars[1].setValue(round(bars[1].value() - angle.x() * PX))
            self._glide.fingers.follow(now)
        elif fingers or (bars[0].maximum() > 0 and abs(angle.y()) >= abs(angle.x())):
            self._glide.turned(angle)           # a page that is shown whole only gives a little
            if bars[0].maximum() > 0:
                self._turns.hold()
        else:
            turn = self._turns.turn(angle)
            if turn:
                self.turn(turn)

    def page_frame(self, pixmap: QPixmap | None) -> QPixmap:
        """How a page will look in the window, for the one pulled in from the side."""
        view, dpr = self.viewport().size(), self.devicePixelRatioF()
        frame = QPixmap(round(view.width() * dpr), round(view.height() * dpr))
        frame.setDevicePixelRatio(dpr)
        frame.fill(self.backgroundBrush().color())
        if pixmap is not None and not pixmap.isNull():
            by_w = min(1.0, view.width() / pixmap.width())
            by_h = min(1.0, view.height() / pixmap.height())
            part = {FitMode.FIT_WIDTH: by_w, FitMode.FIT_HEIGHT: by_h}.get(self._base_fit, min(by_w, by_h))
            w, h = pixmap.width() * part, pixmap.height() * part
            painter = QPainter(frame)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(QRectF((view.width() - w) / 2, max(0.0, (view.height() - h) / 2), w, h),
                               pixmap, QRectF(pixmap.rect()))
            painter.end()
        return frame

    def wheelEvent(self, event):
        if not self._has_image:
            super().wheelEvent(event)
            return

        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self._zoom_by(1.1 ** (delta / 120), event.position())
            event.accept()
            return
        if event.pixelDelta().isNull() and event.phase() == Qt.ScrollPhase.NoScrollPhase:
            self._wheel(event)
            event.accept()
            return

        phase = event.phase()
        px = event.pixelDelta().x()
        py = event.pixelDelta().y()

        # New gesture — reset state
        if phase == Qt.ScrollPhase.ScrollBegin:
            self._swipe_x = 0
            self._swipe_y = 0
            self._swipe_fired = False

        # Ignore momentum (inertia after finger lift) — this was causing wrong directions
        if phase == Qt.ScrollPhase.ScrollMomentum or self._swipe_fired:
            return

        self._swipe_x += px
        self._swipe_y += py

        # Fire as soon as threshold is crossed — don't wait for finger lift
        if abs(self._swipe_x) >= 60 and abs(self._swipe_x) > abs(self._swipe_y):
            self._swipe_fired = True
            forward = self._swipe_x < 0  # swipe left = forward in LTR
            if self._rtl:
                forward = not forward
            (self.page_forward if forward else self.page_back).emit()
            return

        # Pass vertical scroll through for zoomed/fit-width views
        if abs(py) > abs(px):
            super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._has_image and self._fit_mode != FitMode.ACTUAL_SIZE:
            if self._defer_resize_fit:
                self._resize_fit_pending = True
                return
            self._apply_display_pixmap()
            self._apply_fit()

    def _scale_view(self, scale: float) -> None:
        # The page already has the right size: a last half pixel would only blur it.
        if abs(scale - 1) > 0.003:
            self.scale(scale, scale)

    def _apply_fit(self):
        if not self._has_image:
            return

        self.resetTransform()
        pix_size = self._pixmap_item.pixmap().deviceIndependentSize()

        if self._fit_mode == FitMode.FIT_PAGE:
            if pix_size.width() > 0 and pix_size.height() > 0:
                self._scale_view(min(self.viewport().width() / pix_size.width(),
                                     self.viewport().height() / pix_size.height()))
        elif self._fit_mode == FitMode.FIT_WIDTH:
            if pix_size.width() > 0:
                self._scale_view(self.viewport().width() / pix_size.width())
            # Snap scroll position to top of the page when entering fit-width
            self.verticalScrollBar().setValue(0)
        elif self._fit_mode == FitMode.FIT_HEIGHT:
            if pix_size.height() > 0:
                self._scale_view(self.viewport().height() / pix_size.height())
            # Snap scroll position to the left edge when entering fit-height
            self.horizontalScrollBar().setValue(0)
        elif pix_size.width() > 0:  # ACTUAL_SIZE with zoom factor
            self._scale_view(self._zoom_factor * self._source_pixmap.width() / pix_size.width())


_BAR_NOTE = QColor("#f0c76a")
_BOOKMARK_SNAP_PX = 5  # pixels either side of a tick that triggers tooltip


class SeekBar(QWidget):
    """Thin interactive seek bar for scrubbing through comic pages."""

    seeked = pyqtSignal(int)   # page index to jump to (on release/click)
    preview = pyqtSignal(int)  # page index under the handle while dragging

    _GROOVE_H = 2.4  # thickness of the line
    _HANDLE_D = 18   # the ring that marks the page
    _WIDGET_H = 40   # total hit area height

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self._WIDGET_H)
        self.setMouseTracking(True)
        self._fill = QColor("#c10606")
        self._track, self._mark = QColor(255, 255, 255, 77), QColor("#ffffff")
        self._ratio: float = 0.0
        self._drag_ratio: float | None = None
        self._page_count: int = 0
        self._hover: bool = False
        self._bookmarks: list[tuple[int, str | None]] = []  # (page_index, label)
        self._notes: list[tuple[int, str]] = []              # (page_index, body)

    def set_colors(self, fill: QColor) -> None:
        self._fill = fill
        self.update()

    def set_page_count(self, n: int):
        self._page_count = n
        self.update()

    def set_page(self, page: int):
        """Put the ring at a page: the first is the far left, the last the far right."""
        self._ratio = max(0.0, min(1.0, page / max(1, self._page_count - 1)))
        if self._drag_ratio is None:
            self.update()

    def set_bookmarks(self, marks: list[tuple[int, str | None]]) -> None:
        self._bookmarks = marks
        self.update()

    def set_notes(self, notes: list[tuple[int, str]]) -> None:
        self._notes = notes
        self.update()

    def _ratio_from_x(self, x: float) -> float:
        r = self._HANDLE_D / 2
        return max(0.0, min(1.0, (x - r) / max(1.0, self.width() - 2 * r)))

    def _x_from_ratio(self, ratio: float) -> float:
        r = self._HANDLE_D / 2
        return r + ratio * (self.width() - 2 * r)

    def _page_from_ratio(self, ratio: float) -> int:
        return round(ratio * max(0, self._page_count - 1))

    def _tick_x(self, page_idx: int) -> int:
        """X position of a bookmark/note tick."""
        return int(self._x_from_ratio(page_idx / max(1, self._page_count - 1)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_ratio = self._ratio_from_x(event.position().x())
            self.preview.emit(self._page_from_ratio(self._drag_ratio))
            self.update()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and self._drag_ratio is not None:
            self._drag_ratio = self._ratio_from_x(event.position().x())
            self.preview.emit(self._page_from_ratio(self._drag_ratio))
            self.update()
            return

        # Show bookmark/note tooltip when hovering near a tick.
        if self._page_count > 0 and (self._bookmarks or self._notes):
            mx = event.position().x()
            w = self.width()
            for page_idx, body in self._notes:
                tick_x = self._tick_x(page_idx)
                if abs(mx - tick_x) <= _BOOKMARK_SNAP_PX:
                    preview = body.replace("\n", " ").strip()
                    if len(preview) > 80:
                        preview = preview[:77] + "..."
                    QToolTip.showText(
                        event.globalPosition().toPoint(),
                        f"Note, page {page_idx + 1}: {preview}",
                        self,
                    )
                    return
            for page_idx, label in self._bookmarks:
                tick_x = self._tick_x(page_idx)
                if abs(mx - tick_x) <= _BOOKMARK_SNAP_PX:
                    text = label if label else f"Page {page_idx + 1}"
                    QToolTip.showText(event.globalPosition().toPoint(), text, self)
                    return

        QToolTip.hideText()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_ratio is not None:
            ratio = self._ratio_from_x(event.position().x())
            self._drag_ratio = None
            self.seeked.emit(self._page_from_ratio(ratio))

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        QToolTip.hideText()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        w = self.width()
        cy = self._WIDGET_H / 2
        dpr = self.devicePixelRatioF()      # whole screen pixels, or the line looks blurred
        thick = round(self._GROOVE_H * dpr) / dpr
        gy = round((cy - thick / 2) * dpr) / dpr
        ratio = self._drag_ratio if self._drag_ratio is not None else self._ratio

        ring_x = self._x_from_ratio(ratio)
        r = self._HANDLE_D / 2
        painter.fillRect(QRectF(0, gy, max(0.0, ring_x - r + 1), thick), self._mark)
        painter.fillRect(QRectF(ring_x + r - 1, gy, max(0.0, w - ring_x - r + 1), thick), self._track)

        # Bookmark ticks — white lines spanning the full widget height.
        if self._page_count > 0 and self._bookmarks:
            painter.setPen(self._mark)
            for page_idx, _ in self._bookmarks:
                x = self._tick_x(page_idx)
                painter.drawLine(x, 12, x, self._WIDGET_H - 12)
            painter.setPen(Qt.PenStyle.NoPen)

        # Annotation ticks — shorter gold lines so notes and bookmarks are distinct.
        if self._page_count > 0 and self._notes:
            painter.setPen(_BAR_NOTE)
            for page_idx, _ in self._notes:
                x = self._tick_x(page_idx)
                painter.drawLine(x, 14, x, self._WIDGET_H - 14)
            painter.setPen(Qt.PenStyle.NoPen)

        painter.setPen(QPen(self._mark, 2))
        painter.setBrush(self._fill)
        painter.drawEllipse(QPointF(ring_x, cy), r - 1, r - 1)


# ---------------------------------------------------------------------------
# Reader footer (bottom bar): page number, prev/next comic, and the seek bar
# ---------------------------------------------------------------------------


class ComicThumbButton(QLabel):
    """Clickable cover thumbnail for the previous/next comic.

    Used as a floating overlay above the reader footer, so it deliberately does
    NOT manage its own visibility — the owner positions and shows/hides it.
    """

    clicked = pyqtSignal()

    def __init__(self, w: int, h: int, parent=None):
        super().__init__(parent)
        self._w, self._h = w, h
        self.setFixedSize(w, h)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: #000000;")
        self._has_cover = False

    def has_cover(self) -> bool:
        return self._has_cover

    def set_cover(self, cover_path: str | None) -> None:
        """Load the comic's cover; sets has_cover() but leaves visibility to the owner."""
        pixmap = QPixmap(cover_path) if cover_path else QPixmap()
        if pixmap.isNull():
            self.clear()
            self._has_cover = False
            return
        self.setPixmap(themes.fit_pixmap(pixmap, self._w, self._h, self))
        self._has_cover = True

    def mousePressEvent(self, event):
        if self._has_cover and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class _FooterJumpButton(QPushButton):
    """Previous or next comic."""

    def __init__(self, kind: str, tip: str, parent=None):
        super().__init__(parent)
        self._kind = kind
        self.setFlat(True)
        self.setFixedSize(48, 48)
        self.setToolTip(tip)
        self.setStyleSheet("background: transparent; border: none; padding: 0;")

    def paintEvent(self, event):
        color = QColor(255, 255, 255, 255 if self.isEnabled() else 77)
        icons.draw(QPainter(self), self._kind, self.width() / 2, self.height() / 2, color)


class ReaderFooter(QWidget):
    """Bottom reader bar: previous comic, page, slider, number of pages, next comic."""

    prev_comic_clicked = pyqtSignal()
    next_comic_clicked = pyqtSignal()
    HEIGHT = 64
    # Covers of the comics before and after, drawn over the bar's corners by the owner.
    THUMB_W = 64
    THUMB_H = 84
    THUMB_SPACE = 64

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self._total = 0
        self._accent = QColor("#c10606")
        self._covers = (False, False)

        self._prev_btn = _FooterJumpButton("previous", "Previous comic", self)
        self._prev_btn.clicked.connect(self.prev_comic_clicked)
        self._next_btn = _FooterJumpButton("next", "Next comic", self)
        self._next_btn.clicked.connect(self.next_comic_clicked)
        self._page_label = QLabel("", self)
        self._total_label = QLabel("", self)
        for label in (self._page_label, self._total_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFont(themes.ui_font(14, QFont.Weight.Bold))
            label.setStyleSheet("background: transparent; color: #ffffff;")
        self.seek_bar = SeekBar(self)

    def _edges(self) -> tuple[int, int]:
        """Where the controls begin and end: beside the covers, if there are any."""
        before, after = self._covers
        return self.THUMB_SPACE * before, self.width() - self.THUMB_SPACE * after

    def _place(self) -> None:
        left, right = self._edges()
        self._prev_btn.move(left + 16, 8)
        self._next_btn.move(right - 64, 8)
        self._page_label.setGeometry(left + 75, 0, 60, self.HEIGHT)
        self._total_label.setGeometry(right - 135, 0, 60, self.HEIGHT)
        self.seek_bar.setGeometry(left + 137, 12, max(40, right - left - 274), self.seek_bar.height())
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def paintEvent(self, event):
        painter = QPainter(self)
        color = QColor(self._accent)
        color.setAlphaF(0.8)
        painter.fillRect(self.rect(), color)
        left, right = self._edges()
        for x in (left + 72, right - 73):
            painter.fillRect(QRectF(x, 16, 1, 32), QColor(255, 255, 255, 77))

    def set_total(self, total: int) -> None:
        self._total = total
        self._total_label.setText(str(total) if total > 0 else "")

    def set_current(self, page_1based: int) -> None:
        self._page_label.setText(str(page_1based) if self._total > 0 else "")

    def set_neighbors(self, prev: bool, next: bool, prev_cover: bool, next_cover: bool) -> None:
        """Say which comics exist before and after, and which of them have a cover."""
        self._prev_btn.setEnabled(prev)
        self._next_btn.setEnabled(next)
        self._covers = (prev_cover, next_cover)
        self._place()

    def apply_theme(self, c: dict) -> None:
        self._accent = QColor(c["accent"])
        self.seek_bar.set_colors(QColor(c["accent"]))
        self.update()


# ---------------------------------------------------------------------------
# Thumbnail strip
# ---------------------------------------------------------------------------

_THUMB_W = 60
_THUMB_H = 80
_THUMB_SPACING = 4
_STRIP_H = _THUMB_H + 16  # top + bottom padding


class _ThumbLoader(QThread):
    """Loads thumbnails for a given list of page indices, emitting each as a QImage."""

    image_ready = pyqtSignal(int, int, QImage)  # gen, page_index, image

    def __init__(self, reader, indices: list[int], gen: int, dpr: float = 1.0, parent=None):
        super().__init__(parent)
        self._dpr = dpr
        self._reader = reader
        self._indices = indices
        self._gen = gen
        self._abort = False

    def abort(self) -> None:
        self._abort = True

    def run(self):
        for i in self._indices:
            if self._abort:
                return
            try:
                data = self._reader.get_page_bytes(i)
                img = decode(data)
                if not img.isNull():
                    scaled = img.scaled(
                        round(_THUMB_W * self._dpr), round(_THUMB_H * self._dpr),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    scaled.setDevicePixelRatio(self._dpr)
                    self.image_ready.emit(self._gen, i, scaled)
            except Exception:
                pass


class _ThumbCell(QLabel):
    clicked = pyqtSignal(int)

    def __init__(self, page_index: int, parent=None):
        super().__init__(parent)
        self._index = page_index
        self.setFixedSize(_THUMB_W, _THUMB_H)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._selected = False
        self._accent = "#e01b1b"
        self._bg = "rgba(0, 0, 0, 96)"
        self._refresh_style()

    def apply_theme(self, c: dict) -> None:
        self._accent = c.get("accent", "#e01b1b")
        self._bg = _hex_to_rgba(c.get("reader_bar_bg", "#000000"), 96)
        self._refresh_style()

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self._refresh_style()

    def _refresh_style(self) -> None:
        if self._selected:
            self.setStyleSheet(
                f"border: 2px solid {self._accent}; background: {self._bg};"
            )
        else:
            self.setStyleSheet(
                f"border: 2px solid transparent; background: {self._bg};"
            )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._index)


class ThumbnailStrip(QScrollArea):
    """Horizontal strip of page thumbnails for quick navigation."""

    page_selected = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(_STRIP_H)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setObjectName("ThumbnailStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._theme: dict | None = None
        self._selected_index: int = -1
        self._apply_style()

        self._content = QWidget()
        self._content.setStyleSheet("background: transparent;")
        self._row = QHBoxLayout(self._content)
        self._row.setSpacing(_THUMB_SPACING)
        self._row.setContentsMargins(8, 8, 8, 8)
        self._row.addStretch()

        self.setWidget(self._content)
        self.setWidgetResizable(True)

        self._cells: list[_ThumbCell] = []
        self._current: int = -1
        self._reader = None
        self._loaded: set[int] = set()
        self._loader: _ThumbLoader | None = None
        self._loader_gen: int = 0

        # Debounce scroll → load so fast scrubbing doesn't spawn a thread per pixel.
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(60)
        self._load_timer.timeout.connect(self._load_visible)
        self.horizontalScrollBar().valueChanged.connect(self._load_timer.start)

    def apply_theme(self, c: dict) -> None:
        self._theme = c
        self._apply_style()
        for cell in self._cells:
            cell.apply_theme(c)

    def _apply_style(self) -> None:
        c = self._theme or {}
        bg = _hex_to_rgba(c.get("reader_bar_bg", "#000000"), 218)
        border = _hex_to_rgba(c.get("border", "#2a2a2a"), 190)
        self.setStyleSheet(
            f"#ThumbnailStrip {{ background: {bg}; border: none;"
            f" border-top: 2px solid {border}; }}"
            " #ThumbnailStrip > QWidget { background: transparent; }"
        )

    def load_comic(self, reader) -> None:
        self.stop()
        self._reader = reader
        self._loaded.clear()

        # Clear existing cells (all items except the trailing stretch)
        while self._row.count() > 1:
            item = self._row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._cells.clear()
        self._current = -1
        self._selected_index = -1

        page_count = reader.page_count()
        for i in range(page_count):
            cell = _ThumbCell(i)
            if self._theme:
                cell.apply_theme(self._theme)
            cell.clicked.connect(self.page_selected)
            self._row.insertWidget(i, cell)
            self._cells.append(cell)

        # Cells aren't laid out yet — defer the first visible-range load.
        QTimer.singleShot(50, self._load_visible)

    def set_current(self, page_index: int) -> None:
        self._current = page_index
        self._select_index(page_index, ensure_visible=True)

    def set_preview(self, page_index: int) -> None:
        """Temporarily highlight a target page while the footer seek bar is dragged."""
        self._select_index(page_index, ensure_visible=True)

    def _select_index(self, page_index: int, *, ensure_visible: bool) -> None:
        if self._selected_index == page_index:
            return
        if 0 <= self._selected_index < len(self._cells):
            self._cells[self._selected_index].set_selected(False)
        self._selected_index = page_index
        if 0 <= page_index < len(self._cells):
            self._cells[page_index].set_selected(True)
            if ensure_visible:
                self.ensureWidgetVisible(self._cells[page_index])
                self._load_timer.start()

    def _load_visible(self) -> None:
        if not self._reader or not self._cells:
            return
        sx = self.horizontalScrollBar().value()
        vw = self.viewport().width()
        buf = 200  # px of look-ahead on each side
        lo, hi = sx - buf, sx + vw + buf
        want = [
            i for i, c in enumerate(self._cells)
            if i not in self._loaded and c.x() <= hi and c.x() + c.width() >= lo
        ]
        if not want:
            return
        self._stop_loader()
        self._loader_gen += 1
        self._loader = _ThumbLoader(
            self._reader, want, self._loader_gen, self.devicePixelRatioF())
        self._loader.image_ready.connect(self._on_image_ready)
        self._loader.start()

    def _on_image_ready(self, gen: int, index: int, image: QImage) -> None:
        if gen != self._loader_gen:
            return  # stale result — discard
        if 0 <= index < len(self._cells):
            self._cells[index].setPixmap(QPixmap.fromImage(image))
            self._loaded.add(index)

    def reload(self, indices) -> None:
        self._loaded -= set(indices)
        if self._reader and self.isVisible():
            self._load_timer.start()

    def _stop_loader(self) -> None:
        if self._loader and self._loader.isRunning():
            self._loader.abort()
            self._loader.wait()
        self._loader = None

    def stop(self) -> None:
        """Stop the background loader — call before the bound reader is closed."""
        self._stop_loader()
