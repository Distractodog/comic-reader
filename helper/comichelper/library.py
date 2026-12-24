"""Reads comic file names and works out series, gaps, copies and likely matches. Never opens or changes a comic.

Most comics are one-offs, and every folder is judged on its own: nothing is matched across folders.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import os
from pathlib import Path
import re
import unicodedata

from . import names

NOT_ARTISTS = {'english', 'eng', 'en', 'cn', 'jp', 'chinese', 'japanese', 'korean', 'digital', 'translated', 'decensored', 'uncensored', 'color', 'colored'}
COMICS = {'.cbz', '.cbr', '.cb7', '.cbt', '.zip', '.rar', '.7z', '.pdf', '.epub'}
SYSTEM = ('$recycle.bin', 'system volume information', '__macosx', '.trash', '.spotlight-', '.fseventsd', '.temporaryitems', '.git', '.thumbnails')   # other dotted names, like ".singles", are the person's own
IMAGES = {'.jpg', '.jpeg', '.png', '.webp'}
SIMILAR_OVER = 100   # similar titles are only looked for in folders with more comics than this
MAX_NUMBER = 5000  # anything larger is a date or an id, not a chapter

NUM = r'(\d+(?:\.\d+)?)'
CH_WORD = r'(?:chapters?|chaps?|chp|ch|c|episodes?|ep|issue|part|pt|#)'
VOL_WORD = r'(?:volumes?|vols?|v|tome)'


def _marker(word):
    # "1-5" is a range; "1 - 5" only at the end, so "Ch 5 - 100 Ways" stays chapter 5.
    end = rf'(?:-(?:{word}[\s.]*)?{NUM}(?![\w.])|\s+-\s+(?:{word}[\s.]*)?{NUM}\s*$)?'
    return re.compile(rf'(?<![^\W\d_]){word}[\s.]*{NUM}{end}', re.I)


CHAPTER, VOLUME = _marker(CH_WORD), _marker(VOL_WORD)
CJK_CHAPTER = re.compile(rf'第?\s*{NUM}(?:-{NUM})?\s*[话話章回]')
CJK_VOLUME = re.compile(rf'第?\s*{NUM}(?:-{NUM})?\s*[卷巻集]')
BARE_END = re.compile(rf'^(.*\S)[\s-]+{NUM}(?:-{NUM})?$')
BARE_START = re.compile(rf'^{NUM}(?:-{NUM})?(?:\s*-\s+.*)?$')
BARE_MIDDLE = re.compile(rf'^(.+?)[\s-]+{NUM}(?:-{NUM})?\s+-\s+.+$')


@dataclass
class Item:
    path: Path
    folder: Path
    where: str             # the folder, as shown to the person
    series: str
    volume: tuple = None   # (first, last)
    chapter: tuple = None
    unsure: bool = False   # the number may just be part of the title
    tag: str = ''          # leading "[Artist]"
    pages: int = None
    credits: str = ''      # writer and artist named inside the comic
    tags: tuple = ()       # names from the person's tag list, surest first
    read: bool = False     # the pages have been read and tagged


def key(title):
    text = unicodedata.normalize('NFKD', title.casefold()).replace('&', 'and')
    text = re.sub(r'^the\s+', '', text)
    return ''.join(c for c in text if c.isalnum())


def plain(path):
    """The comic's own name: no ending, and without the tags we put at the end."""
    return names.strip(path.stem if path.suffix.lower() in COMICS else path.name)


