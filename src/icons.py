"""Line icons drawn in code, so they are sharp at any screen scaling."""
from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen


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
        p.fillRect(QRectF(0.5, (y - m.dy()) / px, 19, thick / px), p.pen().color())


def _home(p):
    _poly(p, (2, 10), (10, 2.5), (18, 10))
    _poly(p, (4.3, 8), (4.3, 17.5), (8, 17.5), (8, 12), (12, 12), (12, 17.5),
          (15.7, 17.5), (15.7, 8))


def _book(p):
    _poly(p, (10, 5), (8, 3.8), (1.5, 3.8), (1.5, 15.2), (8, 15.2), (10, 16.4),
          (12, 15.2), (18.5, 15.2), (18.5, 3.8), (12, 3.8), (10, 5), (10, 16.4))


def _bookmark(p):
    _poly(p, (5, 2.5), (15, 2.5), (15, 17.5), (10, 13.2), (5, 17.5), close=True)


def _tag(p):
    _poly(p, (2.5, 2.5), (10.3, 2.5), (17.8, 10), (10, 17.8), (2.5, 10.3), close=True)
    p.drawEllipse(QPointF(6.6, 6.6), 1.3, 1.3)


def _search(p):
    p.drawEllipse(QPointF(12, 8), 5.6, 5.6)
    _line(p, 8, 12, 2.2, 17.8)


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


def _manga(p):
    # Pages turning right to left.
    _poly(p, (18, 3), (18, 17), (11, 17), (11, 3), close=True)
    _line(p, 8.5, 10, 1.5, 10)
    _poly(p, (4.6, 6.9), (1.5, 10), (4.6, 13.1))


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


_DRAW = {
    "hamburger": _hamburger, "menu": _hamburger, "home": _home, "book": _book,
    "bookmark": _bookmark, "tag": _tag, "search": _search, "fullscreen": _fullscreen,
    "settings": _settings, "back": _back, "select": _select, "filter": _filter,
    "more": _more, "favorite": _favorite, "done": _done, "fit": _fit,
    "pages": _pages, "manga": _manga, "sort": _sort, "translate": _translate, "ask": _ask, "organize": _organize,
}


def draw(painter: QPainter, kind: str, cx: float, cy: float, color, size: float = 18.0) -> bool:
    """Draw an icon centred on (cx, cy). Returns False for an unknown name."""
    fn = _DRAW.get(kind)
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
    painter.setBrush(Qt.BrushStyle.NoBrush)
    fn(painter)
    painter.restore()
    return True
