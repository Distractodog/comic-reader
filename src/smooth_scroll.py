"""Mouse-wheel scrolling for QScrollArea-based views, tuned like Cover.

One notch moves a fifth of the page. Every turn of the wheel adds to the goal
and starts the easing again from where the page is now. A touchpad on Windows
moves the page along with the fingers, without easing; Windows adds the swing-on.

A Mac trackpad sends pixel deltas; those are left to the system, which has its
own momentum. Wheel with a modifier and sideways scrolling pass through too.
"""

from __future__ import annotations

import math
import time

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPoint, Qt, QTimer, QVariantAnimation
from PyQt6.QtWidgets import QAbstractScrollArea, QScrollArea

import motion
import touchpad
import touchpad_fingers

_NOTCH = 120  # angleDelta units per physical wheel notch


def page_height(widget) -> int:
    """Height of the window below its title bar."""
    window = widget.window()
    return window.height() - getattr(window, "title_bar_height", 0)


class SmoothWheelScroller(QObject):
    """Event filter that animates vertical mouse-wheel scrolling on *area*."""

    def __init__(self, area: QAbstractScrollArea):
        super().__init__(area)
        self._area = area
        self._bar = area.verticalScrollBar()
        self._target: float | None = None
        self._place = 0.0       # where the page is, with fractions of a pixel

        self.fingers = touchpad.Swipe()
        self._real = touchpad_fingers.fingers()
        self._real.touched.connect(self._touched)
        self._real.lifted.connect(self._lifted)
        self.shift = None       # callable(px): moves the page past its end; a QScrollArea needs none
        self._shifted = self._pull = 0.0
        self._drifted_at = 0.0
        self._drift = QTimer(self, interval=8)
        self._drift.setTimerType(Qt.TimerType.PreciseTimer)
        self._drift.timeout.connect(self._drift_on)
        self._release = QTimer(self, singleShot=True, interval=motion.PULL_REST_MS)
        self._release.timeout.connect(self._let_go)
        self._back = QVariantAnimation(self)
        self._back.setDuration(motion.PULL_BACK_MS)
        self._back.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._back.valueChanged.connect(self._shift)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._apply)
        self._anim.finished.connect(self._clear_target)

        # Grabbing the scrollbar or a range change mid-glide shouldn't fight the user.
        self._bar.sliderPressed.connect(self.stop)
        self._bar.rangeChanged.connect(self._on_range_changed)
        area.viewport().installEventFilter(self)

    def stop(self) -> None:
        self._anim.stop()
        self._drift.stop()
        self.fingers.stop()
        if self._shifted:
            self._back.stop()
            self._pull = 0.0
            self._shift(0.0)
        self._target = None

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and self._is_wheel(event):
            self.turned(event.angleDelta())
            event.accept()
            return True
        return super().eventFilter(obj, event)

    def turned(self, angle: QPoint) -> None:
        if self.is_swipe(angle):
            self.swipe(angle.y())
        else:
            self.wheel(angle.y())

    def is_swipe(self, angle: QPoint) -> bool:
        """Fingers on a touchpad, not the wheel of a mouse."""
        return (not touchpad.is_notch(angle.x(), angle.y()) or bool(self._real.now())
                or time.perf_counter() - self.fingers.last < touchpad.PAUSE)

    def swipe(self, units: int) -> None:
        if self.is_gliding() or round(self._place) != self._bar.value():
            self.stop()
            self._place = float(self._bar.value())
        now = time.perf_counter()
        way = self.fingers.turn(now, -units, self._real.now())
        if way or not self.fingers.drifts():
            self._go(way, self.fingers.held)
        self._swing(now)

    def _swing(self, now: float) -> None:
        if self.fingers.drifts() and not self._drift.isActive():
            self._drifted_at = now
            self._drift.start()

    def _touched(self) -> None:
        self._drift.stop()
        self.fingers.touch()

    def _lifted(self) -> None:
        now = time.perf_counter()
        if self.fingers.held and round(self._place) == self._bar.value():
            self.fingers.lift(now)
            if self._pull:
                self.fingers.stop()
            self._let_go()
            self._swing(now)

    def _drift_on(self) -> None:
        now = time.perf_counter()
        way = self.fingers.drift(now - self._drifted_at)
        self._drifted_at = now
        if round(self._place) != self._bar.value():     # someone else moved the page
            self.fingers.stop()
        else:
            self._go(way, False)
        if not self.fingers.drifts():
            self._drift.stop()

    def _go(self, way: float, held: bool) -> None:
        """Move at once. Past the end the page gives a little while the fingers pull."""
        low, high = self._bar.minimum(), self._bar.maximum()
        if self._pull:
            pull = self._pull + way
            if held and pull * self._pull > 0:
                self._stretch(pull)
                return
            if held:
                self._stretch(0.0)
                way = pull
        place = self._place + way
        self._place = max(low, min(high, place))
        self._bar.setValue(round(self._place))
        if held and place != self._place and high > low:
            self._stretch(place - self._place)
        elif not held:
            self.fingers.stop() if self._place in (low, high) else None
            self._let_go()

    def _stretch(self, pull: float) -> None:
        self._back.stop()
        self._pull = pull
        most = page_height(self._area) * motion.PULL_SHARE
        self._shift(math.copysign(most * (1 - math.exp(-abs(pull) / motion.PULL_SOFT)), -pull) if pull else 0.0)
        if pull and self._real.now() is None:
            self._release.start()

    def _let_go(self) -> None:
        self._release.stop()
        if self._pull:
            self._pull = 0.0
            self._back.setStartValue(self._shifted)
            self._back.setEndValue(0.0)
            self._back.start()

    def _shift(self, px) -> None:
        self._shifted = px or 0.0
        if self.shift is not None:
            self.shift(self._shifted)
        elif isinstance(self._area, QScrollArea) and self._area.widget() is not None:
            inside = self._area.widget()
            inside.move(inside.x(), round(self._shifted) - self._bar.value())

    def wheel(self, angle: int) -> None:
        self.glide_by(-angle / _NOTCH * page_height(self._area) * motion.WHEEL_SHARE)

    @staticmethod
    def _is_wheel(event) -> bool:
        if not event.pixelDelta().isNull():
            return False  # Mac trackpad: the system already scrolls it smoothly
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        dx, dy = event.angleDelta().x(), event.angleDelta().y()
        return dy != 0 and abs(dy) >= abs(dx)

    def step(self, direction: int) -> bool:
        """A key press: a third of the hidden part. False when already at the end."""
        length = self._bar.maximum() - self._bar.minimum()
        if length <= 0:
            return False
        # Rounded up, or the last pixel would need a press of its own.
        return self.glide_by(direction * math.ceil(length * motion.KEY_SHARE), motion.KEY_MS,
                             QEasingCurve(QEasingCurve.Type.InOutCubic))

    def is_gliding(self) -> bool:
        return self._anim.state() == QVariantAnimation.State.Running

    def glide_by(self, distance: float, duration_ms: int = motion.WHEEL_MS,
                 curve: QEasingCurve | None = None) -> bool:
        bar = self._bar
        running = self.is_gliding() and self._target is not None
        base = self._target if running else float(bar.value())
        if not running:
            self._place = float(bar.value())
        target = max(bar.minimum(), min(bar.maximum(), base + distance))
        if target == base:
            return False
        start = self._place
        self._anim.stop()
        self._target = target
        self._anim.setEasingCurve(curve or motion.wheel())
        self._anim.setStartValue(start)
        self._anim.setEndValue(float(target))
        self._anim.setDuration(duration_ms)
        self._anim.start()
        return True

    def _apply(self, value) -> None:
        if value is not None and self._target is not None:
            self._place = value
            self._bar.setValue(round(value))

    def _clear_target(self) -> None:
        self._target = None

    def _on_range_changed(self, lo: int, hi: int) -> None:
        if self._target is not None and not (lo <= self._target <= hi):
            self.stop()
