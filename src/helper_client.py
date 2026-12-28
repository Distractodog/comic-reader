"""Talks to the hidden part that answers questions, reads comics and finds tags (the helper folder).

It runs with Manga Drop's Python, because that one has the tools for reading
pages. It starts the first time one of its pages is opened, and stops by itself
after Dokusha closes, once the work at hand is done.
"""

from __future__ import annotations

import http.client
import json
import os
import queue
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from library import Library, _default_db_path
from translating import _home

ENGINE = Path(__file__).resolve().parent.parent / "helper"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Trouble(Exception):
    """Something to tell the person, in their words."""


def _python() -> Path:
    own = os.environ.get("DOKUSHA_HELPER_PYTHON")
    return Path(own) if own else _home() / "venv" / "Scripts" / "python.exe"


def _data() -> Path:
    if os.environ.get("DOKUSHA_DATA"):  # a library for testing gets reading data of its own
        return Path(os.environ["DOKUSHA_DATA"]) / "helper"
    return Path(os.environ.get("LOCALAPPDATA", ""), "ComicHelper")


def tag_list() -> list[tuple[str, list[str]]]:
    """The person's own tag list: each tag with the other words for it. Read from its
    file, so it is there at once, also when the helper has not started."""
    try:
        rows = json.loads((_data() / "tags.json").read_text(encoding="utf-8"))["tags"]
        return [(str(r[0]), [str(w) for w in r[1]]) for r in rows]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return []


class Helper(QObject):
    state_changed = pyqtSignal(dict)
    _back = pyqtSignal(object)

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self._library = library
        self.available = _python().is_file() and (ENGINE / "comichelper").is_dir()
        self.state: dict = {}
        self._folders: list[str] = []
        self._sent: list[str] | None = None
        self._port = 0
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._work: queue.SimpleQueue = queue.SimpleQueue()
        for _ in range(4 if self.available else 0):  # daemons, so a slow answer never holds up closing
            threading.Thread(target=self._worker, daemon=True).start()
        self._back.connect(lambda run: run())
        self._pulse = QTimer(self)
        self._pulse.setInterval(30_000)
        self._pulse.timeout.connect(self.look)

    def later(self, work, done=None, failed=None, owner=None) -> None:
        """Do the work beside the window, then hand the result over, unless its owner is gone."""
        def run():
            try:
                result, then = work(), done
            except Trouble as error:
                result, then = str(error), failed
            except Exception as error:
                result, then = f"That did not work: {error}", failed
            if then and not self._closed:
                self._back.emit(lambda: None if owner is not None and sip.isdeleted(owner) else then(result))
        if not self._closed:
            self._work.put(run)

    def _worker(self) -> None:
        while run := self._work.get():
            if not self._closed:
                run()

    def call(self, path: str, body: dict | None = None, done=None, failed=None, owner=None) -> None:
        self._folders = self._library.get_source_folders()
        if not self._pulse.isActive():
            self._pulse.start()
        self.later(lambda: self._request(path, body), done, failed, owner)

    def look(self) -> None:
        """Ask how it is doing. This also keeps it awake while Dokusha is open."""
        if not self._closed:
            self.call("/state", None, self._seen, lambda _: None)

    def _seen(self, state: dict) -> None:
        self.state = state
        self.state_changed.emit(state)
        if state.get("busy") or state.get("counting"):
            QTimer.singleShot(1000 if state["busy"] else 4000, self.look)

    # ----- beside the window from here -----

    def _request(self, path: str, body: dict | None):
        for again in (True, False):
            port = 0
            try:
                port = self._ready()
                return self._send(port, path, body)
            except urllib.error.HTTPError as error:
                try:
                    said = json.loads(error.read())["error"]
                except (ValueError, KeyError, OSError):
                    said = "That did not work."
                raise Trouble(said) from None
            except TimeoutError:
                raise Trouble("That took too long. Try again in a minute.") from None
            except (OSError, ValueError, http.client.HTTPException):
                with self._lock:
                    if self._port == port:
                        self._port = 0  # it stopped, so start it once more
                if not again:
                    raise Trouble("This part of Dokusha stopped. Try again in a minute.") from None

    @staticmethod
    def _send(port: int, path: str, body: dict | None):
        own = f"http://127.0.0.1:{port}"
        ask = urllib.request.Request(own + path, None if body is None else json.dumps(body).encode(),
                                     {"Origin": own, "Content-Type": "application/json"})
        with _OPENER.open(ask, timeout=300) as reply:
            return json.load(reply)

    def _ready(self) -> int:
        with self._lock:
            if self._closed:
                raise Trouble("Dokusha is closing.")
            if not self._port:
                self._port, self._sent = self._start(), None
            if self._sent != self._folders:
                folders = self._folders
                self._send(self._port, "/folders", {"folders": folders})
                self._sent = folders
            return self._port

    def _start(self) -> int:
        data = _data()
        try:
            data.mkdir(parents=True, exist_ok=True)
            env = {**os.environ, "COMICHELPER_SETTINGS": str(data / "settings.json"), "COMICHELPER_DATA": str(data),
                   "DOKUSHA_DB": str(_default_db_path()), "PYTHONIOENCODING": "utf-8"}
            with open(data / "helper.log", "w", encoding="utf-8") as log:
                self._process = subprocess.Popen(
                    [str(_python()), "-m", "comichelper"], cwd=ENGINE, env=env, text=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
            return int(self._process.stdout.readline())
        except (OSError, ValueError):
            raise Trouble("This part of Dokusha could not start. Restart the computer and try again.") from None

    def stop(self) -> None:
        """It notices the closed pipe, finishes what it is doing and ends."""
        self._closed = True
        self._pulse.stop()
        if self._process:
            try:
                self._process.stdin.close()
            except OSError:
                pass
