"""The controls of Cover's settings page: switch, dropdown, button and link.

Sizes, colours and movements are measured from Cover. All of them react in a
single frame, without fading.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF, QRegion
from PyQt6.QtWidgets import QAbstractButton, QSlider, QWidget

import motion
import themes

ON, ON_HOVER = "#0078d4", "#026ebf"     # Windows' own blue, as Cover has it


def is_dark() -> bool:
    return QColor(themes.active()["text"]).lightness() > 127


def ink(share: float = 1.0) -> QColor:
    """The colour of text, at a share of its strength."""
    colour = QColor(themes.active()["text"])
    colour.setAlphaF(share)
    return colour


def ground(share: float) -> QColor:
    colour = QColor("#000000" if is_dark() else "#ffffff")
    colour.setAlphaF(share)
    return colour


def draw_chevron(painter: QPainter, x: float, y: float, colour: QColor) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(colour, 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolyline(QPolygonF([QPointF(x - 6, y - 3), QPointF(x, y + 3), QPointF(x + 6, y - 3)]))


class _Control(QAbstractButton):
    def __init__(self, width: int, height: int, parent=None):
        super().__init__(parent)
        self.setFixedSize(width, height)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFont(themes.ui_font(14))

    def _focus_line(self, painter: QPainter) -> None:
        if self.hasFocus() and self.window().property("keyboard"):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink(), 1))
            painter.drawRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))


class Switch(_Control):
    """On or Off. 44x20, with the word beside it; clicking the word works too."""

    def __init__(self, on: bool, parent=None):
        super().__init__(96, 32, parent)
        self.setCheckable(True)
        self.setChecked(on)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(0, 6)
        over, pill = self.underMouse(), QRectF(0, 0, 44, 20)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ON_HOVER if over else ON))
            p.drawRoundedRect(pill, 10, 10)
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(34, 10), 5, 5)
        else:
            p.setPen(QPen(ink(1.0 if over else 0.8), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(pill.adjusted(1, 1, -1, -1), 9, 9)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink(1.0 if over else 0.8))
            p.drawEllipse(QPointF(10, 10), 5, 5)
        p.setPen(ink())
        p.drawText(QRect(56, 0, 40, 21), int(Qt.AlignmentFlag.AlignVCenter), "On" if self.isChecked() else "Off")
        p.translate(0, -6)
        self._focus_line(p)


class Slider(QSlider):
    """A thin blue line with an upright handle; a press goes straight there."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setFixedHeight(32)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def _value_at(self, x: float) -> int:
        share = max(0.0, min(1.0, (x - 4) / max(1, self.width() - 8)))
        return round(self.minimum() + share * (self.maximum() - self.minimum()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.setValue(self._value_at(event.position().x()))

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setValue(self._value_at(event.position().x()))

    def mouseReleaseEvent(self, event):
        self.setSliderDown(False)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        share = (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())
        x, y = 4 + share * (self.width() - 8), self.height() / 2
        p.fillRect(QRectF(0, y - 1, self.width(), 2), ink(0.4))
        p.fillRect(QRectF(0, y - 1, x, 2), QColor(ON))
        p.setBrush(QColor(ON))
        p.drawRoundedRect(QRectF(x - 4, y - 12, 8, 24), 4, 4)


class JoinedButton(_Control):
    """One of a row of buttons joined to a bar; the chosen one is filled."""

    def __init__(self, words: str, place: int, last: bool, parent=None):
        super().__init__(90, 36, parent)
        self.setText(words)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self._place, self._last = place, last
        self.setFont(themes.ui_font(11, 700))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # The bar goes on past the sides where the next button is.
        box = QRectF(self.rect()).adjusted(0.5 if not self._place else -9, 0.5, -0.5 if self._last else 9, -0.5)
        p.setPen(QPen(ink(), 1))
        p.setBrush(ink() if self.isChecked() else ink(0.15) if self.underMouse() else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor("#000000" if is_dark() else "#ffffff") if self.isChecked() else ink())
        p.drawText(self.rect().adjusted(6, 0, -6, 0),
                   int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.text())
        self._focus_line(p)


class FlatButton(_Control):
    def __init__(self, words: str, width: int = 250, parent=None):
        super().__init__(width, 32, parent)
        self.setText(words)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), ink(0.4 if self.isDown() else 0.2))
        if self.underMouse() and self.isEnabled() and not self.isDown():
            p.setPen(QPen(ink(0.4), 2))
            p.drawRect(self.rect().adjusted(1, 1, -1, -1))
        p.setPen(ink(1.0 if self.isEnabled() else 0.45))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self.text())
        self._focus_line(p)


