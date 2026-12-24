"""The person's own list of tags: pasted in, tidied up, searched. Saved to one file, with undo.

One tag per line: "horror*, scary, spooky = meant to frighten". The first word is the tag, the rest mean the same,
* puts it in file names, and what follows " = " is its meaning. Commas can also just separate tags: see _read().
"""
from collections import defaultdict
from dataclasses import astuple, dataclass, replace
from itertools import combinations
from pathlib import Path
import re
import threading
import unicodedata

from .names import read_json, save_json

HISTORY = 50
LIST_LINE, LIST_ALONE = 13, 5      # this many words between commas is a list of tags, not one tag; fewer if it is the only line
BULLET = re.compile(r'^(?:[-–—•·●○◦▪■‣⁃]\s*|#+(?:\s+|$)|\d{1,3}[.)]\s+)+')
MEANING = re.compile(r'\s+=(?:\s+|$)')
IRREGULAR = {'men': 'man', 'women': 'woman', 'children': 'child', 'wolves': 'wolf', 'werewolves': 'werewolf', 'elves': 'elf', 'wives': 'wife',
             'housewives': 'housewife', 'knives': 'knife', 'thieves': 'thief', 'people': 'person', 'feet': 'foot', 'teeth': 'tooth', 'mice': 'mouse'}
SPELLING = {'colour': 'color', 'grey': 'gray', 'humour': 'humor', 'armour': 'armor', 'theatre': 'theater', 'neighbour': 'neighbor', 'favourite': 'favorite',
            'moustache': 'mustache', 'pyjama': 'pajama', 'shoujo': 'shojo', 'shounen': 'shonen', 'mahou': 'maho'}
SAME = [line.split(', ') for line in '''sci fi, science fiction, sf
slice of life, sol, everyday life, daily life
girls love, yuri, gl, shojo ai
boys love, yaoi, bl, shonen ai
isekai, another world, other world
rpg, role playing game
post apocalyptic, post apocalypse
4 koma, yonkoma, four panel
gender bender, gender swap, gender change
mecha, giant robot
high school, hs
cat girl, nekomimi, neko girl
video game, videogame, gaming
time travel, time slip
revenge, vengeance
romcom, romantic comedy
virtual reality, vr
artificial intelligence, ai
reincarnation, rebirth
office worker, salaryman
magical girl, maho shojo
demon king, demon lord, maou
gore, gory
funny, comedy, humor
scary, horror
dystopia, dystopian
myth, mythology
historical, history, period piece'''.splitlines()]
SMALL = {'of', 'the', 'a', 'an', 'and', 'in'}
NOT = {'no', 'non', 'not', 'without', 'anti'}


@dataclass(frozen=True)
class Tag:
    name: str
    also: tuple = ()        # other words for the same thing
    star: bool = False      # goes in file names
    meaning: str = ''


def _key(word):
    """The same for "Sci-Fi" and "sci fi"."""
    text = re.sub(r"['’]", '', unicodedata.normalize('NFKC', word).casefold()).replace('&', ' and ')
    return ' '.join(re.sub(r'[^\w+#]|_', ' ', text).split()) or text.strip()


def _one(word):
    """"stories" -> "story". Both forms only have to come out the same, so "movie" becomes "movy"."""
    if word in IRREGULAR:
        return IRREGULAR[word]
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        word = word[:-2] if re.search(r'(?:x|ch|sh|ss|z)es$', word) else word[:-1]
    if len(word) > 3:
        word = re.sub(r'ie$', 'y', re.sub(r'oe$', 'o', word))
    return word


def _single(word):
    return ' '.join(map(_one, _key(word).split()))


def _spelled(word):
    """For finding repeats only: accents and British spellings do not count either."""
    text = ''.join(c for c in unicodedata.normalize('NFKD', _key(word)) if not unicodedata.combining(c))
    return ' '.join(SPELLING.get(w, w) for w in map(_one, text.split()))


SAME_AS = {_spelled(word).replace(' ', ''): n for n, words in enumerate(SAME) for word in words}


def _word(text):
    """A tag as it is kept. Whatever this takes off is what reading a pasted line takes off, so text() can be pasted back."""
    text, before = re.sub(r'\s+', ' ', MEANING.sub(' ', re.sub(r'[{}\x00-\x1f\ufeff\u200b]', ' ', text))), None
    while text != before:
        before, text = text, BULLET.sub('', text.strip(' *"“”:;.='))
    return text


def _unique(words, name=''):
    """Words without repeats or the tag's own name."""
    found = {_key(name): ''}
    for word in words:
        if word:
            found.setdefault(_key(word), word)
    return tuple(word for word in found.values() if word)


