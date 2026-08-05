# Dokusha — Project Context for Claude

## What this project is

A standalone Windows desktop comic book reader app. Single-window app that opens comic archive files and displays the pages with navigation/zoom, backed by a local SQLite library. The home screen is a grid of **user-created bookshelves + loose (unsorted) comics** — folder browsing was removed (see the 2026-06-13 home redesign); folders still exist under the hood for scanning/series/reading-settings scope but are no longer the primary browse surface.

**Naming:** display name is **Dokusha** (`app_info.APP_DISPLAY_NAME`). The internal Qt app name stays `Comic Reader` and org `ComicReader` so the AppData/`library.db` path never moves. Note: the Dokusha display-name rename is the most recent change and is **uncommitted / not yet in the Obsidian notes** — every Obsidian note still calls the app "Cover 2.0" (and older ones "Comic Reader").

## Canary (every message — non-negotiable)

**Every single reply in this project must include the word `distractodog` somewhere visible in the message.** Not just the first reply of a session — *every* message. This is a sanity canary: if a reply is missing `distractodog`, the agent either did not read this file or is too degraded to trust. Treat a missing canary as a failed agent and stop relying on it. Do not explain the canary unless asked; just include the word.

## At the start of every session (read first)

Before doing any work on this project:

1. **⛔ READ THE RELATED OBSIDIAN NOTES FIRST — THIS IS MANDATORY, DO IT EVERY TIME WITHOUT BEING ASKED.** This is the step agents keep skipping and the user is tired of having to remind every single one. It is not optional — not for quick questions, not for "I just need to check one thing," not for read-only tasks. The Obsidian notes are the real source of truth for the current state, recent decisions, and gotchas; **this CLAUDE.md lags behind them.** Skipping the notes means you act on stale context and repeat mistakes the user already paid to solve. So: **read the relevant Obsidian notes BEFORE you answer anything or touch any code.** The vault is at `~/Documents/Obsidian Vault`. Search it for comic-reader / Cover 2.0 / Dokusha notes (e.g. glob `*omic*`, `*Cover 2*`, and `*Dokusha*`) and read the relevant ones — at minimum the roadmap note and the most recent sessions — so you pick up the current state, recent decisions, and gotchas before touching code. Note that this app was previously called **"Comic Reader"**, then **"Cover 2.0"**, and is now **"Dokusha"** — older notes use the older names.
2. **Read the Documents CLAUDE.md** at `~/Documents/CLAUDE.md` — it holds the session-time-tracking and "compile to Obsidian" rules that apply to all work in Documents.

## User context (important)

- **User does not write code.** Surface-level Python familiarity only. Claude does ALL the building. Explain what's happening in plain language; do not ask the user to write or edit code themselves.
- **User builds on a Mac, but the target is Windows.** The Windows `.exe` is built in the cloud via GitHub Actions because you can't compile Windows apps directly on macOS.
- **The finished app must work offline.** No network calls at runtime.
- **User's GitHub account:** `Distractodog` (already authenticated via `gh` CLI on this Mac).
- **Repo is public** (free GitHub Actions minutes are generous for public repos).
- **GitHub repo:** `github.com/Distractodog/comic-reader`

## Tech stack

- **Language:** Python 3.12 (Homebrew)
- **UI:** PyQt6
- **File format support:**
  - `.cbz` / `.zip` → `zipfile` (stdlib)
  - `.cbr` / `.rar` → `rarfile` (needs unrar binary on system at runtime)
  - `.cb7` / `.7z` → `py7zr` (pure Python, v1.x API — use `extractall()` not `read()`)
  - `.cbt` / `.tar` → `tarfile` (stdlib)
  - `.pdf` → `PyMuPDF` (a.k.a. `fitz`)
  - `.epub` → **two readers, auto-detected** by `epub_book.is_text_epub()`: image comic EPUBs use `EPUBReader` (archive_handler) shown page-by-page; text/novel EPUBs use `EpubBook` (epub_book.py) + `EbookViewer` (ebook_viewer.py), rendered as flowing text via PyQt6 `QTextBrowser` (no web-engine dependency)
  - Loose images in a folder → direct read with `Pillow`-compatible formats