class EditButton(_Control):
    """The small word behind a keyboard shortcut."""

    def __init__(self, words: str = "Edit", parent=None):
        super().__init__(37, 24, parent)
        self.setText(words)
        self.setFont(themes.ui_font(12, 600))

    def paintEvent(self, event):
        p = QPainter(self)
        if self.underMouse():
            p.fillRect(self.rect(), ink(0.3 if self.isDown() else 0.15))
        p.setPen(ink(0.85))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self.text())
        self._focus_line(p)


class Choice(_Control):
    """A dropdown. Its list lies over it, with the chosen entry on the old words."""

    chosen = pyqtSignal(object)

    def __init__(self, items, current, parent=None):
        """*items*: pairs of words and value, or a function that makes them when needed."""
        super().__init__(250, 32, parent)
        self._items = items
        self._value = current
        self._list: ChoiceList | None = None
        self.words = None if callable(items) else self._words_for(items, current)
        self.clicked.connect(self.open_list)

    @staticmethod
    def _words_for(items, value) -> str:
        return next((words for words, v in items if v == value), items[0][0] if items else "")

    def value(self):
        return self._value

    def items(self) -> list:
        if callable(self._items):
            self._items = self._items()
        return self._items

    def choose(self, value) -> None:
        if value != self._value:
            self._value = value
            self.words = self._words_for(self.items(), value)
            self.update()
            self.chosen.emit(value)

    def open_list(self) -> None:
        items = self.items()
        at = next((i for i, (_, v) in enumerate(items) if v == self._value), 0)
        self._list = ChoiceList([words for words, _ in items], at, self)
        self._list.picked.connect(lambda i: self.choose(items[i][1]))
        self._list.open_over(self)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            items = self.items()
            at = next((i for i, (_, v) in enumerate(items) if v == self._value), 0)
            at += 1 if event.key() == Qt.Key.Key_Down else -1
            self.choose(items[max(0, min(len(items) - 1, at))][1])
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        over = self.underMouse()
        p.fillRect(self.rect(), ground(0.6 if over else 0.4))
        p.setPen(QPen(ink(0.6 if over else 0.4), 2))
        p.drawRect(self.rect().adjusted(1, 1, -1, -1))
        p.setPen(ink())
        room = self.rect().adjusted(12, 0, -36, 0)
        words = p.fontMetrics().elidedText(self.words or str(self._value), Qt.TextElideMode.ElideRight, room.width())
        p.drawText(room, int(Qt.AlignmentFlag.AlignVCenter), words)
        draw_chevron(p, self.width() - 16, self.height() / 2, ink(0.63))


