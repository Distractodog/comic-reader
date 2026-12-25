"""Dokusha's own title bar on Windows, as in Cover: back arrow, name, full screen,
minimize, maximize and close.

The page reaches over Windows' title bar, and Windows is told which part of ours
is what. So dragging, snapping, the window menu, the snap layouts over maximize
and the resizing at the edges stay Windows' own.
"""

from __future__ import annotations

import ctypes
import sys

from PyQt6.QtCore import QEasingCurve, QEvent, QPoint, QRect, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

import icons
import motion
import themes
from app_info import windows_has_font

HEIGHT = 32
_BUTTON_W = 46
_BUTTONS = ("minimize", "maximize", "close")
_CAPTION_BUTTONS = _BUTTON_W * len(_BUTTONS)
WANTED = sys.platform == "win32"

# Windows' messages, its names for the parts of a window, and its orders.
_NCCALCSIZE, _NCHITTEST, _NCMOUSEMOVE, _NCMOUSELEAVE = 0x83, 0x84, 0xA0, 0x2A2
_NCLBUTTONDOWN, _NCLBUTTONUP, _NCLBUTTONDBLCLK, _SYSCOMMAND = 0xA1, 0xA2, 0xA3, 0x112
_NCRBUTTONUP, _WINDOW_MENU = 0xA5, 0x313
_CLIENT, _TOP, _TOPLEFT, _TOPRIGHT = 1, 12, 13, 14
_PARTS = {"": _CLIENT, "bar": 2, "minimize": 8, "maximize": 9, "close": 20}
_NAMES = {code: name for name, code in _PARTS.items() if name in _BUTTONS}
_MINIMIZE, _MAXIMIZE, _CLOSE, _RESTORE = 0xF020, 0xF030, 0xF060, 0xF120
_WS_CAPTION = 0xC00000

