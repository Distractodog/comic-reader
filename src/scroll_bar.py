"""The scroll bar over the page: a thin line that shows on movement and grows
into a bar with arrows when the pointer rests on it."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPolygonF
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

import motion
import themes

WIDTH = 16
_LINE = 2       # the thin line, and its distance from the edge
_ARROW = 16     # height of the arrows at both ends
_LEAST = 32     # shortest thumb


class OverlayScrollBar(QWidget):
    """Takes the place of *area*'s own scroll bar."""

    def __init__(self, area: QAbstractScrollArea):
        super().__init__(area)
        self._area = area
        self._bar = area.verticalScrollBar()
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._shown = 0.0       # 0 hidden, 1 shown
        self._wide = 0.0        # 0 thin line, 1 full bar
        self._pull: float | None = None     # where on the thumb the pointer holds it
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._fade = QVariantAnimation(self)
        self._fade.setDuration(motion.SCROLLBAR_FADE_MS)
        self._fade.valueChanged.connect(self._set_shown)
        self._grow = QVariantAnimation(self)
        self._grow.setDuration(motion.SCROLLBAR_GROW_MS)
        self._grow.valueChanged.connect(self._set_wide)
        self._hide_timer = self._timer(motion.SCROLLBAR_HIDE_MS, self._hide_line)
        self._grow_timer = self._timer(motion.SCROLLBAR_GROW_WAIT_MS, lambda: self._grow_to(1.0))
        self._shrink_timer = self._timer(motion.SCROLLBAR_SHRINK_WAIT_MS, lambda: self._grow_to(0.0))

        self._bar.valueChanged.connect(self._moved)
        self._bar.rangeChanged.connect(self._fit)
        area.installEventFilter(self)
        self._fit()

    def _timer(self, ms: int, call) -> QTimer:
        timer = QTimer(self, singleShot=True, interval=ms)
        timer.timeout.connect(call)
        return timer

    # ----- showing and hiding -----

    def _fit(self, *_) -> None:
        self.setGeometry(self._area.width() - WIDTH, 0, WIDTH, self._area.height())
        self.setVisible(self._bar.maximum() > self._bar.minimum())
        self.raise_()

    def wake(self) -> None:
        """The pointer or the page moved: show the line at once."""
        self._fade.stop()
        if self._shown < 1:
            self._set_shown(1.0)
        self._hide_timer.start(motion.SCROLLBAR_HIDE_MS)

    def _moved(self, *_) -> None:
        self.wake()
        self.update()

    def _hide_line(self) -> None:
        if self._wide > 0 or self._pull is not None or self.underMouse():
            self._hide_timer.start()
            return
        self._fade.setStartValue(self._shown)
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _set_shown(self, value) -> None:
        self._shown = value or 0.0
        self.update()

    def _grow_to(self, value: float) -> None:
        self._grow.stop()
        self._grow.setStartValue(self._wide)
        self._grow.setEndValue(value)
        self._grow.start()
        if not value:
            self._hide_timer.start(motion.SCROLLBAR_LEFT_MS)

    def _set_wide(self, value) -> None:
        self._wide = value or 0.0
        self.update()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Resize and obj is self._area:
            self._fit()
        elif kind == QEvent.Type.MouseMove and self.isVisible():
            if self._area.rect().contains(self._area.mapFromGlobal(event.globalPosition().toPoint())):
                self.wake()
        return False

    def showEvent(self, event):
        # The covers lie over the area and keep the moves for themselves, so
        # the window is asked: it sees them all.
        if self.window().windowHandle() is not None:
            self.window().windowHandle().installEventFilter(self)

    def enterEvent(self, event):
        self.wake()
        self._shrink_timer.stop()
        if self._wide < 1:
            self._grow_timer.start()

    def leaveEvent(self, event):
        self._grow_timer.stop()
        if self._wide > 0 and self._pull is None:
            self._shrink_timer.start()

    # ----- moving the page -----

    def _track(self) -> QRectF:
        return QRectF(0, _ARROW, WIDTH, max(1, self.height() - 2 * _ARROW))

    def thumb(self) -> QRectF:
        track, bar = self._track(), self._bar
        span = bar.maximum() - bar.minimum()
        size = max(_LEAST, track.height() * bar.pageStep() / max(1, span + bar.pageStep()))
        size = min(size, track.height())
        part = (bar.value() - bar.minimum()) / span if span else 0
        return QRectF(0, track.top() + part * (track.height() - size), WIDTH, size)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        y, thumb, bar = event.position().y(), self.thumb(), self._bar
        bar.sliderPressed.emit()        # ends a glide of the wheel
        if thumb.top() <= y <= thumb.bottom():
            self._pull = y - thumb.top()
        elif y < _ARROW or y > self.height() - _ARROW:
            bar.setValue(bar.value() + (bar.pageStep() if y > _ARROW else -bar.pageStep()))
        else:
            bar.setValue(bar.value() + (bar.pageStep() if y > thumb.bottom() else -bar.pageStep()))
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.wake()
        if self._pull is None:
            return
        track, size, bar = self._track(), self.thumb().height(), self._bar
        room = track.height() - size
        part = (event.position().y() - self._pull - track.top()) / room if room > 0 else 0
        bar.setValue(round(bar.minimum() + min(1.0, max(0.0, part)) * (bar.maximum() - bar.minimum())))

    def mouseReleaseEvent(self, event):
        self._pull = None
        self.update()
        if not self.rect().contains(event.position().toPoint()):
            self.leaveEvent(event)

    def wheelEvent(self, event):
        QApplication.sendEvent(self._area.viewport(), event)    # scrolls the page as beside it

    def paintEvent(self, event):
        if self._shown <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._shown)
        dark = QColor(themes.active()["text"]).lightness() > 127
        ink = QColor("#ffffff" if dark else "#000000")
        if self._wide > 0:
            ground = QColor("#1f1f1f" if dark else "#f0f0f0")
            ground.setAlphaF(self._wide)
            painter.fillRect(self.rect(), ground)
        thumb = self.thumb()
        width = _LINE + (WIDTH - _LINE) * self._wide
        right = WIDTH - _LINE * (1 - self._wide)
        ink.setAlphaF(0.55 if self._pull is None else 0.75)
        painter.fillRect(QRectF(right - width, thumb.top(), width, thumb.height()), ink)
        if self._wide > 0:
            ink.setAlphaF(0.8 * self._wide)
            painter.setBrush(ink)
            painter.setPen(Qt.PenStyle.NoPen)
            mid, low = WIDTH / 2, self.height() - _ARROW / 2
            for y, way in ((_ARROW / 2, -1), (low, 1)):
                painter.drawPolygon(QPolygonF([
                    QPointF(mid - 4, y - 2 * way), QPointF(mid + 4, y - 2 * way), QPointF(mid, y + 3 * way),
                ]))