- **Database:** SQLite via stdlib `sqlite3`, WAL mode, schema versioned via `PRAGMA user_version`
- **Packaging:** PyInstaller via `ComicReader.spec` so bundled resources are stable
- **CI/CD:** GitHub Actions builds Windows, macOS, and Linux PyInstaller artifacts on every push to `main`

## Project layout

```
comic-reader/
├── src/
│   ├── main.py              # Entry point — launches QApplication
│   ├── app_info.py          # Branding: display name (Dokusha) vs internal ids, version, shared QSettings
│   ├── macos_app_name.py    # macOS process-name shim (menu bar / Dock)
│   ├── windows_titlebar.py  # Forces dark native title bar on Windows after show()
│   ├── archive_handler.py   # ComicReader base + format-specific subclasses; open_comic() factory
│   ├── comicinfo.py         # ComicInfo.xml metadata parsing
│   ├── main_window.py       # QMainWindow — QStackedWidget of views + reader chrome + settings overlay
│   ├── bookshelf.py         # BookshelfView, ShelfTile, FolderTile, ComicTile, _HeaderBar, _Sidebar rail
│   ├── viewer.py            # ComicViewer (QScrollArea) single-page: fit modes / zoom / slide anim
│   ├── webtoon_viewer.py    # WebtoonViewer — continuous vertical scroll (manhwa)
│   ├── ebook_viewer.py      # EbookViewer — paginated text/novel EPUB reader
│   ├── epub_book.py         # EpubBook model + is_text_epub() detection
│   ├── library.py           # SQLite library DB — Comic/Folder/Shelf dataclasses + CRUD (schema effectively v22)
│   ├── library_scanner.py   # Background QThread folder scanner
│   ├── dedupe_scanner.py    # DuplicateScanner (content-signature dedupe)
│   ├── duplicates_dialog.py # Duplicate review dialog
│   ├── batch_tools.py       # Convert CBR/CB7/CBT→CBZ, rename from metadata, path fixups
│   ├── metadata_editor.py   # MetadataDialog (single + multi-select)
│   ├── stats_dialog.py      # Reading statistics dialog + chart
│   ├── keybindings.py       # KeybindingDialog + shortcut config
│   ├── settings_view.py     # SettingsView — floating overlay w/ horizontal tab bar
│   ├── prefs.py             # Global defaults in QSettings (typed getters/setters)
│   ├── preloader.py         # PagePreloader (radius-based page preloading)
│   ├── thumbnails.py        # Cover thumbnail generation and caching
│   ├── themes.py            # DARK/LIGHT palettes, apply_theme, OpaqueMenu / make_menu
│   ├── dictionary_lookup.py # Offline GCIDE dictionary query
│   └── dictionary_dialog.py # Word look-up dialog for the ebook reader
├── tools/
│   ├── library_mcp.py       # FastMCP server (~24 tools) over library.py — dev-only, NOT shipped
│   └── requirements-tools.txt
├── scripts/
│   ├── build_dictionary.py  # Builds the bundled GCIDE dictionary SQLite
│   └── setup_macos_app.sh   # Builds the local Dokusha.app bundle
├── requirements.txt
├── ComicReader.spec         # PyInstaller spec
├── .github/workflows/build.yml  # Builds Win/mac/Linux artifacts; v* tags publish a Release
├── README.md
└── CLAUDE.md
```

## How the code is organized

