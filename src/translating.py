"""Translate a comic to English with Manga Drop, which runs beside this app.

A copy goes into Manga Drop's folder and the original is left alone. The
finished English comic is put next to the original, and the person chooses
whether to keep the original too.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

from PyQt6.QtCore import QFile, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

import themes
from archive_handler import open_comic
from library import Library, _default_db_path
from library_scanner import _cloud_only, _probe, _write_cover

TASK = "MangaDrop"
READY_TO_COPY = {".cbz", ".zip"}
CONVERTED = {".cbr", ".cb7", ".cbt", ".rar", ".7z", ".pdf"}
SUFFIX = " (English)"


def _home() -> Path:
    own = os.environ.get("DOKUSHA_MANGADROP")
    return Path(own) if own else Path(os.environ.get("LOCALAPPDATA", ""), "MangaDrop")


def folders() -> tuple[Path, Path, Path] | None:
    """Manga Drop's folders for waiting, finished and failed comics."""
    try:
        settings = json.loads((_home() / "config.json").read_text(encoding="utf-8-sig"))
        return tuple(Path(settings[k]).expanduser() for k in ("inbox", "outbox", "problems"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def can_translate(path: str) -> bool:
    return Path(path).suffix.lower() in READY_TO_COPY | CONVERTED


def _running() -> bool:
    """Manga Drop keeps its lock file locked for as long as it runs."""
    try:
        with open(_home() / "mangadrop.lock", "rb") as f:
            if sys.platform == "win32":
                f.read(1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _start_manga_drop() -> None:
    if sys.platform == "win32" and not _running():
        subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, timeout=30,
                       creationflags=subprocess.CREATE_NO_WINDOW)


def _seconds_per_page() -> float | None:
    try:
        text = (_home() / "logs" / "mangadrop.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    past = re.findall(r" pages=(\d+) seconds=([\d.]+) result=(?:success|partial)", text)[-10:]
    pages = sum(int(p) for p, _ in past)
    return sum(float(s) for _, s in past) / pages if pages else None


def _pack(source: Path, target: Path) -> None:
    """Copy the comic, or put its pages in a zip when Manga Drop cannot open it."""
    if source.suffix.lower() in READY_TO_COPY:
        shutil.copyfile(source, target)
        return
    with open_comic(str(source)) as reader, zipfile.ZipFile(target, "w") as z:
        for i in range(reader.page_count()):
            data = reader.get_page_bytes(i)
            kind = ".png" if data[:4] == b"\x89PNG" else ".webp" if data[8:12] == b"WEBP" else ".jpg"
            z.writestr(f"{i + 1:04d}{kind}", data)


def _free(folder: Path, stem: str, *others: Path) -> Path:
    n, name = 1, f"{stem}.cbz"
    while any((f / name).exists() for f in (folder, *others)):
        n += 1
        name = f"{stem} {n}.cbz"
    return folder / name


class Translator(QObject):
    """The comics being translated. Kept in a file, so closing the app is fine."""

    changed = pyqtSignal()
    library_changed = pyqtSignal()
    _back = pyqtSignal(object, object)  # function, error — from the file thread

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self._library = library
        self._file = Path(_default_db_path()).with_name("translating.json")
        try:
            self.jobs = [j for j in json.loads(self._file.read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            self.jobs = []
        for job in self.jobs:
            if job["state"] == "copying":  # the app was closed halfway
                job.update(state="failed", why="Copying was interrupted. Try again.")
                if places := folders():
                    self._tidy(places[0] / f".adding-{job['name']}")
            elif job["state"] == "fetching":
                job["state"] = "waiting"
        self._work: queue.Queue = queue.Queue()
        self._open = True
        self._back.connect(lambda done, error: done(error) if self._open else None)
        threading.Thread(target=self._files, daemon=True).start()
        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self.check)
        self._timer.start()
        QTimer.singleShot(1500, self.check)

    @property
    def available(self) -> bool:
        return folders() is not None

    def stop(self) -> None:
        self._open = False  # the library closes next
        self._timer.stop()

    def job_for(self, comic_id: int) -> dict | None:
        return next((j for j in self.jobs if j["comic"] == comic_id and j["state"] != "failed"), None)

    def _files(self) -> None:
        while True:
            work, done = self._work.get()
            error = None
            try:
                work()
            except Exception as e:  # shown to the person as the reason
                error = str(e) or type(e).__name__
            try:
                self._back.emit(done, error)
            except RuntimeError:
                return  # the app is closing

    def _save(self) -> None:
        temp = self._file.with_suffix(".tmp")
        temp.write_text(json.dumps(self.jobs, ensure_ascii=False), encoding="utf-8")
        temp.replace(self._file)
        self.changed.emit()

    # ----- sending -----

    def start(self, comic_ids: list[int]) -> int:
        """Returns how many were sent."""
        places, sent = folders(), 0
        if places is None:
            return 0
        inbox, outbox, problems = places
        for comic_id in comic_ids:
            comic = self._library.get_comic_by_id(comic_id)
            if comic is None or not can_translate(comic.file_path) or self.job_for(comic_id):
                continue
            self.jobs = [j for j in self.jobs if j["comic"] != comic_id]  # a failed one, tried again
            source = Path(comic.file_path)
            taken = {j["name"].lower() for j in self.jobs}
            stem, n = source.stem, 1
            name = _free(inbox, stem, inbox / "Done", outbox, problems).name
            while name.lower() in taken:
                n += 1
                name = _free(inbox, f"{stem} {n}", inbox / "Done", outbox, problems).name
            job = {"comic": comic_id, "title": comic.title or stem, "source": str(source),
                   "name": name, "pages": comic.page_count, "state": "copying"}
            self.jobs.append(job)
            sent += 1

            def work(source=source, target=inbox / name):
                if _cloud_only(source):
                    raise ValueError("This comic is only in OneDrive, not on this computer.")
                inbox.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(inbox).free < source.stat().st_size * 3 + 1e9:
                    raise ValueError("There is not enough free disk space.")
                part = target.with_name(f".adding-{target.name}")  # Manga Drop skips dot names
                try:
                    _pack(source, part)
                    part.rename(target)
                finally:
                    part.unlink(missing_ok=True)
                _start_manga_drop()

            def done(error, job=job):
                job.update(state="failed", why=error) if error else job.update(state="waiting")
                self._save()

            self._work.put((work, done))
        self._save()
        return sent

    def cancel(self, job: dict) -> None:
        """Only while it waits: Manga Drop cannot be stopped inside a comic."""
        places = folders()
        if places and job["state"] == "waiting" and not job.get("page"):
            try:
                (places[0] / job["name"]).unlink(missing_ok=True)
            except OSError:
                return  # it has just begun
        self.forget(job)

    def forget(self, job: dict) -> None:
        self.jobs = [j for j in self.jobs if j is not job]
        self._save()

    # ----- watching -----

    def check(self) -> None:
        places = folders()
        waiting = [j for j in self.jobs if j["state"] == "waiting"]
        if not waiting or places is None:
            return
        inbox, outbox, problems = places
        try:
            line = (outbox / "_status.txt").read_text(encoding="utf-8").splitlines()[0]
        except (OSError, IndexError):
            line = ""
        line = line.removeprefix("Current: ")
        for job in waiting:
            name = job["name"]
            if (inbox / name).exists():
                now = re.match(re.escape(name) + r" \u2014 page (\d+)/(\d+)", line)
                job["page"], job["of"] = (int(now[1]), int(now[2])) if now else (0, 0)
            elif (outbox / name).exists():
                self._fetch(job, outbox / name, inbox / "Done" / name, problems / name)
            elif (problems / name).exists():
                job.update(state="failed", why=self._reason(problems / name))
                self._tidy(problems / name)
            else:
                job["missed"] = job.get("missed", 0) + 1  # it may be moving right now
                if job["missed"] > 3:
                    job.update(state="failed", why="The copy is no longer in Manga Drop's folder.")
        if not _running():
            for job in waiting:
                job["asleep"] = True
        else:
            for job in waiting:
                job.pop("asleep", None)
        self._save()

    @staticmethod
    def _reason(path: Path) -> str:
        try:
            text = path.with_name(path.name + ".problem.txt").read_text(encoding="utf-8")
            return text.split("\n\n", 1)[-1].strip()[:300]
        except OSError:
            return "Manga Drop could not translate it."

    @staticmethod
    def _tidy(*copies: Path) -> None:
        """Remove the copies this app made. Never the original."""
        for path in copies:
            for p in (path, path.with_name(path.name + ".problem.txt")):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def _fetch(self, job: dict, output: Path, *copies: Path) -> None:
        """Move the finished comic next to the original and add it to the library."""
        job["state"] = "fetching"
        source = Path(job["source"])
        found = {}

        def work():
            folder = source.parent
            target = _free(folder, source.stem + SUFFIX)
            part = folder / f".adding-{target.name}"
            try:
                shutil.move(str(output), str(part))
                part.rename(target)
            except OSError:
                if part.exists() and not output.exists():
                    shutil.move(str(part), str(output))
                raise
            found["target"], found["probe"] = target, _probe(target)
            found["partial"] = copies[-1].exists()
            self._tidy(*copies)

        def done(error):
            if error:
                job.update(state="failed", why=f"The English comic is in Manga Drop's folder, but could not be moved: {error}")
                self._save()
                return
            target, (pages, meta, cover) = found["target"], found["probe"]
            old = self._library.get_comic_by_id(job["comic"])
            if old:
                meta = {**meta, "title": (old.title or source.stem) + SUFFIX, "author": old.author,
                        "publisher": old.publisher, "year": old.year,
                        "series": old.series, "series_number": old.series_number}
            new = self._library.add_comic(
                str(target), page_count=pages, file_size=target.stat().st_size,
                source_folder=old.source_folder if old else str(target.parent), **meta)
            thumb = _write_cover(target, new, cover)
            if thumb:
                self._library.set_cover_path(new, thumb)
            if old:
                self._library.add_tags_to_comics([new], self._library.get_tags_for_comic(old.id))
                self._library.set_is_manga(new, old.is_manga)
                if old.favorite:
                    self._library.set_favorites([new], True)
                for shelf in self._library.get_shelves_for_comic(old.id):
                    self._library.add_comic_to_shelf(new, shelf.id)
            job.update(state="ready", english=new, file=str(target), partial=found["partial"])
            self._save()
            self.library_changed.emit()

        self._work.put((work, done))

    # ----- the choice -----

    def drop_original(self, job: dict) -> str | None:
        """Put the original in the Recycle Bin. Returns what went wrong, if anything."""
        source = Path(job["source"])
        if not Path(job["file"]).is_file():
            return "The English version is no longer there, so I kept the original."
        if source.exists() and not QFile.moveToTrash(str(source))[0]:
            return "The original could not be moved to the Recycle Bin. It may be open in another program."
        self._library.remove_comic(job["comic"])
        self.forget(job)
        self.library_changed.emit()
        return None

    def describe(self, job: dict) -> str:
        title = job["title"]
        if job["state"] == "ready":
            note = " A few pages could not be translated." if job.get("partial") else ""
            return f"{title} is ready in English.{note}"
        if job["state"] == "failed":
            return f"{title} was not translated. {job.get('why', '')}"
        if job["state"] == "copying":
            return f"{title}: making a copy"
        if job["state"] == "fetching":
            return f"{title}: almost ready"
        if job.get("asleep"):
            return f"{title} is waiting. Manga Drop is not running."
        if job.get("page"):
            pace = _seconds_per_page()
            left = round((job["of"] - job["page"] + 1) * pace / 60) if pace else 0
            return (f"Translating {title}, page {job['page']} of {job['of']}"
                    + (f", about {left} min left" if left else ""))
        return f"{title} is waiting to be translated"

    def short(self, comic_id: int) -> str:
        """For the line under a cover."""
        job = self.job_for(comic_id)
        if not job or job["state"] == "ready":
            return ""
        return f"Translating, page {job['page']} of {job['of']}" if job.get("page") else "Waiting to translate"


class TranslateBar(QWidget):
    """Below the library: what is being translated, and the choice when it is done."""

    read_requested = pyqtSignal(str)
    drop_requested = pyqtSignal(list)
    ROW = 44

    def __init__(self, translator: Translator, parent=None):
        super().__init__(parent)
        self._translator = translator
        self.setObjectName("TranslateBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(self._scroll)
        self._shown = None
        translator.changed.connect(self.refresh)
        self.refresh()

    def apply_theme(self) -> None:
        self._shown = None
        self.refresh()

    def refresh(self) -> None:
        t = self._translator
        order = {"ready": 0, "failed": 1}
        jobs = sorted(t.jobs, key=lambda j: (order.get(j["state"], 3), not j.get("page")))
        now = [(t.describe(j), j["state"], bool(j.get("page"))) for j in jobs]
        if now == self._shown:
            return
        self._shown = now
        self.setVisible(bool(jobs))
        c = themes.active()
        self.setStyleSheet(f"#TranslateBar {{ background: {c['reader_bar_bg']}; }}")
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        rows = QVBoxLayout(page)
        rows.setContentsMargins(24, 0, 16, 0)
        rows.setSpacing(0)
        ready = [j for j in jobs if j["state"] == "ready"]
        if len(ready) > 1:
            rows.addLayout(self._row(f"{len(ready)} comics are ready in English.", [
                ("Keep both for all", lambda: [t.forget(j) for j in ready], False),
                ("Keep only English for all", lambda: self.drop_requested.emit(ready), False)]))
        for job in jobs:
            rows.addLayout(self._row(t.describe(job), self._buttons(job)))
        self._scroll.setWidget(page)
        self.setFixedHeight(self.ROW * min(3, len(jobs) + (len(ready) > 1)))

    def _buttons(self, job: dict) -> list:
        t = self._translator
        if job["state"] == "ready":
            return [("Read", lambda: self.read_requested.emit(job["file"]), True),
                    ("Keep both", lambda: t.forget(job), False),
                    ("Keep only English", lambda: self.drop_requested.emit([job]), False)]
        if job["state"] == "failed":
            return [("Try again", lambda: t.start([job["comic"]]) or t.forget(job), False),
                    ("Close", lambda: t.forget(job), False)]
        if job["state"] == "waiting" and not job.get("page"):
            return [("Cancel", lambda: t.cancel(job), False)]
        return []

    def _row(self, text: str, buttons: list) -> QHBoxLayout:
        c = themes.active()
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setToolTip(text)
        label.setFont(themes.ui_font(14))
        label.setFixedHeight(self.ROW)
        label.setMinimumWidth(40)
        label.setStyleSheet(f"color: {c['text']}; background: transparent;")
        row.addWidget(label, 1)
        for words, action, main in buttons:
            b = QPushButton(words)
            b.setFont(themes.ui_font(13))
            b.setFixedHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if "only English" in words:
                b.setToolTip("The original goes to the Recycle Bin")
            back = c["accent"] if main else "rgba(128,128,128,0.22)"
            over = c["accent_dark"] if main else "rgba(128,128,128,0.42)"
            b.setStyleSheet(
                f"QPushButton {{ background: {back}; color: {'#ffffff' if main else c['text']};"
                f" border: none; border-radius: 2px; padding: 0 14px; }}"
                f"QPushButton:hover {{ background: {over}; }}")
            # Later, because the click rebuilds the row this button is in.
            b.clicked.connect(lambda _=False, a=action: QTimer.singleShot(0, a))
            row.addWidget(b)
        return row