def _read(text, split=None):
    """Pasted text as (tags, how many lines were read as plain lists of separate tags).

    Commas separate tags, rather than give other words for one tag, when the line
    - has 13 words or more, or 5 when it is the only line
    - has a * after a later word, or ends with a comma
    and never when it has a " = ". split True or False decides it for every line instead.
    """
    lines = [re.sub('[，、]', ',', line.strip()) for line in text.replace('\ufeff', '').splitlines()]
    lines = [line for line in lines if line and not re.match(r'#+\s', line) and not (line.endswith(':') and not MEANING.search(line))]
    dots = sum(bool(re.match(r'\*\s', line)) for line in lines)
    if dots > 1 and dots > len(lines) / 2:              # "* " in front of most lines is a bullet, not a star
        lines = [re.sub(r'^\*\s+', '', line) for line in lines]
    found, lists = [], 0
    for line in lines:
        words, *meaning = MEANING.split(line, maxsplit=1)
        parts = [BULLET.sub('', part.strip()) for part in words.split(',')]
        full = [part for part in parts if _word(part)]
        many = len(full) >= (LIST_ALONE if len(lines) == 1 else LIST_LINE)
        starred = [part.startswith('*') or part.endswith('*') for part in full]
        if not full:
            continue
        if not meaning and len(full) > 1 and (split if split is not None else many or any(starred[1:]) or not parts[-1]):
            lists += 1
            full[0] = re.sub(r'^[^:]+:\s+', '', full[0])        # "Genres: horror, comedy"
            found += [Tag(_word(part), (), star) for part, star in zip(full, starred)]
        else:
            name = _word(full[0])
            found.append(Tag(name, _unique(map(_word, full[1:]), name), starred[0], ' '.join(''.join(meaning).split())))
    return [tag for tag in found if tag.name], lists


def _join(tag, other):
    """tag, with everything other had."""
    return Tag(tag.name, _unique((*tag.also, other.name, *other.also), tag.name), tag.star or other.star, tag.meaning or other.meaning)


def _deletes(text):
    return {text, *(text[:n] + text[n + 1:] for n in range(len(text)))}


def _slip(a, b):
    """One letter missing, doubled, swapped or wrong. Strict, because "hunter" and "hunger" are both real. a, b: lists of words."""
    if len(a) == len(b):
        different = [(x, y) for x, y in zip(a, b) if x != y]
        if len(different) != 1:
            return False
        a, b = different[0]
    else:
        a, b = ''.join(a), ''.join(b)
    a, b = sorted((a, b), key=len)
    if a[0] != b[0] or len(b) - len(a) > 1 or re.search(r'\d', a + b) or b.startswith(a):
        return False
    n = next(n for n in range(len(a) + 1) if a[n:n + 1] != b[n:n + 1])
    if len(a) < len(b):
        return a[n:] == b[n + 1:] and len(a) >= (5 if b[n] == b[n - 1] else 6)
    return len(a) >= 6 and a[n:n + 2] == b[n:n + 2][::-1] and a[n + 2:] == b[n + 2:] or len(a) >= 7 and a[n + 1:] == b[n + 1:]