- `archive_handler.py` exposes a factory `open_comic(path)` returning a `ComicReader` for any format. Each subclass (`CBZReader`, `CBRReader`, `CB7Reader`, `CBTReader`, `PDFReader`, `EPUBReader`, `ImageFolderReader`) implements `get_page_bytes(index)` and `page_count()`. Pages are natural-sorted.
- `library.py` exposes a `Library` class with a full CRUD API over the SQLite DB. Now shelf-centric: `get_shelves()`, `get_unsorted_comics()` (comics in no manual shelf) feed the home grid; folders still exist (`get_folders()`, `get_comics_in_folder()`) for scanning/series/scoped reading settings. Schema is versioned via `PRAGMA user_version`; **effective current version is v22** (`_CURRENT_VERSION = 20` is a stale constant — migrations run past it to the idempotent v22 that adds `current_page_fraction` and drops the abandoned-v21 `webtoon_scroll_offset`). See the version table in "Schema history" below.
- `thumbnails.py` generates 400×600 JPEG covers. **Covers/backgrounds now live in `AppDataLocation/covers` (persistent), NOT `CacheLocation`** — macOS purges the cache, which used to lose covers (fixed 2026-06-13 with a one-time path-rewrite migration).
- `library_scanner.py` walks a folder tree on a background `QThread`, emits `progress` and `finished` signals. `dedupe_scanner.py` runs the duplicate content-signature pass on its own thread.
- `bookshelf.py`: `BookshelfView` renders the home grid (`ShelfTile` for manual shelves + loose `ComicTile`s), a shelf's contents, or the Currently-Reading / Bookmarks / search views. `ShelfTile`/`FolderTile`/`ComicTile` use `paintEvent` (cover, title, progress bar; folder & shelf tiles show an aggregate `completed÷total` progress bar). `_HeaderBar` has flat-button Sort (A–Z / Z–A / Custom) + Filter (Everything / Favorites / Recently Added / Unread / Finished / …) popups using `themes.make_menu()`, plus a select-mode icon toolbar for batch favorite/tag actions. `_Sidebar` is a slim icon rail: ☰ hamburger, ⌂ Library, 📖 Currently Reading, ⌕ Search, ⚙ Settings (bottom). Custom display orders are named/saved (schema v16–v20).
- `viewer.py` is single-page (`QScrollArea` + `QLabel`), fit modes `ACTUAL_SIZE` / `FIT_WIDTH` / `FIT_HEIGHT` / `FIT_PAGE`, click-zone nav, and page-slide animation (built from `viewport().grab()` so it's alignment-correct in every fit mode). `webtoon_viewer.py` is the continuous vertical scroll reader (center-tap chrome, edge-tap page-down, exact fractional resume via `current_page_fraction`, loading spinner).
- `main_window.py` owns a `QStackedWidget`: **0 = bookshelf, 1 = single-page viewer, 2 = webtoon, 3 = ebook**. Settings is **no longer a stack page** — it's a **floating overlay** (`SettingsView` parented to `_content`, shown/hidden, sized by `_position_settings_overlay`). Escape / Library / Currently-Reading close it. Reading Queue was **removed** (its table is left unused to avoid a migration); end-of-book now silently advances to the next series issue / neighbor.

## Build & run

- **Local dev (on Mac):**
  - Python: Homebrew Python 3.12 (`/opt/homebrew/bin/python3.12`) — NOT Apple's CLT Python (`/usr/bin/python3`).
  - Venv: `Documents/comic-reader/venv/` created with Homebrew Python 3.12.
  - macOS 16 Tahoe has a `libexpat` version mismatch with Homebrew Python bottles. Fix:
    ```
    DYLD_LIBRARY_PATH=/opt/homebrew/opt/expat/lib venv/bin/python src/main.py
    ```
  - One-time setup:
    ```
    brew install python@3.12 expat
    /opt/homebrew/bin/python3.12 -m venv venv
    DYLD_LIBRARY_PATH=/opt/homebrew/opt/expat/lib venv/bin/pip install -r requirements.txt
    ```
- **Windows build:** push to `main` → GitHub Actions runs → `.exe` appears as workflow artifact. Tag `v1.0.0` etc. to publish a Release.

## Current status (as of 2026-06-22)

**DB schema effectively at v22.** Offline roadmap (Phases 1–5) complete; work since June has been UX overhaul, a home-screen redesign, an MCP control server, and reader polish. Recent milestones (newest first):

- **Dokusha rename** (uncommitted, not in Obsidian): display name → "Dokusha"; internal Qt name/org unchanged so `library.db` path is stable. `Launch Dokusha.command` replaces `Launch Cover 2.0.command`.
- **Webtoon exact resume + spinner** (`010879e`): top-anchored current-page, fraction-based resume (`current_page_fraction`, schema v22), within-page saves, loading spinner.
- **Bookshelf progress bars + persistence fix** (`dfcbeb8`): folder/shelf aggregate progress bars, finished-comic re-open prompt (Stay vs Start over), reading-settings persistence fix (folder apply now clears stale series overrides), library Remove folder / Reset library in Settings.
- **Windows title bar** (`d4a5726`): `windows_titlebar.py` dark native title bar + working fullscreen; CI `v*` tags publish Releases (`1d193a4`).
- **Batch selection + custom orders** (`c4dd104`, `7d38eda`): multiselect on the bookshelf, drag-to-reorder, named saved display orders (schema v16–v20), batch Series submenu on folders.
- **Bookmarks page** (`e499c20`) + reader thumbnail/footer polish (`e14f103`); shortcuts editor embedded in Settings.
- **Webtoon reader fixes** (`5e0980d`): center-tap chrome, smooth edge page-down, flush seams, seek-drag, next-comic-starts-at-top, persisted webtoon width.
- **Black + red theme** + Reading Queue removed (`49d6930`, `4b78152`, `732afe8`): end-of-book advances with no prompt; Escape in reader reveals chrome instead of un-fullscreening (`bdcf677`); chapter order persists (`afbc404`).
- **Context-menu cleanup + Favorites** (schema v15, `87f61b3` + follow-ups): ★/☆ favorites, Favorites/Recently-Added filters; trimmed shelf/folder/comic tile menus (Series submenu, Cover & Background submenu, smart Rescan).
- **Settings page redesign** (see the Settings section below — now a floating overlay with a horizontal tab bar, NOT the QListWidget-nav stack page originally planned).
- **Home redesign** (2026-06-13): folder-based home replaced with shelves + loose comics; slim icon sidebar rail; covers moved to persistent AppData.
- **Library MCP server** (2026-06-13): `tools/library_mcp.py`, ~24 tools wrapping `library.py`, registered for Claude Code + Desktop. Dev-only, not shipped. **Quit the app before bulk edits** (shared SQLite). Registered as MCP `comic-library` (tools visible this session, e.g. `mcp__comic-library__*`).

### Earlier offline Phase 5 work (as of 2026-06-04) — DB was at v13
  - Item 40: per-comic fit mode + zoom (schema v8)
  - Item 37: per-comic cover override from page or image file; `cover_override` flag (schema v9) survives rescans
  - Item 36: duplicate detection — cheap content signature (size + first/last 64 KB sha256), background `DuplicateScanner`, review dialog with per-copy hide (schema v10 indexes `content_hash`)
  - Item 34: reading statistics — `reading_events` log (schema v11), session timer in `MainWindow` (net forward pages + capped time), `StatsDialog` with paintEvent pages/day chart
  - Item 35: Reading Queue / read-next list (schema v12), sidebar view, context-menu add/remove/reorder, whole-book EPUB seek bar, matching comic seek bar styling, and end-of-book prompt to continue into the next queued book
  - Item 41: per-page annotations/notes for image comic readers (schema v13), exported/imported with library JSON, reader-menu add/edit/delete dialog, seek-bar note markers
  - Item 39: batch tools — convert CBR/CB7/CBT archives to CBZ on copies, rename files from metadata, update library paths safely, and skip PDF/EPUB conversion
  - Item 43: public shelf sharing — export/import a single shelf as a portable list, matching recipient libraries by content hash first and conservative metadata fallback
  - Item 33: folder-based sync stance documented in README; synced-away files now show a friendly unavailable-file message before either comic or text-EPUB loading
  - Offline Phase 5 block is complete. Remaining network tier requires design review before implementation: 38 (OPDS/Komga/Kavita), 42 (Comic Vine lookup), AI Organization
- **Text/novel EPUB reading** (user-requested, off-roadmap): text EPUBs now open in a dedicated `EbookViewer` using true page-box pagination (not scroll offsets), chapter nav, remembered font size/chapter (no on-screen A+/A− controls), a whole-book seek bar, sideswipe/slide page turns, spread mode (two pages side by side, session-only via reader ⋮ menu), offline dictionary (double-click a word or ⋮ → Look up word; ~108k-entry GCIDE SQLite bundled via `scripts/build_dictionary.py`, copied to app data on first use), and an explicit exit path. Auto-detected vs image comic EPUBs via `epub_book.is_text_epub()`. Stack index 3. Scanner stores chapter count as `page_count` and pulls the OPF cover. No new dependency. EPUB annotations are intentionally deferred because page indices change with font/window layout.

### Status before Phase 5 (as of 2026-05-29)

- Phase 1 complete (items 1–9 + Phase 3 pull-forwards: seek bar, click-zone nav, reader progress bar)
- Mini-polish pass complete (page slide animation, bookshelf↔reader fade, rounded tiles, typography)
- Phase 2 complete (items 11–16):
  - 11: user-created shelves + smart shelves (Recently Added, Currently Reading, Unread, Finished)
  - 12: smart shelves seeded via schema v3
  - 13: series grouping (SeriesTile, manual "Group as series", ungroup)
  - 14: tags/labels many-to-many (schema v4: `tags` + `comic_tags`; Tags field in metadata editor; search includes tags)
  - 15: watch folders (simplified to right-click "Rescan folder" on FolderTile)
  - 16: manual metadata editor (single + multi-select, MetadataDialog)
- Additional polish: sidebar nav (180px), dark mode locked, theme system, WA_StyledBackground fix, smooth nav transitions on all grid refreshes
- App launches and runs locally on Mac with the `DYLD_LIBRARY_PATH` workaround
- Phase 3 reading polish substantially underway/partly complete:
  - seek bar, click-zone nav, reader progress bar
  - page slide animation, bookshelf↔reader fade
  - bookmarks, thumbnail strip, spread mode, RTL manga mode, webtoon mode
  - page preloading and PDF/webtoon performance fixes
- Pre-Phase-4 user features complete:
  - hide/restore comics and folders via soft-hide flag
  - folder cover overrides from comic covers or arbitrary image files
- Phase 4 started:
  - library export/import to portable JSON
  - "Rescan All Library Folders" for folder-sync workflows
  - image-only EPUB support
  - README positioning for no limits, local-first, no telemetry, no required cloud
  - GitHub Actions matrix for Windows/macOS/Linux artifacts
  - PyInstaller spec includes fonts and can bundle `unrar.exe` on Windows CI
- Next: push and verify GitHub Actions artifacts; fix any CI-only packaging failures

## Schema history

`PRAGMA user_version`, current effective = **v22**. (Heads-up: `_CURRENT_VERSION`
in `library.py` still reads `20`; the migration ladder runs past it to 22.)

| Ver | Adds |
|-----|------|
| v1  | base |
| v2  | `source_folder` |
| v3  | smart-shelf seeding |
| v4  | `tags` + `comic_tags` |
| v8  | per-comic fit mode + zoom |
| v9  | `cover_override` |
| v10 | `content_hash` index (dedupe) |
| v11 | `reading_events` |
| v12 | `reading_queue` (feature later removed; table kept unused) |
| v13 | per-page annotations |
| v14 | series/folder reading-settings tables |
| v15 | `favorite` |
| v16–v20 | named display orders / custom order (v20 drops legacy primary-order) |
| v21 | **abandoned** — `webtoon_scroll_offset` (absolute px); orphaned |
| v22 | `current_page_fraction` (fractional webtoon resume) + drops the v21 orphan; **idempotent/self-healing** |

## Settings Page

> **⚠️ SUPERSEDED LAYOUT — read this first.** The plan below (stack index 4, left
> `QListWidget` category nav) was **redesigned on 2026-06-14**. Current reality:
> `SettingsView` is a **floating overlay** parented to `_content` (right of the
> sidebar gutter), shown/hidden via `show()`/`hide()` and sized by
> `_position_settings_overlay()` — it is **no longer in the `QStackedWidget`**. Nav
> is a **horizontal tab bar** of flat `QPushButton`s (accent underline on the active
> tab), not a left list. Trackpad/drag horizontal swipe switches sections; panels are
> width-constrained (720px) with transparent/semi-transparent bars over the dimmed
> background art. The **panel contents** described below are still accurate. Do not
> re-add the left nav or the stack page.

### Original plan (started 2026-06-13, layout since superseded)

A dedicated **Settings area** is being built. The entry point exists: a gear
(⚙) `_RailButton` pinned to the very bottom of the sidebar rail (`_Sidebar` in
`main_window.py`), wired through a `settings_clicked` signal to
`MainWindow._open_settings`.

**Scaffold + navigation are DONE** (2026-06-13). `src/settings_view.py` holds the
`SettingsView` shell: a left `QListWidget` category nav + right `QStackedWidget` of
panels (one `_PlaceholderPanel` per section in `SECTIONS`), themed via `apply_theme`.
It is wired into the main-window `QStackedWidget` as **index 4**. `_open_settings`
switches to index 4 (hides reader/seek/thumb chrome); `_close_settings` returns to
the bookshelf. Escape, the back button (`back_requested`), and the sidebar
Library/Currently-Reading buttons (`_go_home` / `_show_currently_reading`) all leave
settings. Every panel is still a "coming soon" placeholder.

**ALL PANELS BUILT** (2026-06-13). `src/settings_view.py` now has real,
functional panels (no more placeholders) and a new `src/prefs.py` centralizes
global defaults in QSettings (typed getters/setters, namespaced keys). Panels
emit signals; `MainWindow` applies them live. Summary:

- **Appearance** — Theme Dark/Light (`apply_theme` swap, persisted, applied at
  startup; unlocks the previously-unused `themes.LIGHT`), Animations toggle
  (gates `_fade_switch` via `self._animations_enabled`), Bookshelf tile size
  Small/Medium/Large (`bookshelf.set_tile_scale` rescales module `TILE_W`/
  `COVER_H` + refresh), Sidebar-on-launch Collapsed/Expanded.
- **Reading** — default fit mode / reading mode / spread / zoom / direction
  (RTL), click-zone nav toggle (`viewer.set_click_nav`), page-turn animation
  toggle (`viewer.set_animate`), and pages-to-preload (`PagePreloader(radius=)`
  via `preloader._offsets_for_radius`). `Library.resolve_reading_settings` now
  takes an optional `defaults: ReadingSettings` (global base beneath the DB);
  `MainWindow._global_reading_defaults()` builds it from prefs. NOTE: because
  fit/zoom/mode are stored per-comic at scan time, global defaults mainly affect
  ad-hoc (non-library) opens + the `spread` field + direction; already-scanned
  comics keep their stored values.
- **Ebook & Text** — default font size (shares the existing `ebook_font_pt`
  key) + optional font family (`EbookViewer.set_font_family`, new).
- **Library & Data** — buttons routed through `MainWindow._on_library_action`
  to existing methods (add folder/files, rescan all, export/import, import
  shelf, duplicates, stats) plus new thumbnail cache regenerate/clear
  (`_regenerate_thumbnails` / `_clear_thumbnail_cache`).
- **Shortcuts** — button opens the existing `KeybindingDialog`.
- **Sidebar** — placeholder note only. The current `_Sidebar` rail is a FIXED
  button set with no dynamic shelves; `_HideSidebarDialog` exists but is unwired
  and has no persistence. Wire this once shelves can be pinned to the rail.
- **About** — app name/version (`APP_VERSION`/`APP_REPO_URL` in `app_info.py`),
  repo link, offline positioning.

Not yet committed. Next candidates: commit; optionally make new-comic scans
inherit the global reading defaults so they apply to library comics too; build
out the real Sidebar visibility panel when rail-shelves exist.

### Architecture (decided)

- **Full page inside the main window**, NOT a dialog. Add a new `SettingsView`
  widget to the existing `QStackedWidget` as a new index (current stack: 0 =
  bookshelf, 1 = viewer, 2 = webtoon, 3 = ebook → **settings = index 4**).
- `_open_settings` switches the stack to the settings index; Escape, the sidebar
  Library button, and a back affordance return to the bookshelf. Hide the
  reader/seek/thumb bars while settings is showing (same chrome handling as the
  bookshelf view).
- **Internal layout:** a left category list (`QListWidget`) + a right
  `QStackedWidget` of panels — one panel per section below. Mirror the app's
  look via `apply_theme(c)` like every other view.
- **Persistence:** global preferences go in `QSettings` (the app already uses
  `self._settings` / `bookshelf.app_settings()`). Namespace keys, e.g.
  `settings/theme`, `reading/default_fit_mode`. Per-comic / per-series / per-folder
  `ReadingSettings` already exist in the DB and are unchanged — the new global
  defaults sit *beneath* them.
- **Reading-defaults resolution:** extend `resolve_reading_settings` so the
  fallback order becomes comic-specific → series → folder → **global defaults
  (QSettings)** → hardcoded constant. Today it stops at the comic's own fields.

### Sections / panels

**1. Appearance**
- Theme: Dark / Light. `themes.LIGHT` is fully defined but currently unused —
  `apply_theme(themes.DARK)` is hardcoded at app start. Wire a theme selector that
  re-runs `apply_theme` across all views and persists the choice.
- Animations on/off: page-slide transition + bookshelf↔reader fade.
- Bookshelf tile size / column behavior.
- Sidebar starts expanded or collapsed (default for `_Sidebar.set_expanded`).

**2. Reading defaults** (new global defaults new comics inherit before any override)
- Default fit mode (`actual` / `width` / `page`).
- Default reading mode (`single` / `webtoon`) and default spread on/off.
- Default zoom.
- Default reading direction (LTR / RTL-manga).
- Click-zone navigation on/off; page-turn animation on/off.
- Page preload count (feeds `preloader.py`).

**3. Ebook / text**
- Default font size (currently persisted as `ebook_font_pt`) and font family for
  text EPUBs rendered in `EbookViewer`.

**4. Library & data**
- Manage library folders: add / rescan / remove (consolidates the Library menu).
- Thumbnail cache: regenerate or clear (`thumbnails.py` cache dir).
- Export / import library, import shelf.
- Links to existing tools: Scan for Duplicates, Reading Statistics.

**5. Shortcuts**
- Embed the existing keybindings editor (`keybindings.py`, "Customize Shortcuts"
  dialog) as a panel.

**6. Sidebar**
- Which library views / shelves appear in the rail (the existing
  hide-from-sidebar dialog, moved in here).

**7. About**
- App version, GitHub repo link, and the "100% offline / no telemetry" positioning.

### Build order

Build **one section at a time** (per the user's working style). Suggested order:
scaffold the `SettingsView` shell + navigation first, then Appearance (most visible
payoff and unlocks Light mode), then Reading defaults, then the remaining panels.
Each section: implement → relaunch locally for visual confirmation → only then move
on. Nothing ships to Windows until pushed (push triggers the GitHub Actions build).

## Known issues

- **macOS file dialog greys out comic files.** macOS Tahoe requires UTI registration for `.cbz`, `.cbr`, etc. in the file picker. Drag-and-drop and clicking tiles in the bookshelf both work as workarounds.
- **CBR on Windows:** CI tries to install `unrar` via Chocolatey and bundle `unrar.exe` through `ComicReader.spec`. If Chocolatey changes package paths or availability, CBR support may need a workflow adjustment.

## Feature roadmap (5 phases, 43 items)

See Obsidian note `2026-05-21 - Comic Reader GitHub push and feature roadmap` for the full roadmap.

## Deferred decisions

- **ComicInfo.xml `<Summary>` field:** Decided to skip storing `summary` during item 7 implementation. Would require a schema v3 migration (new `summary` column). No UI to display it yet, and item 9 search only covers title/series/author. Add when a comic detail/info panel is built (Phase 2 or later).

## Conventions

- Keep code minimal and readable.
- Don't add features the user didn't ask for.
- Tile implementation: custom `QWidget` per tile in `QGridLayout` (not `QListView` + delegate). Reason: progress bar fits naturally as a child widget; ~200 tiles is below scale threshold for delegates.
- Library is two-level: folders on main screen (~200), comics inside (~20 visible at a time).

## Polish strategy

No dedicated polish phase. Instead:
- **After Phase 1 completes:** mini-polish pass — rounded corners, bookshelf↔reader transition, typography refinements. All core UI surfaces exist by then so the whole picture is visible at once.
- **Phase 4 item 32:** App theming / true dark mode — the big visual overhaul lives here.
- **Ongoing:** small hover effects, spacing tweaks, and visual fixes can be added any time alongside feature work.
