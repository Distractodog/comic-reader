"""The pages that ask, read, tag and organize. The work behind them is done by helper_client."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import themes
from bookshelf import COVER_H, TILE_SPACING, TILE_W, ComicTile, _crop_to
from scroll_bar import OverlayScrollBar
from smooth_scroll import SmoothWheelScroller
from tags_view import ChipFlow, TagDialog
from translating import _about, _button, _label, _Progress

# Pages that belong together share a row of tabs.
TAGS = (("tags", "All tags"), ("read", "Read and tag"), ("list", "Tag list"))
ORGANIZE = (("make", "Group comics"), ("tidy", "Tidy up names"), ("names", "Tags in file names"))
QUICK = ("Which series are incomplete?", "What belongs together?", "Do I have any copies?", "Sort by pages")


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def _space(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{-(-n // 1e6):.0f} MB"


def _text(words: str, px: int = 14, weight: int = 400, soft: bool = False) -> QLabel:
    label = _label(words, px, weight, soft)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _row(*parts, stretch: bool = True) -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    for p in parts:
        row.addWidget(p)
    if stretch:
        row.addStretch(1)
    return box


def _field(value="", hint: str = "", width: int = 0) -> QLineEdit:
    edit = QLineEdit(str(value or ""))
    edit.setPlaceholderText(hint)
    edit.setFont(themes.ui_font(14))
    edit.setFixedHeight(34)
    if width:
        edit.setFixedWidth(width)
    return edit


def _chips(names, action) -> ChipFlow:
    flow = ChipFlow()
    flow.set_tags([(n, None) for n in names])
    flow.clicked.connect(action)
    return flow


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()


class _Fold(QWidget):
    """A line that opens to show more."""

    def __init__(self, title: str, inside, opened: bool = False):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self._title, self._inside, self._body = title, inside, None
        self._line = QPushButton()
        self._line.setFont(themes.ui_font(14))
        c = themes.active()
        self._line.setStyleSheet(f"QPushButton {{ border: none; background: transparent; color: {c['text_secondary']}; text-align: left; padding: 2px 0; }}"
                                 f"QPushButton:hover {{ color: {c['text']}; }}")
        self._line.clicked.connect(self.toggle)
        box.addWidget(self._line, 0, Qt.AlignmentFlag.AlignLeft)
        self._words()
        if opened:
            self.toggle()

    def _words(self) -> None:
        shown = self._body is not None and not self._body.isHidden()
        self._line.setText(("\u25be  " if shown else "\u25b8  ") + self._title.replace("&", "&&"))

    def toggle(self) -> None:
        if self._body is None:
            self._body = self._inside()
            self.layout().addWidget(self._body)
        else:
            self._body.setVisible(self._body.isHidden())
        self._words()


class _Runs(QWidget):
    """The numbers of a series as one line: grey is there, red is missing."""

    def __init__(self, runs: list[dict]):
        super().__init__()
        self._runs = runs
        self.setFixedHeight(8)
        self.setMaximumWidth(560)

    def paintEvent(self, event):
        p = QPainter(self)
        accent = QColor(themes.active()["accent"])
        first, last = self._runs[0]["from"], self._runs[-1]["to"]
        one = self.width() / (last - first + 1)
        for r in self._runs:
            x = (r["from"] - first) * one
            p.fillRect(QRectF(x, 0, max(2.0, (r["to"] - r["from"] + 1) * one - 1), self.height()),
                       QColor(128, 128, 128, 170) if r["have"] else accent)


class _Covers(QWidget):
    """Some comics from the library, with everything a cover does elsewhere."""

    def __init__(self, page: "Page", comics: list, notes: dict | None = None):
        super().__init__()
        self._tiles = []
        shelf, dpr = page.shelf, page.devicePixelRatioF()
        for comic in comics:
            tile = ComicTile(comic, parent=self)
            tile.opened.connect(shelf.comic_opened)
            tile.shelf_action_requested.connect(shelf._on_comic_context_menu)
            if notes and comic.id in notes:
                tile.set_note(notes[comic.id])
            self._tiles.append(tile)
            if comic.cover_path:
                page.helper.later(lambda path=comic.cover_path: _crop_to(QImage(path), round(TILE_W * dpr), round(COVER_H * dpr)),
                                  lambda image, t=tile: self._show(t, image, dpr), owner=tile)
        self.setMinimumWidth(TILE_W)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)
        self._place()

    @staticmethod
    def _show(tile, image, dpr) -> None:
        if not image.isNull():
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(dpr)
            tile.apply_cover(pixmap)

    def _place(self) -> None:
        if not self._tiles:
            return
        high, step = self._tiles[0].height(), TILE_W + TILE_SPACING
        across = max(1, (self.width() + TILE_SPACING) // step)
        for i, tile in enumerate(self._tiles):
            tile.move(i % across * step, i // across * (high + 16))
        self.setFixedHeight(((len(self._tiles) - 1) // across + 1) * (high + 16))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()


class _Cell(QTreeWidgetItem):
    """Sorts numbers as numbers."""

    def __lt__(self, other):
        at = self.treeWidget().sortColumn() if self.treeWidget() else 0
        mine, theirs = (i.data(at, Qt.ItemDataRole.UserRole + 1) for i in (self, other))
        if mine is not None and theirs is not None:
            return mine < theirs
        return self.text(at).casefold() < other.text(at).casefold()


class _Table(QTreeWidget):
    """Rows to tick. Each row has a key."""

    ticks_changed = pyqtSignal()
    KEY = Qt.ItemDataRole.UserRole

    def __init__(self, heads: list[str], high: int):
        super().__init__()
        self.setHeaderLabels(heads)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setFixedHeight(high)
        self.setFont(themes.ui_font(13))
        self.header().setFont(themes.ui_font(13))
        self.header().setStretchLastSection(False)
        c = themes.active()
        self.setStyleSheet(
            f"QTreeWidget {{ background: transparent; border: 1px solid {c['border']}; color: {c['text']}; outline: 0; }}"
            f"QTreeWidget::item {{ height: 28px; }}"
            f"QTreeWidget::item:hover, QTreeWidget::item:selected {{ background: rgba(128,128,128,0.22); color: {c['text']}; }}"
            f"QHeaderView::section {{ background: {c['app_bg']}; color: {c['text_secondary']}; border: none;"
            f" border-bottom: 1px solid {c['border']}; padding: 6px 8px; }}"
            f"QTreeWidget::indicator {{ width: 14px; height: 14px; border: 1px solid {c['text_secondary']}; background: transparent; }}"
            f"QTreeWidget::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: {themes._picture('ui-check.png')}; }}")
        self.itemChanged.connect(lambda *_: self.ticks_changed.emit())

    def fill(self, rows: list[tuple], ticked) -> None:
        """rows: (key, cells), a cell being text or (text, value to sort by)."""
        self.blockSignals(True)
        self.setSortingEnabled(False)
        self.clear()
        items = []
        for key, cells in rows:
            item = _Cell()
            for n, cell in enumerate(cells):
                words, value = cell if isinstance(cell, tuple) else (cell, None)
                item.setText(n, words)
                item.setToolTip(n, words)
                if value is not None:
                    item.setData(n, Qt.ItemDataRole.UserRole + 1, value)
            item.setData(0, self.KEY, key)
            item.setCheckState(0, Qt.CheckState.Checked if key in ticked else Qt.CheckState.Unchecked)
            items.append(item)
        self.addTopLevelItems(items)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for n in range(1, self.columnCount()):
            self.header().setSectionResizeMode(n, QHeaderView.ResizeMode.Interactive)
            self.resizeColumnToContents(n)
            self.setColumnWidth(n, min(320, max(90, self.columnWidth(n) + 16)))
        self.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.setSortingEnabled(True)
        self.blockSignals(False)

    def ticked(self) -> list:
        items = (self.topLevelItem(n) for n in range(self.topLevelItemCount()))
        return [i.data(0, self.KEY) for i in items if i.checkState(0) == Qt.CheckState.Checked]

    def tick_all(self, on: bool) -> None:
        self.blockSignals(True)
        for n in range(self.topLevelItemCount()):
            item = self.topLevelItem(n)
            if not item.isHidden():
                item.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.blockSignals(False)
        self.ticks_changed.emit()

    def find(self, words: str) -> None:
        for n in range(self.topLevelItemCount()):
            item = self.topLevelItem(n)
            item.setHidden(words.strip().casefold() not in item.text(0).casefold())


class _Folders(QWidget):
    """Folders to tick, with how much of each has been read."""

    def __init__(self, folders: list[dict]):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.table = _Table(["Folder", "Comics", "Read"], min(360, 40 + 28 * max(2, len(folders))))
        self.table.fill([(f["where"], [f["where"], (f"{f['total']:,}", f["total"]), (f"{f['done']:,}", f["done"])]) for f in folders],
                        {folders[0]["where"]} if len(folders) == 1 else ())
        if len(folders) > 8:
            find = _field(hint="Find a folder", width=320)
            find.setClearButtonEnabled(True)
            find.textChanged.connect(self.table.find)
            box.addWidget(_row(find, _button("Tick all", lambda: self.table.tick_all(True)), _button("Untick all", lambda: self.table.tick_all(False))))
        box.addWidget(self.table)

    def ticked(self) -> list[str]:
        return self.table.ticked()


class Page(QWidget):
    """A page that scrolls, with one column of things."""

    def __init__(self, helper, shelf, parent=None):
        super().__init__(parent)
        self.helper, self.shelf = helper, shelf
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("HelperPage")
        self.setStyleSheet("#HelperPage { background: transparent; }")
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.scroll.viewport().setAutoFillBackground(False)
        SmoothWheelScroller(self.scroll)
        OverlayScrollBar(self.scroll)
        body = QWidget()
        body.setObjectName("HelperBody")
        body.setStyleSheet("#HelperBody { background: transparent; }")
        self.scroll.setWidget(body)
        around = QVBoxLayout(body)
        around.setContentsMargins(24, 20, 24, 24)
        around.setSpacing(0)
        self.column = QVBoxLayout()
        self.column.setSpacing(14)
        around.addLayout(self.column)
        around.addStretch(1)
        self.outer.addWidget(self.scroll, 1)
        self._note = None

    def enter(self) -> None:
        """Called each time the page is shown."""

    def start(self, *widgets) -> None:
        """Begin again with these on the page."""
        _clear(self.column)
        self._note = None
        self.add(*widgets)

    def add(self, *widgets) -> None:
        for w in widgets:
            self.column.addWidget(w)

    def say(self, words: str = "") -> None:
        """One line at the bottom of the page: what happened, or what went wrong."""
        if self._note:
            self._note.hide()
            self._note.deleteLater()
            self._note = None
        if words:
            self._note = _text(words)
            self.add(self._note)
            QTimer.singleShot(30, lambda note=self._note: self.reveal(note))

    def reveal(self, widget) -> None:
        if widget is self._note:
            self.scroll.ensureWidgetVisible(widget)

    def call(self, path: str, body: dict | None, done) -> None:
        self.helper.call(path, body, done, self.say, owner=self)

    def known(self, paths) -> list:
        """These files as comics in the library, in the same order."""
        mine = {os.path.normcase(c.file_path): c for c in self.shelf._library.get_all_comics()}
        return [mine[p] for p in map(os.path.normcase, paths) if p in mine]


class AskPage(Page):
    """Questions about the library, with the comics that answer them, and about anything else."""

    opened = pyqtSignal(str)  # another page
    FIRST = 18

    def __init__(self, helper, shelf, parent=None):
        super().__init__(helper, shelf, parent)
        self._fresh, self._busy, self._parts = True, False, None
        self._hello = _text("Ask for comics in your library, or ask anything else. Asking never changes your comics.")
        self._state = _text("", soft=True)
        self.add(self._hello, self._state)
        bottom = QWidget()
        box = QVBoxLayout(bottom)
        box.setContentsMargins(24, 12, 24, 16)
        box.setSpacing(10)
        box.addWidget(_chips(QUICK, self.ask))
        self.question = _field(hint="Try: horror under 40 pages, or: what does isekai mean?")
        self.question.setFixedHeight(38)
        self.question.returnPressed.connect(lambda: self.ask(self.question.text()))
        self._send = _button("Ask", lambda: self.ask(self.question.text()), True)
        self._send.setFixedHeight(38)
        box.addWidget(_row(self.question, self._send, stretch=False))
        self.outer.addWidget(bottom)
        helper.state_changed.connect(self._show_state)

    def enter(self) -> None:
        self.helper.look()
        self.question.setFocus()

    def _show_state(self, state: dict) -> None:
        words = "Reading your folders" if state["busy"] else state["summary"] + "."
        if state["counting"]:
            words += f" Counting pages, {state['counting']:,} comics left."
        self._state.setText("\n".join([words, *state["problems"]]))

    def ask(self, question: str, drop: str = "") -> None:
        question = question.strip()
        if not question or self._busy:
            return
        self._busy = True
        self._send.setEnabled(False)
        self.question.clear()
        for w in (self._hello, self._state):
            w.hide()
        head, answer = _text(question, 18, 600), _text("Looking")
        if self._parts:
            self._parts.hide()  # only the newest request can be changed
        self._parts = None
        self.add(head, answer)
        self._to(head)

        def failed(words):
            answer.setText(words)
            self._ready()

        self.helper.call("/drop" if drop else "/ask", {"id": drop} if drop else {"question": question, "fresh": self._fresh},
                         lambda a: self._answer(a, head, answer), failed, owner=self)

    def _to(self, head) -> None:
        QTimer.singleShot(60, lambda: self.scroll.verticalScrollBar().setValue(max(0, head.y() - 4)))

    def _ready(self) -> None:
        self._busy = False
        self._send.setEnabled(True)
        self.question.setFocus()

    def _answer(self, a: dict, head, answer) -> None:
        self._fresh = False
        if a.get("talk"):
            answer.setText("Thinking")
            self._listen(answer)
            return
        answer.setText(a["text"])
        if a.get("offline"):
            self.add(_text("The AI on this computer is not running, so I can only answer questions about your comics.", soft=True))
        if a.get("parts"):
            ids = {p["text"] + "  \u00d7": p for p in a["parts"]}
            self._parts = _chips(ids, lambda n: self.ask(f"Leave out \u201c{ids[n]['text']}\u201d", ids[n]["id"]))
            self.add(self._parts)
        if a.get("try"):
            self.add(_chips(a["try"], self.ask))
        cards = a["cards"]
        self.add(*(self._card(c) for c in cards[:20]))
        if len(cards) > 20:
            self._more(cards[20:])
        if a.get("make"):
            self.add(_Maker(self, a["make"]))
        if plan := a.get("dokusha"):
            change = _button(plan["label"], lambda: self._carry_out(plan["id"], change), True)
            self.add(_row(change))
        if a.get("tidy"):
            self.add(_row(_button("Tidy up names", lambda: self.opened.emit("tidy"))))
        self._ready()
        self._to(head)

    def _listen(self, answer, seen: int = 0) -> None:
        """The AI writes its answer word by word."""
        def heard(t):
            if t["text"]:
                answer.setText(t["text"])
            if not t["done"]:
                self._listen(answer, len(t["text"]))
                return
            if t["failed"]:
                stopped("The AI on this computer stopped before it was done. Try again in a minute.")
                return
            self.add(_text("Written by the AI on this computer. It can be wrong.", 12, soft=True))
            self._ready()

        def stopped(words):
            self.add(_text(words, soft=True))
            self._ready()

        self.helper.call("/talk", {"seen": seen}, heard, stopped, owner=self)

    def _more(self, cards: list) -> None:
        line = _row(_button(f"Show {len(cards)} more", lambda: (line.hide(), self.add(*(self._card(c) for c in cards)))))
        self.add(line)

    def _carry_out(self, plan: str, button) -> None:
        button.setEnabled(False)

        def failed(words):
            button.setEnabled(True)
            self.say(words)

        self.helper.call("/dokusha/do", {"id": plan}, lambda r: (self.say(r["text"]), self.shelf.refresh_in_place()), failed, owner=self)

    def _card(self, c: dict) -> QWidget:
        box = QWidget()
        inside = QVBoxLayout(box)
        inside.setContentsMargins(0, 0, 0, 8)
        inside.setSpacing(8)
        if c.get("table"):
            rows = c["table"]
            comics = self.known([r["id"] for r in rows])
            pages = {os.path.normcase(r["id"]): r["pages"] for r in rows}
            notes = {k.id: _many(n, "page") for k in comics if (n := pages.get(os.path.normcase(k.file_path)))}
            self._comics(inside, comics, c["title"], self.FIRST, notes)
            if left := len(rows) - len(comics):
                names = {os.path.normcase(k.file_path) for k in comics}
                lost = [r["name"] for r in rows if os.path.normcase(r["id"]) not in names]
                inside.addWidget(_Fold(f"{_many(left, 'more file')} not in the library yet. Choose Rescan all folders to add {'it' if left == 1 else 'them'}.",
                                       lambda: _text("\n".join(lost[:200]), soft=True)))
            return box
        inside.addWidget(_text(c["title"], 15, 600))
        line = ", ".join(filter(None, [c.get("why") or c.get("count"), c.get("where") and f"in {c['where']}"]))
        if line:
            inside.addWidget(_text(line, soft=True))
        for s in c.get("strips") or ():
            inside.addWidget(_Runs(s["runs"]))
            inside.addWidget(_text(f"Missing {s['unit']}s: {s['missing']}" if s["missing"]
                                   else f"No gaps from {s['unit']} {s['runs'][0]['from']} to {s['runs'][-1]['to']}", 13, soft=not s["missing"]))
        if c.get("ids"):
            self._comics(inside, self.known(c["ids"]), c["title"], 6)
        if c.get("members"):
            inside.addWidget(_Fold(_many(len(c["members"]), "name"), lambda: _text("\n".join(c["members"]), 13, soft=True),
                                   not c.get("ids") and len(c["members"]) <= 6))
        return box

    def _comics(self, layout, comics: list, title: str, first: int, notes: dict | None = None) -> None:
        if comics:
            layout.addWidget(_Covers(self, comics[:first], notes))
        if len(comics) > first:
            ids = [k.id for k in comics]
            layout.addWidget(_row(_button(f"Show all {len(ids):,}", lambda: self.shelf.show_found(title, ids))))


class _Maker(QWidget):
    """Choose comics by author, length, name and folder, then put them on a shelf or in a folder."""

    def __init__(self, page: Page, asked: dict):
        super().__init__()
        self.page, self.asked, self._turn = page, asked, 0
        self.also = list(asked.get("also") or [])
        self._rows: list[dict] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        form = QGridLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)
        self.authors = _field(", ".join(asked.get("authors") or []), "Anyone. Separate names with commas")
        self.title = _field(asked.get("title"), "Anything")
        self.places = _field("" if asked.get("only") else asked.get("folder"), "Every folder. Separate names with commas")
        self.name = _field(asked.get("name"), "For example, Short reads")
        self.low, self.high = _field(asked.get("low"), width=80), _field(asked.get("high"), width=80)
        self._choices = {"authors": [], "folders": []}
        lines = [("Authors", _row(self.authors, _button("Choose", lambda: self._choose("authors", self.authors)), stretch=False)),
                 ("Pages", _row(self.low, _label("to"), self.high)),
                 ("Words in the name", self.title),
                 ("Folders", _row(self.places, _button("Choose", lambda: self._choose("folders", self.places)), stretch=False))]
        self.only = QCheckBox(f"Only the {asked.get('onlyCount', 0):,} comics from before")
        self.only.setChecked(bool(asked.get("only")))
        self.only.toggled.connect(lambda _: self.search())
        if asked.get("only"):
            lines.append(("", self.only))
        self._chips = ChipFlow()
        self._chips.clicked.connect(self._leave_out)
        if self.also:
            lines.append(("Also", self._chips))
            self._show_also()
        for n, (words, field) in enumerate(lines):
            form.addWidget(_label(words), n, 0)
            form.addWidget(field, n, 1)
        outer.addLayout(form)
        self._told = _text("Looking")
        outer.addWidget(self._told)
        self.table = _Table(["Comic", "Pages", "Folder", "Author"], 340)
        self.table.ticks_changed.connect(self._count)
        outer.addWidget(self.table)
        outer.addWidget(_row(_button("Tick all", lambda: self.table.tick_all(True)), _button("Untick all", lambda: self.table.tick_all(False))))
        outer.addWidget(_row(_label("Name"), self.name, stretch=False))
        self._actions = _row(_button("Put them on a shelf", self._shelf, True),
                             _button("Make a folder with space-saving copies", lambda: self._make(True)),
                             _button("Make a folder with full copies", lambda: self._make(False)))
        outer.addWidget(self._actions)
        self._where = _text("", 13, soft=True)
        outer.addWidget(self._where)
        self._note = _text("")
        self._note.hide()
        outer.addWidget(self._note)
        self._stop = _row(_button("Stop", lambda: page.call("/collect/stop", {}, lambda _: None)))
        self._stop.hide()
        outer.addWidget(self._stop)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.search)
        for f in (self.authors, self.title, self.places, self.low, self.high):
            f.textChanged.connect(lambda _: self._timer.start())
        page.helper.call("/collect/choices", {}, self._choices.update, lambda _: None, owner=self)
        self.search()

    def _show_also(self) -> None:
        self._chips.set_tags([(p["text"] + "  \u00d7", None) for p in self.also])

    def _leave_out(self, chip: str) -> None:
        self.also = [p for p in self.also if p["text"] + "  \u00d7" != chip]
        self._show_also()
        self.search()

    @staticmethod
    def _names(field) -> list[str]:
        return [n.strip() for n in field.text().split(",") if n.strip()]

    def _choose(self, kind: str, field) -> None:
        title = "Authors" if kind == "authors" else "Folders"
        dialog = TagDialog(title, [(n, c) for n, c in self._choices[kind]], self._names(field), self)
        dialog.setWindowTitle(title)
        dialog._input.setPlaceholderText("Find one")
        if dialog.exec():
            field.setText(", ".join(dialog._picked.values()))

    def _say(self, words: str) -> None:
        self._note.setText(words)
        self._note.setVisible(bool(words))

    def search(self) -> None:
        self._turn += 1
        turn = self._turn
        number = lambda f: int(f.text()) if f.text().strip().isdecimal() else None
        asked = {"authors": self._names(self.authors), "low": number(self.low), "high": number(self.high),
                 "title": self.title.text(), "folder": self.places.text(), "also": self.also}
        if self.only.isChecked():
            asked["only"] = self.asked["only"]
        self.page.helper.call("/collect/find", asked, lambda f: self._found(f) if turn == self._turn else None,
                              lambda words: self._told.setText(words), owner=self)

    def _found(self, f: dict) -> None:
        self._rows = f["rows"]
        self._sizes = {r["id"]: r["size"] for r in self._rows}
        self.table.fill([(r["id"], [Path(r["name"]).stem, (f"{r['pages']:,}" if r["pages"] else "", r["pages"] or 0), r["where"], r["author"] or ""])
                         for r in self._rows], self._sizes)
        self._extra = []
        if f["strangers"]:
            self._extra.append(f"Nothing found by {', '.join(f['strangers'])}. I look in the file name, the folder names and the comic's own details.")
        if f["nowhere"]:
            self._extra.append(f"No comics in a folder called {', '.join(f['nowhere'])}.")
        if f["unknown"]:
            self._extra.append(f"{f['unknown']:,} more may fit, but their length is not known yet.")
        self._where.setText(f"A shelf only exists in Dokusha and needs no copies. A folder goes in {f['home']}, and your originals stay where they are. "
                            "A space-saving copy takes almost no room, but is the same file as the original.")
        self._count()

    def _count(self) -> None:
        ticked = self.table.ticked()
        self._told.setText("\n".join([f"{len(ticked):,} of {_many(len(self._rows), 'comic')} ticked, {_space(sum(self._sizes[i] for i in ticked))}.", *self._extra]))
        self._actions.setEnabled(bool(ticked))

    def _ready(self) -> str:
        name = self.name.text().strip()
        if not name:
            self._say("Give it a name first.")
            self.name.setFocus()
        return name

    def _shelf(self) -> None:
        name = self._ready()
        if not name:
            return
        ticked, library = self.table.ticked(), self.page.shelf._library
        comics = self.page.known(ticked)
        shelf = next((s.id for s in library.get_shelves() if s.kind == "manual" and s.name.casefold() == name.casefold()), None)
        if shelf is None:
            shelf = library.create_shelf(name)
        for c in comics:
            library.add_comic_to_shelf(c.id, shelf)
        lost = len(ticked) - len(comics)
        self._say(f"{_many(len(comics), 'comic')} put on the shelf {name}." + (f" {lost:,} are not in the library yet." if lost else ""))

    def _make(self, linked: bool) -> None:
        if name := self._ready():
            self._say("Starting")
            self.page.helper.call("/collect/make", {"name": name, "ids": self.table.ticked(), "linked": linked}, self._progress, self._say, owner=self)

    def _progress(self, s: dict) -> None:
        self._stop.setVisible(s["running"])
        self._actions.setEnabled(not s["running"])
        if s["running"]:
            self._say(f"Adding {s['done']:,} of {s['total']:,}")
            QTimer.singleShot(700, lambda: self.page.helper.call("/collect", None, self._progress, self._say, owner=self))
            return
        made = s["done"] - s["errorCount"] - s["skipped"]
        words = ("Stopped. " if s["stopped"] else "") + f"Added {_many(made, 'comic')} to {s['to']}."
        if s["skipped"]:
            words += f" {s['skipped']:,} were already there."
        if s["errorCount"]:
            words += f"\n{s['errorCount']:,} could not be copied:\n" + "\n".join(s["errors"])
        self._say(words)


class MakePage(Page):
    def enter(self) -> None:
        if not self.column.count():
            self.start(_Maker(self, {}))


class ReadPage(Page):
    """Reading comics so they get tags from the list."""

    def __init__(self, helper, shelf, parent=None):
        super().__init__(helper, shelf, parent)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(lambda: self.call("/tags", None, self._tick))
        self._line = None

    def enter(self) -> None:
        if not self.column.count():
            self.start(_text("Looking at your folders"))
        self.call("/tags", None, self._show)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def _show(self, now: dict) -> None:
        if now["running"]:
            self._reading(now)
        else:
            self.call("/tags/folders", {}, lambda f: self._choose(now, f))

    def _choose(self, now: dict, f: dict) -> None:
        self._timer.stop()
        self.start()
        if now.get("problem"):
            self.add(_text(now["problem"]))
        if now.get("error"):
            self.add(_text(now["error"] + "."))
        if now.get("failed"):
            self.add(_Fold(f"{_many(len(now['failed']), 'comic')} could not be read",
                           lambda: _text("\n".join(f"{x['name']}: {x['why']}" for x in now["failed"]), 13, soft=True)))
        if not f["folders"]:
            self.add(_text("Add a folder of comics to the library first."))
            return
        if not f["tags"]:
            self.add(_text("Your tag list is empty. You can read now and tag later, or add the list first."),
                     _row(_button("Open the tag list", lambda: self.shelf.show_page("list"))))
        self._folders = _Folders(f["folders"])
        self._limit = QSpinBox()
        self._limit.setRange(0, 99999)
        self._limit.setSpecialValueText("All")
        self._limit.setFixedSize(100, 32)
        self.add(_text("Dokusha reads each comic and gives it tags from your list. Tick the folders to read. Finished comics are skipped, and you can stop at any time."),
                 self._folders, _row(_label("How many comics this time"), self._limit))
        read = f["rows"]
        buttons = [_button("Read", lambda: self._read(False), True)]
        if read:
            buttons.append(_button("Tag again without reading", lambda: self._read(True)))
        self.add(_row(*buttons, _button("Back up", self._backup)))
        if read:
            comics = [c.id for c in self.known([r["id"] for r in read])]
            self.add(_label(_many(len(read), "comic") + " read", 18, 600),
                     _text("Right-click a comic and choose Why these tags to see what each tag is based on, or to correct it."),
                     _row(_button("Show them", lambda: self.shelf.show_found("Read and tagged", comics))))

    def _read(self, again: bool) -> None:
        self.call("/tags/read", {"folders": self._folders.ticked(), "limit": self._limit.value() or None, "retag": again}, self._reading)

    def _backup(self) -> None:
        to = QFileDialog.getExistingDirectory(self, "Where should the backup go?", str(Path.home()))
        if to:
            self.call("/tags/backup", {"to": to}, lambda r: self.say(f"Backed up to {r['to']}"))

    def _reading(self, now: dict) -> None:
        self._words, self._line, self._each = _text("", 15), _Progress(4), _text("", 13, soft=True)
        self._stopping = False
        self.start(self._words, self._line, _row(_button("Stop", self._stop)), self._each)
        self._tick(now)
        self._timer.start()

    def _stop(self) -> None:
        self._stopping = True
        self._words.setText("Stopping after this page")
        self.call("/tags/stop", {}, lambda _: None)

    def _tick(self, s: dict) -> None:
        if not s["running"]:
            if self._timer.isActive():
                self._timer.stop()
                self.enter()
                self.shelf.tags_changed()
            return
        if not self._stopping:
            left = "Working out how long it takes" if s["left_minutes"] is None else _about(s["left_minutes"] * 60)[:1].upper() + _about(s["left_minutes"] * 60)[1:] + " left"
            self._words.setText(f"{s['done']:,} of {_many(s['total'], 'comic')} finished. {left}.\nNow: {s['now']}")
        self._line.set_part(s["done"] / s["total"] if s["total"] else 0)
        lines = [f"{f['where']}: {f['done']:,} of {f['total']:,} read" for f in s["folders"][:12]]
        if s["failed"]:
            lines.append(f"{_many(len(s['failed']), 'comic')} could not be read")
        self._each.setText("\n".join([*lines, "You can keep using Dokusha. If you close it, reading goes on until these are done."]))


class ListPage(Page):
    """The tags the reader may give."""

    def __init__(self, helper, shelf, parent=None):
        super().__init__(helper, shelf, parent)
        self._saved = ""
        self._box = QPlainTextEdit()
        self._box.setFont(themes.ui_font(14))
        self._box.setFixedHeight(380)
        self._box.setPlaceholderText("horror*, scary, spooky\nrevenge*, vengeance\nslow burn = romance that takes most of the story")
        c = themes.active()
        self._box.setStyleSheet(f"QPlainTextEdit {{ background: {c['input_bg']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 6px; }}")
        self._undo = _button("Undo", lambda: self._send("undo", {}))
        self._told = _text("", soft=True)
        self._checks = QVBoxLayout()
        self._checks.setSpacing(14)
        holder = QWidget()
        holder.setLayout(self._checks)
        self._checks.setContentsMargins(0, 0, 0, 0)
        self.add(_text("One tag on each line. Words after a comma mean the same tag. A * puts the tag in file names. "
                       "After an = you can say what a tag means. The list stays on this computer."),
                 self._box, _row(_button("Save list", lambda: self._send("load", {"text": self._box.toPlainText()}), True), self._undo),
                 self._told, holder)

    def enter(self) -> None:
        if self._box.toPlainText() == self._saved:  # never over something not saved yet
            self._send("list", {})

    def _send(self, action: str, body: dict) -> None:
        self.say()
        self.call("/tags/" + action, body, self._show)

    def _show(self, r: dict) -> None:
        self._box.setPlainText(r["text"])
        self._saved = self._box.toPlainText()
        self._undo.setVisible(bool(r["undo"]))
        self._undo.setText(f"Undo: {r['undo']}".replace("&", "&&"))
        words = f"{_many(r['count'], 'tag')}, {r['stars']:,} with a * for file names."
        if new := r.get("loaded"):
            words += f" Saved: {new['added']} added, {new['removed']} removed."
            if new.get("lists"):
                words += f" {_many(new['lists'], 'line')} looked like a plain list, so each word there became its own tag."
            if new.get("apart"):
                words += f" Now tags of their own: {', '.join(new['apart'])}."
        self._told.setText(words)
        _clear(self._checks)
        if r["alike"]:
            self._checks.addWidget(_Fold(f"Tags that look the same ({len(r['alike'])})", lambda: self._pairs(r["alike"]), True))
        if r["suggested"]:
            self._checks.addWidget(_Fold(f"Suggested new tags ({len(r['suggested'])})", lambda: self._ideas(r["suggested"])))

    @staticmethod
    def _stack(rows) -> QWidget:
        box = QWidget()
        inside = QVBoxLayout(box)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(6)
        for title, note, buttons in rows:
            inside.addWidget(_text(title, 15, 600))
            inside.addWidget(_text(note, 13, soft=True))
            inside.addWidget(_row(*buttons))
            inside.addSpacing(10)
        return box

    def _pairs(self, pairs) -> QWidget:
        return self._stack([(f"{p['a']} and {p['b']}", p["why"], [
            _button(f"Use {p['a']}".replace("&", "&&"), lambda p=p: self._send("merge", {"keep": p["a"], "gone": p["b"]})),
            _button(f"Use {p['b']}".replace("&", "&&"), lambda p=p: self._send("merge", {"keep": p["b"], "gone": p["a"]})),
            _button("They are different", lambda p=p: self._send("separate", {"a": p["a"], "b": p["b"]}))]) for p in pairs[:50]])

    def _ideas(self, ideas) -> QWidget:
        return self._stack([(s["name"], f"{_many(s['count'], 'comic')}: {', '.join(s['titles'][:3])}", [
            _button("Add to my list", lambda s=s: self._send("accept", {"word": s["name"]})),
            _button("No", lambda s=s: self._send("dismiss", {"word": s["name"]}))]) for s in ideas[:50]])


class NamesPage(Page):
    """Tags at the end of file names, so other programs can find them too."""

    def enter(self) -> None:
        if not self.column.count():
            self._begin()

    def _begin(self, words: str = "") -> None:
        self.call("/tags/folders", {}, lambda f: self._show(f, words))

    def _show(self, f: dict, words: str) -> None:
        self.start(*([_text(words)] if words else []))
        if not f["folders"]:
            self.add(_text("Add a folder of comics to the library first."))
            return
        self._folders, self._out = _Folders(f["folders"]), None
        buttons = [_button("Show the new names", lambda: self._look(False), True), _button("Take tags off names", lambda: self._look(True))]
        if f["names"]["can_undo"]:
            buttons.append(_button(f"Undo {_many(f['names']['can_undo'], 'name')} from {f['names']['when']}", lambda: self._change("unname", {}, "Put back")))
        self.add(_text("This changes the names of your original comics, so other programs can find a tag too. Nothing inside the comics changes. "
                       "You see every new name first, and you can undo it later."), self._folders, _row(*buttons))

    def _look(self, remove: bool) -> None:
        self.say()
        self.call("/tags/names", {"folders": self._folders.ticked(), "remove": remove}, lambda r: self._preview(r, remove))

    def _preview(self, r: dict, remove: bool) -> None:
        if self._out:
            self._out.hide()
            self._out.deleteLater()
        self._out = QWidget()
        inside = QVBoxLayout(self._out)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(14)
        rows, short = r["rows"], len(r["no_room"]) + sum(bool(x["left_out"]) for x in r["rows"])
        words = [f"{_many(len(rows), 'comic')} would get a new name." if rows else "No names need to change."]
        if not remove and r["read"] < r["total"]:
            words.append(f"{_many(r['total'] - r['read'], 'comic')} in these folders not tagged yet, so no change there.")
        if short:
            words.append(f"{_many(short, 'name')} had no room for every tag, so the least certain ones are left out.")
        inside.addWidget(_text(" ".join(words)))
        if rows:
            inside.addWidget(_row(_button("Take the tags off" if remove else "Rename them", lambda: self._change("rename", {"rows": rows}, "Changed"), True)))
            table = _Table(["Now", "New name"], 360)
            table.fill([(x["path"], [x["old"], x["new"]]) for x in rows], ())
            for n in range(table.topLevelItemCount()):  # a list to read, nothing to tick
                table.topLevelItem(n).setData(0, Qt.ItemDataRole.CheckStateRole, None)
            table.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            inside.addWidget(table)
        self.add(self._out)

    def _change(self, action: str, body: dict, word: str) -> None:
        def done(r):
            self.shelf.files_renamed()
            words = f"{word} {_many(r['renamed'], 'name')}."
            if r["failed"]:
                words += f"\n{len(r['failed'])} did not work:\n" + "\n".join(f"{x['name']}: {x['why']}" for x in r["failed"][:10])
            self._begin(words)

        self.call("/tags/" + action, body, done)


class TidyPage(Page):
    """Better series names, in a copy of the comics folder."""

    def enter(self) -> None:
        if not self.column.count():
            self._begin()

    def _begin(self, words: str = "") -> None:
        self.call("/tidy", None, lambda s: self._show(s, words))

    def _show(self, s: dict, words: str = "") -> None:
        self.start(*([_text(words)] if words else []))
        copy = s["copy"]
        if s["running"]:
            self._words, self._line = _text("Getting ready to copy", 15), _Progress(4)
            self.add(self._words, self._line, _row(_button("Stop", lambda: self.call("/tidy/stop", {}, lambda _: None))))
            self._tick(s)
        elif not copy:
            folders = self.helper._library.get_source_folders()
            if not folders:
                self.add(_text("Add a folder of comics to the library first."))
                return
            self.add(_text("Books of one series with slightly different names are not seen as a series. Dokusha can give them matching names. It copies your comics folder first, and only the copy gets new names."))
            for f in folders:
                self.add(_row(_button(f"Copy the folder {Path(f).name}".replace("&", "&&"), lambda f=f: self.call("/tidy/measure", {"folder": f}, lambda m: self._measured(f, m)))))
        else:
            self.add(_text(f"{'Space-saving copy' if copy['linked'] else 'Copy'}: {copy['to']}"))
            if s["errorCount"]:
                self.add(_text(f"{s['errorCount']:,} files could not be copied:\n" + "\n".join(s["errors"])))
            if (not copy["finished"] or s["errorCount"]) and not s["canUndo"]:
                self.add(_row(_button("Try those again" if copy["finished"] else "Carry on copying", lambda: self._copy(copy["from"], copy["linked"]))))
            if copy["finished"]:
                buttons = [_button("Suggest names", lambda: self.call("/tidy/plan", {}, self._suggest), True)]
                if s["canUndo"]:
                    buttons.append(_button("Undo the last renaming", lambda: self.call("/tidy/undo", {}, lambda r: self._done(r, "Put back"))))
                self.add(_row(*buttons))

    def _tick(self, s: dict) -> None:
        if not s["running"]:
            self._begin()
            return
        if s["total"]:
            self._words.setText(f"Copying {s['done']:,} of {s['total']:,} files. You can keep using Dokusha.")
            self._line.set_part(s["done"] / s["total"])
        QTimer.singleShot(1000, lambda: self.call("/tidy", None, self._tick))

    def _copy(self, folder: str, linked: bool) -> None:
        self.call("/tidy/copy", {"folder": folder, "linked": linked}, self._show)

    def _measured(self, folder: str, m: dict) -> None:
        fits = m["size"] + 1e9 < m["free"]
        buttons = [_button("Make a space-saving copy", lambda: self._copy(folder, True), not fits)]
        if fits:
            buttons.insert(0, _button("Make a full copy", lambda: self._copy(folder, False), True))
        self.start(_text(f"{m['files']:,} files, {_space(m['size'])}. You have {_space(m['free'])} free.\nThe copy goes in {m['to']}"),
                   _text("A full copy is completely separate from your originals." if fits else "There is not enough space for a full copy."),
                   _text("A space-saving copy takes almost no room: both folders point to the same comics, but each has its own names. It is not a backup."),
                   _row(*buttons, _button("Back", self._begin)))

    def _suggest(self, r: dict) -> None:
        groups = r["groups"]
        if not groups:
            self._begin("Every series already has names that group well.")
            return
        picks = []

        def rename():
            chosen = {key: name.text() for key, tick, name in picks if tick.isChecked()}
            if chosen:
                self.call("/tidy/rename", {"groups": chosen}, lambda r: self._done(r, "Changed"))
            else:
                self.say("Tick at least one series.")

        self.start(_text(f"{len(groups):,} series, looking across every folder. Change any series name by typing over it. Files stay in the folders they are in."),
                   _row(_button("Rename the ticked series", rename, True), _button("Back", self._begin)))
        for g in groups:
            tick, name = QCheckBox(), _field(g["name"], width=420)
            tick.setChecked(not g["check"])
            picks.append((g["id"], tick, name))
            note = _many(len(g["files"]), "comic") + (f" in {g['folders']} folders" if g["folders"] > 1 else "")
            if g["check"]:
                note += f". {g['check']}. Tick it if that is right."
            self.add(_row(tick, name), _text(note, 13, soft=True),
                     _Fold("Old and new names", lambda g=g, name=name: _text("\n".join(f"{f['old']}  \u2192  {name.text().strip()}{f['tail']}" for f in g["files"]), 13, soft=True)))

    def _done(self, r: dict, word: str) -> None:
        self.shelf.files_renamed()
        failed = f" {len(r['failed'])} did not work: {'; '.join(r['failed'][:5])}" if r["failed"] else ""
        self._begin(f"{word} {_many(r['moved'], 'name')}.{failed}")


class WhyDialog(QDialog):
    """What each tag of a comic is based on, and whether that is right."""

    def __init__(self, helper, path: str, parent=None):
        super().__init__(parent)
        self._helper, self._path = helper, path
        self.setWindowTitle("Why these tags")
        self.resize(620, 560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(12)
        outer.addWidget(_text(Path(path).stem, 18, 600))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        around = QVBoxLayout(body)
        around.setContentsMargins(0, 0, 12, 0)
        self._list = QVBoxLayout()
        self._list.setSpacing(12)
        around.addLayout(self._list)
        around.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(_row(_button("Close", self.accept)))
        self._list.addWidget(_text("Looking"))
        self._ask("comic", {})

    def _ask(self, action: str, more: dict) -> None:
        self._helper.call("/tags/" + action, {"id": self._path, **more}, self._show,
                          lambda words: self._list.addWidget(_text(words)), owner=self)

    def _hand(self, name: str, yes: bool) -> None:
        self._ask("hand", {"name": name, "yes": yes})

    def _show(self, c: dict) -> None:
        _clear(self._list)
        if not c["tags"]:
            self._list.addWidget(_text("No tags from your list fit." if c["status"] else "Not read yet. Tick its folder under Tags, Read and tag."))
        for t in c["tags"]:
            sure = " (your choice)" if t["hand"] else " (not sure)" if t["sure"] < 0.6 else ""
            why = t["why"] if t["why"] == "seen on the pages" else ", ".join(filter(None, [t["why"] and f"\u201c{t['why']}\u201d", t["page"] and f"page {t['page']}"]))
            words = QWidget()
            box = QVBoxLayout(words)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            box.addWidget(_text(t["name"] + sure, 15, 600))
            if why:
                box.addWidget(_text(why, 13, soft=True))
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(words, 1)
            if not t["hand"]:
                row.addWidget(_button("Right", lambda n=t["name"]: self._hand(n, True)))
            row.addWidget(_button("Remove" if t["hand"] else "Wrong", lambda n=t["name"]: self._hand(n, False)))
            self._list.addWidget(line)
        if c["text"]:
            self._list.addWidget(_Fold("The text it read", lambda: _text("\n\n".join(f"Page {n}: {t or 'no text'}" for n, t in enumerate(c["text"], 1)), 13, soft=True)))


class Tabs(QWidget):
    """The row above pages that belong together."""

    picked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(44)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(24, 0, 24, 0)
        self._row.setSpacing(24)
        self.hide()

    def show_for(self, page: str) -> None:
        group = next((g for g in (TAGS, ORGANIZE) if page in dict(g)), ())
        while self._row.count():
            item = self._row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        c = themes.active()
        for key, words in group:
            tab = QPushButton(words)
            tab.setFont(themes.ui_font(14, 600 if key == page else 400))
            tab.setFixedHeight(36)
            line = c["accent"] if key == page else "transparent"
            tab.setStyleSheet(f"QPushButton {{ background: transparent; border: none; border-bottom: 2px solid {line}; padding: 0;"
                              f" color: {c['text' if key == page else 'text_secondary']}; }} QPushButton:hover {{ color: {c['text']}; }}")
            tab.clicked.connect(lambda _=False, k=key: QTimer.singleShot(0, lambda: self.picked.emit(k)))
            self._row.addWidget(tab)
        self._row.addStretch(1)
        self.setVisible(bool(group))


PAGES = {"ask": AskPage, "read": ReadPage, "list": ListPage, "make": MakePage, "tidy": TidyPage, "names": NamesPage}
TITLES = {"ask": "Ask", "read": "Tags", "list": "Tags", "make": "Organize", "tidy": "Organize", "names": "Organize"}
