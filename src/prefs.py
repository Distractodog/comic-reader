"""Global user preferences, stored in QSettings (app-wide defaults).

These are the *base* defaults that sit beneath the per-comic / per-folder /
per-series ``ReadingSettings`` in the DB — those still win when present. Keys are
namespaced so everything lands in the one shared plist (see ``app_info``).

Typed getters/setters live here so every view reads and writes the same keys
with the same coercion (QSettings round-trips bools/ints as strings on some
platforms, so we coerce explicitly).
"""
from __future__ import annotations

from app_info import app_settings

# ----- keys -----
THEME = "appearance/theme"                  # 'dark' | 'light'
ANIMATIONS = "appearance/animations"        # bool — bookshelf<->reader fade
TILE_SIZE = "appearance/tile_size"          # 'small' | 'medium' | 'large'
SIDEBAR_EXPANDED = "appearance/sidebar_expanded"  # bool
SKIP_SINGLE_FOLDER = "appearance/skip_single_folder"  # bool — shelf with one folder opens straight to its comics

DEFAULT_FIT = "reading/fit_mode"            # 'actual' | 'width' | 'page'
DEFAULT_MODE = "reading/reading_mode"       # 'single' | 'webtoon'
DEFAULT_SPREAD = "reading/spread"           # bool
DEFAULT_ZOOM = "reading/zoom"               # float
DEFAULT_RTL = "reading/rtl"                 # bool — right-to-left (manga)
CLICK_NAV = "reading/click_nav"             # bool
PAGE_ANIM = "reading/page_animation"        # bool — page-slide on turn
PRELOAD = "reading/preload_count"           # int — pages to preload ahead
COVER_ALONE = "reading/first_page_is_cover"  # bool — two pages: the first stands alone
IMAGE_QUALITY = "reading/image_quality"     # 'fast' | 'balanced' | 'best'
IMAGE_BRIGHTNESS = "reading/brightness"     # float 0.1 to 1
IMAGE_NIGHT = "reading/night_filter"        # bool
WEBTOON_WIDTH = "reading/webtoon_width"     # int — webtoon page width %% (100/80/.../30)

PAGE_GROUND = "reading/page_background"     # 'white' | 'black'
SMART_LAYOUT = "reading/smart_layout"       # bool — wide pages stand alone in two-page mode
TRIM_BORDERS = "reading/trim_borders"       # bool — cut off empty page margins
STACK_PAGES = "reading/stack_pages"         # bool — two pages one above the other
KEEP_AWAKE = "reading/keep_awake"           # bool — the screen stays on
FOLDERS_FIRST = "library/folders_first"     # bool
SMART_NAMES = "library/smart_names"         # bool — only the important part of a name
AUTO_REFRESH = "library/auto_refresh"       # bool — look for new comics by itself
TRANSLATE_BAR = "library/translate_bar"     # bool — the bar below the library while something is translated
SHOW_HIDDEN = "library/show_hidden"         # bool
STORED_TITLES = "library/stored_titles"     # bool — names from inside the files, not the file names

EBOOK_FONT_PT = "ebook_font_pt"             # int (pre-existing key)
EBOOK_FONT_FAMILY = "ebook/font_family"     # str ('' = app default)

# ----- defaults -----
_DEFAULTS = {
    THEME: "dark",
    TRANSLATE_BAR: True,
    ANIMATIONS: True,
    TILE_SIZE: "medium",
    SIDEBAR_EXPANDED: False,
    SKIP_SINGLE_FOLDER: True,
    DEFAULT_FIT: "page",
    DEFAULT_MODE: "single",
    DEFAULT_SPREAD: True,
    DEFAULT_ZOOM: 1.0,
    DEFAULT_RTL: False,
    CLICK_NAV: True,
    PAGE_ANIM: False,
    PRELOAD: 5,
    WEBTOON_WIDTH: 100,
    COVER_ALONE: True,
    IMAGE_QUALITY: "best",
    IMAGE_BRIGHTNESS: 1.0,
    IMAGE_NIGHT: False,
    PAGE_GROUND: "black",
    SMART_LAYOUT: True,
    TRIM_BORDERS: False,
    STACK_PAGES: False,
    KEEP_AWAKE: False,
    FOLDERS_FIRST: False,
    SMART_NAMES: True,
    AUTO_REFRESH: True,
    SHOW_HIDDEN: False,
    STORED_TITLES: False,
    EBOOK_FONT_PT: 19,
    EBOOK_FONT_FAMILY: "",
}


def _coerce_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() in ("true", "1", "yes")
    return bool(val)


def get_str(key: str) -> str:
    return str(app_settings().value(key, _DEFAULTS[key]))


def get_bool(key: str) -> bool:
    return _coerce_bool(app_settings().value(key, _DEFAULTS[key]))


def get_int(key: str) -> int:
    try:
        return int(app_settings().value(key, _DEFAULTS[key]))
    except (TypeError, ValueError):
        return int(_DEFAULTS[key])


def get_float(key: str) -> float:
    try:
        return float(app_settings().value(key, _DEFAULTS[key]))
    except (TypeError, ValueError):
        return float(_DEFAULTS[key])


def set_value(key: str, value) -> None:
    app_settings().setValue(key, value)
