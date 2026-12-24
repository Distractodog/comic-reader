"""The reader's image settings: how pages are scaled, and how bright they are."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPoint, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QLabel, QWidget

import controls
import motion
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
    WIDTH, HEIGHT = 322, 358

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setStyleSheet("background: transparent;")
        self._label("Quality", 18, 17, 18)
        self._about = self._label("", 12, 31, 102, 260)
        self._about.setFixedHeight(34)
        self._about.setWordWrap(True)
        self._about.setStyleSheet("color: #808080;")
        self.choices = {}
        for i, (key, words, about) in enumerate(QUALITIES):
            choice = self.choices[key] = controls.JoinedButton(words, i, i == len(QUALITIES) - 1, self)
            choice.move(26 + 90 * i, 59)
            choice.toggled.connect(lambda on, k=key, a=about: on and self._choose(k, a))
        self._label("Night mode", 18, 17, 166)
        self._label("Brightness", 14, 25, 206)
        self.brightness = controls.Slider(self)
        self.brightness.setGeometry(33, 229, 256, 32)
        self.brightness.setRange(2, 20)         # steps of 0.05, from 0.1 to 1
        self.brightness.setValue(round(prefs.get_float(prefs.IMAGE_BRIGHTNESS) * 20))
        self.brightness.valueChanged.connect(lambda v: self._store(prefs.IMAGE_BRIGHTNESS, v / 20))
        self._label("Night filter", 14, 25, 281)
        self.night = controls.Switch(prefs.get_bool(prefs.IMAGE_NIGHT), self)
        self.night.move(33, 308)
        self.night.toggled.connect(lambda on: self._store(prefs.IMAGE_NIGHT, on))
        self.choices.get(prefs.get_str(prefs.IMAGE_QUALITY), self.choices["best"]).setChecked(True)

        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(lambda level: self.setWindowOpacity(level or 0.0))

    def _label(self, text: str, px: int, x: int, y: int, width: int = 0) -> QLabel:
        label = QLabel(text, self)
        label.setFont(themes.ui_font(px))
        label.setStyleSheet(f"color: {themes.active()['text']};")
        label.move(x, y)
        label.setFixedWidth(width or self.WIDTH - x)
        return label

    def _choose(self, key: str, about: str) -> None:
        self._about.setText(about)
        if key != prefs.get_str(prefs.IMAGE_QUALITY):
            self._store(prefs.IMAGE_QUALITY, key)

    def _store(self, key: str, value) -> None:
        prefs.set_value(key, value)
        self.changed.emit()

    def show_under(self, button: QWidget) -> None:
        """Below the middle of the button, and never past the edge of the window."""
        window = button.window()
        at = button.mapToGlobal(QPoint(button.width() // 2, button.height()))
        left = window.mapToGlobal(QPoint(0, 0)).x()
        x = max(left, min(at.x() - self.WIDTH // 2, left + window.width() - self.WIDTH))
        self.move(x, at.y() + 4)
        self.setWindowOpacity(0.0)
        wait, fade = motion.PANEL_WAIT_MS, motion.PANEL_IN_MS
        self._fade.setKeyValues([(0.0, 0.0), (wait / (wait + fade), 0.0), (1.0, 1.0)])
        self._fade.setDuration(wait + fade)
        self._fade.start()
        self.show()

    def mousePressEvent(self, event):
        if self.rect().contains(event.position().toPoint()):
            super().mousePressEvent(event)
        else:       # only closes it; Qt forgets this if it is set before
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
            self.close()

    def closeEvent(self, event):
        """What was seen of it fades away over the window."""
        window = self.parentWidget() and self.parentWidget().window()
        if window and window.isVisible() and self.windowOpacity() == 1.0:
            _Ghost(self.grab(), window.mapFromGlobal(self.pos()), window)
        super().closeEvent(event)

    def paintEvent(self, event):
        look, painter = themes._menu_look(), QPainter(self)
        painter.fillRect(self.rect(), QColor(look["ground"]))
        painter.setPen(QColor(look["edge"]))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class _Ghost(QWidget):
    def __init__(self, picture, place: QPoint, window: QWidget):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._picture, self._level = picture, 1.0
        self.setGeometry(place.x(), place.y(), ImageSettings.WIDTH, ImageSettings.HEIGHT)
        self._fade = QVariantAnimation(self)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setDuration(motion.PANEL_OUT_MS)
        self._fade.valueChanged.connect(self._set)
        self._fade.finished.connect(self.deleteLater)
        self._fade.start()
        self.show()
        self.raise_()

    def _set(self, level) -> None:
        self._level = level or 0.0
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self._level)
        painter.drawPixmap(0, 0, self._picture)
