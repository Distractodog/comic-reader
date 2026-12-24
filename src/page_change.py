"""From the library into a comic and back, as Cover shows it.

Opening: the covers go at once, the ground stays a moment, black, and the page
fades in. Back: black at once, then the library with its covers fading in.
The real views change underneath; this lies over them until it is done.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QEvent, QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

import motion


class PageChange(QWidget):
    def __init__(self, host: QWidget, page: QWidget):
        super().__init__(host)
        self._page = page       # the part of *host* that shows a comic
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.hide()
        self._began = 0.0
        self._back = False
        self._ready = False
        self._shown_at: float | None = None     # when the page began to fade in
        self._old = self._ground = self._new = QPixmap()
        self._now: tuple = ("old", 1.0)
        self._tick = QTimer(self, interval=8)
        self._tick.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick.timeout.connect(self._step)
        host.installEventFilter(self)

    # ----- the two ways -----

    def open(self, hide_covers) -> None:
        """A comic was clicked. *hide_covers* takes the tiles away and back."""
        self._start(back=False)
        hide_covers(True)
        self._ground = self.parentWidget().grab()
        hide_covers(False)
        self._cover_all()

    def page_is_there(self) -> None:
        self._ready = True

    def back(self) -> float:
        """Leaving a comic. Returns when the library is to come in."""
        self._start(back=True)
        self._cover_all()
        return self._began + motion.CLOSE_BLACK_MS / 1000

    def stop(self) -> None:
        self._tick.stop()
        self.hide()
        self._old = self._ground = self._new = QPixmap()

    def page_changed(self) -> None:
        """The page, its place or the bars change: no older picture over them."""
        if self._shown_at is not None:
            self.stop()

    # ----- in between -----

    def _start(self, back: bool) -> None:
        began, seen = time.perf_counter(), self.parentWidget().grab()     # with this over it, if it is still busy
        self.stop()
        self._began, self._old = began, seen
        self._back, self._ready, self._shown_at = back, False, None
        self._now = ("old", 1.0)

    def _cover_all(self) -> None:
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._tick.start()

    def _step(self) -> None:
        ms = (time.perf_counter() - self._began) * 1000
        self.raise_()
        if self._back:
            now = ("old", 1.0) if ms < motion.CLOSE_LEAVE_MS else ("black", 1.0)
            if ms >= motion.CLOSE_BLACK_MS:
                return self.stop()
        elif ms < motion.OPEN_LEAVE_MS:
            now = ("old", 1.0)
        elif ms < motion.OPEN_BLACK_MS:
            now = ("ground", 1.0)
        elif ms < motion.OPEN_PAGE_MS:
            now = ("black", 1.0)
        elif not self._ready:
            return self.stop()      # a slow one: the loading picture is there by now
        else:
            if self._shown_at is None:
                self._shown_at = ms
                self._new = self._page.grab()
            part = (ms - self._shown_at - motion.OPEN_HOLD_MS) / motion.OPEN_FADE_MS
            if part >= 1:
                return self.stop()
            now = ("new", motion.OPEN_FIRST + (1 - motion.OPEN_FIRST) * max(0.0, part))
        if now != self._now:
            self._now = now
            self.update()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self.stop()             # its pictures no longer fit
        return False

    def paintEvent(self, event):
        what, share = self._now
        painter = QPainter(self)
        if what in ("old", "ground"):
            painter.drawPixmap(0, 0, self._old if what == "old" else self._ground)
            return
        painter.fillRect(self.rect(), QColor("#000000"))
        if what == "new":
            painter.setOpacity(share)
            painter.drawPixmap(QPointF(self._page.pos()), self._new)
