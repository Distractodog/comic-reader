"""Makes a copy of a comic folder and gives the copies names that group well. Originals are only ever read."""
import json
import os
from pathlib import Path
import re
import shutil
import threading

from . import library as lib

BRACKETS = re.compile(r'\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|【[^】]*】')
ALLOWED = str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊')     # Windows forbids the plain ones in names


def long(path):
    """Windows stops at 260 characters unless a path is written this way."""
    text = os.path.abspath(path)
    if os.name != 'nt' or text.startswith('\\\\?\\'):
        return Path(text)
    return Path('\\\\?\\UNC\\' + text[2:] if text.startswith('\\\\') else '\\\\?\\' + text)


def _files(root):
    for where, folders, files in os.walk(root):
        folders[:] = [f for f in folders if not Path(where, f).is_symlink()]
        for name in files:
            yield Path(where, name)


def _number(span, width):
    def one(n):
        whole, _, part = f'{n:g}'.partition('.')
        return whole.zfill(width) + (f'.{part}' if part else '')
    return one(span[0]) if span[0] == span[1] else f'{one(span[0])}-{one(span[1])}'


def _tails(title):
    """What follows the series name in each file's new name."""
    items = title['items']
    names = {id(i): i.path.stem if i.path.suffix.lower() in lib.COMICS else i.path.name for i in items}
    width = lambda spans: max([2, *(len(str(int(s[1]))) for s in spans if s)])
    volume_width, chapter_width = width(i.volume for i in items), width(i.chapter for i in items)
    labelled = any(i.chapter and lib.read(names[id(i)])[4] for i in items)
    tails = []
    for item in items:
        name = names[id(item)]
        rest = lib.read(name)[5] if item.volume or item.chapter else ''
        tail = f' Vol {_number(item.volume, volume_width)}' if item.volume else ''
        if item.chapter:
            tail += (' Ch ' if labelled or item.volume else ' ') + _number(item.chapter, chapter_width)
        tail += f' - {rest}' if rest else ''
        fixed = re.search(r'\d(v\d)\b', name, re.I)
        extras = BRACKETS.findall(name) + ([f'[{fixed.group(1)}]'] if fixed else [])
        extras.sort(key=lambda extra: extra.startswith('{'))      # tags stay last
        tail += ''.join(f' {extra}' for extra in extras if extra not in tail and extra not in title['name'])
        tails.append(tail.translate(ALLOWED))
    return tails


def plan(root):
    """Suggested names for every series under root, across all its folders."""
    items, _ = lib.scan([root])
    titles = [t for t in lib.group_together(items) if t['numbered']]
    groups, used = [], set()
    for n, title in enumerate(titles):
        if n in used:
            continue
        alike = [m for m in range(n + 1, len(titles)) if m not in used and lib._why(title, titles[m]) == 'Almost the same spelling']
        used.update(alike)
        members = sorted([title, *(titles[m] for m in alike)], key=lambda t: -len(t['items']))
        joined = {**members[0], 'items': [i for t in members for i in t['items']]}
        if len(joined['items']) < 2:
            continue
        name = joined['name'].translate(ALLOWED)
        files = []
        for item, tail in zip(joined['items'], _tails(joined)):
            ending = item.path.suffix if item.path.suffix.lower() in lib.COMICS else ''
            files.append({'old': str(item.path.relative_to(root)), 'tail': tail + ending})
        if all(Path(f['old']).name == name + f['tail'] for f in files):
            continue
        notes = []
        if alike:
            notes.append('Joins ' + ' and '.join(t['name'] for t in members) + ', which are spelled almost the same')
        if len({i.tag for i in joined['items'] if i.tag}) > 1:
            notes.append('The names in brackets differ, so these may be different comics')
        folders = len({i.folder for i in joined['items']})
        files.sort(key=lambda f: f['tail'])
        groups.append({'id': joined['key'], 'name': name, 'files': files, 'check': '. '.join(notes), 'folders': folders})
    return sorted(groups, key=lambda g: g['name'].casefold())


