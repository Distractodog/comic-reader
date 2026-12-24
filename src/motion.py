"""The movements of the app, measured frame by frame from Cover on Windows."""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF


def bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve


def wheel() -> QEasingCurve:
    return bezier(0.17, 0.44, 0.67, 0.98)


def settle() -> QEasingCurve:
    """Windows' own curve for pages and panels coming in."""
    return bezier(0.1, 0.9, 0.2, 1.0)


WHEEL_MS = 232
WHEEL_SHARE = 0.2       # of the page height, for one notch
KEY_MS = 500            # in-out cubic
KEY_SHARE = 1 / 3       # of the hidden part of the page

RAIL_OPEN_MS = 330
RAIL_CLOSE_MS = 140     # out expo

PAGE_LEAVE_MS = 240     # old covers stay this long after the click
PAGE_IN_MS = 340
PAGE_IN_WAY = 140       # px the new page comes up from below
PAGE_BACK_MS = 600
PAGE_BACK_WAY = 40
PAGE_FADE_MS = 120      # old title and background
TITLE_FADE_MS = 200
COVER_FADE_MS = 975     # linear
COVER_FADE_STEP_MS = 20  # each tile a little later than the one before

BAR_IN_DELAY_MS = 55
BAR_IN_MS = 170         # out cubic
BAR_OUT_MS = 70
BAR_DIM_IN_MS = 150     # linear, page and rail together
BAR_DIM_OUT_MS = 300
RAIL_FADE_OUT_MS = 190

POINTER_HIDE_MS = 2700
SCROLLBAR_HIDE_MS = 2100
SCROLLBAR_FADE_MS = 80
SCROLLBAR_GROW_WAIT_MS = 410
SCROLLBAR_GROW_MS = 100
SCROLLBAR_SHRINK_WAIT_MS = 2000
