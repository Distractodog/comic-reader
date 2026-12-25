"""The Settings page, laid out like Cover's: names of the parts along the top, one
left column below, every change stored at once.

Cover's own settings come first and in its order, Dokusha's follow under them.
Defaults are kept through ``prefs``; settings of a comic, folder or series still
win over these. Signals tell the main window what to change right away.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QVariantAnimation, QEvent, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import motion
import prefs
import themes
from app_info import APP_DISPLAY_NAME, APP_REPO_URL, APP_VERSION
from bookshelf import _HeaderBackButton
from controls import Choice, EditButton, FlatButton, KeyCaps, Switch, ground, ink
from keybindings import ACTIONS, KeybindingManager
from scroll_bar import OverlayScrollBar
from smooth_scroll import SmoothWheelScroller

SECTIONS = ["General", "Tile", "Keyboard shortcuts", "Text books", "Library tools", f"About {APP_DISPLAY_NAME}"]
HEAD_H = TABS_H = 48


def _qt_value(value) -> int:
    return int(getattr(value, "value", value))


class _Words(QLabel):
    """A line of text in the colour of the theme, at a share of its strength."""

    def __init__(self, words: str, px: int, weight=QFont.Weight.Normal, share: float = 1.0, parent=None):
        super().__init__(words, parent)
        self.setFont(themes.ui_font(px, weight))
        self._share = share
        self.apply_theme()

    def apply_theme(self) -> None:
        colour = ink(self._share)
        self.setStyleSheet(f"color: rgba({colour.red()},{colour.green()},{colour.blue()},{colour.alpha()});"
                           " background: transparent;")


class _Panel(QWidget):
    """One part: a single column, as high as its entries."""

    def __init__(self, owner: "SettingsView"):
        super().__init__()
        self.owner = owner
        self.setObjectName("SettingsPanel")
        self._words: list[_Words] = []
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(24, 16, 24, 29)
        self.column.setSpacing(0)
        self.build()
        self.column.addStretch(1)

    def build(self) -> None:
        raise NotImplementedError

    def _text(self, *args, **kw) -> _Words:
        words = _Words(*args, **kw)
        self._words.append(words)
        return words

    def heading(self, words: str) -> None:
        label = self._text(words, 24, QFont.Weight.Light)
        label.setFixedHeight(32)
        self.column.addWidget(label)
        self.column.addSpacing(16)

    def line(self) -> None:
        self.column.addWidget(_Line())

    def label(self, words: str) -> None:
        label = self._text(words, 15)
        label.setFixedHeight(22)
        label.setContentsMargins(0, 0, 0, 2)    # the letters stand one pixel higher, as in Cover
        self.column.addWidget(label)

    def switch(self, words: str, key: str, about: str = "", then=None) -> Switch:
        """A setting that is on or off, stored under *key*."""
        self.label(words)
        control = Switch(prefs.get_bool(key))
        control.toggled.connect(lambda on: self._store(key, on, then))
        self.column.addWidget(control)
        if about:
            note = self._text(about, 14, QFont.Weight.Light, share=0.5)
            note.setWordWrap(True)
            note.setMinimumHeight(20)
            note.setContentsMargins(0, 0, 0, 2)
            self.column.addWidget(note)
            self.column.addSpacing(27)
        else:
            self.column.addSpacing(16)
        return control

    def choice(self, words: str, items, current, then) -> Choice:
        self.label(words)
        self.column.addSpacing(5)
        control = Choice(items, current)
        control.chosen.connect(then)
        self.column.addWidget(control)
        self.column.addSpacing(24)
        return control

    def stored_choice(self, words: str, items, key: str, current, then=None) -> Choice:
        return self.choice(words, items, current, lambda value: self._store(key, value, then))

    def button(self, words: str, on_it: str, action: str) -> FlatButton:
        self.label(words)
        self.column.addSpacing(5)
        control = FlatButton(on_it)
        control.clicked.connect(lambda: self.owner.library_action.emit(action))
        self.column.addWidget(control)
        self.column.addSpacing(10)
        return control

    def _store(self, key: str, value, then) -> None:
        prefs.set_value(key, value)
        if then is not None:
            then(value)

    def apply_theme(self) -> None:
        for words in self._words:
            words.apply_theme()


class _Line(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(5)

    def paintEvent(self, event):
        QPainter(self).fillRect(0, 0, self.width(), 1, ink(0.1))


class GeneralPanel(_Panel):
    def build(self) -> None:
        owner = self.owner
        reading = lambda _value=None: owner.reading_defaults_changed.emit()
        shelf = lambda _value=None: owner.library_view_changed.emit()

        self.heading("Read settings")
        self.stored_choice("Change page background color", [("White", "white"), ("Black", "black")],
                           prefs.PAGE_GROUND, prefs.get_str(prefs.PAGE_GROUND), reading)
        self.switch("Enable manga mode by default", prefs.DEFAULT_RTL, then=reading)
        self.switch("Smart page layout", prefs.SMART_LAYOUT,
                    "In two pages display mode, this option searches automatically for double pages, "
                    "in order to display them correctly as plain pages.", then=reading)
        self.switch("Auto detect page borders", prefs.TRIM_BORDERS, then=reading)
        self.switch("Stack pages vertically", prefs.STACK_PAGES, then=reading)
        self.switch("Keep screen active while reading", prefs.KEEP_AWAKE, then=reading)
        self.stored_choice("Fit new comics to",
                           [("Fit width", "width"), ("Fit both", "page"), ("Actual size", "actual")],
                           prefs.DEFAULT_FIT, prefs.get_str(prefs.DEFAULT_FIT), reading)
        self.choice("Show new comics as",
                    [("One page", "single"), ("Two pages", "double"),
                     ("Two pages, first page is cover", "cover"), ("Continuous scroll", "webtoon")],
                    self._layout_now(), self._set_layout)
        self.stored_choice("Zoom at actual size", [(f"{z}%", z / 100) for z in (50, 75, 100, 125, 150, 200)],
                           prefs.DEFAULT_ZOOM, round(prefs.get_float(prefs.DEFAULT_ZOOM), 2), reading)
        self.stored_choice("Pages to load ahead", [(str(n), n) for n in range(21)],
                           prefs.PRELOAD, prefs.get_int(prefs.PRELOAD), reading)
        self.switch("Turn pages by clicking the edges", prefs.CLICK_NAV, then=reading)
        self.switch("Slide pages when turning", prefs.PAGE_ANIM, then=reading)

        self.line()
        self.heading("Library settings")
        self.switch("Display folders before files", prefs.FOLDERS_FIRST, then=shelf)
        self.switch("Smart rename books and shelves", prefs.SMART_NAMES,
                    "When enabled, Dokusha will try to extract the important information from the book or "
                    "shelf name and display only that. Your files keep their names.", then=shelf)
        self.switch("Use the titles stored inside comics", prefs.STORED_TITLES, then=shelf)
        self.switch("Auto refresh library", prefs.AUTO_REFRESH)
        self.switch("Show hidden elements in library", prefs.SHOW_HIDDEN, then=shelf)

        self.line()
        self.heading("Look")
        self.stored_choice("Theme", [("Dark", "dark"), ("Light", "light")], prefs.THEME,
                           prefs.get_str(prefs.THEME), owner.theme_changed.emit)
        self.switch("Animations", prefs.ANIMATIONS, then=owner.animations_changed.emit)
        self.switch("Start with the menu open", prefs.SIDEBAR_EXPANDED, then=owner.sidebar_default_changed.emit)

    @staticmethod
    def _layout_now() -> str:
        if prefs.get_str(prefs.DEFAULT_MODE) == "webtoon":
            return "webtoon"
        if not prefs.get_bool(prefs.DEFAULT_SPREAD):
            return "single"
        return "cover" if prefs.get_bool(prefs.COVER_ALONE) else "double"

    def _set_layout(self, way: str) -> None:
        prefs.set_value(prefs.DEFAULT_MODE, "webtoon" if way == "webtoon" else "single")
        if way != "webtoon":
            prefs.set_value(prefs.DEFAULT_SPREAD, way != "single")
        if way in ("double", "cover"):
            prefs.set_value(prefs.COVER_ALONE, way == "cover")
        self.owner.reading_defaults_changed.emit()


class TilePanel(_Panel):
    def build(self) -> None:
        self.heading("Tile options")
        self.stored_choice("Size of the covers", [("Small", "small"), ("Medium", "medium"), ("Large", "large")],
                           prefs.TILE_SIZE, prefs.get_str(prefs.TILE_SIZE), self.owner.tile_size_changed.emit)
        self.switch("Open bookshelves with one folder directly", prefs.SKIP_SINGLE_FOLDER)


class BooksPanel(_Panel):
    """Books of text, which have no pages of their own."""

    def build(self) -> None:
        self.heading("Text books")
        change = lambda _value=None: self.owner.ebook_defaults_changed.emit()
        self.stored_choice("Font size", [(f"{n} pt", n) for n in range(10, 49)], prefs.EBOOK_FONT_PT,
                           prefs.get_int(prefs.EBOOK_FONT_PT), change)
        now = prefs.get_str(prefs.EBOOK_FONT_FAMILY)
        fonts = self.stored_choice(     # listing the fonts takes Windows a while: only when asked for
            "Font", lambda: [("Dokusha's own", ""), *((f, f) for f in QFontDatabase.families())],
            prefs.EBOOK_FONT_FAMILY, now, change)
        fonts.words = now or "Dokusha's own"


class ToolsPanel(_Panel):
    def build(self) -> None:
        self.heading("Folders")
        self.button("Add a folder of comics", "Add folder…", "add_folder")
        self.button("Add single comics", "Add files…", "add_files")
        self.button("Look for new comics now", "Refresh", "rescan_all")
        self.button("Take a folder out of the library", "Choose…", "remove_folder")
        self.column.addSpacing(6)
        self.line()
        self.heading("Tools")
        self.button("Find comics you have twice", "Find duplicates…", "duplicates")
        self.button("Reading statistics", "Show", "stats")
        self.button("Make all covers again", "Make covers", "regen_thumbs")
        self.column.addSpacing(6)
        self.line()
        self.heading("Copies of the library")
        self.button("Save the library to a file", "Save…", "export")
        self.button("Load the library from a file", "Load…", "import")
        self.button("Save a bookshelf to a file", "Save…", "export_shelf")
        self.button("Load a bookshelf from a file", "Load…", "import_shelf")
        self.button("Empty the library. Your files stay on the disk.", "Empty library…", "reset_library")


class _ShortcutRow(QWidget):
    captured = pyqtSignal(str)

    def __init__(self, words: str, ways: list[str], fixed: bool, extras: list[str]):
        super().__init__()
        self._extras = extras
        self._waiting = False
        self.setFixedHeight(40)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.words = _Words(words, 14)
        self.words.setFixedSize(300, 32)
        self.caps = KeyCaps(ways + extras)
        self.prompt = _Words("Press the new keys", 14, share=0.6)
        self.prompt.hide()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 8)
        row.setSpacing(0)
        row.addWidget(self.words)
        row.addWidget(self.caps)
        row.addWidget(self.prompt)
        self.edit = None
        if not fixed:
            self.edit = EditButton()
            self.edit.clicked.connect(self._begin)
            row.addSpacing(8)
            row.addWidget(self.edit)
        row.addStretch(1)

    def show_keys(self, keys: str) -> None:
        self._waiting = False
        self.prompt.hide()
        self.caps.show()
        self.caps.show_ways([keys] + self._extras)

    def _begin(self) -> None:
        self._waiting = True
        self.caps.hide()
        self.prompt.show()
        self.setFocus()

    def event(self, event):
        # Before the shortcuts of the window: they would take the key.
        if event.type() == QEvent.Type.ShortcutOverride and self._waiting:
            event.accept()
            return True
        return super().event(event)

    def focusOutEvent(self, event):
        if self._waiting:
            self._waiting = False
            self.prompt.hide()
            self.caps.show()

    def keyPressEvent(self, event) -> None:
        if not self._waiting:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return
        keys = QKeySequence(_qt_value(event.modifiers()) | _qt_value(key)).toString(
            QKeySequence.SequenceFormat.PortableText)
        if keys:
            self._waiting = False
            self.captured.emit(keys)


class ShortcutsPanel(_Panel):
    def build(self) -> None:
        self._manager = KeybindingManager()
        self.rows: dict[str, _ShortcutRow] = {}
        title = self._text("Keyboard shortcuts", 24, QFont.Weight.Bold, share=0.6)
        title.setFixedHeight(32)
        self.column.addWidget(title)
        self.column.addSpacing(20)
        group = None
        for action, meta in ACTIONS.items():
            if group is not None and meta["group"] != group:
                self.column.addSpacing(18)
            if meta["group"] != group and meta["group"] == 2:
                for words, ways in (("Read forward", ["Space", "Down", "Right"]), ("Read backwards", ["Up", "Left"])):
                    self._add(_ShortcutRow(words, ways, True, []))
            group = meta["group"]
            row = _ShortcutRow(meta["label"], [self._manager.get(action)], False, meta["extras"])
            row.captured.connect(lambda keys, a=action: self.set_shortcut(a, keys))
            self.rows[action] = row
            self._add(row)
        self.column.addSpacing(20)
        reset = FlatButton("Reset all shortcuts", 132)
        reset.clicked.connect(self._reset_all)
        self.column.addWidget(reset)
        self.column.addSpacing(14)

    def _add(self, row: _ShortcutRow) -> None:
        self._words += [row.words, row.prompt]
        self.column.addWidget(row)

    def set_shortcut(self, action: str, keys: str) -> None:
        now = self._manager.all_shortcuts()
        for other, taken in now.items():
            if other == action or taken != keys:
                continue
            if QMessageBox.question(
                self, "Shortcut in use",
                f'"{keys}" is already used by "{ACTIONS[other]["label"]}".\n\nUse it here instead?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                self.rows[action].show_keys(now[action])
                return
            swap = now[action]      # the other action gets the keys this one had
            self._manager.set(other, swap)
            self.rows[other].show_keys(swap)
            break
        self._manager.set(action, keys)
        self.rows[action].show_keys(keys)
        self.owner.shortcut_changed.emit()

    def _reset_all(self) -> None:
        for action, meta in ACTIONS.items():
            self._manager.set(action, meta["default"])
            self.rows[action].show_keys(meta["default"])
        self.owner.shortcut_changed.emit()


class AboutPanel(_Panel):
    def build(self) -> None:
        self.heading(APP_DISPLAY_NAME)
        self._line(APP_VERSION)
        self._line("Works without the internet. Your library stays on this computer.")
        self.link = self._text("", 16)
        self.link.setFixedHeight(24)
        self.link.setOpenExternalLinks(True)
        self.column.addWidget(self.link)

    def _line(self, words: str) -> None:
        label = self._text(words, 16)
        label.setFixedHeight(24)
        self.column.addWidget(label)

    def apply_theme(self) -> None:
        super().apply_theme()
        self.link.setText(f'<a style="color: {themes.active()["accent"]};" href="{APP_REPO_URL}">'
                          "The program's page on GitHub</a>")


class TabNames(QWidget):
    picked = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(TABS_H)
        self.setMouseTracking(True)
        self.setFont(themes.ui_font(15, 350))
        self.at, self._over = 0, -1
        width = QFontMetrics(self.font()).horizontalAdvance
        self.boxes, x = [], 9
        for name in SECTIONS:
            self.boxes.append(QRect(x, 0, width(name) + 30, TABS_H))
            x += width(name) + 30

    def _at_point(self, pos) -> int:
        return next((i for i, box in enumerate(self.boxes) if box.contains(pos)), -1)

    def mouseMoveEvent(self, event):
        over = self._at_point(event.position().toPoint())
        if over != self._over:
            self._over = over
            self.update()

    def leaveEvent(self, event):
        self._over = -1
        self.update()

    def mouseReleaseEvent(self, event):
        at = self._at_point(event.position().toPoint())
        if at >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(at)

    def paintEvent(self, event):
        p = QPainter(self)
        for i, (name, box) in enumerate(zip(SECTIONS, self.boxes)):
            p.setPen(ink(0.8 if i == self._over else 1.0 if i == self.at else 0.6))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), name)


class SettingsView(QWidget):
    back_requested = pyqtSignal()
    theme_changed = pyqtSignal(str)
    animations_changed = pyqtSignal(bool)
    tile_size_changed = pyqtSignal(str)
    sidebar_default_changed = pyqtSignal(bool)
    reading_defaults_changed = pyqtSignal()
    ebook_defaults_changed = pyqtSignal()
    library_view_changed = pyqtSignal()
    library_action = pyqtSignal(str)
    shortcut_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ground = QPixmap()
        self._ground_fade = QVariantAnimation(self)
        self._ground_fade.setStartValue(0.0)
        self._ground_fade.setEndValue(1.0)
        self._ground_fade.setDuration(motion.BACKDROP_MS if prefs.get_bool(prefs.ANIMATIONS) else 1)
        self._ground_fade.valueChanged.connect(lambda _: self.update())
        self._old = QPixmap()       # the page before, for the first moment
        self._opened = 0.0
        self._left = 0
        self._body = QWidget(self)
        column = QVBoxLayout(self._body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._title = _Words("Settings", 15, QFont.Weight.Bold)
        self._title.setFixedHeight(HEAD_H)
        self._title.setContentsMargins(24, 0, 0, 0)
        column.addWidget(self._title)
        self._back_btn = _HeaderBackButton(self._title)
        self._back_btn.clicked.connect(self.back_requested)
        self._tabs = TabNames()
        self._tabs.picked.connect(self._go_to_section)
        column.addWidget(self._tabs)
        self._panels = QStackedWidget()
        self._panel_widgets = [GeneralPanel(self), TilePanel(self), ShortcutsPanel(self), BooksPanel(self),
                               ToolsPanel(self), AboutPanel(self)]
        for panel in self._panel_widgets:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(panel)
            scroll.setStyleSheet("QScrollArea, #SettingsPanel { background: transparent; }")
            scroll.viewport().setAutoFillBackground(False)
            self._panels.addWidget(scroll)
            SmoothWheelScroller(scroll)
            OverlayScrollBar(scroll)
        column.addWidget(self._panels, 1)
        self._strength = QGraphicsOpacityEffect(self._panels)
        self._strength.setEnabled(False)
        self._panels.setGraphicsEffect(self._strength)

        self._tick = QTimer(self, interval=8)
        self._tick.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick.timeout.connect(self._step)
        self._change: tuple[int, int] | None = None     # part to show, and which side it comes from
        self._change_at = 0.0

    def put_back_outside(self, outside: bool) -> None:
        """The back arrow is in the window's title bar, or here in full screen."""
        self._back_btn.setVisible(not outside)
        self._back_btn.set_colors(themes.active()["text"])
        self._title.setContentsMargins(24 if outside else 52, 0, 0, 0)

    # ----- which part -----

    @property
    def section(self) -> int:
        return self._tabs.at

    def _go_to_section(self, at: int) -> None:
        if at == self._tabs.at:
            return
        if not (self.isVisible() and prefs.get_bool(prefs.ANIMATIONS)):
            self._show_section(at)
            return
        self._change, self._change_at = (at, 1 if at > self._tabs.at else -1), time.perf_counter()
        self._tick.start()

    def _show_section(self, at: int) -> None:
        self._tabs.at = at
        self._tabs.update()
        self._panels.setCurrentIndex(at)

    def reset(self) -> None:
        """Back to the first part, from its top: each time the page is opened."""
        self._change = None
        self._strength.setEnabled(False)
        self._show_section(0)
        for i in range(self._panels.count()):
            self._panels.widget(i).verticalScrollBar().setValue(0)

    # ----- the movements -----

    def enter(self, old: QPixmap) -> None:
        """Come in like Cover's page: the old one is gone at once, the words follow from below."""
        if not prefs.get_bool(prefs.ANIMATIONS):
            return
        self._old, self._opened = old, time.perf_counter()
        self._body.hide()
        self._tick.start()

    def _step(self) -> None:
        busy = False
        if self._opened:
            ms = (time.perf_counter() - self._opened) * 1000
            if ms >= motion.SETTINGS_OLD_MS and not self._old.isNull():
                self._old = QPixmap()
                self.update()
            part = (ms - motion.SETTINGS_WAIT_MS) / motion.SETTINGS_IN_MS
            if part >= 0:
                share = motion.settle().valueForProgress(min(1.0, part))
                self._body.move(self._left, round(motion.SETTINGS_WAY * (1 - share)))
                self._body.show()
            if part >= 1:
                self._opened = 0.0
                if not self._ground.isNull():
                    self._ground_fade.start()
            else:
                busy = True
        if self._change is not None:
            busy = self._step_section() or busy
        if not busy:
            self._tick.stop()

    def _step_section(self) -> bool:
        at, side = self._change
        ms = (time.perf_counter() - self._change_at) * 1000
        page = self._panels.widget(at)
        if ms < motion.TAB_SWAP_MS:
            self._strength.setEnabled(True)
            self._strength.setOpacity(max(0.0, min(1.0, 1 - (ms - 30) / 62)))
            return True
        if self._tabs.at != at:
            self._show_section(at)
        self._strength.setOpacity(min(1.0, (ms - motion.TAB_SWAP_MS) / 75))
        part = min(1.0, (ms - motion.TAB_SWAP_MS) / motion.TAB_IN_MS)
        page.move(round(side * motion.TAB_WAY * (1 - part) ** 3), 0)
        if ms - motion.TAB_SWAP_MS > 75:
            self._strength.setEnabled(False)
        if part < 1:
            return True
        self._change = None
        return False

    # ----- place and look -----

    def set_left(self, left: int) -> None:
        """Room for the open menu; the ground still fills the space behind it."""
        self._left = left
        self._place()

    def _place(self) -> None:
        self._body.setGeometry(self._left, self._body.y() if self._opened else 0,
                               max(1, self.width() - self._left), self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._tick.stop()
        self._opened, self._old = 0.0, QPixmap()
        if self._change is not None:
            self._show_section(self._change[0])
            self._change = None
        self._strength.setEnabled(False)
        self._body.show()
        self._place()

    def set_ground(self, picture: QPixmap | None) -> None:
        """The picture behind this page. It fades in."""
        self._ground = picture or QPixmap()
        self._ground_fade.stop()
        if picture and not self._opened:    # else it waits until the page is there
            self._ground_fade.start()
        self.update()

    def apply_theme(self, c: dict) -> None:
        self._title.apply_theme()
        for panel in self._panel_widgets:
            panel.apply_theme()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        if not self._old.isNull():
            p.drawPixmap(0, 0, self._old)
            return
        p.fillRect(self.rect(), QColor(themes.active()["app_bg"]))
        if self._ground.isNull() or self._opened:
            return
        p.setOpacity(self._ground_fade.currentValue())
        p.drawPixmap(self.rect(), self._ground)
        p.setOpacity(1)
        slope = QLinearGradient(0, HEAD_H + TABS_H, 0, self.height())
        for at, share in ((0, 0.45), (0.3, 0.55), (0.55, 0.8), (1, 1.0)):
            slope.setColorAt(at, ground(share))
        p.fillRect(QRectF(0, HEAD_H + TABS_H, self.width(), self.height()), slope)
        p.fillRect(QRectF(0, 0, self.width(), HEAD_H + TABS_H), ground(0.92))
