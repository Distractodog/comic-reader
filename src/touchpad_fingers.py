"""When fingers are laid on the touchpad and when they are lifted (Windows).

The turns of the wheel do not tell it, so the touchpad is also read itself ("raw input").
That comes only while Dokusha is in front. Where it does not work, now() is None and
touchpad.Swipe guesses from the times between the turns.
"""

from __future__ import annotations

import sys
import time

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QGuiApplication

FRESH = 0.25            # s; fingers that lie there tell it all the time
_PAGE, _TOUCHPAD, _TIP, _ID, _COUNT = 0x0D, 0x05, 0x42, 0x51, 0x54


class Fingers(QObject):
    touched = pyqtSignal()      # the second finger came down
    lifted = pyqtSignal()       # no longer two fingers

    def __init__(self):
        super().__init__()
        self.down = False
        self._heard = 0.0
        self._ids: set[int] = set()

    def now(self) -> bool | None:
        """Whether two fingers lie there; None if that is not known."""
        if not self._heard or QGuiApplication.focusWindow() is None or (self.down and self._stale()):
            return None
        return self.down

    def _stale(self) -> bool:
        return time.perf_counter() - self._heard > FRESH

    def report(self, contacts: list[tuple[int, bool]]) -> None:
        if self._stale():
            self._ids.clear()
            self.down = False
        self._heard = time.perf_counter()
        for number, tip in contacts:
            (self._ids.add if tip else self._ids.discard)(number)
        down = len(self._ids) >= 2
        if down != self.down:
            self.down = down
            (self.touched if down else self.lifted).emit()


_fingers: Fingers | None = None


def fingers() -> Fingers:
    global _fingers
    if _fingers is None:
        _fingers = Fingers()
        if sys.platform == "win32":
            try:
                _fingers.reader = _Reader(_fingers.report)
            except (OSError, AttributeError):
                pass
    return _fingers


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as w

    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class _Class(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("proc", _WNDPROC), ("extra", ctypes.c_int), ("more", ctypes.c_int),
                    ("instance", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE),
                    ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

    class _Device(ctypes.Structure):
        _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("window", w.HWND)]

    class _Header(ctypes.Structure):
        _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("param", w.WPARAM)]

    class _Value(ctypes.Structure):
        _fields_ = [("page", w.USHORT), ("report", ctypes.c_ubyte), ("alias", ctypes.c_ubyte), ("bits", w.USHORT),
                    ("link", w.USHORT), ("between", ctypes.c_ubyte * 48), ("usage", w.USHORT), ("rest", w.USHORT * 7)]

    class _Reader:
        """A window nobody sees, that gets the reports of the touchpad."""

        def __init__(self, tell):
            self._tell = tell
            self._devices: dict[int, tuple] = {}
            self._left = 0          # fingers of this moment that come with the next report
            user, kernel, self._hid = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("hid")
            self._data, self._info, self._default = (user.GetRawInputData, user.GetRawInputDeviceInfoW,
                                                     user.DefWindowProcW)
            self._data.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
            self._info.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT)]
            self._default.argtypes, self._default.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t
            kernel.GetModuleHandleW.restype, kernel.GetModuleHandleW.argtypes = w.HMODULE, [w.LPCWSTR]
            user.CreateWindowExW.restype = w.HWND
            user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + \
                                            [w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
            self._proc = _WNDPROC(self._message)
            me = kernel.GetModuleHandleW(None)
            kind = _Class(proc=self._proc, instance=me, name="DokushaTouchpad")
            user.RegisterClassW(ctypes.byref(kind))
            window = user.CreateWindowExW(0, "DokushaTouchpad", None, 0, 0, 0, 0, 0, w.HWND(-3), None, me, None)
            device = _Device(_PAGE, _TOUCHPAD, 0, window)
            if not window or not user.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)):
                raise OSError("no raw input")

        def _message(self, window, message, wparam, lparam):
            if message == 0x00FF:
                try:
                    self._read(lparam)
                except Exception:       # an odd touchpad: then without it
                    pass
            return self._default(window, message, wparam, lparam)

        def _read(self, handle) -> None:
            size, head = w.UINT(), ctypes.sizeof(_Header)
            self._data(handle, 0x10000003, None, ctypes.byref(size), head)
            raw = ctypes.create_string_buffer(size.value)
            if self._data(handle, 0x10000003, raw, ctypes.byref(size), head) != size.value:
                return
            header = _Header.from_buffer(raw)
            if header.type != 2:
                return
            length, count = (w.DWORD * 2).from_buffer(raw, head)
            about, links = self._device(header.device)
            for n in range(count):
                report = ctypes.create_string_buffer(raw.raw[head + 8 + n * length:head + 8 + (n + 1) * length], length)
                self._left = self._value(about, 0, _COUNT, report) or self._left
                now = links[:self._left]
                self._left -= len(now)
                self._tell([(self._value(about, link, _ID, report), self._tip(about, link, report)) for link in now])

        def _device(self, device) -> tuple:
            if device not in self._devices:
                size = w.UINT()
                self._info(device, 0x20000005, None, ctypes.byref(size))
                about = ctypes.create_string_buffer(size.value)
                self._info(device, 0x20000005, about, ctypes.byref(size))
                number = w.USHORT(200)
                values = (_Value * number.value)()
                self._hid.HidP_GetValueCaps(0, values, ctypes.byref(number), about)
                self._devices[device] = about, sorted({v.link for v in values[:number.value]
                                                       if (v.page, v.usage) == (_PAGE, _ID)})
            return self._devices[device]

        def _value(self, about, link: int, usage: int, report) -> int:
            value = w.ULONG()
            self._hid.HidP_GetUsageValue(0, _PAGE, link, usage, ctypes.byref(value), about, report, len(report))
            return value.value

        def _tip(self, about, link: int, report) -> bool:
            number, usages = w.ULONG(8), (w.USHORT * 8)()
            self._hid.HidP_GetUsages(0, _PAGE, link, usages, ctypes.byref(number), about, report, len(report))
            return _TIP in usages[:number.value]
