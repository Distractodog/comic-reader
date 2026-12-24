"""Line icons drawn in code, so they are sharp at any screen scaling."""
from __future__ import annotations

import math
import sys
from functools import lru_cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from app_info import windows_has_font


def _line(p, x1, y1, x2, y2):
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _poly(p, *pts, close=False):
    path = QPainterPath(QPointF(*pts[0]))
    for pt in pts[1:]:
        path.lineTo(QPointF(*pt))
    if close:
        path.closeSubpath()
    p.drawPath(path)


def _hamburger(p):
    # Filled on whole screen pixels: thin level lines turn grey otherwise.
    m = p.deviceTransform()
    px, thick = m.m22() or 1.0, max(1, round(p.pen().widthF() * m.m22() * 0.9))
    middle, step = round(m.dy() + 10 * px - thick / 2), round(5.5 * px)
    for y in (middle - step, middle, middle + step):
        p.fillRect(QRectF(-1.1, (y - m.dy()) / px, 22.2, thick / px), p.pen().color())


def _home(p):
    _poly(p, (2, 10), (10, 2.5), (18, 10))
    _poly(p, (4.3, 8), (4.3, 17.5), (8, 17.5), (8, 12), (12, 12), (12, 17.5),
          (15.7, 17.5), (15.7, 8))


def _book(p):
    _poly(p, (10, 5), (8, 3.8), (1.5, 3.8), (1.5, 15.2), (8, 15.2), (10, 16.4),
          (12, 15.2), (18.5, 15.2), (18.5, 3.8), (12, 3.8), (10, 5), (10, 16.4))


def _bookmark(p):
    _poly(p, (4, 2.2), (16, 2.2), (16, 17.8), (10, 13.2), (4, 17.8), close=True)


def _tag(p):
    _poly(p, (2.5, 2.5), (10.3, 2.5), (17.8, 10), (10, 17.8), (2.5, 10.3), close=True)
    p.drawEllipse(QPointF(6.6, 6.6), 1.3, 1.3)


def _search(p):
    p.drawEllipse(QPointF(12.1, 7.6), 6.3, 6.3)
    _line(p, 7.6, 12.1, 1.3, 18.5)


def _fullscreen(p):
    _line(p, 3, 17, 17, 3)
    _poly(p, (10.5, 3), (17, 3), (17, 9.5))
    _poly(p, (3, 10.5), (3, 17), (9.5, 17))


def _settings(p):
    path = QPainterPath()
    teeth = 8
    for i in range(teeth):
        a = 2 * math.pi * i / teeth
        for off, r in ((-0.27, 6.3), (-0.17, 8.4), (0.17, 8.4), (0.27, 6.3)):
            pt = QPointF(10 + r * math.sin(a + off), 10 - r * math.cos(a + off))
            path.moveTo(pt) if i == 0 and off == -0.27 else path.lineTo(pt)
    path.closeSubpath()
    p.drawPath(path)
    p.drawEllipse(QPointF(10, 10), 2.7, 2.7)


def _back(p):
    _line(p, 2.5, 10, 18, 10)
    _poly(p, (9, 3.5), (2.5, 10), (9, 16.5))


def _select(p):
    for y in (4, 10, 16):
        _line(p, 9, y, 19, y)
        _poly(p, (1, y), (3, y + 1.9), (6.4, y - 2))


def _filter(p):
    _poly(p, (2, 3), (18, 3), (11.8, 10.5), (11.8, 17.5), (8.2, 15.2), (8.2, 10.5), close=True)


def _more(p):
    p.setBrush(p.pen().color())
    for x in (3.5, 10, 16.5):
        p.drawEllipse(QPointF(x, 10), 0.8, 0.8)


def _favorite(p):
    pts = []
    for i in range(10):
        r = 8.6 if i % 2 == 0 else 3.6
        a = math.pi * i / 5
        pts.append((10 + r * math.sin(a), 10.6 - r * math.cos(a)))
    _poly(p, *pts, close=True)


def _done(p):
    _poly(p, (3, 10.5), (8, 15.5), (17.5, 5))


def _fit(p):
    _line(p, 10, 1.5, 10, 18.5)
    _line(p, 1.5, 10, 18.5, 10)
    _poly(p, (7.4, 4), (10, 1.5), (12.6, 4))
    _poly(p, (7.4, 16), (10, 18.5), (12.6, 16))
    _poly(p, (4, 7.4), (1.5, 10), (4, 12.6))
    _poly(p, (16, 7.4), (18.5, 10), (16, 12.6))


