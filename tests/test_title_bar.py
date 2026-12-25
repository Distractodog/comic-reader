"""The window's own title bar and the line at the side. Run: python -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_tags_and_mcp as base
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QVBoxLayout, QWidget
import title_bar
from main_window import MainWindow

setUpModule = base.setUpModule


class Parts(unittest.TestCase):
    def test_what_is_where(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        bar = title_bar.TitleBar(window)
        for width in (500, 1366, 1920):
            window.resize(width, 300)
            bar.setGeometry(0, 0, width, title_bar.HEIGHT)
            window.show()
            base.spin(0.05)
            right = width - 138
            places = {10: "", 60: "bar", right - 60: "bar", right - 40: "", right: "minimize",
                      right + 46: "maximize", right + 92: "close", width - 1: "close"}
            self.assertEqual({x: bar.part_at(x, 16) for x in places}, places)
            self.assertEqual(bar.part_at(width - 1, 0), "close")
            self.assertEqual((bar.part_at(200, 32), bar.part_at(-1, 5)), ("", ""))
        bar.back.hide()         # nothing to go back to: more room to drag
        self.assertEqual(bar.part_at(10, 16), "bar")


    def test_in_full_screen_it_comes_with_the_pointer_at_the_top(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        column = QVBoxLayout(window)
        bar = title_bar.TitleBar(window)
        column.addWidget(bar)
        window.resize(900, 300)
        window.show()
        window.activateWindow()
        bar.set_floating(True)
        base.spin(0.2)
        self.assertFalse(bar.isVisible())
        at = lambda x, y: bar.follow(window.mapToGlobal(QPoint(x, y)))
        bar._watch.stop()       # the real pointer is somewhere else
        at(300, 20)
        self.assertFalse(bar._come.isActive())
        at(300, 2)
        base.spin(0.05)
        at(300, 40)             # only passing by
        base.spin(0.3)
        self.assertFalse(bar._out)
        at(300, 0)
        base.spin(0.6)
        self.assertEqual((bar.isVisible(), bar.geometry().getRect()), (True, (0, 0, 900, title_bar.HEIGHT)))
        self.assertEqual((bar.part_at(899, 0), bar.part_at(300, 16)), ("close", ""))
        at(300, 20)
        self.assertFalse(bar._go.isActive())
        at(300, 60)
        base.spin(0.5)
        self.assertTrue(bar._out)       # it stays for a second
        base.spin(1.0)
        self.assertFalse(bar.isVisible())
        bar.set_floating(False)
        self.assertTrue(bar.isVisible())
        self.assertEqual(bar.part_at(300, 16), "bar")


class InTheWindow(unittest.TestCase):
    def setUp(self):
        self.w = w = MainWindow()
        self.addCleanup(w.close)
        w.resize(900, 420)       # so low that the page can be scrolled
        w.show()
        base.spin(0.6)

    @unittest.skipUnless(title_bar.WANTED, "Windows only")
    def test_full_screen_has_no_bar(self):
        w = self.w
        size = w.size()
        self.assertTrue(w._title_bar.isVisible())
        w._toggle_window_fullscreen()
        base.spin(0.2)
        self.assertFalse(w._title_bar.isVisible())
        self.assertEqual((w._content.height(), w.title_bar_height), (w.height(), 0))
        w._toggle_window_fullscreen()
        base.spin(0.2)
        self.assertEqual((w._title_bar.isVisible(), w.size()), (True, size))

    def test_the_line_shows_when_the_pointer_moves_over_a_cover(self):
        shelf = self.w._bookshelf
        shelf._show_comics(str(Path(self.w._library.get_all_comics()[0].file_path).parent))
        base.spin(1.0)
        line, tile = shelf._scroll_line, shelf._ordered_tiles[0]
        line._fade.stop()
        line._set_shown(0.0)
        for x in (40, 44):
            QTest.mouseMove(tile, QPoint(x, 60))
            base.spin(0.05)
        self.assertEqual((line.isVisible(), line._shown), (True, 1.0))

    def test_the_back_arrow_is_as_dark_as_covers(self):
        from title_bar import _TitleButton
        seen = {}
        for kind in ("back", "fullscreen"):
            button = _TitleButton(kind, "")
            button.underMouse = lambda: True
            for down in (False, True):
                button.setDown(down)
                seen[kind, down] = button.grab().toImage().pixelColor(2, 2).name()
        self.assertEqual(seen, {("back", False): "#2d2d2d", ("back", True): "#292929",
                                ("fullscreen", False): "#e6e6e6", ("fullscreen", True): "#cccccc"})

    def test_out_of_full_screen_it_is_maximized_again(self):
        w, state = self.w, Qt.WindowState
        self.addCleanup(w.showNormal)       # the next window starts as this one was closed
        w.setWindowState(state.WindowMaximized)
        w._toggle_window_fullscreen()
        w.setWindowState(state.WindowFullScreen)    # what is left after minimizing and coming back
        w._toggle_window_fullscreen()
        self.assertEqual(w.windowState(), state.WindowMaximized)

    @unittest.skipUnless(title_bar.WANTED, "Windows only")
    def test_one_back_arrow_and_it_keeps_the_full_screen(self):
        w = self.w
        self.addCleanup(w.showNormal)
        shelf, settings = w._bookshelf, w._settings_view
        places = {"window": w._title_bar.back, "page": shelf._header._back_btn,
                  "reader": w._reader_bar._back_btn, "settings": settings._back_btn}
        shown = lambda: [name for name, arrow in places.items() if arrow.isVisible()]
        self.assertEqual(shown(), [])
        w._toggle_window_fullscreen()
        w._open_settings()
        base.spin(1.0)
        arrow = places["settings"]
        self.assertEqual((shown(), arrow.mapTo(settings, QPoint(0, 0))), (["settings"], QPoint(0, 0)))
        arrow.click()
        self.assertEqual((shown(), settings.isHidden(), w.isFullScreen()), ([], True, True))
        shelf._show_comics(str(Path(w._library.get_all_comics()[0].file_path).parent))
        base.spin(0.4)
        self.assertEqual(shown(), ["page"])
        w._toggle_window_fullscreen()
        self.assertEqual(shown(), ["window"])
        w._open_settings()
        self.assertEqual(shown(), ["window"])
        w._close_settings()
        w._toggle_window_fullscreen()
        places["page"].click()
        base.spin(0.4)
        self.assertEqual((shown(), shelf._current_folder, w.isFullScreen()), ([], None, True))


# With real windows of Windows, on a desktop of its own that nobody sees. A maximized window
# lies over the whole screen, as Windows does it on a screen without a taskbar.
_REAL = """
import ctypes, json, sys, time
from ctypes import wintypes as W
u = ctypes.WinDLL("user32", use_last_error=True)
u.CreateDesktopW.restype = W.HANDLE
u.CreateDesktopW.argtypes = [W.LPCWSTR, W.LPCWSTR, W.LPVOID, W.DWORD, W.DWORD, W.LPVOID]
u.SetThreadDesktop.argtypes = [W.HANDLE]
u.IsZoomed.argtypes = [W.HWND]
assert u.SetThreadDesktop(u.CreateDesktopW("DokushaTest", None, None, 0, 0x10000000, None))
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from main_window import MainWindow
import title_bar
def spin(s):
    end = time.time() + s
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)
def now():
    bar = w._title_bar
    return [w.isFullScreen(), bool(u.IsZoomed(hwnd)), title_bar._has_caption(hwnd), bar._floating]