class Tidy:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.running, self.stop, self.done, self.total, self.errors = False, False, 0, 0, []
        try:
            self.saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.saved = {}

    def save(self):
        self.path.write_text(json.dumps(self.saved, ensure_ascii=False), encoding='utf-8')

    def state(self):
        if self.saved and not self.running and not long(self.saved['to']).is_dir():      # deleted by hand: start fresh
            self.saved = {}
        return {'copy': {k: v for k, v in self.saved.items() if k != 'undo'} or None, 'canUndo': len(self.saved.get('undo', [])),
                'running': self.running, 'done': self.done, 'total': self.total, 'errors': self.errors[:20], 'errorCount': len(self.errors)}

    def measure(self, folder):
        root = Path(folder)
        if root.parent == root:
            raise ValueError('That is a whole drive. Add the comics folder itself, then try again')
        if not root.is_dir():
            raise ValueError(f'{root} could not be found')
        size = files = 0
        for path in _files(long(root)):
            size, files = size + path.stat().st_size, files + 1
        return {'size': size, 'files': files, 'free': shutil.disk_usage(root.parent).free, 'to': str(self._target(root))}

    @staticmethod
    def _target(root):
        for n in range(1, 100):
            target = root.with_name(f'{root.name} - renamed copy' + (f' {n}' if n > 1 else ''))
            if not target.exists():
                return target
        raise ValueError('There are too many copies already')

    def start(self, folder, linked):
        """Copy in the background. An unfinished copy carries on where it stopped."""
        with self.lock:
            if self.running:
                return
            self.state()
            if self.saved.get('undo'):
                raise ValueError('This copy already has new names')
            if not self.saved:
                measured = self.measure(folder)
                if not linked and measured['size'] + 1_000_000_000 > measured['free']:
                    raise ValueError('There is not enough free space for a full copy')
                long(measured['to']).mkdir()
                self.saved = {'from': str(folder), 'to': measured['to'], 'linked': bool(linked), 'finished': False}
                self.save()
            self.running, self.stop, self.done, self.total, self.errors = True, False, 0, 0, []
        threading.Thread(target=self._copy, daemon=True).start()

    def _copy(self):
        try:
            source, target = long(self.saved['from']), long(self.saved['to'])
            files = list(_files(source))
            self.total = len(files)
            for path in files:
                if self.stop:
                    return
                try:
                    self._copy_one(path, target / path.relative_to(source))
                except OSError as error:
                    self.errors.append(f'{path.relative_to(source)}: {error.strerror or error}')
                self.done += 1
            self.saved['finished'] = True
        except Exception as error:
            self.errors.append(f'The copy stopped: {error}')
        finally:
            self.running = False
            self.save()

    def _copy_one(self, path, new):
        if new.exists() and new.stat().st_size == path.stat().st_size:
            return
        new.parent.mkdir(parents=True, exist_ok=True)
        if self.saved['linked']:
            os.link(path, new)
            return
        part = new.with_name(new.name + '.part')        # a half-copied comic must never look finished
        shutil.copy2(path, part)
        os.replace(part, new)

    def _ready(self):
        self.state()
        if self.running or not self.saved.get('finished'):
            raise ValueError('Make the copy first')
        return long(self.saved['to'])

    def groups(self):
        return plan(self._ready())

    def rename(self, chosen):
        """chosen: {group id: series name}. Only files inside the copy can be reached."""
        with self.lock:
            root = self._ready()
            moves, taken = [], set()
            for group in plan(root):
                if group['id'] not in chosen:
                    continue
                name = re.sub(r'[\x00-\x1f]', '', str(chosen[group['id']])).translate(ALLOWED).strip(' .') or group['name']
                for file in group['files']:
                    old = root / file['old']
                    ending = old.suffix if old.suffix.lower() in lib.COMICS else ''
                    stem = (name + file['tail'].removesuffix(ending)).rstrip(' .')
                    if stem + ending == old.name:
                        taken.add(str(old).casefold())
                        continue
                    if len(stem + ending) > 240:
                        continue
                    for n in range(1, 1000):
                        new = old.with_name(stem + (f' ({n})' if n > 1 else '') + ending)
                        if str(new).casefold() not in taken and (not new.exists() or new.samefile(old)):
                            break
                    taken.add(str(new).casefold())
                    moves.append((old, new))
            moves.sort(key=lambda move: -len(move[0].parts))       # inner folders first, so outer paths stay valid
            # Saved before renaming: a crash half way can still be undone.
            self.saved.setdefault('undo', []).append([[str(o.relative_to(root)), str(n.relative_to(root))] for o, n in moves])
            self.save()
            return self._move(moves)

    def undo(self):
        with self.lock:
            root = self._ready()
            if not self.saved.get('undo'):
                raise ValueError('There is nothing to undo')
            result = self._move([(root / new, root / old) for old, new in reversed(self.saved['undo'][-1])], undoing=True)
            if not result['failed']:
                self.saved['undo'].pop()
            self.save()
            return result

    @staticmethod
    def _move(moves, undoing=False):
        moved, failed = 0, []
        for old, new in moves:
            if undoing and not old.exists() and new.exists():
                continue
            try:
                if new.exists() and not new.samefile(old):        # os.rename would overwrite on some systems
                    raise FileExistsError(0, 'a file with that name is already there')
                old.rename(new)
                moved += 1
            except OSError as error:
                failed.append(f'{old.name}: {error.strerror or error}')
        return {'moved': moved, 'failed': failed}
