"""Dokusha's own title bar on Windows, as in Cover: back arrow, name, full screen.

Windows still draws minimize, maximize and close at the right, over this bar.
"""

from __future__ import annotations

import sys

from PyQt6.QtCore import QT_VERSION, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

import icons
import themes

HEIGHT = 32
_CAPTION_BUTTONS = 138      # room Windows needs at the right
WANTED = sys.platform == "win32" and QT_VERSION >= 0x060900


def prepare(window) -> None:
    """Before the window is made: let the page reach to the very top."""
    window.setWindowFlag(Qt.WindowType.ExpandedClientAreaHint, True)
    window.setWindowFlag(Qt.WindowType.NoTitleBarBackgroundHint, True)
    window.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)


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
        if over:
            ground = QColor("#cccccc" if self.isDown() else "#e6e6e6") if dark else QColor(c["hover_bg"])
            ink = QColor("#000000")
        painter = QPainter(self)
        painter.fillRect(self.rect(), ground)
        icons.draw(painter, self.kind, self.width() / 2, self.height() / 2, ink, 13)


class TitleBar(QWidget):
    back_clicked = pyqtSignal()
    fullscreen_clicked = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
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
        window.windowTitleChanged.connect(self.update)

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

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        window = self.window()
        window.showNormal() if window.isMaximized() else window.showMaximized()
