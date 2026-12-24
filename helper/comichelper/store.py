"""Keeps what was read in each comic, its tags, and the person's own decisions, all in one file."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time

from .pages import ONLINE_ONLY, PICTURES
from .tidy import long

VERSION = 1          # raise it when TABLES changes, and bring older files up to date in _open
TABLES = (
    'CREATE TABLE comic (key TEXT PRIMARY KEY, title TEXT, seen TEXT, checked TEXT)',      # checked: tag names looked for; empty until tagged
    'CREATE TABLE page (key TEXT, n INTEGER, text TEXT, PRIMARY KEY (key, n))',
    'CREATE TABLE found (key TEXT, name TEXT, sure REAL, why TEXT, page INTEGER, PRIMARY KEY (key, name))',
    'CREATE TABLE hand (turn INTEGER PRIMARY KEY, key TEXT, name TEXT, yes INTEGER, UNIQUE (key, name))',      # the highest turn is the latest decision
    'CREATE TABLE file (path TEXT PRIMARY KEY, stamp TEXT, key TEXT)',
)
PART = 65536


def _plain(error):
    code = (getattr(error, 'sqlite_errorcode', None) or 0) & 0xff
    if code == sqlite3.SQLITE_FULL:
        return 'The disk is full'
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
        return 'The saved reading is damaged, close Comic Helper and open it again'
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return 'The saved reading is in use by another program'
    return f'The saved reading could not be used ({error})'


def _pictures(folder):
    with os.scandir(folder) as entries:
        return sorted((e for e in entries if e.name.lower().endswith(PICTURES) and not e.name.startswith('.') and e.is_file()), key=lambda e: e.name)


def online(path):
    """True when OneDrive holds some of the comic and opening it would download it."""
    path = long(path)
    files = [e.stat() for e in _pictures(path)] if path.is_dir() else [path.stat()]
    return any(getattr(s, 'st_file_attributes', 0) & ONLINE_ONLY for s in files)


def _sample(file, size, into):
    """The start, middle and end. The end of a zip lists every page with its checksum, so zips that begin alike still differ."""
    with open(file, 'rb') as f:
        for at in sorted({0, max(0, (size - PART) // 2), max(0, size - PART)}):
            f.seek(at)
            into.update(f.read(PART))


def _fingerprint(path, info):
    if online(path):
        raise ValueError('This comic is only in OneDrive, right-click it and choose "Always keep on this device" first')
    into = hashlib.blake2b(digest_size=16)
    if not stat.S_ISDIR(info.st_mode):
        into.update(b'%d ' % info.st_size)
        _sample(path, info.st_size, into)
        return into.hexdigest()
    files = [(e.name, e.stat().st_size) for e in _pictures(path)]
    if not files:
        raise ValueError('There are no pictures in this folder')
    into.update(json.dumps(files).encode())
    for name, size in (files[0], files[len(files) // 2], files[-1]):
        _sample(path / name, size, into)
    return into.hexdigest()


def _combine(found, hand, find):
    """One entry per tag as the list stands now. found: (name, sure, why, page). hand: (name, yes), oldest first."""
    decided = {}
    for name, yes in hand:
        if tag := find(name):
            decided[tag] = yes
    tags = {}
    for name, sure, why, page in found:
        tag = find(name)
        if tag and decided.get(tag) != 0 and (tag not in tags or sure > tags[tag]['sure']):
            tags[tag] = {'name': tag, 'sure': sure, 'why': why, 'page': page, 'hand': False}
    for tag, yes in decided.items():
        if yes:
            tags[tag] = {'why': '', 'page': None, **tags.get(tag, {}), 'name': tag, 'sure': 1.0, 'hand': True}
    return sorted(tags.values(), key=lambda t: (-t['sure'], t['name']))


def _finder(taglist):
    """taglist.find, asked once per name."""
    known = {}

    def find(name):
        if name not in known:
            tag = taglist.find(name)
            known[name] = tag and tag.name
        return known[name]
    return find


class Store:
    def __init__(self, file):
        self.file = Path(file)
        self.problem = ''          # plain words for the person when a damaged file had to be set aside
        self.lock = threading.RLock()      # one connection, one user at a time: nothing in here can find the file locked
        self.file.parent.mkdir(parents=True, exist_ok=True)
        try:
            damaged = not self._open()
        except sqlite3.Error as error:
            if (getattr(error, 'sqlite_errorcode', None) or 0) & 0xff not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):      # busy or not allowed is not damage
                raise ValueError(_plain(error)) from error
            damaged = True
        if damaged:
            self.close()
            self._set_aside()
            self._open()
        self.files, self.stamps, self.fresh = {}, defaultdict(set), {}
        for path, stamp, key in self._rows('SELECT path, stamp, key FROM file'):
            self.files[path] = stamp, key
            self.stamps[stamp].add(key)

    def _open(self):
        """False when the file is damaged."""
        self.db = sqlite3.connect(self.file, timeout=30, isolation_level=None, check_same_thread=False)
        self.db.execute('PRAGMA synchronous = FULL')       # what is saved survives the power going out
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version > VERSION:
            self.close()
            raise ValueError('The saved reading was made by a newer Comic Helper, update Comic Helper to use it')
        if self.db.execute('PRAGMA quick_check(1)').fetchone()[0] != 'ok':
            return False
        if not version:
            with self._write() as db:
                for table in TABLES:
                    db.execute(table)
                db.execute(f'PRAGMA user_version = {VERSION}')
        return True

    def _set_aside(self):
        aside = self.file.with_name(f'{self.file.stem} damaged {time.strftime("%Y-%m-%d %H%M%S")}{self.file.suffix}')
        try:
            os.rename(self.file, aside)
            journal = Path(f'{self.file}-journal')
            if journal.exists():
                os.rename(journal, f'{aside}-journal')
        except OSError as error:
            raise ValueError('The saved reading is damaged and could not be set aside, restart the laptop and try again') from error
        self.problem = f'The saved reading was damaged. It was kept as "{aside.name}" and a new one was started'

    def close(self):
        with self.lock:
            self.db.close()

    @contextmanager
    def _write(self):
        """All of it is saved, or none of it."""
        with self.lock:
            try:
                self.db.execute('BEGIN IMMEDIATE')
                yield self.db
                self.db.execute('COMMIT')
            except BaseException as error:
                if self.db.in_transaction:
                    self.db.execute('ROLLBACK')
                if isinstance(error, sqlite3.Error):
                    raise ValueError(_plain(error)) from error
                raise

    def _rows(self, sql, args=()):
        with self.lock:
            try:
                return self.db.execute(sql, args).fetchall()
            except sqlite3.Error as error:
                raise ValueError(_plain(error)) from error

    # which comic is it

    def _remembered(self, path):
        """(key or None, stamp, stat). The stamp tells whether the file changed."""
        info = long(path).stat()
        folder = stat.S_ISDIR(info.st_mode)
        identity = f'{info.st_dev} {info.st_ino}'
        stamp = f'folder {identity} {info.st_mtime_ns}' if folder else f'{identity} {info.st_size} {info.st_mtime_ns}'
        old = self.files.get(str(path))
        if old and old[0] == stamp:
            return old[1], stamp, info
        # File identity distinguishes a real rename from an unrelated file with
        # the same size and coarse timestamp on Windows.
        same = self.stamps.get(stamp, ())
        if len(same) == 1:
            key = next(iter(same))
            self._remember(path, stamp, key)
            return key, stamp, info
        return None, stamp, info

    def _remember(self, path, stamp, key):
        self.files[str(path)] = self.fresh[str(path)] = stamp, key
        self.stamps[stamp].add(key)

    def flush(self):
        """Write down newly met files together, as one write each would be slow. Losing them only costs looking again."""
        if self.fresh:
            fresh, self.fresh = self.fresh, {}
            with self._write() as db:
                db.executemany('REPLACE INTO file VALUES (?, ?, ?)', [(path, *rest) for path, rest in list(fresh.items())])

    def key(self, path):
        try:
            key, stamp, info = self._remembered(path)
            if not key:
                key = _fingerprint(long(path), info)
                self._remember(path, stamp, key)
        except OSError as error:
            raise ValueError('This comic could not be opened, it may have been moved or deleted') from error
        if len(self.fresh) >= 200:
            self.flush()
        return key

    def known(self, items, taglist):
        """{path: (status, tag names surest first)} for a whole library at once. Opens no comics: one never met before is ('', ())."""
        find = _finder(taglist)
        keys = {}
        for item in items:
            try:
                keys[item.path] = self._remembered(item.path)[0]
            except OSError:
                keys[item.path] = None
        try:
            self.flush()
        except ValueError:
            pass                   # a full disk must not hide the library
        found, hand = defaultdict(list), defaultdict(list)
        with self.lock:
            status = dict(self._rows("SELECT key, CASE WHEN checked IS NULL THEN 'read' ELSE 'tagged' END FROM comic"))
            for key, *row in self._rows('SELECT key, name, sure, why, page FROM found'):
                found[key].append(row)
            for key, *row in self._rows('SELECT key, name, yes FROM hand ORDER BY turn'):
                hand[key].append(row)
        return {path: (status.get(key, ''), tuple(t['name'] for t in _combine(found.get(key, ()), hand.get(key, ()), find)))
                for path, key in keys.items()}

    # what was read

    def save(self, key, title, pages, seen):
        """Text of every page and the picture tags. Tags found earlier stay on show until the comic is tagged again."""
        if not pages:
            raise ValueError('No pages were read')
        with self._write() as db:
            db.execute('REPLACE INTO comic VALUES (?, ?, ?, NULL)', (key, title, json.dumps(seen, ensure_ascii=False)))
            db.execute('DELETE FROM page WHERE key = ?', (key,))
            db.executemany('INSERT INTO page VALUES (?, ?, ?)', [(key, n, text) for n, text in enumerate(pages, 1)])
        self.flush()               # after a crash the list must still know which file this was

    def text(self, key):
        return [text for text, in self._rows('SELECT text FROM page WHERE key = ? ORDER BY n', (key,))] or None

    def seen(self, key):
        rows = self._rows('SELECT seen FROM comic WHERE key = ?', (key,))
        return json.loads(rows[0][0]) if rows else {}

    def status(self, key):
        rows = self._rows('SELECT checked FROM comic WHERE key = ?', (key,))
        return '' if not rows else 'read' if rows[0][0] is None else 'tagged'

    def find_text(self, word, keys=None):
        """Each page with the word or phrase on it, and the first line that has it. Whole words, plurals too."""
        parts = re.findall(r'\w+', word)
        if not parts:
            return []
        edge = [r'(?<!\w)' if parts[0][0] < '\u3000' else '', r"(?:e?s)?(?!\w)" if parts[-1][-1] < '\u3000' else '']      # Japanese has no gaps between words
        exact = re.compile(edge[0] + r'\W+'.join(map(re.escape, parts)) + edge[1], re.I)
        like = '%' + '%'.join(re.sub(r'[^\x00-\x7f]', '_', p) for p in parts) + '%'      # LIKE only knows that A is a, not that É is é
        sql, args = 'SELECT key, n, text FROM page WHERE text LIKE ?', [like]
        if keys is not None:
            sql, args = sql + ' AND key IN (SELECT value FROM json_each(?))', [like, json.dumps(list(keys))]
        found = []
        for key, page, text in self._rows(sql + ' ORDER BY key, n', args):
            if line := next((line for line in text.splitlines() if exact.search(line)), None):
                found.append({'key': key, 'page': page, 'line': line})
        return found

    # tags

    def set_tags(self, key, found, checked=(), add=False):
        """Replace the machine's tags. checked: every tag name that was looked for. add: keep the earlier ones, these were new tags only."""
        rows = {t['name']: (key, t['name'], t['sure'], t.get('why', ''), t.get('page')) for t in sorted(found, key=lambda t: t['sure'])}
        with self._write() as db:
            if add:
                checked = set(checked) | (self.checked(key) or set())
            else:
                db.execute('DELETE FROM found WHERE key = ?', (key,))
            db.executemany('REPLACE INTO found VALUES (?, ?, ?, ?, ?)', rows.values())
            db.execute('UPDATE comic SET checked = ? WHERE key = ?', (json.dumps(sorted(checked), ensure_ascii=False), key))

    def checked(self, key):
        """Tag names this comic was checked against, as they were called then. None when it is not tagged yet."""
        rows = self._rows('SELECT checked FROM comic WHERE key = ?', (key,))
        return set(json.loads(rows[0][0])) if rows and rows[0][0] is not None else None

    def tag_again(self, keys):
        """Mark comics as read but not tagged. Their present tags stay on show until then."""
        with self._write() as db:
            db.executemany('UPDATE comic SET checked = NULL WHERE key = ?', [(key,) for key in keys])

    def hand(self, key, name, yes):
        """True: added by hand. False: marked wrong. None: forget the decision, also one made under an older name of the tag."""
        with self._write() as db:
            db.execute('REPLACE INTO hand (key, name, yes) VALUES (?, ?, ?)', (key, name, yes))

    def tags(self, key, taglist):
        return _combine(self._rows('SELECT name, sure, why, page FROM found WHERE key = ?', (key,)),
                        self._rows('SELECT name, yes FROM hand WHERE key = ? ORDER BY turn', (key,)), _finder(taglist))

    def backup(self, to):
        """A complete copy in one file, also while comics are being read."""
        to = Path(to)
        if to.resolve() == self.file.resolve():
            raise ValueError('Choose another place for the copy')
        part = to.with_name(to.name + '.part')
        try:
            to.parent.mkdir(parents=True, exist_ok=True)
            part.unlink(missing_ok=True)
            copy = sqlite3.connect(part)
            try:
                with self.lock:
                    self.db.backup(copy)
            finally:
                copy.close()
            os.replace(part, to)
        except (OSError, sqlite3.Error) as error:
            part.unlink(missing_ok=True)
            raise ValueError('The copy could not be made, check that there is enough free space') from error
