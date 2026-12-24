"""Puts tags at the end of the names of the original comics: "Owl Song {horror, school}.cbz".

The only code that touches originals. It changes names, never contents, never deletes and never replaces another file.
library.py reads names through strip(), so library and tidy are imported inside functions here, not at the top.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import threading
import time

TAGS = re.compile(r'(?<=.) \{([^{}]+)\}\Z', re.S)      # in a name without its ending
NAME_MOST, PATH_MOST = 255, 259                         # Windows; Cover may not open anything longer
RUNS = 20                                               # how many times undo can go back


def strip(name):
    """The name without our tags. name has no ending."""
    return TAGS.sub('', name)


def read_json(file, empty):
    """What was saved, or empty. A damaged file is kept beside the new one."""
    try:
        return json.loads(file.read_text(encoding='utf-8'))
    except FileNotFoundError:
        pass
    except ValueError:
        os.replace(file, file.with_name(file.name + '.broken'))
    return empty


def save_json(file, data):
    part = file.with_name(file.name + '.part')
    try:
        with open(part, 'w', encoding='utf-8') as out:
            json.dump(data, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())                      # a power cut must not leave it empty
        for wait in (.1, .3, 0):
            try:
                return os.replace(part, file)
            except PermissionError:                     # a virus scanner can hold the old one for a moment
                if not wait:
                    raise
                time.sleep(wait)
    except OSError as error:
        raise ValueError(f'{file.name} could not be saved. Check that the disk is not full, then try again') from error


def _long(path):
    from . import tidy
    return tidy.long(path)


def _safe(tag):
    from . import tidy
    return re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f{},]', ' ', tag).translate(tidy.ALLOWED)).strip()


def _words(stem):
    match = TAGS.search(stem)
    return match[1].split(', ') if match else []


def _name(base, words):
    return f'{base} {{{", ".join(words)}}}' if words else base


def _length(text):
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2      # the way Windows counts


def _inside(path):
    """Length of the longest path inside a folder of pictures: those have to stay reachable too."""
    root = str(_long(path))
    return max((_length(os.path.join(where, f)) - _length(root) for where, _, files in os.walk(root) for f in files), default=0)


def _fits(path, name, inside):
    return _length(name) <= NAME_MOST and _length(str(path.with_name(name))) + inside <= PATH_MOST


def _look(path):
    """(name without ending, ending, size, length of what is inside). A folder has no ending and no size."""
    real = _long(path)
    if real.is_dir():
        return path.name, '', None, _inside(path)
    try:
        size = real.stat().st_size
    except OSError:
        size = None
    return path.stem, path.suffix, size, 0


def _move(now, to):
    now, to = _long(now), _long(to)
    if os.path.lexists(to) and not (to.name.casefold() == now.name.casefold() and to.samefile(now)):
        raise ValueError('There is already another comic with that name')      # some systems would replace it
    os.rename(now, to)


def _why(error):
    if isinstance(error, PermissionError):
        return 'It is open in Cover or another program, or its folder is locked. Close it, then try again'
    if isinstance(error, FileNotFoundError):
        return 'It is no longer there'
    return f'It could not be renamed: {error.strerror or error}' if isinstance(error, OSError) else str(error)


class Names:
    def __init__(self, file):
        self.file = Path(file)
        self.lock = threading.Lock()
        self.no_room = []           # names in the last plan where not even one tag fits
        saved = read_json(self.file, {})
        self.runs = saved.get('runs', [])                          # [{'when', 'moves': [[old path, new path, size]]}]
        self.ours = {tuple(o) for o in saved.get('ours', [])}      # (name without ending, size) of everything written
        self._remember()

    def _remember(self):
        self.stems = {stem for stem, _ in self.ours}
        self.groups = {(TAGS.search(stem)[1], size) for stem, size in self.ours if size is not None}

    def _save(self):
        save_json(self.file, {'runs': self.runs, 'ours': sorted(self.ours, key=str)})

    def _base(self, stem, size, wanted):
        """The name without tags written by us. A {group} the comic came with stays.

        Ours: the same name was written before, or the same group on a file of that size (renamed by hand since),
        or every word in it is about to be written again, so nothing is lost (the saved record is gone).
        """
        match = TAGS.search(stem)
        if match and (stem in self.stems or (match[1], size) in self.groups or set(_words(stem)) <= set(wanted)):
            return stem[:match.start()]
        return stem

    def plan(self, wanted):
        """wanted: [(path, [tag names, surest first])]. Returns only the names that change; no tags takes old ones off."""
        rows, no_room = [], []
        for path, tags in wanted:
            path = Path(path)
            stem, ending, size, inside = _look(path)
            unique = {}
            for word in filter(None, map(_safe, tags)):
                unique.setdefault(word.casefold(), word)
            words = list(unique.values())
            base = self._base(stem, size, words)
            chosen, left_out = [], []
            for word in words:
                fits = _fits(path, _name(base, chosen + [word]) + ending, inside)
                (chosen if fits else left_out).append(word)
            already = _words(stem) if base != stem else []
            if set(already) != set(chosen):                 # another order is not worth a new name
                rows.append({'path': str(path), 'old': path.name, 'new': _name(base, chosen) + ending, 'left_out': left_out})
            elif left_out and not chosen:
                no_room.append(path.name)
        self.no_room = no_room
        return rows

    def _check(self, row):
        """(old path, new path, size), and the name written if it has tags, for a row from the page, or ValueError. Only the tags may differ."""
        from . import library as lib
        path, new = Path(str(row.get('path', ''))), str(row.get('new', ''))
        if not path.is_absolute() or '..' in path.parts or not path.name or path.name != row.get('old'):
            raise ValueError('This is not one of the comics')
        real = _long(path)
        if not os.path.lexists(real):
            raise ValueError('It is no longer there')
        stem, ending, size, inside = _look(path)
        if not (any(Path(f).suffix.lower() in lib.IMAGES for f in os.listdir(real)) if real.is_dir() else ending.lower() in lib.COMICS):
            raise ValueError('This is not one of the comics')
        new_stem = new.removesuffix(ending)
        words = _words(new_stem)
        base = self._base(stem, size, words)
        tagged = bool(words) and new_stem == _name(base, words) and all(w and w == _safe(w) for w in words)
        if new != new_stem + ending or not (tagged or new_stem == base):
            raise ValueError('Only the tags at the end of a name can be changed')
        if tagged and not _fits(path, new, inside):
            raise ValueError('The new name would be too long')
        return (str(path), str(path.with_name(new)), size), new_stem if tagged else ''

    def apply(self, rows):
        with self.lock:
            moves, failed, written = [], [], set()
            for row in rows:
                try:
                    move, stem = self._check(row)
                    if move[0] != move[1]:
                        moves.append(move)
                        written |= {(stem, move[2])} if stem else set()
                except (OSError, ValueError) as error:
                    failed.append({'name': str(row.get('old', '')), 'why': _why(error)})
            if not moves:
                return {'renamed': 0, 'failed': failed}
            moves.sort(key=lambda move: -len(Path(move[0]).parts))      # inner folders first, so outer paths stay valid
            before = self.runs, self.ours
            run = {'when': datetime.now().strftime('%Y-%m-%d %H:%M'), 'moves': moves}
            self.runs = [*self.runs, run][-RUNS:]
            self.ours = self.ours | written
            try:
                self._save()            # before the first new name: a crash half way can still be undone
            except ValueError:
                self.runs, self.ours = before
                raise
            self._remember()
            done = []
            for move in moves:
                try:
                    _move(*move[:2])
                    done.append(move)
                except (OSError, ValueError) as error:
                    failed.append({'name': Path(move[0]).name, 'why': _why(error)})
            run['moves'] = done
            self._finish()
            return {'renamed': len(done), 'failed': failed}

    def undo(self):
        """Put back the names from the last apply. Files that were open stay in it, so undo can be pressed again."""
        with self.lock:
            if not self.runs:
                raise ValueError('There is nothing to undo')
            run, renamed, failed, again = self.runs[-1], 0, [], []
            for move in reversed(run['moves']):
                old, new, size = move
                try:
                    if not os.path.lexists(_long(new)):
                        if os.path.lexists(_long(old)):     # never renamed, or already put back
                            continue
                        raise ValueError('It was moved, renamed or deleted since')
                    if _look(Path(new))[2] != size:
                        raise ValueError('It has changed since')
                    _move(new, old)
                    renamed += 1
                except (OSError, ValueError) as error:
                    failed.append({'name': Path(new).name, 'why': _why(error)})
                    if isinstance(error, OSError):
                        again.append(move)
            run['moves'] = again[::-1]
            self._finish()
            return {'renamed': renamed, 'failed': failed}

    def _finish(self):
        self.runs = [run for run in self.runs if run['moves']]
        try:
            self._save()
        except ValueError:
            pass            # the record saved earlier still holds every rename

    def state(self):
        """can_undo: how many names the next undo puts back. when: when they were changed."""
        last = self.runs[-1] if self.runs else {'moves': [], 'when': ''}
        return {'can_undo': len(last['moves']), 'when': last['when']}
