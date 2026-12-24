"""Windows hides files whose path is longer than 260 characters, unless the path starts with \\\\?\\.

The library stores and shows normal paths. on_disk() is only for touching the file itself."""
from __future__ import annotations

import os
from pathlib import Path

PREFIX = "\\\\?\\"
LONG = 240  # a folder's own limit is 248


def on_disk(path, always: bool = False) -> str:
    """The path to open. Always: also for a short folder that may have long paths inside."""
    path = str(path)
    if os.name != "nt" or path.startswith(PREFIX) or (len(path) < LONG and not always):
        return path
    path = os.path.abspath(path)
    return PREFIX + "UNC" + path[1:] if path.startswith("\\\\") else PREFIX + path


def shown(path) -> str:
    """The normal path again, for the library and for people."""
    path = str(path)
    if path.startswith(PREFIX + "UNC\\"):
        return "\\" + path[len(PREFIX) + 3:]
    return path[len(PREFIX):] if path.startswith(PREFIX) else path