class TagList:
    def __init__(self, file):
        self.file = Path(file)
        self.hints = self.file.with_name(self.file.stem + '-suggested.json')     # apart, so a long read never rewrites the list itself
        self.lock = threading.RLock()
        saved = read_json(self.file, {})
        self.apart = {tuple(pair) for pair in saved.get('apart', [])}            # keys of names the person said are different
        self.history = saved.get('history', [])
        self._use(self._unpack(saved.get('tags', [])))
        hints = read_json(self.hints, {})
        self.wanted, self.dismissed = hints.get('wanted', {}), set(hints.get('dismissed', []))

    @staticmethod
    def _unpack(rows):
        return [Tag(name, tuple(also), star, meaning) for name, also, star, meaning in rows]

    def _use(self, tags):
        exact, single = {}, {}
        for tag in tags:
            exact.setdefault(_key(tag.name), tag)
            single.setdefault(_single(tag.name), tag)
        for tag in tags:                                 # a tag's own name goes before another tag's other words
            for word in tag.also:
                exact.setdefault(_key(word), tag)
                single.setdefault(_single(word), tag)
        self.close = {_spelled(w).replace(' ', '') for t in tags for w in (t.name, *t.also)}
        self._now = tags, exact, single                  # in one step: searches run in other threads

    def _change(self, tags, what, apart=None):
        """Save first, then use it."""
        apart = self.apart if apart is None else apart
        before = {'what': what, 'tags': [astuple(t) for t in self.tags], 'apart': sorted(self.apart)}
        self._keep(tags, apart, [*self.history, before][-HISTORY:])

    def _keep(self, tags, apart, history):
        save_json(self.file, {'tags': [astuple(t) for t in tags], 'apart': sorted(apart), 'history': history})
        self.apart, self.history = apart, history
        self._use(tags)

    def _get(self, name):
        tag = next((t for t in self.tags if t.name == name), None) or self.find(name)
        if not tag:
            raise ValueError(f'"{name}" is not on the list')
        return tag

    @property
    def tags(self):
        return list(self._now[0])

    def load(self, text, add=False, split=None):
        """Read a pasted list. Without add it becomes the whole list, exactly as pasted: a line taken out is a tag taken out,
        and joined words stay joined because text() shows them after their tag. With add nothing is taken away, and a
        pasted word that was joined to a tag before stays joined. "These are different" answers are kept either way.
        split: None decides line by line whether commas separate tags, True always, False never.

        Returns added (new tags), joined (repeats put together), total, removed, words (other words on the list),
        lists (lines read as separate tags), apart (words that belonged to another tag and are now tags themselves).
        """
        found, lists = _read(text, split)
        if not found:
            raise ValueError('No tags were found in that text')
        with self.lock:
            old = {_key(t.name) for t in self.tags}
            tags, joined = {_key(t.name): t for t in self.tags} if add else {}, 0
            home = {_key(w): k for k, t in reversed(tags.items()) for w in t.also}
            fresh = set()
            for tag in found:
                key = _key(tag.name)
                key = key if key in tags else home.get(key, key)
                if key in tags:
                    joined += key in fresh or key != _key(tag.name)
                    tags[key] = replace(_join(tags[key], tag), meaning=tag.meaning or tags[key].meaning)
                else:
                    tags[key] = tag
                fresh.add(key)
            exact = self._now[1]
            apart = [t.name for k, t in tags.items() if k not in old and k in exact and _key(exact[k].name) in tags]
            result = {'added': len(tags.keys() - old), 'joined': joined, 'total': len(tags), 'removed': len(old - tags.keys()),
                      'words': sum(len(t.also) for t in tags.values()), 'lists': lists, 'apart': apart}
            if list(tags.values()) != self.tags:
                self._change(list(tags.values()), 'Added to the list' if add else 'Changed the list')
            return result

    def text(self):
        """The list as it can be pasted back. A bare " =" keeps a long line from being read as a list of separate tags."""
        lines = []
        for tag in self.tags:
            line = ', '.join((tag.name + '*' * tag.star, *tag.also))
            long = len(tag.also) + 1 >= (LIST_ALONE if len(self.tags) == 1 else LIST_LINE)
            lines.append(line + (f' = {tag.meaning}' if tag.meaning else ' =' if long else ''))
        return '\n'.join(lines)

    def find(self, word):
        """The tag with this name or other word, whatever the capitals, hyphens or plural. No guessing."""
        _, exact, single = self._now
        return exact.get(_key(word)) or single.get(_single(word)) if _key(word) else None

    def wider(self, word):
        """Names of the tags a search for word should match: "school" also finds "high school"."""
        tag = self.find(word)
        wanted = {_single(w) for w in ([word, tag.name] if tag else [word])} - {''}
        found = {tag.name} if tag else set()
        for other in self.tags:
            for text in map(_single, (other.name, *other.also)):
                for w in wanted:
                    before, inside, _ = f' {text} '.partition(f' {w} ')
                    if inside and not NOT & set(before.split()):     # "human" is not "non-human"
                        found.add(other.name)
        return found

    def lookalikes(self):
        """Likely repeats, [{'a', 'b', 'why'}]. Related tags and opposites are left alone."""
        tags = self.tags
        spelled = [_spelled(t.name) for t in tags]
        joined = [s.replace(' ', '') for s in spelled]
        found = {}

        def pairs(keys, why):
            groups = defaultdict(list)
            for n, key in keys:
                if key is not None and n not in groups[key]:
                    groups[key].append(n)
            for members in groups.values():
                for a, b in combinations(sorted(members), 2):
                    if tuple(sorted((_key(tags[a].name), _key(tags[b].name)))) not in self.apart and (reason := why(a, b)):
                        found.setdefault((a, b), reason)

        def same(a, b):
            if _key(tags[a].name).replace(' ', '') == _key(tags[b].name).replace(' ', ''):
                return 'The same word with and without a space'
            if _single(tags[a].name).replace(' ', '') == _single(tags[b].name).replace(' ', ''):
                return 'One is the plural of the other'
            return 'Two spellings of the same word'

        pairs(enumerate(joined), same)
        names = defaultdict(list)
        for n, key in enumerate(joined):
            names[key].append(n)
        for n, tag in enumerate(tags):
            for word in tag.also:
                for m in names.get(_spelled(word).replace(' ', ''), []):
                    if m != n:
                        pairs([(n, 0), (m, 0)], lambda a, b: f'"{word}" is already another word for {tag.name}')
        pairs(((n, SAME_AS.get(key)) for n, key in ((n, k) for n, k in enumerate(joined)) if key in SAME_AS), lambda a, b: 'Two names for the same thing')
        order = {}
        for n, text in enumerate(spelled):
            words = [w for w in text.split() if w not in SMALL]
            if 2 <= len(words) <= 3 and 'to' not in words:       # "enemies to lovers" is not "lovers to enemies"
                order[n] = ' '.join(sorted(words))
        pairs(order.items(), lambda a, b: 'The same words in another order')
        pairs(((n, cut) for n, key in enumerate(joined) if len(key) >= 5 for cut in _deletes(key)),
              lambda a, b: _slip(spelled[a].split(), spelled[b].split()) and 'Almost the same spelling')
        return [{'a': tags[a].name, 'b': tags[b].name, 'why': why} for (a, b), why in sorted(found.items())]

    def merge(self, keep, gone):
        """gone and its other words become other words for keep."""
        with self.lock:
            keep, gone = self._get(keep), self._get(gone)
            if keep is gone:
                raise ValueError('That is the same tag twice')
            self._change([_join(t, gone) if t is keep else t for t in self.tags if t is not gone], f'Joined {gone.name} to {keep.name}')

    def rename(self, old, new):
        """The old name stays as another word for it."""
        if re.search('[{},，、]', new) or MEANING.search(new):
            raise ValueError('A tag cannot have a comma, { } or = in it')
        new = _word(new)
        if not new:
            raise ValueError('Give the tag a name')
        with self.lock:
            tag, key = self._get(old), _key(new)
            if any(_key(t.name) == key and t is not tag for t in self.tags):
                raise ValueError(f'"{new}" is already on the list. Join the two instead')
            changed = replace(tag, name=new, also=_unique((*tag.also, tag.name), new))
            swap = lambda k: key if k == _key(tag.name) else k
            self._change([changed if t is tag else t for t in self.tags], f'Renamed {tag.name} to {new}', {tuple(sorted(map(swap, p))) for p in self.apart})

    def separate(self, a, b):
        """The person says these are different: stop asking."""
        with self.lock:
            a, b = self._get(a), self._get(b)
            self._change(self.tags, f'Kept {a.name} and {b.name} apart', self.apart | {tuple(sorted((_key(a.name), _key(b.name))))})

    def star(self, name, on):
        with self.lock:
            tag = self._get(name)
            if tag.star != bool(on):
                self._change([replace(t, star=bool(on)) if t is tag else t for t in self.tags], f'{"Put" if on else "Took"} {tag.name} {"in" if on else "out of"} file names')

    def can_undo(self):
        """What undo would take back, in words, or ''."""
        return self.history[-1]['what'] if self.history else ''

    def undo(self):
        """Take back the last change to the list. Returns what it was."""
        with self.lock:
            if not self.history:
                raise ValueError('There is nothing to undo')
            last = self.history[-1]
            self._keep(self._unpack(last['tags']), {tuple(pair) for pair in last['apart']}, self.history[:-1])
            return last['what']

    def _known(self, word):
        return self.find(word) or _spelled(word).replace(' ', '') in self.close

    def _save_hints(self):
        save_json(self.hints, {'wanted': self.wanted, 'dismissed': sorted(self.dismissed)})

    def suggest(self, word, title):
        """A word the AI wanted for this comic that is not on the list."""
        word = _word(word.replace(',', ' '))
        key = _single(word)
        with self.lock:
            if not key or len(word) > 40 or key in self.dismissed or self._known(word):
                return
            titles = self.wanted.setdefault(key, {'name': word, 'titles': []})['titles']
            if title not in titles:
                titles.append(title)
                self._save_hints()

    def suggested(self):
        """[{'name', 'count', 'titles': the first 10}], most wanted first."""
        with self.lock:
            left = [w for w in self.wanted.values() if not self._known(w['name'])]
        left.sort(key=lambda w: (-len(w['titles']), w['name'].casefold()))
        return [{'name': w['name'], 'count': len(w['titles']), 'titles': w['titles'][:10]} for w in left]

    def accept(self, word):
        """Put a suggested word on the list. undo makes it a suggestion again."""
        word = _word(word.replace(',', ' '))
        if not word:
            raise ValueError('Give the tag a name')
        with self.lock:
            if not self.find(word):
                self._change([*self.tags, Tag(word)], f'Added {word}')

    def dismiss(self, word):
        key = _single(_word(word.replace(',', ' ')))
        with self.lock:
            self.dismissed.add(key)
            self.wanted.pop(key, None)
            self._save_hints()
