"""Names and their order as in Cover with "Smart rename books and shelves" on.

Two steps, found by comparing Cover's tiles with the files: the letters that nearly all
files of a folder begin with are left out, and an underscore becomes a space. The first
step looks at the files as they are, so there "_" and " " are different letters, "A" and "a" are not.
Folders keep their names.
"""

from __future__ import annotations

import math
import os
import re
import sys
from collections import defaultdict
from functools import lru_cache

SHARED = 0.9        # so many files of a folder begin alike
FEWEST = 4          # files in a folder; in smaller ones Cover leaves the names whole

COMIC_FILES = {
    ".cbz", ".cbr", ".cb7", ".cbt", ".pdf", ".epub",
    ".zip", ".rar", ".7z", ".tar",
}

all_paths = None                    # callable() -> the paths of all comics, set by the library
_cleaned: dict[str, str] = {}
_shared: dict[str, str] | None = None       # folder -> the beginning that is left out


def forget() -> None:
    """Comics came or went."""
    global _shared
    _shared = None
    _cleaned.clear()


def stem(path) -> str:
    """The file's name without its ending. A folder of pictures has none: "Vol. 2" stays whole."""
    name = os.path.basename(str(path))
    start, ending = os.path.splitext(name)
    return start if ending.lower() in COMIC_FILES else name


def _plain(stem: str) -> str:
    return stem.replace("_", " ").strip()


def shared_beginning(stems: list[str]) -> str:
    """The longest beginning that enough of them have, in small letters. When it has more
    than one word it ends after a whole one."""
    if len(stems) < FEWEST:
        return ""
    row, enough = sorted(s.lower() for s in stems), math.ceil(SHARED * len(stems))
    same = max((os.path.commonprefix([row[i], row[i + enough - 1]]) for i in range(len(row) - enough + 1)), key=len)
    end = max(same.rfind(sign) for sign in " _-") + 1
    return same[:end] if end else same


def clean(path: str) -> str:
    """The name of a comic, without its ending."""
    name = _cleaned.get(path)
    if name is None:
        name = _cleaned[path] = _clean(path)
    return name


def _clean(path: str) -> str:
    global _shared
    shared = _shared        # the refresh beside the window may call forget() at any time
    if shared is None:
        held = defaultdict(list)
        for other in all_paths() if all_paths else ():
            held[os.path.dirname(other)].append(stem(other))
        shared = _shared = {folder: same for folder, stems in held.items() if (same := shared_beginning(stems))}
    own, same = stem(path), shared.get(os.path.dirname(path), "")
    return (_plain(own[len(same):]) if own.lower().startswith(same) else "") or _plain(own)


@lru_cache(maxsize=20000)
def order(text: str):
    """Sorts "Chapter 2" before "Chapter 10", on Windows by its own rules as Cover does."""
    if sys.platform == "win32":
        key = _windows_key(text)
        if key is not None:
            return key
    return tuple((0, int(part), "") if part.isdecimal() else (1, 0, part)
                 for part in re.split(r"(\d+)", text.lower()) if part)


def _windows_key(text: str) -> bytes | None:
    import ctypes
    make_key, signs_count, digits_are_numbers = 0x400, 0x1000, 0x8
    call = ctypes.windll.kernel32.LCMapStringEx
    call.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
                     ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    flags = make_key | signs_count | digits_are_numbers
    size = call("en-US", flags, text, -1, None, 0, None, None, 0)
    if not size:
        return None
    key = ctypes.create_string_buffer(size)
    call("en-US", flags, text, -1, key, size, None, None, 0)
    return key.raw