class ChoiceList(QWidget):
    """The open list of a dropdown."""

    picked = pyqtSignal(int)
    ROW, PAD = 32, 5

    def __init__(self, words: list[str], at: int, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setFont(themes.ui_font(14))
        self._words, self._at = words, at
        self._over = -1
        self._top = 0           # how far the entries are scrolled
        self._pressed_here = False
        self._unfold = QVariantAnimation(self)
        self._unfold.valueChanged.connect(self._show_part)
        self._unfold.finished.connect(self.clearMask)

    def open_over(self, field: QWidget) -> None:
        window = field.window()
        room = window.height() - 12
        height = min(len(self._words) * self.ROW + 2 * self.PAD, max(room, 3 * self.ROW))
        spot = field.mapTo(window, QPoint(0, 0))
        y = spot.y() - self.PAD - self._at * self.ROW
        if len(self._words) * self.ROW + 2 * self.PAD > height:     # scrolled so that the chosen one shows
            y = max(y, spot.y() + self.ROW + self.PAD - height)
        y = max(6, min(y, window.height() - 6 - height))
        self.resize(field.width(), height)
        self._scroll_to(self._at)
        self.move(window.mapToGlobal(QPoint(spot.x(), y)))
        self._middle = self.PAD + self._at * self.ROW - self._top + self.ROW // 2
        if height > 150:
            self._unfold.setDuration(motion.MENU_MS)
            self._unfold.setEasingCurve(motion.unfold())
            self._unfold.setStartValue(0.4)
            self._unfold.setEndValue(1.0)
            self._show_part(0.4)
            self._unfold.start()
        self.show()
        self.setFocus()

    def _show_part(self, part) -> None:
        """Open like a blind, up and down from the chosen entry."""
        up = round(self._middle * part)
        down = round((self.height() - self._middle) * part)
        self.setMask(QRegion(0, self._middle - up, self.width(), max(1, up + down)))

    def _most(self) -> int:
        return max(0, len(self._words) * self.ROW + 2 * self.PAD - self.height())

    def _scroll_to(self, at: int) -> None:
        y = at * self.ROW
        if y < self._top or y + self.ROW + 2 * self.PAD > self._top + self.height():
            self._top = max(0, min(self._most(), y - (self.height() - self.ROW) // 2))

    def _row_at(self, pos) -> int:
        if not self.rect().contains(pos):
            return -1
        row = (pos.y() - self.PAD + self._top) // self.ROW
        return row if 0 <= row < len(self._words) else -1

    def _pick(self, row: int) -> None:
        self.close()
        if row >= 0:
            self.picked.emit(row)

    def mouseMoveEvent(self, event):
        row = self._row_at(event.position().toPoint())
        if row != self._over:
            self._over = row
            self.update()

    def leaveEvent(self, event):
        self._over = -1
        self.update()

    def mousePressEvent(self, event):
        if not self.rect().contains(event.position().toPoint()):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)      # only closes it; set before, Qt forgets it
            self.close()
            return
        self._pressed_here = True

    def mouseReleaseEvent(self, event):
        if self._pressed_here:
            self._pressed_here = False
            row = self._row_at(event.position().toPoint())
            if row >= 0:
                self._pick(row)

    def wheelEvent(self, event):
        self._top = max(0, min(self._most(), self._top - round(event.angleDelta().y() / 120 * 3 * self.ROW)))
        self._over = self._row_at(event.position().toPoint())
        self.update()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            start = self._over if self._over >= 0 else self._at
            self._over = max(0, min(len(self._words) - 1, start + (1 if key == Qt.Key.Key_Down else -1)))
            self._scroll_to(self._over)
            self.update()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._pick(self._over if self._over >= 0 else self._at)
        elif key == Qt.Key.Key_Escape:
            self.close()

    def paintEvent(self, event):
        dark, p = is_dark(), QPainter(self)
        p.fillRect(self.rect(), QColor("#1f1f1f" if dark else "#f2f2f2"))
        for i, words in enumerate(self._words):
            row = QRect(1, self.PAD + i * self.ROW - self._top, self.width() - 2, self.ROW)
            if not row.intersects(self.rect()):
                continue
            if i == self._at:
                fill = ("#003e92" if i == self._over else "#001967") if dark else (
                    "#7ab8ea" if i == self._over else "#99c9ef")
                p.fillRect(row, QColor(fill))
            elif i == self._over:
                p.fillRect(row, QColor("#363636" if dark else "#dadada"))
            p.setPen(ink())
            room = row.adjusted(11, 0, -12, 0)
            p.drawText(room, int(Qt.AlignmentFlag.AlignVCenter),
                       p.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, room.width()))
        if self._most():
            track = self.height() - 16
            size = max(24, round(track * self.height() / (self._most() + self.height())))
            p.fillRect(self.width() - 4, 8 + round((track - size) * self._top / self._most()), 2, size, ink(0.5))
        p.setPen(QPen(QColor("#141414" if dark else "#cccccc"), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class KeyCaps(QWidget):
    """Keys drawn as boxes: "Ctrl+PgDown" with a plus between them, several ways with a slash."""

    _NAMES = {"PgDown": "PgDn", "Escape": "Esc", "Meta": "Win"}
    _ARROWS = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}

    def __init__(self, ways: list[str], parent=None):
        super().__init__(parent)
        self.setFixedHeight(32)
        self.show_ways(ways)

    def show_ways(self, ways: list[str]) -> None:
        self._ways = []
        x = 0
        for n, way in enumerate(ways):
            if n:
                self._ways.append(("/", QRect(x, 0, 19, 32)))
                x += 19
            keys = [k or "+" for k in (way[:-2].split("+") + ["+"] if way.endswith("++") else way.split("+"))]
            for m, key in enumerate(keys):
                if m:
                    self._ways.append(("+", QRect(x, 0, 22, 32)))
                    x += 22
                name = self._NAMES.get(key, key)
                low = name in ("Esc", "PgDn", "PgUp", "Home", "End", "Up", "Down", "Del", "Ins", "Tab")
                width = {"Backspace": 80, "Space": 120, "Left": 32, "Right": 32}.get(name) or (42 if low or len(name) > 2 else 32)
                if len(name) > 6 and name not in ("Backspace",):
                    width = 80
                self._ways.append((f"key:{name}", QRect(x, 5 if low else 0, width, 22 if low else 32)))
                x += width
        self.setFixedWidth(max(1, x))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for what, box in self._ways:
            if not what.startswith("key:"):
                p.setPen(ink())
                p.setFont(themes.ui_font(14, 700))
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), what)
                continue
            name = what[4:]
            p.setPen(QPen(ink(0.52), 2))
            p.drawRoundedRect(QRectF(box).adjusted(1, 1, -1, -1), 3, 3)
            if name in self._ARROWS:
                dx, dy = self._ARROWS[name]
                c, a, b = QRectF(box).center(), 2.5, 4.5
                p.setPen(QPen(ink(), 2))
                p.drawPolyline(QPolygonF([
                    QPointF(c.x() - dx * a - dy * b, c.y() - dy * a - dx * b),
                    QPointF(c.x() + dx * a, c.y() + dy * a),
                    QPointF(c.x() - dx * a + dy * b, c.y() - dy * a + dx * b)]))
            else:
                p.setPen(ink())
                p.setFont(themes.ui_font(10, 700))
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), name)
