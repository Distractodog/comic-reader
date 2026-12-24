"""Counts the pages in each comic. Reads only the list of files inside it, and remembers the answer until the comic changes."""
from concurrent.futures import ThreadPoolExecutor
import html
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import zipfile
import zlib

from . import tidy

PICTURES = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif', '.jxl', '.tif', '.tiff')
ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000      # OneDrive files not on this computer: opening one would download it


def _pictures(names):
    names = [n.replace('\\', '/').casefold() for n in names]
    return sum(n.endswith(PICTURES) and '__macosx/' not in n and not n.rsplit('/', 1)[-1].startswith('.') for n in names)


def _tar(path):
    """Windows 10 and later come with a tar that can list RAR and 7Z."""
    exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tar.exe') if os.name == 'nt' else 'tar'
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    done = subprocess.run([exe, '-tf', str(path)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=flags)
    if done.returncode and os.name == 'nt':    # it can trip over unusual letters in the path, so hand it the open file instead
        with open(path, 'rb') as file:
            done = subprocess.run([exe, '-tf', '-'], capture_output=True, stdin=file, timeout=60, creationflags=flags)
    return 0 if done.returncode else _pictures(done.stdout.decode('utf-8', 'replace').splitlines())


def _pdf(path):
    data = path.read_bytes()
    # shortcut: page lists inside compressed PDF objects are not read, use a PDF library if many PDFs show no count
    return len(re.findall(rb'/Type\s*/Page(?![a-zA-Z])', data)) or max(map(int, re.findall(rb'/Count\s+(\d+)', data)), default=0)


def count(path):
    """Number of pages, or None when it cannot be told."""
    try:
        if path.is_dir():
            return _pictures(os.listdir(path)) or None
        if getattr(path.stat(), 'st_file_attributes', 0) & ONLINE_ONLY:
            return None
        if path.suffix.lower() == '.pdf':
            return _pdf(path) or None
        if zipfile.is_zipfile(path):           # many .cbr files are really zips
            with zipfile.ZipFile(path) as archive:
                return _pictures(archive.namelist()) or None
        return _tar(path) or None
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError, NotImplementedError):
        return None


def credits(path):
    """Writers and artists from the ComicInfo.xml many comics carry."""
    try:
        if path.is_dir() or getattr(path.stat(), 'st_file_attributes', 0) & ONLINE_ONLY or not zipfile.is_zipfile(path):
            return ''
        with zipfile.ZipFile(path) as archive:
            name = next((n for n in archive.namelist() if n.casefold().rsplit('/', 1)[-1] == 'comicinfo.xml'), None)
            if not name:
                return ''
            with archive.open(name) as file:
                text = file.read(200_000).decode('utf-8', 'replace')
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError, zlib.error):
        return ''
    names = [n.strip() for _, found in re.findall(r'<(Writer|Penciller)>([^<]*)<', text) for n in html.unescape(found).split(',')]
    return ', '.join(dict.fromkeys(n for n in names if n))


class Pages:
    def __init__(self, file):
        self.file = file
        self.turn = 0
        self.left = 0
        try:
            self.known = {k: v for k, v in json.loads(file.read_text(encoding='utf-8')).items() if len(v) == 3}
        except (OSError, ValueError):
            self.known = {}

    def get(self, path):
        """(pages, credits)"""
        return tuple(self.known.get(str(path), [None, None, ''])[1:3])

    def start(self, items):
        """Count in the background. A newer start replaces an older one."""
        self.turn += 1
        paths = [i.path for i in items]
        self.left = len(paths)
        threading.Thread(target=self._run, args=(self.turn, paths), daemon=True).start()

    def _one(self, turn, path):
        if turn != self.turn:
            return
        try:
            real = tidy.long(path)
            stat = real.stat()
            stamp = f'{stat.st_size} {stat.st_mtime_ns}'
        except OSError:
            stamp = None
        if stamp and self.known.get(str(path), [None])[0] != stamp:
            self.known[str(path)] = [stamp, count(real), credits(real)]
        if turn == self.turn:
            self.left -= 1

    def _run(self, turn, paths):
        for start in range(0, len(paths), 400):
            with ThreadPoolExecutor(3) as pool:      # few, so the laptop stays usable
                list(pool.map(lambda path: self._one(turn, path), paths[start:start + 400]))
            if turn != self.turn:
                return
            try:
                part = self.file.with_suffix('.part')
                part.write_text(json.dumps(dict(self.known), ensure_ascii=False), encoding='utf-8')
                os.replace(part, self.file)
            except OSError:
                pass                                 # only costs counting again next time
        self.left = 0
