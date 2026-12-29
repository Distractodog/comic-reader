"""Reading single comics so they get tags, asked for from a comic's own menu."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from helper_client import Helper
from library import Library, comic_name

READABLE = {".cbz", ".cbr", ".cb7", ".cbt", ".zip", ".rar", ".7z", ".pdf", ".epub"}


class Tagger(QObject):
    """Sends comics to the helper and keeps an eye on them until they have their tags."""

    changed = pyqtSignal()
    tagged = pyqtSignal()       # the library has new tags
    said = pyqtSignal(str)
    finished = pyqtSignal(int, str, str)     # comic, in a few words, in full

    def __init__(self, helper: Helper, library: Library, parent=None):
        super().__init__(parent)
        self._helper, self._library = helper, library
        self._waiting: dict[str, int] = {}      # path: comic
        self._notes: dict[int, str] = {}
        self._unseen: dict[str, int] = {}       # path: how often in a row the helper did not name it
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._look)

    def can(self, comic) -> bool:
        path = Path(comic.file_path)
        return (self._helper.available and comic.id not in self._waiting.values()
                and (path.suffix.lower() in READABLE or path.is_dir()))

    def short(self, comic_id: int) -> str:
        """For the line under a cover."""
        return self._notes.get(comic_id, "")

    def start(self, comics: list) -> None:
        new = {c.file_path: c.id for c in comics if c.id not in self._waiting.values()}
        if not new:
            return
        self._waiting.update(new)
        self._notes.update(dict.fromkeys(new.values(), "Waiting to be read"))
        self.changed.emit()
        self._helper.call("/tags/these", {"comics": list(new)}, lambda now: self._taken(new, now), lambda why: self._drop(new, why))

    def _taken(self, new: dict, now: dict) -> None:
        self._unseen.update(dict.fromkeys(new, 0))
        self._seen(now)

    def _drop(self, paths, why: str) -> None:
        gone = [self._waiting.pop(path) for path in list(paths) if path in self._waiting]
        for path in list(self._unseen.keys() - self._waiting.keys()):
            del self._unseen[path]
        for comic_id in gone:
            self._notes.pop(comic_id, None)
        self.changed.emit()
        for comic_id in gone:
            self.finished.emit(comic_id, "Not tagged", why)
        self.said.emit(why)

    def _look(self) -> None:
        self._helper.call("/tags", None, self._seen, lambda why: self._drop(self._waiting, why))

    def _seen(self, now: dict) -> None:
        asked, done, failed, new = now.get("asked", {}), [], [], False
        for path, comic_id in list(self._waiting.items()):
            how = asked.get(path)
            if how is None and self._unseen.get(path, 0) < 2:       # an answer from just before it was asked for
                if path in self._unseen:
                    self._unseen[path] += 1
                continue
            if how and how["state"] in ("waiting", "reading"):
                self._notes[comic_id] = self._words(comic_id, how)
                self._unseen[path] = 0
                continue
            del self._waiting[path]
            self._unseen.pop(path, None)
            self._notes.pop(comic_id, None)
            comic = self._library.get_comic_by_id(comic_id)
            if comic is None:
                continue
            if how and how["state"] == "done":
                if how["tags"]:         # the helper leaves out tags taken off by hand before, but now they were asked for
                    self._library.add_tags_to_comics([comic_id], how["tags"])
                done.append((comic, how["tags"]))
                new = True
            else:
                failed.append((comic, how["why"] if how else "The reading stopped halfway"))
        self.changed.emit()
        if new:
            self.tagged.emit()
        for comic, tags in done:
            words = f"{len(tags)} tag{'s' if len(tags) != 1 else ''} found" if tags else "No tag fits"
            self.finished.emit(comic.id, words, self._result([(comic, tags)], []))
        for comic, why in failed:
            self.finished.emit(comic.id, "Not tagged", self._result([], [(comic, why)]))
        if done or failed:
            self.said.emit(self._result(done, failed))
        if self._waiting:
            self._timer.start()

    def _words(self, comic_id: int, how: dict) -> str:
        if how["state"] == "waiting":
            return "Waiting to be read"
        comic = self._library.get_comic_by_id(comic_id)
        of = comic.page_count if comic else 0
        if not how["page"] or of and how["page"] >= of:
            return "Choosing tags" if how["page"] else "Getting ready to read"
        return f"Reading, page {how['page']} of {of}" if of else f"Reading, page {how['page']}"

    @staticmethod
    def _result(done: list, failed: list) -> str:
        if failed:
            comic, why = failed[0]
            more = f" {len(failed) - 1} more were not tagged either." if len(failed) > 1 else ""
            return f"{comic_name(comic)} was not tagged: {why}.{more}"
        if len(done) > 1:
            return f"{len(done)} comics are read and tagged."
        comic, tags = done[0]
        return f"{comic_name(comic)}: {', '.join(tags)}" if tags else f"{comic_name(comic)} is read, but no tag on your list fits it."