if WANTED:
    from ctypes import wintypes

    class _TrackMouse(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hwnd", wintypes.HWND), ("wait", wintypes.DWORD)]

    _user = ctypes.WinDLL("user32")
    _message = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user.DefWindowProcW.argtypes = _user.PostMessageW.argtypes = _message
    _user.DefWindowProcW.restype = ctypes.c_ssize_t
    _user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    for _call in (_user.IsZoomed, _user.IsIconic, _user.GetDpiForWindow):
        _call.argtypes = [wintypes.HWND]


def prepare(window) -> None:
    """Once the bar is in the window: let the page reach to the very top."""
    if QGuiApplication.platformName() == "windows":
        keep_place_and_size, frame_changed = 0x1 | 0x2 | 0x4 | 0x10, 0x20
        _user.SetWindowPos(int(window.winId()), None, 0, 0, 0, 0, keep_place_and_size | frame_changed)


def _has_caption(hwnd) -> bool:
    """Not so in full screen: there the whole window is the page."""
    return _user.GetWindowLongW(hwnd, -16) & _WS_CAPTION == _WS_CAPTION


def _edge(hwnd) -> int:
    """How wide the edge for resizing is, on the screen the window is on."""
    dpi = _user.GetDpiForWindow(hwnd)
    return _user.GetSystemMetricsForDpi(33, dpi) + _user.GetSystemMetricsForDpi(92, dpi)


class _TitleButton(QPushButton):
    def __init__(self, kind: str, tip: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setToolTip(tip)
        self.setFixedSize(48, HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        c, over = themes.active(), self.underMouse()
        dark = QColor(c["text"]).lightness() > 127
        ground = QColor(c["sidebar_bg"])
        ink = QColor(c["text"])
        if over and dark and self.kind == "back":
            ground = QColor("#292929" if self.isDown() else "#2d2d2d")
            ink = QColor("#979797" if self.isDown() else "#ffffff")
        elif over:
            ground = QColor("#cccccc" if self.isDown() else "#e6e6e6") if dark else QColor(c["hover_bg"])
            ink = QColor("#000000")
        painter = QPainter(self)
        painter.fillRect(self.rect(), ground)
        icons.draw(painter, self.kind, self.width() / 2, self.height() / 2, ink, 13)


class TitleBar(QWidget):
    back_clicked = pyqtSignal()
    fullscreen_clicked = pyqtSignal()
    pressed = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self.setFixedHeight(HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, _CAPTION_BUTTONS, 0)
        row.setSpacing(0)
        self.back = _TitleButton("back", "Back", self)
        self.back.clicked.connect(self.back_clicked)
        self.full = _TitleButton("fullscreen", "Full screen", self)
        self.full.clicked.connect(self.fullscreen_clicked)
        row.addWidget(self.back)
        row.addStretch(1)
        row.addWidget(self.full)
        self.place: QRect | None = None     # of the window, when neither maximized nor full screen
        self._over = ""         # the window button under the pointer
        self._held = ""         # the one that is pressed
        self._floating = False          # full screen: away until the pointer is at the top edge
        self._out = False               # on its way in, or there
        self._watch = QTimer(self)
        self._watch.setInterval(motion.TITLE_WATCH_MS)
        self._watch.timeout.connect(lambda: self.follow(QCursor.pos()))
        self._come = QTimer(self, singleShot=True, interval=motion.TITLE_REST_MS)
        self._come.timeout.connect(lambda: self._move_out(True))
        self._go = QTimer(self, singleShot=True, interval=motion.TITLE_STAY_MS)
        self._go.timeout.connect(lambda: self._move_out(False))
        self._slide = QVariantAnimation(self)
        self._slide.valueChanged.connect(lambda y: self.move(0, round(y)))
        self._slide.finished.connect(lambda: self.setVisible(self._out or not self._floating))
        window.windowTitleChanged.connect(self.update)
        window.installEventFilter(self)

    def eventFilter(self, obj, event):
        # Qt reckons with a title bar above the page, so its own idea of the normal
        # size is wrong once the window is maximized or in full screen.
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize) and QGuiApplication.platformName() == "windows":
            hwnd = int(obj.winId())
            if _has_caption(hwnd) and not _user.IsZoomed(hwnd) and not _user.IsIconic(hwnd):
                self.place = obj.geometry()
        return False

    # ----- full screen -----

    def set_floating(self, on: bool) -> None:
        """In full screen the bar lies over the page and comes when the pointer
        goes to the top edge, so the window can be closed from there."""
        if on == self._floating:
            return
        self._floating, self._out = on, False
        self._slide.stop()
        self._come.stop()
        self._go.stop()
        self.full.setVisible(not on)        # the middle one of the window buttons does that here
        column = self.parentWidget().layout()
        if on:
            column.removeWidget(self)
            self.setGeometry(0, -HEIGHT, self.parentWidget().width(), HEIGHT)
            self.hide()
            self._watch.start()
        else:
            self._watch.stop()
            column.insertWidget(0, self)
            self.show()

    def follow(self, pointer: QPoint) -> None:
        """Come or go with the pointer, given in places of the screen."""
        window = self.window()
        spot = window.mapFromGlobal(pointer)
        here = window.isActiveWindow() and 0 <= spot.x() < window.width() and spot.y() >= 0
        if not self._out:
            self._go.stop()
            at_edge = here and spot.y() < motion.TITLE_EDGE
            if not at_edge:
                self._come.stop()
            elif not self._come.isActive():
                self._come.start()
        elif (here and spot.y() < HEIGHT) or self._held:
            self._go.stop()
        elif not self._go.isActive():
            self._go.start()

    def _move_out(self, out: bool) -> None:
        self._out = out
        self.setGeometry(0, self.y(), self.window().width(), HEIGHT)
        self.show()
        self.raise_()
        self._slide.stop()
        self._slide.setStartValue(float(self.y()))
        self._slide.setEndValue(0.0 if out else float(-HEIGHT))
        self._slide.setDuration(motion.TITLE_IN_MS if out else motion.TITLE_OUT_MS)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.start()

    # ----- the look -----

    def _button_rect(self, name: str) -> QRect:
        left = self.width() - _CAPTION_BUTTONS + _BUTTONS.index(name) * _BUTTON_W
        return QRect(left, 0, _BUTTON_W, self.height())

    def paintEvent(self, event):
        c = themes.active()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(c["sidebar_bg"]))
        painter.setPen(QColor(c["text_secondary"]))
        painter.setFont(themes.ui_font(12))
        left = 60 if self.back.isVisible() else 12
        room = self.rect().adjusted(left, 0, -_CAPTION_BUTTONS - 60, 0)
        words = painter.fontMetrics().elidedText(
            self.window().windowTitle(), Qt.TextElideMode.ElideRight, room.width())
        painter.drawText(room, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), words)
        self._paint_buttons(painter, c)

    def _paint_buttons(self, painter: QPainter, c: dict) -> None:
        """Windows' own signs and colours, measured from Cover."""
        dark = QColor(c["text"]).lightness() > 127
        signs = {"minimize": 0xE921, "close": 0xE8BB,
                 "maximize": 0xE73F if self._floating else 0xE923 if self.window().isMaximized() else 0xE922}
        font = QFont("Segoe Fluent Icons" if windows_has_font("SegoeIcons.ttf") else "Segoe MDL2 Assets")
        font.setPixelSize(10)
        painter.setFont(font)
        for name in _BUTTONS:
            rect, ink = self._button_rect(name), QColor(c["text"])
            if not self.window().isActiveWindow():
                ink = QColor(c["text_secondary"])
            if name == self._over:
                pressed = name == self._held
                if name == "close":
                    ground, ink = QColor("#b32a1c" if pressed else "#c42b1c"), QColor("#ffffff")
                elif dark:
                    ground, ink = QColor("#292929" if pressed else "#2d2d2d"), QColor(c["text"])
                else:
                    ground, ink = QColor("#ededed" if pressed else "#e9e9e9"), QColor(c["text"])
                painter.fillRect(rect, ground)
            painter.setPen(ink)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), chr(signs[name]))

    def _mark(self, over: str, held: str) -> None:
        if (over, held) != (self._over, self._held):
            self._over, self._held = over, held
            self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            self.update()

    def hideEvent(self, event):
        self._mark("", "")

    # ----- what Windows asks -----

    def part_at(self, x: float, y: float) -> str:
        """What is there: a window button, the "bar" to drag, or "" for the page and our buttons."""
        spot = QPoint(int(x), int(y))
        if not self.rect().contains(spot) or isinstance(self.childAt(spot), QPushButton):
            return ""
        rest = "" if self._floating else "bar"      # in full screen there is nothing to drag
        return next((name for name in _BUTTONS if self._button_rect(name).contains(spot)), rest)

    def native(self, message) -> int | None:
        """Answer a message of Windows to the window; None leaves it to Qt."""
        msg = wintypes.MSG.from_address(int(message))
        hwnd, what = msg.hWnd, msg.message
        if what == _NCCALCSIZE and msg.wParam and _has_caption(hwnd):
            page = ctypes.cast(msg.lParam, ctypes.POINTER(wintypes.RECT))[0]
            top = page.top
            _user.DefWindowProcW(hwnd, what, msg.wParam, msg.lParam)
            # A maximized window is larger than the screen by its edges.
            page.top = top
            if _user.IsZoomed(hwnd):
                page.top += _edge(hwnd)
                # On a screen without a taskbar the page would now be exactly as large as the
                # screen, and Qt takes any such window for a full screen one. One row more,
                # below the edge of the screen, keeps the two apart.
                page.bottom += 1
            return 0
        if what == _NCHITTEST and self.isVisible():
            return self._hit(hwnd, msg)
        if what == _NCLBUTTONDOWN:
            self.pressed.emit()
        if what == _NCMOUSELEAVE:
            self._mark("", "")
        elif what == _NCRBUTTONUP and msg.wParam == _PARTS["bar"]:
            _user.PostMessageW(hwnd, _WINDOW_MENU, 0, msg.lParam)
            return 0
        elif what in (_NCMOUSEMOVE, _NCLBUTTONDOWN, _NCLBUTTONDBLCLK, _NCLBUTTONUP):
            return self._on_button(hwnd, what, _NAMES.get(msg.wParam, ""))
        return None

    def _hit(self, hwnd, msg) -> int:
        code = _user.DefWindowProcW(hwnd, msg.message, msg.wParam, msg.lParam)
        if code != _CLIENT:
            return code         # the edges at the left, right and bottom
        spot = wintypes.POINT(ctypes.c_short(msg.lParam & 0xFFFF).value,
                              ctypes.c_short(msg.lParam >> 16 & 0xFFFF).value)
        _user.ScreenToClient(hwnd, ctypes.byref(spot))
        edge = _edge(hwnd)
        if not _user.IsZoomed(hwnd) and spot.y < edge // 2:
            page = wintypes.RECT()
            _user.GetClientRect(hwnd, ctypes.byref(page))
            return _TOPLEFT if spot.x < edge else _TOPRIGHT if spot.x >= page.right - edge else _TOP
        scale = self.devicePixelRatioF()
        return _PARTS[self.part_at(spot.x / scale, spot.y / scale)]

    def _on_button(self, hwnd, what: int, name: str) -> int | None:
        """The pointer over minimize, maximize and close. Windows would draw its old buttons."""
        held = self._held
        if what == _NCMOUSEMOVE:
            if name and not self._over:
                leave, outside = 0x2, 0x10
                ask = _TrackMouse(ctypes.sizeof(_TrackMouse), leave | outside, hwnd, 0)
                _user.TrackMouseEvent(ctypes.byref(ask))
            self._mark(name, held)
        elif what == _NCLBUTTONUP:
            self._mark(name, "")
            if name == held == "maximize" and self._floating:
                self.fullscreen_clicked.emit()
            elif name and name == held:
                order = {"minimize": _MINIMIZE, "close": _CLOSE,
                         "maximize": _RESTORE if _user.IsZoomed(hwnd) else _MAXIMIZE}[name]
                _user.PostMessageW(hwnd, _SYSCOMMAND, order, 0)
        else:
            self._mark(name, name)
        return 0 if name else None