def _pages(p):
    for x in (1.5, 11):
        _poly(p, (x, 3), (x + 4.5, 3), (x + 7.5, 6), (x + 7.5, 17), (x, 17), close=True)


def _fit_width(p):
    _line(p, 1.6, 10, 18.9, 10)
    _poly(p, (5.8, 6.7), (1.6, 10), (5.8, 13.3))
    _poly(p, (14.7, 6.7), (18.9, 10), (14.7, 13.3))


def _fit_height(p):
    _line(p, 10, 1.6, 10, 18.9)
    _poly(p, (6.7, 5.8), (10, 1.6), (13.3, 5.8))
    _poly(p, (6.7, 14.7), (10, 18.9), (13.3, 14.7))


def _page(p):
    _poly(p, (4.6, 1.8), (11.5, 1.8), (15.5, 5.5), (15.5, 17.7), (4.6, 17.7), close=True)


def _manga(p):
    _line(p, 6.4, 1.6, 6.4, 4.4)
    _line(p, 2.4, 4.6, 10.4, 4.6)
    sweep = QPainterPath(QPointF(9, 6.3))
    sweep.quadTo(QPointF(8, 13.5), QPointF(2.9, 17.4))
    p.drawPath(sweep)
    _line(p, 3.7, 8, 9.3, 15.4)
    _line(p, 10.8, 6.4, 18.4, 6.4)
    hook = QPainterPath(QPointF(16.4, 1.8))
    hook.lineTo(16.4, 15.4)
    hook.quadTo(QPointF(16.4, 17.4), QPointF(14.6, 17.4))
    hook.lineTo(12.9, 17.4)
    p.drawPath(hook)
    _line(p, 11, 9.1, 13.2, 13.3)


def _window(p):
    """Two arrows meeting: leave full screen."""
    _line(p, 17.9, 2.1, 11.4, 8.6)
    _poly(p, (11.2, 4), (11.2, 8.8), (16, 8.8))
    _line(p, 2.1, 17.9, 8.6, 11.4)
    _poly(p, (4, 11.2), (8.8, 11.2), (8.8, 16))


def _next(p):
    _poly(p, (2.7, 4), (12.1, 10.4), (2.7, 16.8), close=True)
    _line(p, 16.7, 3.8, 16.7, 17)


def _previous(p):
    _poly(p, (17.3, 4), (7.9, 10.4), (17.3, 16.8), close=True)
    _line(p, 3.3, 3.8, 3.3, 17)


def _sort(p):
    _line(p, 5.5, 3, 5.5, 17)
    _poly(p, (2.5, 14), (5.5, 17), (8.5, 14))
    for y, x in ((5, 18.5), (10, 16.5), (15, 14.5)):
        _line(p, 11, y, x, y)


def _ask(p):
    _poly(p, (2, 3), (18, 3), (18, 14), (9, 14), (5, 17.8), (5, 14), (2, 14), close=True)
    _line(p, 6, 7, 14, 7)
    _line(p, 6, 10.2, 11.5, 10.2)


def _organize(p):
    _poly(p, (1.5, 16.5), (1.5, 3.5), (7.5, 3.5), (9.5, 6), (18.5, 6), (18.5, 16.5), close=True)
    _line(p, 10, 8.6, 10, 13.8)
    _line(p, 7.4, 11.2, 12.6, 11.2)


def _translate(p):
    # A page in one language becoming a page in another.
    _poly(p, (1.5, 2), (11, 2), (11, 6))
    _poly(p, (1.5, 2), (1.5, 12), (5, 12))
    _line(p, 4, 5, 8.5, 5)
    _line(p, 4, 8.2, 5.5, 8.2)
    _poly(p, (8, 8.5), (18.5, 8.5), (18.5, 18.5), (8, 18.5), close=True)
    _poly(p, (10.6, 16.2), (13.25, 10.8), (15.9, 16.2))
    _line(p, 11.6, 14.3, 14.9, 14.3)


def _select_all(p):
    p.drawRect(QRectF(1.5, 1.5, 17, 17))
    _poly(p, (5, 10.2), (8.4, 13.6), (15, 6.6))


def _select_none(p):
    p.drawRect(QRectF(1.5, 1.5, 17, 17))
    _line(p, 5.5, 10, 14.5, 10)


