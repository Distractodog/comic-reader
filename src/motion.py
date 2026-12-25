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


def unfold() -> QEasingCurve:
    """Windows' own curve for a menu."""
    return bezier(0.0, 0.0, 0.0, 1.0)


WHEEL_MS = 232
WHEEL_SHARE = 0.2       # of the page height, for one notch
PULL_SHARE = 0.1        # of the page height: how far a touchpad pulls the page past its end
PULL_SOFT = 225         # px of the fingers
PULL_REST_MS = 90       # without a movement the page springs back
PULL_DEAD = 26          # px of the fingers before the page gives
PULL_BACK_MS = 250
PULL_BACK_FAST_MS = 180 # after a flick that took the page as far as it goes
PULL_STILL_MS = 17      # at the farthest
PULL_RUN_MS = 133       # a flick into the end: from there to the farthest
PULL_JUMP = (0.4, 0.36) # let go at rest: from this share on it first gives this much more
SWIPE_FAST = 1700       # px/s when the fingers are lifted: the next page, however short the way
SWIPE_REST_MS = 150
SWIPE_NEXT_MS = 450
SWIPE_BACK_MS = 560
NOTCH_REST = 0.15       # s between two pages turned by the mouse wheel
KEY_MS = 500            # in-out cubic
KEY_SHARE = 1 / 3       # of the hidden part of the page

RAIL_OPEN_MS = 330
RAIL_CLOSE_MS = 140     # out expo

PAGE_LEAVE_MS = 145     # old covers stay this long after the click
PAGE_EMPTY_MS = 185     # then only the ground, until the new page comes
RAIL_LEAVE_MS = 85      # the same from the rail
RAIL_EMPTY_MS = 140
PAGE_IN_MS = 340
PAGE_IN_WAY = 140       # px the new page comes up from below
PAGE_BACK_MS = 650
PAGE_BACK_WAY = 22
PAGE_FADE_MS = 120      # old title and background
BACKDROP_MS = 600       # the picture behind a page, once the page itself is there
TITLE_WAIT_MS = 65       # between the old title and the new one
TITLE_FADE_MS = 250
COVER_FADE_MS = 975     # linear
COVER_FADE_STEP_MS = 20  # each tile a little later than the one before

# From the click on a comic: covers gone, black, page seen; then its fade.
OPEN_LEAVE_MS = 150
OPEN_BLACK_MS = 320
OPEN_PAGE_MS = 480
OPEN_FIRST = 0.1        # how strong the page is at first, and for how long
OPEN_HOLD_MS = 95
OPEN_FADE_MS = 285      # linear
# From the click on back: comic gone, library seen.
CLOSE_LEAVE_MS = 145
CLOSE_BLACK_MS = 295

BAR_IN_DELAY_MS = 55
BAR_IN_MS = 170         # out cubic
BAR_OUT_MS = 70
BAR_DIM_IN_MS = 150     # linear, page and rail together
BAR_DIM_OUT_MS = 300
RAIL_FADE_OUT_MS = 190

# Full screen: the title bar comes when the pointer rests at the top edge.
TITLE_EDGE = 4          # px from the edge
TITLE_WATCH_MS = 40
TITLE_REST_MS = 180     # with the watch, about 200
TITLE_IN_MS = 230
TITLE_STAY_MS = 1080    # after the pointer has left it
TITLE_OUT_MS = 180

MENU_MS = 290           # the list of a dropdown in Settings
LIST_MS = 240           # the other menus
PANEL_WAIT_MS = 110     # image settings: after the click, then the fade
PANEL_IN_MS = 90
PANEL_OUT_MS = 140

# Settings: the old page goes, the words come up; and from one part to the next.
SETTINGS_OLD_MS = 117
SETTINGS_WAIT_MS = 250
SETTINGS_IN_MS = 260
SETTINGS_WAY = 140
TAB_SWAP_MS = 163
TAB_IN_MS = 420
TAB_WAY = 18

POINTER_HIDE_MS = 2700
SCROLLBAR_HIDE_MS = 2100
SCROLLBAR_LEFT_MS = 1200        # the line stays this long after the bar was wide
SCROLLBAR_FADE_MS = 80
SCROLLBAR_GROW_WAIT_MS = 410
SCROLLBAR_GROW_MS = 100
SCROLLBAR_SHRINK_WAIT_MS = 2000
