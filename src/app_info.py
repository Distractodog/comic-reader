"""Shared app branding — display name vs internal ids used for data paths."""

import os
from pathlib import Path

# Shown in the window title, dock (when launched as .app), and menu bar.
APP_DISPLAY_NAME = "Dokusha"

# Internal Qt application name — keep stable so AppData/library.db paths don't move.
APP_INTERNAL_NAME = "Comic Reader"
APP_ORGANIZATION = "ComicReader"

# User-facing version + project links (shown on the Settings → About panel).
APP_VERSION = "1.0.0"
APP_REPO_URL = "https://github.com/Distractodog/comic-reader"


def app_settings():
    """Shared QSettings — stable path shared by dev runs and packaged builds.

    Uses the short app id ``ComicReader`` (not the display/internal name
    ``Comic Reader``) so backgrounds and other prefs land in one plist:
    ``com.comicreader.ComicReader.plist``.
    """
    from PyQt6.QtCore import QSettings

    own = os.environ.get("DOKUSHA_DATA")
    if own:
        return QSettings(str(Path(own) / "settings.ini"), QSettings.Format.IniFormat)
    return QSettings(APP_ORGANIZATION, "ComicReader")


def writable_location(kind) -> str:
    """Qt's folder for this kind of data. DOKUSHA_DATA puts everything in one
    folder of its own instead, so tests never touch the real library."""
    from PyQt6.QtCore import QStandardPaths

    own = os.environ.get("DOKUSHA_DATA")
    if own:
        return str(Path(own) / kind.name)
    return QStandardPaths.writableLocation(kind)


def windows_has_font(file_name: str) -> bool:
    """Asked by file: a list of all fonts takes Qt most of a second to make,
    and so does any name that is not there."""
    return Path(os.environ.get("WINDIR", "C:/Windows"), "Fonts", file_name).exists()
