"""Mouse-wheel scrolling for QScrollArea-based views, tuned like Cover.

One notch moves a fifth of the page. Every turn of the wheel adds to the goal
and starts the easing again from where the page is now. Small steps, as sent by
precision touchpads on Windows, move exactly their share of a notch.

A Mac trackpad sends pixel deltas; those are left to the system, which has its
own momentum. Wheel with a modifier and sideways scrolling pass through too.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PyQt6.QtWidgets import QAbstractScrollArea

import motion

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

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._apply)
        self._anim.finished.connect(self._clear_target)

        # Grabbing the scrollbar or a range change mid-glide shouldn't fight the user.
        self._bar.sliderPressed.connect(self.stop)
        self._bar.rangeChanged.connect(self._on_range_changed)
        area.viewport().installEventFilter(self)

    def stop(self) -> None:
        self._anim.stop()
        self._target = None

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and self._is_wheel(event):
            self.wheel(event.angleDelta().y())
            event.accept()
            return True
        return super().eventFilter(obj, event)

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
