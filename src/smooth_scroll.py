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


def overshoot(speed: float, pulled: float | None = None) -> float:
    """How far a page with *speed* px/s runs past its end, as a share of the most.
    *pulled*: the share the fingers have already pulled it when they are lifted."""
    reach = 80 / 70
    if pulled is None:
        return min(1.0, reach * (1 - math.exp(-speed / 2200)))
    return min(1.0, reach - (reach - pulled) * math.exp(-(speed / 2400) ** 1.6))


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
        self._course = (0.0, 0.0, 0, 1)     # from where, how far, ms to there, ms back
        self._side = 1
        self._used = 0.0        # of the way back, by the fingers
        self._spring = QVariantAnimation(self)
        self._spring.valueChanged.connect(self._spring_on)
        self._spring.finished.connect(lambda: self._shift(0.0))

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
        self._release.stop()
        self._spring.stop()
        self._pull = 0.0
        if self._shifted:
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
            self.fingers.meet_end(self._bar.minimum() - self._place, self._bar.maximum() - self._place)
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
                self._let_go(self.fingers.speed)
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
        """Move at once. Past the end the page gives, also one that is shown whole."""
        low, high = self._bar.minimum(), self._bar.maximum()
        if self._shifted and not self._pull:        # still on its way back
            if way * self._shifted > 0:             # away from the end: that is used up first
                left = abs(self._shifted) - abs(way)
                if left > 0:
                    self._used += abs(way)
                    self._shift(math.copysign(left, self._shifted))
                    return
                self._spring.stop()
                self._shift(0.0)
                way = math.copysign(left, way)
            elif held and way:
                self._pull = math.copysign(self._fingers_for(abs(self._shifted)), way)
        if self._pull and held:
            pull = self._pull + way
            if pull * self._pull > 0:
                self._stretch(pull)
                return
            self._stretch(0.0)
            way = pull
        elif self._pull:
            self._let_go(self.fingers.speed)
            return
        place = self._place + way
        self._place = max(low, min(high, place))
        self._bar.setValue(round(self._place))
        if place == self._place:
            return
        if held:
            self._stretch(place - self._place)
        else:
            speed = self.fingers.pace()
            self.fingers.stop()
            if speed * way > 0:
                self._spring_from(abs(self._shifted), speed)

    def _most(self) -> float:
        return page_height(self._area) * motion.PULL_SHARE

    def _fingers_for(self, px: float) -> float:
        """The way of the fingers that pulls the page this far."""
        return motion.PULL_DEAD - motion.PULL_SOFT * math.log(max(0.001, 1 - px / self._most()))

    def _stretch(self, pull: float) -> None:
        self._spring.stop()
        self._pull = pull
        way = max(0.0, abs(pull) - motion.PULL_DEAD)
        self._shift(math.copysign(self._most() * (1 - math.exp(-way / motion.PULL_SOFT)), -pull) if way else 0.0)
        if pull and self._real.now() is None:
            self._release.start()

    def _let_go(self, speed: float = 0.0) -> None:
        """The fingers are lifted; with *speed* px/s the page first runs on."""
        self._release.stop()
        if self._pull:
            side, self._pull = self._pull, 0.0
            self._spring_from(abs(self._shifted), math.copysign(speed, side) if speed * side > 0 else 0.0, side)

    def _spring_from(self, start: float, speed: float, side: float = 0.0) -> None:
        most = self._most()
        if speed:
            far = max(start, overshoot(abs(speed), start / most if side or start else None) * most)
            run = motion.PULL_RUN_MS if not start else 30 + 100 * (1 - start / far)
        else:
            share, more = motion.PULL_JUMP
            far, run = min(most, start + max(0.0, start - share * most) * more), 0
        if far < 0.5:
            self._shift(0.0)
            return
        back = motion.PULL_BACK_FAST_MS if speed and far >= most else motion.PULL_BACK_MS
        self._side = -1 if (speed or side) > 0 else 1
        self._course, self._used = (start, far, run, back), 0.0
        whole = round(run + motion.PULL_STILL_MS + back)
        self._spring.stop()
        self._spring.setDuration(whole)
        self._spring.setStartValue(0.0)
        self._spring.setEndValue(float(whole))
        self._spring.start()

    def _spring_on(self, ms) -> None:
        if ms is None or self._pull:
            return
        start, far, run, back = self._course
        if ms < run:
            px = start + (far - start) * touchpad.swung(ms / (run * 1.13))
        else:
            px = far * (1 - min(1.0, max(0.0, ms - run - motion.PULL_STILL_MS) / back)) ** 2
        self._shift(self._side * max(0.0, px - self._used))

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
