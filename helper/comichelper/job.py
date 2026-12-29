"""Reads and tags comics in the background, one at a time. Each finished step is saved, so stopping loses at most one comic."""
from collections import defaultdict
import ctypes
import errno
import math
import os
import threading
import time
import zipfile
import zlib

from . import library as lib
from .store import online
from .tidy import long

LOOK_AT = 8              # pages per comic whose pictures are looked at
SURE = .85               # one page is enough when the picture tag is this sure
SAME_REASON = 3          # failures in a row that stop the job
ASLEEP = 1800            # a step this many seconds long means the laptop slept


class _Halt(Exception):
    """Going on would only fail the same way."""


class _Failed(Exception):
    def __init__(self, why, everywhere):
        super().__init__(why)
        self.everywhere = everywhere       # the reason is not this one comic


def _awake(on):
    """Windows would go to sleep in the middle of the night's reading. Counts only for the thread that asks."""
    if os.name == 'nt':
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000001 if on else 0x80000000))


def _why(error, step):
    """(plain reason, whether other comics would fail the same way)"""
    if isinstance(error, OSError) and (error.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(error, 'winerror', 0) in (39, 112)):
        return 'The disk is full', True
    if isinstance(error, MemoryError):
        return 'The laptop ran out of memory', True
    if isinstance(error, ImportError):
        return f'A part of Comic Helper is missing ({error.name})', True
    if type(error) is ValueError:
        return str(error), step != 'read'
    if step == 'tag' and isinstance(error, OSError):
        return 'The small AI did not answer', True
    if isinstance(error, PermissionError):
        return 'The file could not be opened, another program may be using it', False
    if isinstance(error, FileNotFoundError):
        return 'The file is no longer there', False
    if isinstance(error, (OSError, EOFError, zipfile.BadZipFile, zlib.error)):
        return 'The file could not be read, it may be damaged', False
    return f'Something unexpected went wrong ({error or type(error).__name__})', step != 'read'


class _Sample:
    """Keeps small copies of pages spread through a comic, without knowing beforehand how long it is."""
    def __init__(self):
        self.kept, self.every = {}, 1

    def add(self, n, image):
        if n % self.every:
            return
        small = image.copy()
        small.thumbnail((1024, 1024))
        self.kept[n] = small
        if len(self.kept) > 3 * LOOK_AT:
            self.every *= 2
            self.kept = {n: i for n, i in self.kept.items() if n % self.every == 0}

    def pick(self, last):
        inner = [n for n in self.kept if 1 < n < last]         # not the cover, nor the credits at the end
        pages = inner if len(inner) >= 4 else list(self.kept)
        take = min(LOOK_AT, len(pages))
        return [self.kept[pages[int((i + .5) * len(pages) / take)]] for i in range(take)]


def combine(looks):
    """One confidence per picture tag: seen on two or more pages, or very sure on one."""
    sure = defaultdict(list)
    for look in looks:
        for name, value in look.items():
            sure[name].append(float(value))
    return {name: max(values) for name, values in sure.items() if len(values) > 1 or values[0] >= SURE}


def _title(item):
    from . import names
    title = names.strip(item.path.stem if item.path.suffix.lower() in lib.COMICS else item.path.name)      # tags in the name must not prove themselves
    return title if lib.read(title)[0] else f'{item.path.parent.name} {title}'       # "012" means nothing outside its own folder


