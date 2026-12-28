"""Tags: the page listing every tag, and the dialog for editing a comic's tags."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import themes


class ChipFlow(QWidget):
    """Tag buttons that wrap onto as many rows as they need."""

    clicked = pyqtSignal(str)
    menu_requested = pyqtSignal(str, object)  # tag, global position

    GAP = 8
    ROW = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chips: list[tuple[str, QPushButton]] = []
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("ChipFlow { background: transparent; }")
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_tags(self, tags: list[tuple[str, int | None]], selected=()) -> None:
        """tags is (name, number of comics or None); selected names are filled in."""
        for _, chip in self._chips:
            chip.hide()
            chip.deleteLater()
        self._chips = []
        c = themes.active()
        picked = {t.lower() for t in selected}
        for name, count in tags:
            text = name.replace("&", "&&")
            chip = QPushButton(f"{text}   {count}" if count is not None else text, self)
            chip.setFont(themes.ui_font(13))
            on = name.lower() in picked
            back = c["accent"] if on else "rgba(128,128,128,0.22)"
            over = c["accent"] if on else "rgba(128,128,128,0.42)"
            fore = "#ffffff" if on else c["text"]
            chip.setStyleSheet(
                f"QPushButton {{ background: {back}; color: {fore}; border: none;"
                f" border-radius: 2px; padding: 0 12px; }}"
                f"QPushButton:hover {{ background: {over}; }}"
            )
            chip.clicked.connect(lambda _=False, n=name: self.clicked.emit(n))
            chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chip.customContextMenuRequested.connect(
                lambda pos, n=name, b=chip: self.menu_requested.emit(n, b.mapToGlobal(pos))
            )
            chip.setFixedSize(min(chip.sizeHint().width(), 420), self.ROW)
            chip.show()
            self._chips.append((name, chip))
        self._place(self.width(), True)
        self.updateGeometry()

    def filter(self, text: str) -> int:
        """Show only tags containing the text. Returns how many are left."""
        needle = text.strip().lower()
        left = 0
        for name, chip in self._chips:
            show = needle in name.lower()
            chip.setVisible(show)
            left += show
        self._place(self.width(), True)
        self.updateGeometry()
        return left

    def _place(self, width: int, move: bool) -> int:
        x = y = 0
        for _, chip in self._chips:
            if chip.isHidden():
                continue
            if x and x + chip.width() > width:
                x, y = 0, y + self.ROW + self.GAP
            if move:
                chip.move(x, y)
            x += chip.width() + self.GAP
        return y + self.ROW if (x or y) else 0

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._place(w, False)

    def sizeHint(self):
        return QSize(400, self._place(max(self.width(), 200), False))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place(self.width(), True)
        self.setMinimumHeight(self._place(self.width(), False))


class TagsPage(QWidget):
    """Every tag with its number of comics, and a box to narrow the list."""

    tag_opened = pyqtSignal(str)
    menu_requested = pyqtSignal(str, object)

    def __init__(self, tags: list[tuple[str, int]], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("TagsPage { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        self._find = QLineEdit()
        self._find.setPlaceholderText("Find a tag")
        self._find.setClearButtonEnabled(True)
        self._find.setFixedSize(320, 34)
        self._flow = ChipFlow()
        self._flow.set_tags(tags)
        self._none = QLabel("No tag matches.")
        self._none.setStyleSheet("background: transparent;")
        self._none.hide()
        self._find.textChanged.connect(lambda t: self._none.setVisible(not self._flow.filter(t)))
        self._flow.clicked.connect(self.tag_opened)
        self._flow.menu_requested.connect(self.menu_requested)
        layout.addWidget(self._find)
        layout.addWidget(self._flow)
        layout.addWidget(self._none)
        layout.addStretch(1)


class _TickList(QListWidget):
    """Names in columns, each with a box to tick. A click anywhere on a name ticks it."""

    ROW = 32

    def __init__(self, names: list[str], parent=None):
        super().__init__(parent)
        c = themes.active()
        self.setFont(themes.ui_font(14))
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: none; }}"
            f"QListWidget::item {{ color: {c['text']}; padding: 0 6px; }}"
            f"QListWidget::item:hover {{ background: rgba(128,128,128,0.22); }}"
            f"QListWidget::indicator {{ width: 18px; height: 18px; border: 1px solid {c['text_secondary']}; }}"
            f"QListWidget::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']};"
            f" image: {themes._picture('ui-check.png')}; }}")
        self._longest = 0
        for name in names:
            self._put(name)
        self._columns()

    def put(self, name: str) -> None:
        self._put(name)
        self._columns()

    def _put(self, name: str) -> None:
        """Add a name in its place in the alphabet."""
        item = QListWidgetItem(name)
        item.setToolTip(name)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)     # the click is handled here, for the box and the name alike
        item.setCheckState(Qt.CheckState.Unchecked)
        at = self.count()
        while at and self.item(at - 1).text().casefold() > name.casefold():
            at -= 1
        self.insertItem(at, item)
        self._longest = max(self._longest, self.fontMetrics().horizontalAdvance(name) + 52)

    def none_shown(self) -> bool:
        return all(self.isRowHidden(i) for i in range(self.count()))

    def _columns(self) -> None:
        room = max(1, self.viewport().width() - 1)
        size = QSize(room // max(1, min(4, room // max(150, self._longest))), self.ROW)
        if size != self.gridSize():
            self.setGridSize(size)
        for i in range(self.count()):
            if self.item(i).sizeHint() != size:
                self.item(i).setSizeHint(size)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._columns()


class TagDialog(QDialog):
    """Pick tags for one or more comics. Nothing is saved until Save is pressed."""

    def __init__(self, title: str, all_tags: list[tuple[str, int]], start: list[str], parent=None,
                 words: dict[str, list[str]] | None = None):
        """*words*: other words a tag can be found by."""
        super().__init__(parent)
        self.setWindowTitle("Tags")
        self.resize(720, 640)
        self._all = {name.lower(): name for name in (*(n for n, _ in all_tags), *start)}
        self._words = {k.lower(): [w.lower() for w in v] for k, v in (words or {}).items()}
        self._start = {t.lower(): t for t in start}
        self._picked = dict(self._start)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        head = QLabel(title)
        head.setFont(themes.ui_font(18, 600))
        head.setWordWrap(True)
        layout.addWidget(head)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Find a tag, or type a new one and press Enter")
        self._input.setFixedHeight(34)
        self._input.returnPressed.connect(self._enter)
        self._input.textChanged.connect(self._filter)
        layout.addWidget(self._input)

        self._flow = ChipFlow()                 # the chosen ones; a click takes one off again
        self._flow.clicked.connect(self._toggle)
        self._chosen = QScrollArea()
        self._chosen.setWidgetResizable(True)
        self._chosen.setFrameShape(QScrollArea.Shape.NoFrame)
        self._chosen.setWidget(self._flow)
        layout.addWidget(self._chosen)

        self._list = _TickList(sorted(self._all.values(), key=str.casefold))
        self._list.itemClicked.connect(lambda item: self._toggle(item.text()))
        layout.addWidget(self._list, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        for b in buttons.buttons():
            b.setAutoDefault(False)  # Enter in the box adds a tag, it does not save
            b.setDefault(False)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh()
        self._input.setFocus()

    def _filter(self, *_) -> None:
        needle = " ".join(self._input.text().lower().split())
        for i in range(self._list.count()):
            name = self._list.item(i).text().lower()
            self._list.setRowHidden(i, not (needle in name or any(needle in w for w in self._words.get(name, ()))))

    def _refresh(self) -> None:
        for i in range(self._list.count()):
            item = self._list.item(i)
            on = item.text().lower() in self._picked
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self._flow.set_tags([(n, None) for n in sorted(self._picked.values(), key=str.casefold)], self._picked)
        self._chosen.setVisible(bool(self._picked))
        self._fit_chosen()

    def _fit_chosen(self) -> None:
        """As high as the chosen ones need, but never more than three rows."""
        row = ChipFlow.ROW + ChipFlow.GAP
        self._chosen.setFixedHeight(min(self._flow.heightForWidth(max(200, self.width() - 60)), 3 * row - ChipFlow.GAP))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_chosen()

    def _toggle(self, name: str) -> None:
        if self._picked.pop(name.lower(), None) is None:
            self._picked[name.lower()] = name
        self._input.clear()                     # what was typed was for finding it, it is not a new tag
        self._refresh()

    def _enter(self) -> None:
        for part in self._input.text().split(","):
            name = " ".join(part.split())
            if not name:
                continue
            key = name.lower()
            if key not in self._all:            # another word for a tag on the list means that tag
                key = next((k for k, words in self._words.items() if key in words and k in self._all), key)
            if key not in self._all:
                self._all[key] = name
                self._list.put(name)
            self._picked[key] = self._all[key]
        self._input.clear()
        self._refresh()

    def _save(self) -> None:
        if self._list.none_shown() or self._input.text().strip().lower() in self._all:
            self._enter()  # keep a tag that was typed but not entered; "hor" to find horror is none
        self.accept()

    def added(self) -> list[str]:
        return [n for k, n in self._picked.items() if k not in self._start]

    def removed(self) -> list[str]:
        return [n for k, n in self._start.items() if k not in self._picked]
