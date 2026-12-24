"""Smooth mouse-wheel scrolling for QScrollArea-based views.

A mouse wheel moves a scroll area in hard ~60px jumps per notch. This glides
to the same destination over a short eased animation instead, and stacks rapid
notches onto the in-flight target so fast spinning stays fluid.

Trackpad scrolling (pixel deltas, or fractional angle deltas from Windows
precision touchpads) is left to the OS, which already scrolls it smoothly with
its own momentum. Modifier-wheel and horizontal events are passed through too.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication

_DURATION_MS = 250
_NOTCH = 120  # angleDelta units per physical wheel notch


class SmoothWheelScroller(QObject):
    """Event filter that animates vertical mouse-wheel scrolling on *area*."""

    def __init__(self, area: QAbstractScrollArea, duration_ms: int = _DURATION_MS,
                 notch_share: float | None = None):
        super().__init__(area)
        self._area = area
        self._bar = area.verticalScrollBar()
        self._target: float | None = None
        self._duration = duration_ms
        self._notch_share = notch_share     # of the height, for one notch

        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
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
        if event.type() == QEvent.Type.Wheel and self._is_mouse_notch(event):
            self._glide(event.angleDelta().y())
            return True
        return super().eventFilter(obj, event)

    @staticmethod
    def _is_mouse_notch(event) -> bool:
        if not event.pixelDelta().isNull():
            return False  # trackpad — OS already scrolls it smoothly
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        dx, dy = event.angleDelta().x(), event.angleDelta().y()
        return dy != 0 and abs(dy) >= abs(dx) and dy % _NOTCH == 0

    def _glide(self, angle_dy: int) -> None:
        if self._notch_share:
            step = self._area.viewport().height() * self._notch_share
        else:
            step = QApplication.wheelScrollLines() * self._bar.singleStep()
        self.glide_by(-angle_dy / _NOTCH * step)

    def step(self, direction: int, duration_ms: int = 450) -> bool:
        """Move on by most of a screen, in equal steps. False when already at the end."""
        bar, height = self._bar, self._area.viewport().height()
        length = bar.maximum() - bar.minimum()
        if length <= 0:
            return False
        steps = max(1, math.ceil(length / (height * 0.8)))
        return self.glide_by(direction * length / steps, duration_ms)

    def is_gliding(self) -> bool:
        return self._anim.state() == QVariantAnimation.State.Running

    def glide_by(self, distance: float, duration_ms: int | None = None) -> bool:
        bar = self._bar
        running = self._anim.state() == QVariantAnimation.State.Running
        base = self._target if running and self._target is not None else bar.value()
        target = max(bar.minimum(), min(bar.maximum(), base + distance))
        if abs(target - base) < 1:
            return False
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(float(bar.value()))
        self._anim.setEndValue(float(target))
        self._anim.setDuration(duration_ms or self._duration)
        self._anim.start()
        return True

    def _apply(self, value) -> None:
        if value is not None:
            self._bar.setValue(round(value))

    def _clear_target(self) -> None:
        self._target = None

    def _on_range_changed(self, lo: int, hi: int) -> None:
        if self._target is not None and not (lo <= self._target <= hi):
            self.stop()
