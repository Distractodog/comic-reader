"""Finds comics by author, length, words or folder, and copies the chosen ones into a new folder. Originals are only read."""
import os
from pathlib import Path
import re
import shutil
import threading

from . import library as lib, search, tidy
from .search import authors, words      # noqa: F401  used by the rest of the program

HOME = 'Comic collections'      # every new folder goes in here, so Cover needs only this one added


def split_folders(text, library):
    """Folder names typed with commas between them. A name may hold a comma itself."""
    found = []
    for name in sorted({n for t in library for n in (t['where'], *Path(t['where']).parts) if ',' in n}, key=len, reverse=True):
        if name.casefold() in text.casefold():
            found.append(name)
            text = re.sub(re.escape(name), ',', text, flags=re.I)
    return found + [part.strip() for part in text.split(',') if part.strip()]


def form(request):
    """The boxes on the "Make a folder" form. What has no box of its own is in "also", which find() takes back as it is."""
    boxes = {'authors': [], 'folder': [], 'title': '', 'low': None, 'high': None, 'name': request.name, 'also': []}
    for part in request.parts:
        if part.want and part.kind in ('author', 'folder'):
            boxes['authors' if part.kind == 'author' else 'folder'] += part.value
        elif part.want and part.kind == 'title' and len(part.value) == 1 and not boxes['title']:
            boxes['title'] = part.value[0]
        elif part.want and part.kind == 'pages':
            boxes['low'], boxes['high'] = part.value
        else:
            boxes['also'].append({'id': part.id, 'text': part.text, 'kind': part.kind, 'value': list(part.value), 'want': part.want, 'say': part.say})
    return {**boxes, 'folder': ', '.join(boxes['folder'])}


def find(library, asked):
    """Return (items that fit, authors with no comics, comics left out because their length is unknown)."""
    shelf = search.Shelf(library)
    parts = [search.Part(p['kind'], tuple(p['value']), p.get('want', True), p.get('say', '')) for p in asked.get('also') or []]
    people = [a for a in asked.get('authors') or [] if search.words(a)]
    parts += [search.Part('author', (a,)) for a in people]
    for name in split_folders(asked.get('folder') or '', library):
        typed = search.fold(name)                       # half a name will do when no folder has all of it
        parts += [search.Part('folder', (f,)) for f in ([name] if typed in shelf.folders else [v for k, v in shelf.folders.items() if typed and k.startswith(typed + ' ')] or [name])]
    if search.words(asked.get('title')):
        parts.append(search.Part('typed', (asked['title'],)))
    if (asked.get('low'), asked.get('high')) != (None, None):
        parts.append(search.Part('pages', (asked.get('low'), asked.get('high'))))
    if asked.get('paths') is not None:
        parts.append(search.Part('ids', tuple(asked['paths'])))
    found = search.pick(shelf, parts)
    return found.items, [a for a in people if not any(search.holds(search.Part('author', (a,)), i, None) for i in shelf.items)], found.no_length


def home(roots):
    root = Path(roots[0])
    return (root if root.parent == root else root.parent) / HOME


def size(path):
    try:
        return sum(p.stat().st_size for p in path.iterdir() if p.is_file()) if path.is_dir() else path.stat().st_size
    except OSError:
        return 0


class Collector:
    def __init__(self):
        self.lock = threading.Lock()
        self.running, self.stop, self.done, self.total, self.errors, self.to, self.skipped = False, False, 0, 0, [], '', 0

    def state(self):
        return {'running': self.running, 'done': self.done, 'total': self.total, 'errors': self.errors[:20], 'errorCount': len(self.errors),
                'to': self.to, 'skipped': self.skipped, 'stopped': self.stop}

    def start(self, items, base, name, linked):
        name = re.sub(r'[\x00-\x1f]', '', name).translate(tidy.ALLOWED).strip(' .')[:120]
        if not name:
            raise ValueError('Give the new folder a name')
        if not items:
            raise ValueError('Tick at least one comic')
        with self.lock:
            if self.running:
                raise ValueError('Another folder is still being made')
            if not linked:
                need, free = sum(size(tidy.long(i.path)) for i in items), shutil.disk_usage(base.parent).free
                if need + 1_000_000_000 > free:
                    raise ValueError('There is not enough free space for full copies')
            target = base / name
            tidy.long(target).mkdir(parents=True, exist_ok=True)
            self.running, self.stop, self.done, self.total, self.errors, self.to, self.skipped = True, False, 0, len(items), [], str(target), 0
        threading.Thread(target=self._run, args=(list(items), tidy.long(target), linked), daemon=True).start()

    def _run(self, items, target, linked):
        used = set()
        try:
            for item in items:
                if self.stop:
                    return
                try:
                    self._add(item, target, linked, used)
                except OSError as error:
                    self.errors.append(f'{item.path.name}: {error.strerror or error}')
                self.done += 1
        finally:
            self.running = False

    def _add(self, item, target, linked, used):
        source = tidy.long(item.path)
        folder = source.is_dir()
        ending = '' if folder else source.suffix
        stem = source.name if folder else source.stem
        if not lib.read(stem)[0]:                       # "012.cbz" means nothing outside its own folder
            stem = f'{item.path.parent.name} {stem}'
        for n in range(1, 1000):
            new = target / (stem + (f' ({n})' if n > 1 else '') + ending)
            if new.name.casefold() in used:
                continue
            if not new.exists():
                break
            if new.is_dir() == folder and size(new) == size(source):       # added on an earlier run
                used.add(new.name.casefold())
                self.skipped += 1
                return
        used.add(new.name.casefold())
        put = os.link if linked else shutil.copy2
        part = new.with_name(new.name + '.part')        # a half-copied comic must never look finished
        if folder:
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir()
            for file in source.iterdir():
                if file.is_file():
                    put(file, part / file.name)
        else:
            part.unlink(missing_ok=True)
            put(source, part)
        os.rename(part, new)
