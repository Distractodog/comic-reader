"""Reads the text on comic pages and names what is in the pictures. Needs extra files that setup puts beside the program folder."""
import csv
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from PIL import Image, ImageDraw, ImageFont

from . import pages as counting, tidy

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('COMICHELPER_DATA') or HERE.parent)
LIB, MODELS = DATA / 'lib', DATA / 'models'
THREADS = max(1, (os.cpu_count() or 2) // 2)       # leaves half the laptop for everything else

# Everything that setup fetches. The two models that read text come inside the rapidocr package.
PACKAGES = (
    ('rapidocr', '3.10.1', '2ee479ab844a802aaffb22b8dd3ae05b5a5f73094578cfdd533c16bf8431a31d'),
    ('colorlog', '6.12.0', '30d392604e9110045a2c2aeefc27d7a017abbab63f3a8aee594eac0801df784e'),
)
TAGGER = 'https://huggingface.co/SmilingWolf/wd-vit-tagger-v3/resolve/7f6b584d0bd3f55c4531f14ba3d4761b2bccdc0f/'
FILES = (
    ('selected_tags.csv', TAGGER + 'selected_tags.csv', 308_468, '298633d94d0031d2081c0893f29c82eab7f0df00b08483ba8f29d1e979441217'),
    ('model.onnx', TAGGER + 'model.onnx', 378_536_310, '35f23693620b668f4d53fd3c62bf65e40af739bc52c7eb0fbc49258b58d065b6'),
)

PAGE_WIDTH = 1600      # wider pages are shrunk to this
LOOK = 1024            # height of a page while searching it for text. 800 loses a sixth of the text, 1280 gains almost none
SURE = .6              # less certain lines are nearly always sound effects or bits of the drawing
DAMAGED = 'It could not be opened. The file may be damaged'


# ---- pages

def _picture(file):
    """One page as an RGB picture, shrunk when it is huge."""
    with Image.open(file) as image:
        w, h = image.size
        scale = PAGE_WIDTH / (w if w <= h else w / 2)       # a double page is two pages wide
        size = (max(1, round(w * scale)), max(1, round(h * scale))) if scale < 1 else image.size
        image.draft('RGB', size)                            # lets JPEGs open quicker at a smaller size
        if image.has_transparency_data:
            clear = image.convert('RGBA')
            image = Image.new('RGB', clear.size, 'white')
            image.paste(clear, mask=clear)
        image = image.convert('RGB')
        return image if image.size == size else image.resize(size, Image.Resampling.BILINEAR, reducing_gap=2)


def _natural(name):
    return [(0, int(t), '') if t.isdecimal() else (1, 0, t) for t in re.split(r'(\d+)', str(name).replace('\\', '/').casefold())]


def _here(path):
    if getattr(path.stat(), 'st_file_attributes', 0) & counting.ONLINE_ONLY:
        raise ValueError('It is only in OneDrive, not on this laptop. Right-click it and choose "Always keep on this device"')


def _unpack(path, to):
    """Windows 10 and later come with a tar that can open RAR and 7Z. It refuses names that lead outside the folder."""
    exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tar.exe') if os.name == 'nt' else 'tar'
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    with open(path, 'rb') as file:          # handing over the open file works with every letter in the path
        done = subprocess.run([exe, '-xf', '-', '-C', to], stdin=file, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=900, creationflags=flags)
    if done.returncode and re.search(rb'encrypt|passphrase|password|crypto', done.stderr, re.I):
        raise ValueError('It is locked with a password')


def _files(path, folder):
    """(name, function that opens it) for every picture inside."""
    if path.is_dir():
        return [(p.name, lambda p=p: _here(p) or p) for p in path.iterdir() if p.is_file()]
    _here(path)
    with open(path, 'rb') as file:
        if file.read(5) == b'%PDF-' or path.suffix.lower() == '.pdf':
            raise ValueError('PDF comics cannot be read yet')
    if zipfile.is_zipfile(path):            # many .cbr files are really zips
        archive = zipfile.ZipFile(path)
        inside = [i for i in archive.infolist() if not i.is_dir()]
        if any(i.flag_bits & 1 for i in inside):
            raise ValueError('It is locked with a password')
        return [(i.filename, lambda i=i: io.BytesIO(archive.read(i))) for i in inside]
    _unpack(path, folder)
    found = [Path(where, name) for where, _, names in os.walk(folder) for name in names]
    return [(p.relative_to(folder).as_posix(), lambda p=p: p) for p in found if not p.is_symlink()]


def pages(path):
    """(page number, picture) for every page that opens. The first page is 1. A damaged page is skipped but keeps its number."""
    path = tidy.long(path)
    for old in Path(tempfile.gettempdir()).glob('comichelper-*'):      # left by a crash
        try:
            if old.stat().st_mtime < time.time() - 86400:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    with tempfile.TemporaryDirectory(prefix='comichelper-', ignore_cleanup_errors=True) as folder:
        try:
            files = [f for f in _files(path, folder) if counting._pictures([f[0]])]
        except (OSError, zipfile.BadZipFile, subprocess.SubprocessError, NotImplementedError) as e:
            raise ValueError(DAMAGED) from e
        if not files:
            raise ValueError('No pages were found in it')
        opened = 0
        for number, (_, get) in enumerate(sorted(files, key=lambda f: _natural(f[0])), 1):
            source = get()
            try:
                image = _picture(source)
            except Exception:               # a damaged picture can fail in many ways
                continue
            opened += 1
            yield number, image
        if not opened:
            raise ValueError('None of its pages could be opened')


# ---- text

def _strips(image):
    """(top, piece) for a very tall webtoon page, cut where nothing is drawn so no line of text is split."""
    import numpy as np
    w, h = image.size
    if h <= 2.5 * w:
        return [(0, image)]
    grey = np.asarray(image.convert('L').resize((64, h)), dtype=np.float32)
    busy = np.convolve(grey.std(axis=1), np.ones(15) / 15, 'same')
    cuts = [0]
    while h - cuts[-1] > 2.5 * w:
        start, end = int(cuts[-1] + 1.3 * w), int(cuts[-1] + 2 * w)
        cuts.append(start + int(busy[start:end].argmin()))
    return [(a, image.crop((0, a, w, b))) for a, b in zip(cuts, cuts[1:] + [h])]


def _together(a, b):
    """Are two lines (left, top, right, bottom, ...) in the same speech bubble?"""
    ha, hb = a[3] - a[1], b[3] - b[1]
    small = min(ha, hb)
    if max(ha, hb) > 1.8 * small:
        return False
    across = min(a[2], b[2]) - max(a[0], b[0])       # how far they overlap. Below zero it is the gap between them
    down = min(a[3], b[3]) - max(a[1], b[1])
    if down > .5 * small:
        return across > -.25 * small                 # one line that was found in two halves
    return down > -.5 * small and across > .3 * min(a[2] - a[0], b[2] - b[0])


def _bubbles(lines):
    """Joins lines into bubbles: (left, top, right, bottom, text)."""
    groups = []
    for line in lines:
        near = [g for g in groups if any(_together(line, other) for other in g)]
        groups = [g for g in groups if g not in near] + [[line] + [other for g in near for other in g]]
    found = []
    for group in groups:
        rows = []
        for line in sorted(group, key=lambda l: l[1] + l[3]):
            if rows and (line[1] + line[3]) / 2 < rows[-1][0][3] - .3 * (line[3] - line[1]):
                rows[-1].append(line)
            else:
                rows.append([line])
        text = ' '.join(l[4] for row in rows for l in sorted(row))
        text = re.sub(r'(?<=[^\W\d_])- (?=[^\W\d_])', '', text)          # ENTER- TAINING
        letters = sum(c.isalpha() for c in text)
        if letters < 2 or letters < 4 and max(l[5] for l in group) < .9:
            continue                                                     # page numbers, lone symbols, scraps of sound effects
        found.append((min(l[0] for l in group), min(l[1] for l in group), max(l[2] for l in group), max(l[3] for l in group), text))
    return found


def _order(bubbles, least, manga=True):
    """Reading order. Cuts the page into rows at clear gaps of at least `least`, then each row into columns, right to left for manga."""
    if len(bubbles) < 2:
        return bubbles
    for side, gap in ((1, least), (0, 0), (1, 0)):
        parts, end = [], None
        for bubble in sorted(bubbles, key=lambda b: b[side]):
            if end is None or bubble[side] - end > gap:
                parts.append([])
            parts[-1].append(bubble)
            end = max(bubble[side + 2], end or 0)
        if len(parts) > 1:
            if side == 0 and manga:
                parts.reverse()
            return [b for part in parts for b in _order(part, least, manga)]
    return sorted(bubbles, key=lambda b: (b[1], -b[2] if manga else b[0]))


def _quietly():
    """Lets every other program on the laptop go first."""
    if os.name == 'nt':
        import ctypes
        windows = ctypes.WinDLL('kernel32')
        windows.GetCurrentProcess.restype = ctypes.c_void_p
        windows.SetPriorityClass(ctypes.c_void_p(windows.GetCurrentProcess()), 0x4000)     # below normal


class Reader:
    def __init__(self):
        if not ready()['text']:
            raise ValueError('Reading is not set up yet. Run Setup again')
        if str(LIB) not in sys.path:
            sys.path.append(str(LIB))        # last, so Manga Drop's own packages always win
        from rapidocr import RapidOCR
        _quietly()
        models = LIB / 'rapidocr' / 'models'
        self.engine = RapidOCR(params={
            'Global.log_level': 'critical', 'Global.use_cls': False, 'Global.max_side_len': 100_000,
            'Det.model_path': str(models / 'PP-OCRv6_det_small.onnx'), 'Rec.model_path': str(models / 'PP-OCRv6_rec_small.onnx'),
            'Det.limit_type': 'max', 'Det.limit_side_len': LOOK,
            'Rec.rec_img_shape': [3, 48, 48],          # the usual [3, 48, 320] pads every short line, which costs a third more time
            'EngineConfig.onnxruntime.intra_op_num_threads': THREADS})
        self.finder = self.engine._load_det_model()

    def _lines(self, image, top):
        import numpy as np
        w, h = image.size
        self.finder.limit_side_len = max(LOOK, round(LOOK * w / h / 1.42)) if w > h else LOOK      # a double page gets the same detail as two pages
        found = self.engine(np.ascontiguousarray(np.asarray(image)[:, :, ::-1]))                  # it expects blue first
        if getattr(found, 'txts', None) is None:
            return []
        return [(*box.min(axis=0) + (0, top), *box.max(axis=0) + (0, top), text.strip(), sure)
                for box, text, sure in zip(found.boxes, found.txts, found.scores) if sure >= SURE and any(c.isalnum() for c in text)]

    def read(self, image):
        """All the text on a page, one bubble per line, in manga reading order. Webtoons are read left to right."""
        w, h = image.size
        strips = _strips(image)
        bubbles = _bubbles([line for top, piece in strips for line in self._lines(piece, top)])
        if len(strips) > 1:
            bubbles = _order(bubbles, 0, manga=False)
        elif w > h:                          # two pages side by side: the right one comes first
            halves = [b for b in bubbles if b[0] + b[2] > w], [b for b in bubbles if b[0] + b[2] <= w]
            bubbles = [b for half in halves for b in _order(half, .04 * h)]
        else:
            bubbles = _order(bubbles, .04 * h)
        return '\n'.join(b[4] for b in bubbles)


# ---- pictures

class Pictures:
    def __init__(self):
        if not ready()['pictures']:
            raise ValueError('Looking at pictures is not set up yet. Run Setup again')
        import onnxruntime
        _quietly()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.add_session_config_entry('session.intra_op.allow_spinning', '0')
        self.model = onnxruntime.InferenceSession(str(MODELS / 'model.onnx'), options, providers=['CPUExecutionProvider'])
        with open(MODELS / 'selected_tags.csv', encoding='utf-8', newline='') as file:
            self.names = [(row['name'].replace('_', ' '), row['category']) for row in csv.DictReader(file)]

    def tags(self, image, least=.35):
        """What the picture shows, surest first. 0.35 is the limit the model's maker uses."""
        import numpy as np
        w, h = image.size
        parts = [image]
        if h > 2.5 * w:                      # a webtoon page would shrink to a thread, so look at three pieces
            tall = int(1.4 * w)
            parts = [image.crop((0, y, w, y + tall)) for y in (0, (h - tall) // 2, h - tall)]
        batch = []
        for part in parts:                   # same preparation as the maker's demo: white square, 448 wide, blue first, 0 to 255
            side = max(part.size)
            square = Image.new('RGB', (side, side), 'white')
            square.paste(part, ((side - part.width) // 2, (side - part.height) // 2))
            batch.append(np.asarray(square.resize((448, 448), Image.Resampling.BICUBIC), dtype=np.float32)[:, :, ::-1])
        sure = self.model.run(None, {self.model.get_inputs()[0].name: np.stack(batch)})[0].max(axis=0)
        found = [(name, round(float(s), 3)) for (name, kind), s in zip(self.names, sure) if kind == '0' and s >= least]
        return dict(sorted(found, key=lambda f: -f[1]))


# ---- setup

def ready():
    text = all((LIB / f'{name}-{version}.dist-info').is_dir() for name, version, _ in PACKAGES)
    pictures = all((MODELS / name).is_file() and (MODELS / name).stat().st_size == size for name, _, size, _ in FILES)
    missing = ['the part that reads the text'] * (not text) + ['the part that looks at the pictures'] * (not pictures)
    return {'text': text, 'pictures': pictures, 'missing': missing}


def _install():
    """Into our own folder, so nothing of Manga Drop changes. Swapped in whole, so a broken download leaves nothing half done."""
    new = DATA / 'lib.part'
    shutil.rmtree(new, ignore_errors=True)
    with tempfile.TemporaryDirectory() as folder:
        wanted = Path(folder, 'packages.txt')
        wanted.write_text(''.join(f'{n}=={v} --hash=sha256:{h}\n' for n, v, h in PACKAGES), encoding='utf-8')
        done = subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--require-hashes', '--only-binary', ':all:', '--disable-pip-version-check',
                               '--quiet', '--retries', '1', '--target', str(new), '-r', str(wanted)], capture_output=True, text=True, errors='replace')
    if done.returncode:
        print('  ' + (done.stderr.strip().splitlines() or [''])[-1], flush=True)      # for whoever helps with it
        raise OSError('the download did not finish')
    shutil.rmtree(LIB, ignore_errors=True)
    os.replace(new, LIB)


def _sum(path):
    with open(path, 'rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def _download(name, url, size, sha):
    """Carries on where an earlier try stopped."""
    target, part = MODELS / name, MODELS / f'{name}.part'
    MODELS.mkdir(parents=True, exist_ok=True)
    have = part.stat().st_size if part.exists() else 0
    if have < size:
        ask = urllib.request.Request(url, headers={'Range': f'bytes={have}-'} if have else {})
        try:
            answer = urllib.request.urlopen(ask, timeout=60)
        except OSError as e:
            raise OSError('the download site could not be reached') from e
        with answer, open(part, 'ab' if answer.status == 206 else 'wb') as file:
            shown = have = file.tell()
            while block := answer.read(1 << 20):
                file.write(block)
                have += len(block)
                if have - shown >= 40_000_000:
                    shown = have
                    print(f'  {have // 1_000_000} of {size // 1_000_000} MB', flush=True)
        if have < size:
            raise OSError('the download stopped early')
    if _sum(part) != sha:
        part.unlink()
        raise OSError('the download was damaged')
    os.replace(part, target)


def _try(what, *args):
    for left in (2, 1, 0):
        try:
            return what(*args)
        except OSError as e:
            if not left:
                raise
            print(f'  Trying again ({e})', flush=True)
            time.sleep(3)


def setup():
    """Fetches what is missing and checks that it works. True when everything is ready."""
    try:
        if not ready()['text']:
            print('Getting the part that reads the text (27 MB)...', flush=True)
            _try(_install)
        for name, url, size, sha in FILES:
            if not ((MODELS / name).is_file() and _sum(MODELS / name) == sha):
                if size > 1_000_000:
                    print(f'Getting the part that looks at the pictures ({size // 1_000_000} MB, this can take a while)...', flush=True)
                _try(_download, name, url, size, sha)
        print('Checking that it works...', flush=True)
        page = Image.new('RGB', (800, 1100), 'white')
        ImageDraw.Draw(page).text((150, 400), 'HELLO THERE', fill='black', font=ImageFont.load_default(70))
        if 'HELLO' not in Reader().read(page):
            raise ValueError('it could not read the test page')
        Pictures().tags(page)
    except Exception as e:                   # Comic Helper itself must still be installed
        print(f'Reading comics is not set up yet: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}', flush=True)
        return False
    print('Reading comics is ready.', flush=True)
    return True


if __name__ == '__main__':
    sys.exit(0 if '--setup' in sys.argv and setup() else 1)
