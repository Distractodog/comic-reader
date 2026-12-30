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
import time
import zipfile
from pathlib import Path

from PyQt6.QtCore import QFile, QObject, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

import prefs
import themes
from archive_handler import open_comic
from library import Library, _default_db_path, comic_name, natural_key
from library_scanner import _cloud_only, _probe, _write_cover
from long_paths import on_disk, shown

TASK = "MangaDrop"
READY_TO_COPY = {".cbz", ".zip"}
CONVERTED = {".cbr", ".cb7", ".cbt", ".rar", ".7z", ".pdf"}
SUFFIX = " (English)"
PICTURES = (".jpg", ".jpeg", ".png", ".webp")
START_AGAIN = 600  # seconds between tries to start Manga Drop when it stopped by itself
USUAL_PACE = 6  # seconds a page, as measured on a laptop without a graphics card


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


def _seconds_per_page() -> float:
    """From the last comics Manga Drop finished. Only a few, so a faster version soon shows."""
    try:
        text = (_home() / "logs" / "mangadrop.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return USUAL_PACE
    past = re.findall(r" pages=(\d+) seconds=([\d.]+) result=(?:success|partial)", text)[-3:]
    pages = sum(int(p) for p, _ in past)
    return sum(float(s) for _, s in past) / pages if pages else USUAL_PACE


def _pack(source: Path, target: Path) -> None:
    """Copy the comic, or put its pages in a zip when Manga Drop cannot open it."""
    if source.suffix.lower() in READY_TO_COPY and zipfile.is_zipfile(source):
        shutil.copyfile(source, target)
        return
    with open_comic(str(source)) as reader, zipfile.ZipFile(target, "w") as z:
        for i in range(reader.page_count()):
            data = reader.get_page_bytes(i)
            kind = ".png" if data[:4] == b"\x89PNG" else ".webp" if data[8:12] == b"WEBP" else ".jpg"
            z.writestr(f"{i + 1:04d}{kind}", data)


def _about(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"about {minutes} min"
    hours, rest = divmod(round(minutes / 5) * 5, 60)
    return f"about {hours} h {rest} min" if rest else f"about {hours} h"


def _clock(seconds: float) -> str:
    """When something that takes this long will be done."""
    end = time.time() + seconds
    when = time.strftime("%I:%M %p", time.localtime(end)).lstrip("0")
    days = (time.mktime(time.strptime(time.strftime("%Y%m%d", time.localtime(end)), "%Y%m%d"))
            - time.mktime(time.strptime(time.strftime("%Y%m%d"), "%Y%m%d"))) / 86400
    if days < 0.5:
        return f"ready around {when}"
    return f"ready {'tomorrow' if days < 1.5 else time.strftime('%A', time.localtime(end))} around {when}"


def _free(folder: Path, stem: str, *others: Path) -> Path:
    n, name = 1, f"{stem}.cbz"
    while any((f / name).exists() for f in (folder, *others)):
        n += 1
        name = f"{stem} {n}.cbz"
    return folder / name


class LivePages:
    """The English pages that are done, for a comic that is read while it is translated.
    First from Manga Drop's folder, later from the finished comic."""

    def __init__(self, name: str, reader):
        self._folder = _home() / "live" / name
        self._names = list(reader.pages)
        self._at: dict[int, int] = {}       # page of the reader -> Manga Drop's number for it
        self.done: frozenset[int] = frozenset()
        self.comic: int | None = None       # the finished English comic
        self._file = ""

    def finished(self, comic_id: int, file: str) -> None:
        self.comic, self._file = comic_id, file

    def refresh(self) -> set[int]:
        """Look for new pages, and return them."""
        try:
            if not self._at:
                names = json.loads((self._folder / "pages.json").read_text(encoding="utf-8"))
                if len(names) != len(self._names):
                    return set()
                # A comic that had to be repacked has other names, in the same order.
                places = {n: i for i, n in enumerate(names)}
                same = set(names) == set(self._names)
                self._at = {i: places[n] if same else i for i, n in enumerate(self._names)}
            there = {p.stem for p in self._folder.glob("*.page")}
        except (OSError, ValueError, TypeError):
            return set()
        new = {i for i, n in self._at.items() if str(n) in there} - self.done
        self.done |= new
        return new

    def page(self, index: int) -> bytes | None:
        if index not in self.done:
            return None
        try:
            return (self._folder / f"{self._at[index]}.page").read_bytes()
        except OSError:
            pass
        try:
            # Opened for each page, so the file is never held back from being moved or deleted.
            with zipfile.ZipFile(on_disk(self._file)) as z:
                names = sorted((n for n in z.namelist() if n.lower().endswith(PICTURES)), key=natural_key)
                own = str(self._names[index])
                return z.read(own if own in names else names[index])
        except (OSError, KeyError, IndexError, ValueError, zipfile.BadZipFile):
            return None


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
        self._counted: dict[tuple, int] = {}
        self._seen: list[tuple[str, int, float]] = []  # when each page of the current comic began
        self._tried = -START_AGAIN
        self.note = ""  # what a button just did, shown for a few seconds
        self._note_off = QTimer(self)
        self._note_off.setSingleShot(True)
        self._note_off.timeout.connect(lambda: self.say(""))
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
        self._note_off.stop()

    def say(self, words: str) -> None:
        self.note = words
        if words:
            self._note_off.start(7000)
        self.changed.emit()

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
        try:
            temp.write_text(json.dumps(self.jobs, ensure_ascii=False), encoding="utf-8")
            temp.replace(self._file)
        except OSError:  # another program looks at it right now
            if self._open:
                QTimer.singleShot(1000, self._save)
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
            job = {"comic": comic_id, "title": comic_name(comic), "source": str(source),
                   "name": name, "pages": comic.page_count, "state": "copying"}
            self.jobs.append(job)
            sent += 1

            def work(source=Path(on_disk(source)), target=inbox / name):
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
        if sent:
            prefs.set_value(prefs.TRANSLATE_BAR, True)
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
        # By name: a job that came through a signal is a copy.
        self.jobs = [j for j in self.jobs if j["name"] != job["name"]]
        self._save()

    def keep_both(self, jobs: list[dict]) -> None:
        for job in jobs:
            self.forget(job)
        self.say(f"Kept both versions of {jobs[0]['title']}." if len(jobs) == 1 else
                 f"Kept both versions of {len(jobs)} comics.")

    def _forget_settled(self) -> None:
        """Nothing is left to choose once one of the two files is gone."""
        for job in [j for j in self.jobs if j["state"] == "ready"]:
            for file in (job["source"], job["file"]):
                path = Path(on_disk(file))
                if not path.exists() and path.parent.is_dir():  # else the drive may be away
                    self.forget(job)
                    break

    def wake(self) -> None:
        """Start Manga Drop beside the window, then look again."""
        self._tried = time.monotonic()
        self._work.put((_start_manga_drop, lambda error: self.check()))

    # ----- watching -----

    def check(self) -> None:
        self._forget_settled()
        places = folders()
        waiting = [j for j in self.jobs if j["state"] == "waiting"]
        if not waiting or places is None:
            return
        inbox, outbox, problems = places
        running = _running()
        page = self._page_now(outbox) if running else None  # else it is from before it stopped
        for job in waiting:
            name = job["name"]
            if (inbox / name).exists():
                job["page"], job["of"] = page[1:] if page and page[0] == name else (0, 0)
            elif (outbox / name).exists():
                self._fetch(job, outbox / name, inbox / "Done" / name, problems / name)
            elif (problems / name).exists():
                job.update(state="failed", why=self._reason(problems / name))
                self._tidy(problems / name)
            else:
                job["missed"] = job.get("missed", 0) + 1  # it may be moving right now
                if job["missed"] > 3:
                    job.update(state="failed", why="The copy is no longer in Manga Drop's folder.")
        if not running:
            for job in waiting:
                job["asleep"] = True
            if time.monotonic() - self._tried > START_AGAIN:
                self.wake()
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
            folder = Path(on_disk(source.parent, always=True))
            target = _free(folder, source.stem + SUFFIX)
            part = folder / f".adding-{target.name}"
            try:
                shutil.move(str(output), str(part))
                part.rename(target)
            except OSError:
                if part.exists() and not output.exists():
                    shutil.move(str(part), str(output))
                raise
            found["target"], found["probe"] = Path(shown(target)), _probe(target)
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
                str(target), page_count=pages, file_size=Path(on_disk(target)).stat().st_size,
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
                if job.get("live"):     # read while it was translated: go on from there
                    self._library.update_progress(new, old.current_page, old.current_page_fraction)
            job.update(state="ready", english=new, file=str(target), partial=found["partial"])
            self._save()
            self.library_changed.emit()

        self._work.put((work, done))

    # ----- the queue -----

    def _page_count(self, path: Path) -> int:
        """Pages of a comic that was put in Manga Drop's folder from elsewhere."""
        try:
            key = (path.name, path.stat().st_mtime)
            if key not in self._counted:
                if path.is_dir():
                    names = [p.name for p in path.rglob("*")]
                elif path.suffix.lower() in READY_TO_COPY:
                    with zipfile.ZipFile(path) as z:
                        names = z.namelist()
                else:
                    names = [path.name]
                self._counted[key] = sum(n.lower().endswith(PICTURES) for n in names)
            return self._counted[key]
        except (OSError, zipfile.BadZipFile):
            return 0

    def queue(self) -> list[dict]:
        """Everything still to do, in the order Manga Drop takes it: by name.
        Each has title, pages, page, seconds (its own) and ends (from now)."""
        places = folders()
        if places is None:
            return []
        mine = {j["name"]: j for j in self.jobs if j["state"] in ("copying", "waiting", "fetching")}
        rows = [{"title": j["title"], "pages": j.get("of") or j["pages"], "page": j.get("page", 0),
                 "job": j, "name": n} for n, j in mine.items()]
        try:
            others = [p for p in places[0].iterdir()
                      if p.name not in mine and not p.name.startswith((".", "_")) and p.name.lower() != "done"
                      and (p.is_dir() or p.suffix.lower() in (*READY_TO_COPY, *PICTURES))]
        except OSError:
            others = []
        page = self._page_now(places[1]) if _running() else None
        for p in others:
            at, of = page[1:] if page and page[0] == p.name else (0, 0)
            rows.append({"title": p.stem, "pages": of or self._page_count(p), "page": at,
                         "job": None, "name": p.name})
        rows.sort(key=lambda r: (not r["page"], natural_key(r["name"])))
        now = next(((r["name"], r["page"]) for r in rows if r["page"]), None)
        pace, ends = self._pace_now(now) or _seconds_per_page(), 0.0
        for r in rows:
            r["seconds"] = max(1, r["pages"] - max(0, r["page"] - 1)) * pace
            ends += r["seconds"]
            r["ends"] = ends
        return rows

    def _pace_now(self, now: tuple[str, int] | None) -> float | None:
        """Seconds a page of the comic being translated, over its last pages."""
        if now is None:
            self._seen = []
            return None
        name, page = now
        if self._seen and (self._seen[-1][0] != name or page < self._seen[-1][1]):
            self._seen = []
        if not self._seen or page > self._seen[-1][1]:
            self._seen = [*self._seen, (name, page, time.monotonic())][-20:]
        # The first page seen may have been going for a while, so count from the next one.
        seen = self._seen[1:]
        pages = seen[-1][1] - seen[0][1] if seen else 0
        if pages < 3:
            return None
        # A page that takes long counts as soon as it is slower than the rest.
        return max((seen[-1][2] - seen[0][2]) / pages, (time.monotonic() - seen[0][2]) / (pages + 1))

    @staticmethod
    def _page_now(outbox: Path) -> tuple[str, int, int] | None:
        try:
            line = (outbox / "_status.txt").read_text(encoding="utf-8").splitlines()[0]
        except (OSError, IndexError):
            return None
        now = re.match(r"Current: (.*) \u2014 page (\d+)/(\d+)", line)
        return (now[1], int(now[2]), int(now[3])) if now else None

    # ----- the choice -----

    def drop_original(self, job: dict) -> str | None:
        """Put the original in the Recycle Bin. Returns what went wrong, if anything."""
        source = Path(job["source"])
        if not Path(on_disk(job["file"])).is_file():
            self.forget(job)
            return "The English version is no longer there, so I kept the original."
        if Path(on_disk(source)).exists() and not QFile.moveToTrash(str(source))[0]:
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
            return f"Translating {title}, page {job['page']} of {job['of']}"
        return f"{title} is waiting to be translated"

    def short(self, comic_id: int) -> str:
        """For the line under a cover."""
        job = self.job_for(comic_id)
        if not job or job["state"] == "ready":
            return ""
        return f"Translating, page {job['page']} of {job['of']}" if job.get("page") else "Waiting to translate"


class _Progress(QWidget):
    """A thin line that fills up, as under the covers."""

    def __init__(self, height: int, parent=None):
        super().__init__(parent)
        self._part = 0.0
        self.setFixedHeight(height)

    def set_part(self, part: float) -> None:
        self._part = min(1.0, max(0.0, part))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        c = themes.active()
        p.fillRect(self.rect(), QColor(128, 128, 128, 80))
        p.fillRect(QRectF(0, 0, self.width() * self._part, self.height()), QColor(c["accent"]))


def _label(text: str, px: int = 14, weight: int = 400, soft: bool = False) -> QLabel:
    c = themes.active()
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setFont(themes.ui_font(px, weight))
    label.setMinimumWidth(40)
    label.setStyleSheet(f"color: {c['text_secondary' if soft else 'text']}; background: transparent;")
    return label


def _button(words: str, action, main: bool = False) -> QPushButton:
    c = themes.active()
    b = QPushButton(words)
    b.setFont(themes.ui_font(13))
    b.setFixedHeight(30)
    if "only English" in words:
        b.setToolTip("The original goes to the Recycle Bin")
    back = c["accent"] if main else "rgba(128,128,128,0.22)"
    over = c["accent_dark"] if main else "rgba(128,128,128,0.42)"
    b.setStyleSheet(
        f"QPushButton {{ background: {back}; color: {'#ffffff' if main else c['text']};"
        f" border: none; border-radius: 2px; padding: 0 14px; }}"
        f"QPushButton:hover {{ background: {over}; }}")
    # Later, because the click rebuilds the row this button is in.
    b.clicked.connect(lambda: QTimer.singleShot(0, action))
    return b


class _Rows(QWidget):
    """What the bar and the page share: the buttons for a comic."""

    read_requested = pyqtSignal(str)
    drop_requested = pyqtSignal(list)

    def __init__(self, translator: Translator, parent=None):
        super().__init__(parent)
        self._translator = translator
        self._shown = None

    def apply_theme(self) -> None:
        self._shown = None
        self.refresh()

    def _jobs(self, state: str) -> list[dict]:
        return [j for j in self._translator.jobs if j["state"] == state]

    def _buttons(self, job: dict) -> list[QPushButton]:
        t = self._translator
        if job["state"] == "ready":
            return [_button("Read", lambda: self.read_requested.emit(job["file"]), True),
                    _button("Keep both", lambda: t.keep_both([job])),
                    _button("Keep only English", lambda: self.drop_requested.emit([job]))]
        if job["state"] == "failed":
            return [_button("Try again", lambda: t.start([job["comic"]]) or t.forget(job)),
                    _button("Close", lambda: t.forget(job))]
        if job["state"] == "waiting" and not job.get("page"):
            return [_button("Cancel", lambda: t.cancel(job))]
        if job.get("page", 0) > 1:
            read = _button("Read now", lambda: self.read_requested.emit(job["source"]))
            read.setToolTip("Pages turn English as they are done")
            return [read]
        return []

    def _all_buttons(self, ready: list[dict]) -> list[QPushButton]:
        t = self._translator
        return [_button("Keep both for all", lambda: t.keep_both(ready)),
                _button("Keep only English for all", lambda: self.drop_requested.emit(ready))]


class TranslateBar(_Rows):
    """Below the library: how far the translator is, and the choice when a comic is done."""

    queue_requested = pyqtSignal()
    ROW = 44

    def __init__(self, translator: Translator, parent=None):
        super().__init__(translator, parent)
        self.setObjectName("TranslateBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._off = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._line = _Progress(3)
        outer.addWidget(self._line)
        self._body = QWidget()
        outer.addWidget(self._body)
        translator.changed.connect(self.refresh)
        self.refresh()

    def set_off(self, off: bool) -> None:
        """Hidden while the page with the whole queue is open."""
        self._off = off
        self.refresh()

    def _shut(self) -> None:
        """The translating goes on, and the Translations page still has everything."""
        self._translator.note = ""
        prefs.set_value(prefs.TRANSLATE_BAR, False)
        self.refresh()

    def refresh(self) -> None:
        t = self._translator
        todo, ready, failed = t.queue(), self._jobs("ready"), self._jobs("failed")
        rows = []
        if todo:
            first, more = todo[0], len(todo) - 1
            text = (f"Translating {first['title']}, page {first['page']} of {first['pages']}" if first["page"]
                    else t.describe(first["job"]) if first["job"] else f"{first['title']} is waiting to be translated")
            if more:
                text += f". {more} more waiting"
            if _running():
                text += f", {_about(todo[-1]['ends'])} left"
            rows.append((text, None))
        done = ready + failed
        if len(done) == 1:
            rows.append((t.describe(done[0]), done[0]))
        elif len(ready) > 1:
            rows.append((f"{len(ready)} comics are ready in English.", ready))
        elif done:
            rows.append((f"{len(ready)} ready in English, {len(failed)} not translated." if ready
                         else f"{len(failed)} comics were not translated.", []))
        if not prefs.get_bool(prefs.TRANSLATE_BAR):
            rows = []       # closed by hand, until another comic is sent
        if t.note:
            rows.insert(0, (t.note, False))
        self.setVisible(bool(rows) and not self._off)
        todo = todo if any(what is None for _, what in rows) else []
        asleep = bool(todo) and not _running()
        now = [text for text, _ in rows], bool(todo) and todo[0]["page"], asleep
        if now == self._shown:
            return
        self._shown = now
        c = themes.active()
        self.setStyleSheet(f"#TranslateBar {{ background: {c['reader_bar_bg']}; }}")
        self._line.setVisible(bool(todo))
        if todo:
            self._line.set_part((todo[0]["page"] - 1) / max(1, todo[0]["pages"]) if todo[0]["page"] else 0)
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 0, 8, 0)
        layout.setSpacing(0)
        for at, (text, what) in enumerate(rows):
            row = QHBoxLayout()
            row.setSpacing(8)
            label = _label(text)
            label.setFixedHeight(self.ROW)
            label.setToolTip(text)
            row.addWidget(label, 1)
            if isinstance(what, dict):
                buttons = self._buttons(what)
            elif what:
                buttons = self._all_buttons(what)
            else:
                buttons = []
            for b in buttons:
                row.addWidget(b)
            if what is None and asleep:
                row.addWidget(_button("Start it", t.wake, True))
                if todo[0]["job"]:
                    row.addWidget(_button("Cancel", lambda job=todo[0]["job"]: t.cancel(job)))
            if what is None and not asleep and todo and todo[0]["job"] and todo[0]["page"] > 1:
                row.addWidget(self._buttons(todo[0]["job"])[0])
            if what is None or isinstance(what, list):
                row.addWidget(_button("Show all", self.queue_requested.emit))
            if at == 0:
                shut = _button("\u2715", self._shut)
                shut.setFixedWidth(40)
                shut.setToolTip("Hide this bar until you translate another comic")
                shut.setAccessibleName("Hide this bar")
                row.addWidget(shut)
            else:
                row.addSpacing(48)
            layout.addLayout(row)
        self.layout().replaceWidget(self._body, body)
        self._body.hide()
        self._body.deleteLater()
        self._body = body
        self.setFixedHeight(self.ROW * max(1, len(rows)) + (3 if todo else 0))


class TranslationsPage(_Rows):
    """The whole queue: what is being translated, what comes next, and how long it takes."""

    ROW = 76

    def __init__(self, translator: Translator, library: Library, parent=None):
        super().__init__(translator, parent)
        self._library = library
        self.setStyleSheet("background: transparent;")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._body = QWidget()
        outer.addWidget(self._body)
        outer.addStretch(1)
        translator.changed.connect(self.refresh)
        self.refresh()

    def _cover(self, comic_id: int | None) -> QLabel:
        pic = QLabel()
        pic.setFixedSize(40, 58)
        pic.setStyleSheet("background: rgba(128,128,128,0.22);")
        comic = self._library.get_comic_by_id(comic_id) if comic_id is not None else None
        pixmap = QPixmap(comic.cover_path) if comic and comic.cover_path else QPixmap()
        if not pixmap.isNull():
            dpr = self.devicePixelRatioF()
            pixmap = pixmap.scaled(round(40 * dpr), round(58 * dpr),
                                   Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            pixmap = pixmap.copy((pixmap.width() - round(40 * dpr)) // 2, 0, round(40 * dpr), round(58 * dpr))
            pixmap.setDevicePixelRatio(dpr)
            pic.setPixmap(pixmap)
        return pic

    def _row(self, layout, comic_id, title, note, buttons, part=None) -> None:
        holder = QWidget()
        holder.setFixedHeight(self.ROW)
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        row.addWidget(self._cover(comic_id))
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addStretch(1)
        name = _label(title, 15, 600)
        name.setToolTip(title)
        words.addWidget(name)
        under = _label(note, 13, soft=True)
        under.setToolTip(note)
        words.addWidget(under)
        if part is not None:
            line = _Progress(4)
            line.set_part(part)
            words.addSpacing(4)
            words.addWidget(line)
        words.addStretch(1)
        row.addLayout(words, 1)
        side = QHBoxLayout()
        side.setSpacing(8)
        for b in buttons:
            side.addWidget(b)
        row.addLayout(side)
        layout.addWidget(holder)

    def refresh(self) -> None:
        t = self._translator
        todo, ready, failed = t.queue(), self._jobs("ready"), self._jobs("failed")
        asleep = bool(todo) and not _running()
        now = ([(r["name"], r["page"], r["pages"], r["job"] and r["job"]["state"], round(r["ends"] / 60)) for r in todo],
               [j["name"] for j in ready], [j["name"] for j in failed], asleep, int(time.time() / 60), t.note)
        if now == self._shown:
            return
        self._shown = now
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        def heading(text, buttons=()):
            layout.addSpacing(20 if layout.count() else 0)
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(_label(text, 18, 600), 1)
            for b in buttons:
                row.addWidget(b)
            layout.addLayout(row)
            layout.addSpacing(8)

        if t.note:
            layout.addWidget(_label(t.note, 14))
        if ready:
            heading("Ready in English", self._all_buttons(ready) if len(ready) > 1 else ())
            for j in ready:
                note = "A few pages could not be translated" if j.get("partial") else "Do you want to keep the original too?"
                self._row(layout, j["english"], j["title"], note, self._buttons(j))
        if todo:
            pages = sum(max(1, r["pages"] - max(0, r["page"] - 1)) for r in todo)
            heading(f"To translate: {len(todo)} {'comic' if len(todo) == 1 else 'comics'}, "
                    f"{pages:,} {'page' if pages == 1 else 'pages'}, {_about(todo[-1]['ends'])}")
            if asleep:
                layout.addWidget(_label("Manga Drop is not running, so nothing is being translated right now.", 14))
                layout.addWidget(_button("Start it", t.wake), 0, Qt.AlignmentFlag.AlignLeft)
                layout.addSpacing(8)
            for r in todo:
                job, comic = r["job"], r["job"]["comic"] if r["job"] else None
                if r["page"]:
                    note = f"Page {r['page']} of {r['pages']}, {_about(r['seconds'])} left, {_clock(r['ends'])}"
                    part = (r["page"] - 1) / max(1, r["pages"])
                else:
                    count = f"{r['pages']} {'page' if r['pages'] == 1 else 'pages'}" if r["pages"] else "Pages not known"
                    note = f"{count}, {_about(r['seconds'])}" + ("" if asleep else f", {_clock(r['ends'])}")
                    part = None
                self._row(layout, comic, r["title"], note, self._buttons(job) if job else [], part)
        if failed:
            heading("Not translated")
            for j in failed:
                self._row(layout, j["comic"], j["title"], j.get("why", ""), self._buttons(j))
        if not (todo or ready or failed):
            layout.addWidget(_label("Nothing to translate right now.", 18, 600))
            layout.addSpacing(8)
            layout.addWidget(_label("Right-click a comic and choose Translate to English, "
                                    "or press Translate while you read it."))
        self.layout().replaceWidget(self._body, body)
        self._body.hide()
        self._body.deleteLater()
        self._body = body
