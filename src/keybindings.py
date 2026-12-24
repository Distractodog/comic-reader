"""Keyboard shortcuts: Cover's, then Dokusha's own. Changed in Settings."""

from __future__ import annotations

import json
from app_info import writable_location
from pathlib import Path


# action → its name, its keys, further keys that always work, and its group in Settings.
def _action(label: str, keys: str, group: int, *extras: str) -> dict:
    return {"label": label, "default": keys, "group": group, "extras": list(extras)}


ACTIONS: dict[str, dict] = {
    "search":          _action("Search in library", "F3", 1),
    "fullscreen":      _action("Toggle full screen", "Ctrl+F", 1, "F11"),
    "library":         _action("Go to library", "Backspace", 1),
    "controls":        _action("Toggle reading controls", "Escape", 1),
    "read_forward":    _action("Read forward", "S", 2),
    "read_back":       _action("Read backwards", "Z", 2),
    "page_next":       _action("Go to next page", "PgDown", 2),
    "page_before":     _action("Go to previous page", "PgUp", 2),
    "first_page":      _action("Go to first page", "Home", 2),
    "last_page":       _action("Go to last page", "End", 2),
    "comic_next":      _action("Go to next book", "Ctrl+PgDown", 2),
    "comic_before":    _action("Go to previous book", "Ctrl+PgUp", 2),
    "night":           _action("Cycle night mode", "N", 3),
    "manga":           _action("Toggle manga mode", "M", 3),
    "page_mode":       _action("Cycle page mode", "P", 3),
    "fit_mode":        _action("Cycle fit mode", "F", 3),
    "fit_page":        _action("Fit the whole page", "1", 4),
    "fit_width":       _action("Fit width", "2", 4),
    "actual_size":     _action("Actual size", "3", 4),
    "zoom_in":         _action("Zoom in", "Ctrl++", 4),
    "zoom_out":        _action("Zoom out", "Ctrl+-", 4),
    "bookmark":        _action("Bookmark this page", "B", 4),
    "prev_bookmark":   _action("Previous bookmark", "[", 4),
    "next_bookmark":   _action("Next bookmark", "]", 4),
    "thumbnail_strip": _action("Show small pages", "T", 4),
}


def _config_path() -> Path:
    from PyQt6.QtCore import QStandardPaths
    base = Path(
        writable_location(QStandardPaths.StandardLocation.AppConfigLocation)
    )
    base.mkdir(parents=True, exist_ok=True)
    return base / "keybindings.json"


class KeybindingManager:
    """Loads and saves primary keyboard shortcuts for each action."""

    def __init__(self):
        self._bindings: dict[str, str] = {k: v["default"] for k, v in ACTIONS.items()}
        self._load()

    def get(self, action_id: str) -> str:
        return self._bindings.get(action_id, ACTIONS[action_id]["default"])

    def set(self, action_id: str, shortcut: str) -> None:
        self._bindings[action_id] = shortcut
        self._save()

    def all_shortcuts(self) -> dict[str, str]:
        return dict(self._bindings)

    def _load(self) -> None:
        path = _config_path()
        if path.exists():
            try:
                data = json.loads(path.read_text())
                for k, v in data.items():
                    if k in ACTIONS and isinstance(v, str):
                        self._bindings[k] = v
            except Exception:
                pass

    def _save(self) -> None:
        try:
            _config_path().write_text(json.dumps(self._bindings, indent=2))
        except Exception:
            pass
