"""Two fingers on a touchpad, moving the page as in Cover.

Windows gives a touchpad to the app as turns of a mouse wheel: very many small ones,
whose sum is far more than the fingers moved. While the fingers lie there the page goes
with them. When they are lifted Windows sends a short, steep rest. Cover's page swings on
longer than that, in its own way: how far and how long only depends on how fast the fingers
were. So the page swings as Cover's and the rest is not used. touchpad_fingers tells when they
are laid there and lifted; without that the slower turns of the rest are the sign.

All numbers are fitted to swipes that Cover and this got alike.
"""

from __future__ import annotations

import math

NOTCH = 120
PAUSE = 0.15            # s without a turn: the next one starts a new swipe
HELD_GAP = 0.0125       # s; on average closer together than this while the fingers lie there

PX = 0.227              # way for one unit while the fingers lie there
WAIT_SHARE = 0.18       # of the first turn: Windows collects it before it knows it is a swipe

LIFT_REST = 0.04        # s; the fingers rested this long before they were lifted
SLOW = 300              # px/s; a slower swipe has no swing, if the lifting is only guessed
SWING_AT = 4740         # px/s, for the next two; further and longer with the speed
SWING_WAY = 850         # px
SWING_S = 1.55          # s
END_SPEED = 0.93        # of the fingers' speed; a swing that reaches the end of the page is
END_S = 0.27            # s; faster than one that ends by itself
SWING_CATCH = 0.01      # s; the swing starts a little late and catches up softly


def is_notch(x: int, y: int) -> bool:
    """The size of a step of a mouse wheel. Alone, that is one."""
    return x % NOTCH == 0 and y % NOTCH == 0


def swung(part: float) -> float:
    """The share of the way after this part of the time."""
    return 1 - (1 - min(1.0, part) ** 0.55) ** 1.7


def swing(speed: float) -> tuple[float, float]:
    """How far (px) and how long (s) the page swings on."""
    fast = abs(speed) / SWING_AT
    way = SWING_WAY * fast ** (1.58 if fast < 1 else 0.95)      # faster only by swipes one after the other
    return math.copysign(way, speed), SWING_S * (fast if fast < 1 else fast ** 0.1)


class Swipe:
    """One direction of a swipe. Times in seconds, way in px.

    The times must come from time.perf_counter(): time.monotonic() on Windows only moves
    on every 15.6 ms, twice as long as from one turn to the next."""

    def __init__(self):
        self.last = -1.0        # time of the last turn
        self.held = False       # the fingers lie there
        self.speed = 0.0        # px/s, of the fingers
        self._fresh = True      # laid there, no turn yet
        self._turns: list[tuple[float, float]] = []     # the last gaps and ways; some come late, then in a bunch
        self._lifted = 0.0      # time of the last turn from the fingers
        self._since = 0.0       # what the page has moved after that
        self._way = self._long = self._passed = 0.0     # the swing: px, s, s
        self._to_end = False

    def touch(self) -> None:
        """Fingers are laid on the touchpad: the page stands still."""
        self.stop()
        self._fresh = True

    def starts(self, now: float, down: bool | None = None) -> bool:
        """Is a turn at this time the first of a swipe?"""
        return self._fresh or (now - self.last > PAUSE and not down)

    def follow(self, now: float) -> None:
        """A turn of this swipe that something else has used."""
        self.last, self._fresh = now, False

    def turn(self, now: float, units: float, down: bool | None = None) -> float:
        """A turn came. What the page moves for it at once.
        *down*: whether the fingers lie there, None if that is not known."""
        gap, first = now - self.last, self.starts(now, down)
        self.follow(now)
        way = units * PX
        if first or (down is None and way * self.speed < 0):
            self.stop()
            self.held, self.speed, self._turns = down is not False, 0.0, []
            self._lifted, self._since = now, 0.0
            return way * WAIT_SHARE
        if down is False:
            self.held = False
            return 0.0 if self.speed else way
        self._turns = self._turns[-3:] + [(gap, way)]
        times = [t for t, _ in self._turns]
        was_held, self.held = self.held, down or sum(times) / len(times) <= HELD_GAP
        if self.held:
            self.stop()
            if down or max(times[-3:]) <= HELD_GAP:
                self.speed = sum(w for _, w in self._turns) / max(sum(times), 0.007 * len(times))
                self._lifted, self._since = now, 0.0
            else:
                self._since += way
            return way
        if was_held and abs(self.speed) > SLOW:
            self._way, self._long = swing(self.speed)
            self._passed = now - self._lifted
        return 0.0 if self._way else way

    def lift(self, now: float) -> None:
        """The fingers are lifted: the page swings on, if they did not rest before."""
        self.held = False
        if now - self.last > LIFT_REST:
            self.speed = 0.0
        elif self.speed:
            self._way, self._long = swing(self.speed)
            self._passed, self._since = 0.0, -0.008 * self.speed    # the last turn is still on its way

    def drift(self, passed: float) -> float:
        """The way of the swing in this time."""
        self._passed += passed
        part = self._passed / self._long if self._long else 1.0
        if self._to_end:
            whole = END_SPEED * self.speed * END_S * (1 - math.exp(-self._passed / END_S))
        else:
            whole = self._way * swung(part)
        left = whole - self._since
        way = left * (1 - math.exp(-passed / SWING_CATCH)) if left * self._way > 0 else 0.0
        self._since += way
        if part >= 1 and (not way or abs(left - way) < 0.5):
            self.stop()
        return way

    def pace(self) -> float:
        """How fast the swing is now, px/s."""
        if not self._way or self._passed >= self._long:
            return 0.0
        if self._to_end:
            return END_SPEED * self.speed * math.exp(-self._passed / END_S)
        part = max(self._passed, 0.008) / self._long
        steep = 0.55 * 1.7 * part ** -0.45 * (1 - min(1.0, part) ** 0.55) ** 0.7
        return self._way / self._long * steep

    def meet_end(self, back: float, on: float) -> None:
        """How far the page can still go, both ways."""
        self._to_end = self._way < back or self._way > on

    def drifts(self) -> bool:
        return self._way != 0.0

    def stop(self) -> None:
        self._way = 0.0
        self._to_end = False