def _sliders(p):
    """Three sliders, each with its knob at another height."""
    for x, y in ((4, 13), (10, 6), (16, 11)):
        _line(p, x, 1.5, x, y - 2)
        _line(p, x, y + 2, x, 18.5)
        _line(p, x - 2.2, y, x + 2.2, y)


def _image(p):
    p.drawRect(QRectF(1, 3, 18, 14))
    _poly(p, (1, 14), (6.5, 8.5), (11, 13), (13.5, 10.5), (19, 15.5))
    p.drawEllipse(QPointF(14, 7), 1.2, 1.2)


def _close(p):
    _line(p, 4, 4, 16, 16)
    _line(p, 16, 4, 4, 16)


def _hide(p):
    path = QPainterPath(QPointF(1, 10))
    path.quadTo(QPointF(10, 1), QPointF(19, 10))
    path.quadTo(QPointF(10, 19), QPointF(1, 10))
    p.drawPath(path)
    p.drawEllipse(QPointF(10, 10), 3, 3)
    _line(p, 3, 17, 17, 3)


def _sheet(p):
    _poly(p, (12, 2), (4, 2), (4, 18), (16, 18), (16, 6), (12, 2), (12, 6), (16, 6))


def _read(p):
    _sheet(p)
    _poly(p, (6.8, 12), (9, 14.2), (13.2, 9.6))


def _go(p):
    _poly(p, (6, 2), (14, 10), (6, 18))


_DRAW = {
    "hamburger": _hamburger, "menu": _hamburger, "home": _home, "book": _book,
    "bookmark": _bookmark, "tag": _tag, "search": _search, "fullscreen": _fullscreen,
    "settings": _settings, "back": _back, "select": _select, "filter": _filter,
    "more": _more, "favorite": _favorite, "done": _done, "fit": _fit,
    "fit_width": _fit_width, "fit_height": _fit_height, "page": _page, "window": _window,
    "select_all": _select_all, "select_none": _select_none, "sliders": _sliders, "image": _image,
    "close": _close, "read": _read, "unread": _sheet, "hide": _hide, "go": _go,
    "next": _next, "previous": _previous,
    "pages": _pages, "manga": _manga, "sort": _sort, "translate": _translate, "ask": _ask, "organize": _organize,
}


# Windows brings an icon font of its own, the one Cover uses.
_GLYPHS = {
    "home": 0xE80F, "settings": 0xE713, "search": 0xE721, "more": 0xE712, "back": 0xE72B,
    "hamburger": 0xE700, "menu": 0xE700, "sort": 0xE8CB, "filter": 0xE71C, "close": 0xE711,
    "favorite": 0xE734, "favorite_on": 0xE735, "next": 0xE893, "previous": 0xE892,
    "fullscreen": 0xE740, "window": 0xE73F, "select_all": 0xE8B3, "hide": 0xED1A, "go": 0xE76C,
}


@lru_cache(maxsize=None)
def _glyph_font() -> str:
    return "Segoe MDL2 Assets" if sys.platform == "win32" and windows_has_font("segmdl2.ttf") else ""


def _draw_glyph(painter: QPainter, kind: str, cx: float, cy: float, color, size: float) -> bool:
    if kind not in _GLYPHS or not _glyph_font():
        return False
    painter.save()
    font = QFont(_glyph_font())
    font.setPixelSize(max(10, round(size * 16 / 18)))       # 18 is a 16 px icon of Cover
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(QRectF(cx - size, cy - size, 2 * size, 2 * size),
                     int(Qt.AlignmentFlag.AlignCenter), chr(_GLYPHS[kind]))
    painter.restore()
    return True


def draw(painter: QPainter, kind: str, cx: float, cy: float, color, size: float = 18.0) -> bool:
    """Draw an icon centred on (cx, cy). Returns False for an unknown name."""
    if _draw_glyph(painter, kind, cx, cy, color, size):
        return True
    filled = kind.endswith("_on")
    fn = _DRAW.get(kind.removesuffix("_on"))
    if fn is None:
        return False
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(cx - size / 2, cy - size / 2)
    painter.scale(size / 20, size / 20)
    pen = QPen(QColor(color), 1.35)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QColor(color) if filled else Qt.BrushStyle.NoBrush)
    fn(painter)
    painter.restore()
    return True
