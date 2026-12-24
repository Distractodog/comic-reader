"""Entry point: launches the comic book reader application."""

import os
import sys
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontDatabase, QIcon
from PyQt6.QtWidgets import QApplication

from app_info import APP_DISPLAY_NAME, APP_INTERNAL_NAME, APP_ORGANIZATION, app_settings
from macos_app_name import apply_macos_app_name
from main_window import MainWindow
from themes import DARK, AppStyle, app_stylesheet, dress_window, ui_font


def resource_path(relative: str) -> Path:
    """Return a source/dev or PyInstaller onefile resource path."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / relative


def app_icon() -> QIcon | None:
    # An icon of one's own, kept beside the program so an update leaves it alone.
    own = Path(__file__).resolve().parents[2] / "own-icon.ico"
    if sys.platform == "win32" and own.exists():
        return QIcon(str(own))
    path = resource_path(
        "assets/app-icon.png" if sys.platform == "darwin" else "assets/app-window.ico"
    )
    if path.exists():
        return QIcon(str(path))
    return None


def _activate_macos_app() -> None:
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication  # type: ignore[import-untyped]

        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    except Exception:
        pass


def prepare(app: QApplication) -> None:
    """Fonts and base style, before any window exists."""
    app.setStyle(AppStyle())
    for effect in (Qt.UIEffect.UI_AnimateMenu, Qt.UIEffect.UI_FadeMenu):
        app.setEffectEnabled(effect, False)     # menus unfold in their own way
    # Bundled serif, used for the text of ebooks.
    for ttf in resource_path("fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(ttf))
    app.setFont(ui_font(14))
    app.setStyleSheet(app_stylesheet(DARK))


def _windows_identity() -> None:
    """Own taskbar button and icon, and a mark that the app is running."""
    if sys.platform != "win32":
        return
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Dokusha.ComicReader")
    ctypes.windll.kernel32.CreateMutexW(None, False, "DokushaIsRunning")


def main():
    apply_macos_app_name(APP_DISPLAY_NAME)
    _windows_identity()
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORGANIZATION)
    app.setApplicationName(APP_INTERNAL_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    prepare(app)

    icon = app_icon()
    if icon is not None:
        # macOS already shows the bundle's own .icns for the Dock tile;
        # overriding it here at runtime replaces that polished icon with
        # this flat PNG and loses the proper masking/appearance handling.
        if sys.platform != "darwin":
            app.setWindowIcon(icon)

    window = MainWindow()
    if icon is not None:
        window.setWindowIcon(icon)
    dress_window(window)  # before show(), so no light title bar flashes up
    if sys.platform == "win32":     # unseen until painted, or it would flash up white
        window.setWindowOpacity(0)
        QTimer.singleShot(0, lambda: (window.repaint(), QTimer.singleShot(60, lambda: window.setWindowOpacity(1))))
    window.show()
    window.raise_()
    window.activateWindow()
    _activate_macos_app()

    # If a file path was passed on the command line, open it
    if len(sys.argv) > 1:
        window.load_file(sys.argv[1])

    code = app.exec()
    # Everything is saved and closed by now. Python's own clearing up can crash in Qt.
    app_settings().sync()
    os._exit(code)


if __name__ == "__main__":
    main()
