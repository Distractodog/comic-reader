"""Smooth mouse-wheel scrolling for QScrollArea-based views.

A mouse wheel moves a scroll area in hard ~60px jumps per notch. This glides
to the same destination over a short eased animation instead, and stacks rapid
notches onto the in-flight target so fast spinning stays fluid.

Trackpad scrolling (pixel deltas, or fractional angle deltas from Windows
precision touchpads) is left to the OS, which already scrolls it smoothly with
its own momentum. Modifier-wheel and horizontal events are passed through too.
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication

_DURATION_MS = 220
_NOTCH = 120  # angleDelta units per physical wheel notch


class SmoothWheelScroller(QObject):
    """Event filter that animates vertical mouse-wheel scrolling on *area*."""

    def __init__(self, area: QAbstractScrollArea, duration_ms: int = _DURATION_MS):
        super().__init__(area)
        self._area = area
        self._bar = area.verticalScrollBar()
        self._target: float | None = None

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(duration_ms)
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
        bar = self._bar
        step = QApplication.wheelScrollLines() * bar.singleStep()
        running = self._anim.state() == QVariantAnimation.State.Running
        base = self._target if running and self._target is not None else bar.value()
        target = base - angle_dy / _NOTCH * step
        target = max(bar.minimum(), min(bar.maximum(), target))
        if target == bar.value() and not running:
            return
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(float(bar.value()))
        self._anim.setEndValue(float(target))
        self._anim.start()

    def _apply(self, value) -> None:
        if value is not None:
            self._bar.setValue(round(value))

    def _clear_target(self) -> None:
        self._target = None

    def _on_range_changed(self, lo: int, hi: int) -> None:
        if self._target is not None and not (lo <= self._target <= hi):
            self.stop()