w = MainWindow()
w.show()
hwnd = int(w.winId())
# Without a maximize box Windows gives a maximized window the whole screen, not only the work area.
u.GetWindowLongW.argtypes, u.SetWindowLongW.argtypes = [W.HWND, W.INT], [W.HWND, W.INT, W.LONG]
u.SetWindowLongW(hwnd, -16, u.GetWindowLongW(hwnd, -16) & ~0x10000)
w.showMaximized()
spin(0.6)
page = W.RECT()
u.GetClientRect.argtypes = [W.HWND, W.LPVOID]
u.GetClientRect(hwnd, ctypes.byref(page))
assert page.bottom >= round(w.screen().geometry().height() * w.devicePixelRatioF()), "not over the whole screen"
seen = [now()]
w._toggle_window_fullscreen()
spin(0.4)
seen.append(now())
w._toggle_window_fullscreen()
spin(0.4)
seen.append(now())
print(json.dumps(seen), flush=True)
import os
os._exit(0)
"""


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealWindow(unittest.TestCase):
    def test_a_maximized_window_over_the_whole_screen_is_not_full_screen(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            run = subprocess.run(
                [sys.executable, "-c", _REAL], capture_output=True, text=True, timeout=60,
                env={**os.environ, "QT_QPA_PLATFORM": "windows", "DOKUSHA_DATA": home,
                     "PYTHONPATH": str(Path(title_bar.__file__).parent)})
        self.assertEqual(run.returncode, 0, run.stderr[-800:])
        # full screen for Qt, maximized for Windows, has a caption, bar only for the pointer
        maximized, full = [False, True, True, False], [True, False, False, True]
        self.assertEqual(json.loads(run.stdout.splitlines()[-1]), [maximized, full, maximized])


if __name__ == "__main__":
    unittest.main()
