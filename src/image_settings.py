"""The reader's image settings: how pages are scaled, and how bright they are."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QCheckBox, QLabel, QRadioButton, QSlider, QVBoxLayout, QWidget

import prefs
import themes

QUALITIES = (
    ("fast", "Best performance", "Pages are drawn quickly. Lines can look rough."),
    ("balanced", "Balanced", "Pages are made to fit the window. A little softer on a sharp screen."),
    ("best", "Best quality",
     "Pages will be displayed at original size for a crisper result. Uses more resources."),
)


class PageTint(QWidget):
    """Lies over the page: makes it darker, and warmer at night. Lets clicks through."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._level, self._night = 1.0, False
        self.hide()
        parent.installEventFilter(self)

    def set(self, level: float, night: bool, reading: bool) -> None:
        self._level, self._night = level, night
        self.setGeometry(self.parentWidget().rect())
        self.setVisible(reading and (level < 1 or night))
        self.raise_()
        self.update()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._night:
            painter.fillRect(self.rect(), QColor(255, 140, 0, 60))
        painter.fillRect(self.rect(), QColor(0, 0, 0, round(255 * (1 - self._level))))


class ImageSettings(QWidget):
    """The panel under the reader's button."""

    changed = pyqtSignal()
    WIDTH, HEIGHT = 322, 359

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("ImageSettings")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        c = themes.active()
        self.setStyleSheet(
            f"#ImageSettings {{ background: {c['input_bg']}; border: 1px solid {c['border']}; }}"
            f"QLabel, QRadioButton, QCheckBox, QSlider {{ background: transparent; color: {c['text']}; }}"
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(8)

        column.addWidget(self._heading("Quality"))
        now = prefs.get_str(prefs.IMAGE_QUALITY)
        self._about = QLabel()
        self._about.setWordWrap(True)
        self._about.setFont(themes.ui_font(12))
        self._about.setMinimumHeight(36)
        self._about.setStyleSheet(f"color: {c['text_secondary']}; background: transparent;")
        self.choices = {}
        for key, words, about in QUALITIES:
            choice = self.choices[key] = QRadioButton(words)
            choice.setFont(themes.ui_font(14))
            choice.setFixedHeight(28)
            choice.toggled.connect(lambda on, k=key, a=about: on and self._choose(k, a))
            column.addWidget(choice)
        column.addWidget(self._about)
        column.addSpacing(4)

        column.addWidget(self._heading("Night mode"))
        label = QLabel("Brightness")
        label.setFont(themes.ui_font(14))
        column.addWidget(label)
        self.brightness = QSlider(Qt.Orientation.Horizontal)
        self.brightness.setRange(2, 20)         # steps of 0.05, from 0.1 to 1
        self.brightness.setValue(round(prefs.get_float(prefs.IMAGE_BRIGHTNESS) * 20))
        self.brightness.valueChanged.connect(
            lambda v: self._store(prefs.IMAGE_BRIGHTNESS, v / 20))
        column.addWidget(self.brightness)
        self.night = QCheckBox("Night filter")
        self.night.setFont(themes.ui_font(14))
        self.night.setFixedHeight(28)
        self.night.setChecked(prefs.get_bool(prefs.IMAGE_NIGHT))
        self.night.toggled.connect(lambda on: self._store(prefs.IMAGE_NIGHT, on))
        column.addWidget(self.night)
        column.addStretch(1)
        self.choices.get(now, self.choices["best"]).setChecked(True)

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setFont(themes.ui_font(16, 600))
        return label

    def _choose(self, key: str, about: str) -> None:
        self._about.setText(about)
        if key != prefs.get_str(prefs.IMAGE_QUALITY):
            self._store(prefs.IMAGE_QUALITY, key)

    def _store(self, key: str, value) -> None:
        prefs.set_value(key, value)
        self.changed.emit()

    def show_under(self, button: QWidget) -> None:
        """Below the button, and never past the edge of the window."""
        window = button.window()
        at = button.mapToGlobal(QPoint(0, button.height()))
        right = window.mapToGlobal(QPoint(window.width(), 0)).x()
        self.move(min(at.x(), right - self.WIDTH), at.y())
        self.show()
