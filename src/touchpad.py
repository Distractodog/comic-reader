"""Two fingers on a touchpad, moving the page as in Cover.

Windows gives a touchpad to the app as turns of a mouse wheel: very many small ones,
whose sum is far more than the fingers moved. While the fingers lie there the page goes
with them. When they are lifted Windows sends a short, steep rest; Cover's page swings on
longer than that, so a part of the rest is given out slowly.

All numbers are fitted to swipes that Cover and this got alike.
"""

from __future__ import annotations

import math

NOTCH = 120
PAUSE = 0.15            # s without a turn: the next one starts a new swipe
HELD_GAP = 0.0125       # s; on average closer together than this while the fingers lie there

PX = 0.227              # way for one unit while the fingers lie there
PX_AFTER = 0.29         # after they were lifted
FAST = 500              # px/s; a slower swipe has no swing
DIRECT = 0.4           # share of the rest that is given at once
WAIT = 80               # units that Windows collects before it knows it is a swipe
WAIT_SHARE = 0.35


def is_notch(x: int, y: int) -> bool:
    """The size of a step of a mouse wheel. Alone, that is one."""
    return x % NOTCH == 0 and y % NOTCH == 0


def slowness(speed: float) -> float:
    """How long the slow part takes to go, in seconds."""
    return 0.05 + 0.45 * min(1.6, speed / 4500) ** 2


class Swipe:
    """One direction of a swipe. Times in seconds, way in px."""

    def __init__(self):
        self.last = -1.0        # time of the last turn
        self.held = False       # the fingers lie there
        self.speed = 0.0        # px/s, of the fingers
        self._gaps: list[float] = []    # between the last turns; some come late and then in a bunch
        self._slow, self._tau = 0.0, 0.1

    def turn(self, now: float, units: float) -> float:
        """A turn came. What the page moves for it at once."""
        gap = now - self.last
        self.last = now
        if gap > PAUSE:
            self.held, self.speed, self._gaps, self._slow = True, 0.0, [], 0.0
            return math.copysign(max(0.0, abs(units) - WAIT) * WAIT_SHARE * PX, units)
        self._gaps = self._gaps[-3:] + [gap]
        usual = sum(self._gaps) / len(self._gaps)
        if self.held and usual > HELD_GAP:
            self._tau = slowness(abs(self.speed))
        self.held = usual <= HELD_GAP
        if self.held:
            self.speed += (units * PX / 0.008 - self.speed) * (0.3 if self.speed else 1)
            return units * PX
        if abs(self.speed) < FAST:
            return units * PX
        self._slow += units * PX_AFTER * (1 - DIRECT)
        return units * PX_AFTER * DIRECT

    def drift(self, passed: float) -> float:
        """The way of the slow part in this time."""
        way = self._slow * (1 - math.exp(-passed / self._tau))
        self._slow -= way
        if abs(self._slow) < 0.5:
            way, self._slow = way + self._slow, 0.0
        return way

    def drifts(self) -> bool:
        return self._slow != 0.0

    def stop(self) -> None:
        self._slow = 0.0