def clean(name):
    text = unicodedata.normalize('NFKC', names.strip(name)).replace('_', ' ')
    text = re.sub(r'[–—~]', '-', text)
    text = re.sub(r'\bno\.\s*(?=\d)', '#', text, flags=re.I)
    text = re.sub(r'\b(?:19|20)\d\d([-.])\d\d?\1\d\d?\b', ' ', text)   # full dates
    text = re.sub(r'(?<=\d)v\d\b', '', text, flags=re.I)              # "012v2" is a corrected chapter 12
    text = re.sub(r'\[[^\]]*\]|\{[^}]*\}|【[^】]*】', ' ', text)
    text = re.sub(r'\((?!(?:19|20)\d\d\))[^)]*\)', ' ', text)      # keep "(2016)": it separates reboots
    text = re.sub(r'(?<!\d)\.|\.(?!\d)', ' ', text)
    text = re.sub(r'(?:\s*\((?:19|20)\d\d\))+\s*$', '', text)      # a year at the very end is only a date
    text = re.sub(r"(?<![\w'’])(?:season\s*|s)0*(\d{1,2})\b", r'Season \1', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip(' -,')


def _span(first, *lasts):
    first = float(first)
    last = next((float(x) for x in lasts if x), first)
    return (first, last if last > first else first) if first <= MAX_NUMBER and last <= MAX_NUMBER else None


def read(name):
    """Return (series, volume, chapter, unsure, labelled, rest) for one file or folder name.

    labelled: the number came with "ch" or "vol". rest: what follows the number, such as a chapter title.
    """
    text = clean(name)
    found, spots = {}, []
    unsure = True
    for kind, patterns in (('volume', (VOLUME, CJK_VOLUME)), ('chapter', (CHAPTER, CJK_CHAPTER))):
        for pattern in patterns:
            match = pattern.search(text)
            if match and _span(*match.groups()):
                found[kind] = _span(*match.groups())
                spots.append(match.span())
                # A lone "v2" or "C95" is often a version or an event; "v02" and "ch 2" are not.
                unsure = unsure and bool(re.match(r'[cv]\W*[1-9]', match.group(), re.I))
                break
    if found:
        spots.sort()
        between = text[spots[0][1]:spots[-1][0]] if len(spots) > 1 else ''
        rest = ' '.join(part.strip(' -,') for part in (between, text[spots[-1][1]:])).strip()
        return text[:spots[0][0]].strip(' -,('), found.get('volume'), found.get('chapter'), unsure, True, rest
    if re.search(r'\b(19|20)\d\d-\d\d?$', text):      # "Monthly 2019-05" is an issue date
        return text, None, None, False, False, ''
    for pattern in (BARE_START, BARE_END, BARE_MIDDLE):
        match = pattern.match(text)
        if match:
            groups = match.groups()
            title, numbers = ('', groups) if pattern is BARE_START else (groups[0], groups[1:])
            is_year = re.fullmatch(r'(19|20)\d\d', numbers[0])
            is_season = re.search(r'\bseason$', title, re.I)
            if _span(*numbers) and not is_year and not is_season:
                return title.strip(' -,'), None, _span(*numbers), True, False, text[match.end(match.lastindex):].strip(' -,')
    return text, None, None, False, False, ''


def parse(name):
    """Return (series, volume, chapter, unsure)."""
    return read(name)[:4]


def _folder_series(folder):
    """What a file called just "012" belongs to: its folder, or the one above when that is only "Volume 3"."""
    volume = None
    for place in (folder, folder.parent):
        series, vol, _, unsure = parse(place.name)
        volume = volume or (None if unsure else vol)
        if series:
            return (clean(place.name) if unsure else series), volume
    return '', volume


def _tag(name):
    match = re.match(r'\s*(?:\([^)]*\)\s*)?\[([^\]]+)\]', name)
    return match.group(1).strip() if match and key(match.group(1)) not in NOT_ARTISTS else ''


def scan(folders, skip=()):
    """Return (items, problems). skip: folders inside these to leave out."""
    items, problems, seen = [], [], set()
    for root in map(Path, folders):
        if not root.is_dir():
            problems.append(f'{root} could not be found')
            continue
        for where, subfolders, files in os.walk(root, onerror=lambda e: problems.append(f'{e.filename} could not be read')):
            here = Path(where)
            subfolders[:] = [d for d in subfolders if not d.casefold().startswith(SYSTEM) and here / d not in skip]
            paths = [here / f for f in files if Path(f).suffix.lower() in COMICS and not f.startswith('._')]
            pictures = sum(Path(f).suffix.lower() in IMAGES for f in files)
            if here != root and pictures >= 3 and not paths:   # fewer is just cover art
                paths = [here]
            for path in paths:
                if path in seen:
                    continue
                seen.add(path)
                name = names.strip(path.name if path == here else path.stem)
                series, volume, chapter, unsure = parse(name)
                if not series:
                    series, folder_volume = _folder_series(path.parent)
                    volume = volume or folder_volume
                shown = path.parent.relative_to(root)
                shown = str(shown) if shown.parts else root.name or str(root)
                items.append(Item(path, path.parent, shown, series or clean(name) or name, volume, chapter, unsure, _tag(name)))
    return items, problems


def _own_title(item):
    """The number was part of the name after all: treat the comic as a one-off."""
    name = plain(item.path)
    item.series, item.volume, item.chapter = clean(name) or name, None, None


def group_together(items):
    """Titles among these items, whatever folder they are in."""
    groups = defaultdict(list)
    for item in items:
        groups[key(item.series) or item.series].append(item)
    for members in list(groups.values()):
        numbered = [i for i in members if i.volume or i.chapter]
        if not numbered:
            continue
        unit = 'chapter' if any(i.chapter for i in numbered) else 'volume'
        have = _covered(getattr(i, unit) for i in numbered if getattr(i, unit))
        plain = [i for i in members if i not in numbered]
        if plain and have and min(have) > 1:           # "Title" next to "Title 2" is the first one
            have.add(1)
        else:
            plain = []
        # "Room 101" and "Room 305", or one lone "Summer 5", are titles rather than a series full of holes.
        if all(i.unsure for i in numbered) and (len(have) < 2 or len(have) < (max(have) - min(have) + 1) / 4):
            for item in numbered:
                _own_title(item)
        else:
            for item in plain:
                setattr(item, unit, (1.0, 1.0))
    groups.clear()
    for item in items:
        groups[key(item.series) or item.series].append(item)
    return [{'key': k, 'name': Counter(i.series for i in members).most_common(1)[0][0], 'items': members,
             'folder': members[0].folder, 'where': members[0].where, 'numbered': any(i.volume or i.chapter for i in members)}
            for k, members in groups.items()]


def by_folder(things, folder=lambda thing: thing['folder']):
    folders = defaultdict(list)
    for thing in things:
        folders[folder(thing)].append(thing)
    return folders


def group(items):
    """Return a list of title dicts, sorted by name. One-offs have 'numbered' False."""
    result = [title for members in by_folder(items, lambda i: i.folder).values() for title in group_together(members)]
    return sorted(result, key=lambda s: (s['name'].casefold(), s['where'].casefold()))


def _covered(spans):
    have = set()
    for first, last in spans:
        if first == last:
            # Split chapters (5.1, 5.2) stand for chapter 5; 5.5 and up are extras.
            if round(first % 1, 2) < 0.5:
                have.add(int(first))
        else:
            have.update(range(int(-(-first // 1)), int(last) + 1))
    return have


def strips(series):
    """Runs of owned and missing numbers, for chapters and for whole volumes."""
    items = series['items']
    chapters = _covered(i.chapter for i in items if i.chapter)
    volumes = _covered(i.volume for i in items if i.volume and not i.chapter)
    out = []
    for unit, have, start_matters in (('volume', volumes, True), ('chapter', chapters, not volumes)):
        if not have:
            continue
        low = 1 if start_matters else min(have)
        low = min(low, min(have))
        runs = []
        for n in range(low, max(have) + 1):
            owned = n in have
            if runs and runs[-1]['have'] == owned:
                runs[-1]['to'] = n
            else:
                runs.append({'from': n, 'to': n, 'have': owned})
        out.append({'unit': unit, 'runs': runs, 'missing': [r for r in runs if not r['have']]})
    return out


def runs_text(runs):
    text = ', '.join(str(r['from']) if r['from'] == r['to'] else f"{r['from']}-{r['to']}" for r in runs[:40])
    return text + (f' and {len(runs) - 40} more gaps' if len(runs) > 40 else '')


def incomplete(library):
    found = [s for s in library if any(strip['missing'] for strip in strips(s))]
    count = lambda s: sum(r['to'] - r['from'] + 1 for strip in strips(s) for r in strip['missing'])
    return sorted(found, key=count)     # nearly complete ones first: the easiest to finish


def duplicates(library):
    """Return [(series, [items that are the same chapter or volume])]."""
    out = []
    for series in library:
        same = defaultdict(list)
        for item in series['items']:
            number = (item.volume, item.chapter)
            same[number if any(number) else key(clean(plain(item.path)))].append(item)
        out += [(series, items) for items in same.values() if len(items) > 1]
    return out


def _tokens(name):
    return re.findall(r'\w+', re.sub(r'^the\s+', '', name.casefold()))


def _why(a, b):
    ta, tb = sorted((_tokens(a['name']), _tokens(b['name'])), key=len)
    digits = lambda s: re.sub(r'\d+', '', s['key'])
    if digits(a) == digits(b) and len(digits(a)) >= 3:
        return 'Same title with a different number'
    # One shared word only counts next to a real series: "Naruto" and "Naruto Shippuden", not "Summer" and "Summer Job".
    if tb[:len(ta)] == ta and len(''.join(ta)) >= 5 and (len(ta) > 1 or a['numbered'] or b['numbered']):
        return 'One title starts with the other'
    shared = len(os.path.commonprefix([ta, tb]))
    if shared >= 3 and len(''.join(ta[:shared])) >= 12:
        return 'The titles start the same way'
    # A typo changes one long word a little. "Frozen River" and "Frozen Sister" are simply different comics.
    different = [(x, y) for x, y in zip(ta, tb) if x != y]
    if len(ta) == len(tb) and len(different) == 1:
        x, y = different[0]
        if min(len(x), len(y)) >= 5 and x[0] == y[0] and not re.search(r'\d', x + y) and SequenceMatcher(None, x, y, autojunk=False).ratio() >= .7:
            return 'Almost the same spelling'
    return None


def lookalikes(library):
    """Return [(reason, [titles])] for different titles that probably belong together, in big folders only."""
    out = []
    for titles in by_folder(library).values():
        if sum(len(t['items']) for t in titles) > SIMILAR_OVER:
            out += _alike(titles)
            tags = defaultdict(list)
            for title in titles:
                for tag in {i.tag for i in title['items'] if i.tag}:
                    tags[tag].append(title)
            # A tag on most of the folder says nothing about which comics go together.
            out += [(f'All marked [{tag}]', members) for tag, members in sorted(tags.items()) if 3 <= len(members) <= len(titles) / 2]
    return out


def _alike(titles):
    blocks = defaultdict(set)
    for n, title in enumerate(titles):
        for token in [title['key'][:4], title['key'][:8]] + [t for t in _tokens(title['name']) if len(t) >= 4]:
            blocks[token].add(n)
    leader = list(range(len(titles)))

    def find(n):
        while leader[n] != n:
            n = leader[n]
        return n

    reasons = {}
    for members in blocks.values():
        if len(members) > 80:      # a word this common says nothing
            continue
        for a in members:
            for b in members:
                if a < b and (a, b) not in reasons:
                    reasons[a, b] = _why(titles[a], titles[b])
                    if reasons[a, b]:
                        leader[find(b)] = find(a)
    groups, why = defaultdict(list), {}
    for n in range(len(titles)):
        groups[find(n)].append(titles[n])
    for (a, _), reason in reasons.items():
        if reason:
            why.setdefault(find(a), reason)
    return [(why[n], members) for n, members in groups.items() if len(members) > 1]


def match(library, title):
    """Series that fit a title typed by a person, best first."""
    wanted = key(title)
    if len(wanted) < 2:
        return []
    exact = [s for s in library if s['key'] == wanted]
    if exact:
        return exact
    inside = [s for s in library if wanted in s['key'] or (len(s['key']) >= 4 and s['key'] in wanted)]
    if inside:
        return inside[:200]
    scored = [(SequenceMatcher(None, wanted, s['key']).ratio(), n) for n, s in enumerate(library)]
    return [library[n] for score, n in sorted(scored, reverse=True)[:3] if score >= .7]