class Job:
    def __init__(self, store, taglist):
        self.after = None          # called when a run ends
        self.each = lambda: ''     # called when a comic is finished; gives back what went wrong, if anything
        self.asked = []            # (id, comic) wanted one by one, before the rest
        self.answers = {}          # {id: what became of it}
        self.at = None             # the id being read now
        self.page = 0
        self.store, self.taglist = store, taglist
        self.lock = threading.Lock()
        self.running = self.stop = False
        self._reset(0)

    def _reset(self, total):
        self.done, self.total, self.now, self.failed, self.error = 0, total, '', [], ''
        self.folders, self.todo, self.tools = {}, {}, None
        self.row = '', 0                                          # the last reason that would hit every comic, and how often in a row
        self.spent = {'read': [0, 0, 0], 'tag': [0, 0, 0]}        # seconds, pages, comics

    def start(self, items, retag=False):
        """retag: only tag, from the saved text. Tags new on the list are looked for alone; a comic with none new is tagged afresh."""
        items = list(items)
        if not items:
            raise ValueError('There are no comics to read')
        if retag and not self.taglist.tags:
            raise ValueError('Add some tags to the list first')
        with self.lock:
            if self.running:
                raise ValueError('Comics are already being read')
            self._reset(len(items))
            self.running, self.stop = True, False
        threading.Thread(target=self._run, args=(items, retag), daemon=True).start()

    def ask(self, wanted):
        """Read and tag these (id, comic) next, also while others are being read. One read before is tagged afresh from its saved text."""
        if not self.taglist.tags:
            raise ValueError('Add some tags to the list first')
        with self.lock:
            busy = {self.at, *(name for name, _ in self.asked)}
            new = [(name, item) for name, item in wanted if name not in busy]
            for name, _ in new:
                self.answers.pop(name, None)
            self.asked += new
            if self.running or not new:
                return
            self._reset(0)
            self.running, self.stop = True, False
        threading.Thread(target=self._run, args=([], False), daemon=True).start()

    def halt(self):
        with self.lock:
            self.stop = True
            self._give_up('It was stopped')

    def _give_up(self, why):
        for name, _ in self.asked:
            self.answers[name] = {'state': 'failed', 'why': why}
        self.asked = []

    def asked_state(self):
        """{id: how far it is} for the comics asked for one by one."""
        with self.lock:
            found = {**self.answers, **{name: {'state': 'waiting'} for name, _ in self.asked}}
            if self.at is not None:
                found[self.at] = {'state': 'reading', 'page': self.page}
            return found

    def state(self):
        return {'running': self.running, 'done': self.done, 'total': self.total, 'now': self.now, 'left_minutes': self._left(),
                'failed': list(self.failed), 'folders': [{'where': where, 'done': done, 'total': total} for where, (done, total) in list(self.folders.items())],
                'error': self.error}

    def _left(self):
        """From the speed so far, or None when that says too little yet."""
        todo = list(self.todo.values())
        if not self.running or not todo:
            return None
        known = [pages for _, pages in todo if pages]
        usual = sum(known) / len(known) if known else 30
        seconds = 0
        for step, enough in (('read', lambda pages, comics: pages >= 20), ('tag', lambda pages, comics: comics >= 2)):
            left = sum(pages or usual for steps, pages in todo if step in steps)
            if left:
                spent, pages, comics = self.spent[step]
                if not pages or not enough(pages, comics):
                    return None
                seconds += left * spent / pages
        return max(1, math.ceil(seconds / 60))

    def _time(self, step, began, pages=0, comics=0):
        took = time.monotonic() - began
        if took < ASLEEP:
            for i, value in enumerate((took, pages, comics)):
                self.spent[step][i] += value

    def _run(self, items, retag):
        _awake(True)
        while True:
            self._round(items, retag)
            with self.lock:
                if not self.asked:
                    self.running = False
                    break
                items, self.stop = [], False       # asked for just as the last round ended
        _awake(False)
        if self.after:
            self.after()

    def _round(self, items, retag):
        try:
            self.now = 'Looking through your comics'
            for key, (same, item) in (self._plan(items, retag) if items else {}).items():
                self._serve()
                if self.stop:
                    return
                self.now = item.path.name
                try:
                    if not self._one(key, item):
                        return
                    self._finish(same)
                    self.each()
                    self.row = '', 0
                except _Failed as error:
                    self._fail(item, str(error), error.everywhere)
                self.todo.pop(key, None)
            self._serve()
        except _Halt as halt:
            self.error = str(halt)
        except Exception as error:
            self.error = _why(error, 'tag')[0]
        finally:
            try:
                self.store.flush()
            except ValueError:
                pass
            self.now, self.tools = '', None        # frees their memory
            if self.error:
                with self.lock:
                    self._give_up(self.error)

    def _serve(self):
        """The comics somebody is waiting for."""
        while not self.stop:
            with self.lock:
                if not self.asked:
                    return
                name, item = self.asked.pop(0)
                self.at, self.page = name, 0
            answer = {'state': 'failed', 'why': 'It was stopped'}
            try:
                self.now = item.path.name
                self.total += 1
                self.folders.setdefault(item.where, [0, 0])[1] += 1
                try:
                    key = self.store.key(item.path)
                    again = self.store.status(key) == 'tagged'
                    if again:
                        self.store.tag_again([key])
                except ValueError as error:
                    raise _Failed(str(error), False) from error
                self.todo[key] = {'tag'} if self.store.status(key) else {'read', 'tag'}, item.pages
                done = self._one(key, item)
                self.todo.pop(key, None)
                if done:
                    self._finish([item])
                    self.row = '', 0
                    _, tags = self.store.known([item], self.taglist)[item.path]
                    answer = {'state': 'done', 'tags': list(tags), 'unsent': self.each()}
            except _Failed as error:
                answer['why'] = str(error)
                self._fail(item, str(error), error.everywhere)
            except Exception as error:
                answer['why'] = str(error)
                raise
            finally:
                with self.lock:
                    self.answers[name], self.at = answer, None

    def _finish(self, items):
        self.done += len(items)
        for item in items:
            self.folders[item.where][0] += 1

    def _fail(self, item, why, everywhere):
        if not long(item.folder).exists():
            why, everywhere = f'The folder {item.folder} could not be found', True
        self.failed.append({'name': item.path.name, 'why': why})
        if everywhere:
            self.row = why, self.row[1] + 1 if self.row[0] == why else 1
            if self.row[1] >= SAME_REASON:
                raise _Halt(f'{why}. This stopped {SAME_REASON} comics in a row, so the rest were left for later. Everything read so far is saved')

    # what there is to do

    def _new(self, checked):
        """Tags on the list that a comic was not checked against. A renamed or joined tag is not new."""
        find = self.taglist.find
        had = {tag.name for tag in map(find, checked) if tag}
        return [tag for tag in list(self.taglist.tags) if tag.name not in had]

    def _plan(self, items, retag):
        """{key: ([its copies], the first of them)} for comics with something left to do."""
        work, again, folders = {}, [], {}
        for item in items:
            if self.stop:
                return {}
            try:
                key = self.store.key(item.path)
            except ValueError as error:
                folders.setdefault(item.where, [0, 0])[1] += 1
                self.folders = folders
                self._fail(item, str(error), False)
                continue
            self.row = '', 0
            if retag and not self.store.status(key):
                continue
            folders.setdefault(item.where, [0, 0])[1] += 1
            work.setdefault(key, ([], item))[0].append(item)
        self.folders = folders
        self.total = sum(total for _, total in folders.values())
        if retag and not work and not self.failed:
            raise _Halt('No comics have been read yet')
        tags = list(self.taglist.tags)
        todo, new = {}, {}
        for key, (same, item) in list(work.items()):
            checked = self.store.checked(key)
            names = frozenset(checked or ())      # mostly the same for every comic
            if names not in new:
                new[names] = self._new(names)
            if checked is not None and not new[names]:
                if not retag:
                    self._finish(same)
                    del work[key]
                    continue
                again.append(key)
            steps = {'tag'} if self.store.status(key) else {'read', 'tag'}
            if not tags:
                steps.discard('tag')
            if not steps:                     # read, and no tags to look for yet
                self._finish(same)
                del work[key]
                continue
            todo[key] = steps, item.pages
        self.store.tag_again(again)           # so a tagging that is stopped goes on where it was
        self.todo = todo
        return work

    # one comic

    def _one(self, key, item):
        """True when the comic is finished, False when asked to stop."""
        step = 'load'
        try:
            title = _title(item)
            if not self.store.status(key):
                tools = self._helpers()
                step = 'read'
                read = self._read(item, *tools)
                if read is None:
                    return False
                step = 'save'
                self.store.save(key, title, *read)
                self.todo[key] = {'tag'}, len(read[0])
            step = 'tag'
            tags = list(self.taglist.tags)
            if not tags:
                return True
            from . import story
            began = time.monotonic()
            checked = self.store.checked(key)
            look, add = story.tag_comic, False
            wanted = tags
            if checked is not None:
                look, add, wanted = story.check_tags, True, self._new(checked)
                if not wanted:
                    return True
            pages = self.store.text(key)
            try:
                found = look(title, pages, self.store.seen(key), wanted, lambda: self.stop)
            except story.Stopped:
                return False
            step = 'save'
            self.store.set_tags(key, found['tags'], [tag.name for tag in wanted], add)
            for word in found.get('suggested', ()):
                self.taglist.suggest(word, title)
            self._time('tag', began, len(pages), 1)
            return True
        except _Halt:
            raise
        except Exception as error:
            raise _Failed(*_why(error, step)) from error

    def _helpers(self):
        """What opens, reads and looks at pages. Loaded once per run."""
        if not self.tools:
            from . import reader
            ready = reader.ready()
            if not (ready['text'] and ready['pictures']):       # without the pictures every comic would need reading twice
                raise _Halt(f'Reading is not set up yet, still missing: {", ".join(ready["missing"])}')
            self.tools = reader.pages, reader.Reader(), reader.Pictures()
        return self.tools

    def _read(self, item, pages, reader, pictures):
        """(text of every page, picture tags), or None when asked to stop."""
        if online(item.path):
            raise ValueError('This comic is only in OneDrive, right-click it and choose "Always keep on this device" first')
        texts, sample = {}, _Sample()
        began = time.monotonic()
        for n, image in pages(item.path):
            if self.stop:
                return None
            self.page = n
            texts[n] = reader.read(image)
            sample.add(n, image)
            self._time('read', began, 1)
            began = time.monotonic()
        if not texts:
            raise ValueError('There are no pages in this comic that can be opened')
        looks = []
        for image in sample.pick(max(texts)):
            if self.stop:
                return None
            began = time.monotonic()
            looks.append(pictures.tags(image))
            self._time('read', began)
        return [texts.get(n, '') for n in range(1, max(texts) + 1)], combine(looks)
