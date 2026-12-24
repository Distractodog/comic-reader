"""Names and their order as in Cover with "Smart rename books and shelves" on.

Two steps, found by comparing Cover's tiles with the files: an underscore becomes a
space, and a first word that nearly all comics of a folder share is left out.
Folders keep their names.
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

SHARED = 0.9        # so many comics of a folder have the same first word
FEWEST = 8          # comics in a folder; in smaller ones Cover was not seen

_FIRST = re.compile(r"[^\s-]*[\s-]*")

all_paths = None                    # callable() -> the paths of all comics, set by the library
_shared: dict[str, str] | None = None       # folder -> the word that is left out


def forget() -> None:
    """Comics came or went."""
    global _shared
    _shared = None


def _plain(stem: str) -> str:
    return stem.replace("_", " ").strip()


def shared_word(stems: list[str]) -> str:
    if len(stems) < FEWEST:
        return ""
    word, times = Counter(_FIRST.match(_plain(s))[0] for s in stems).most_common(1)[0]
    return word if times >= SHARED * len(stems) else ""


def clean(path: str) -> str:
    """The name of a comic, without its ending."""
    global _shared
    if _shared is None:
        held = defaultdict(list)
        for other in all_paths() if all_paths else ():
            held[str(Path(other).parent)].append(Path(other).stem)
        _shared = {folder: word for folder, stems in held.items() if (word := shared_word(stems))}
    name, word = _plain(Path(path).stem), _shared.get(str(Path(path).parent), "")
    return name[len(word):] if word and len(name) > len(word) and _FIRST.match(name)[0] == word else name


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
