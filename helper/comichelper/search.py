"""Works out which comics a sentence asks for. Plain rules only, so the same words always mean the same thing."""
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path
import random
import re
import unicodedata

from . import library as lib

LONG, SHORT = 60, 20           # what "not the long ones" and "something short" mean, in pages
NUMBER = {w: n for n, w in enumerate('one two three four five six seven eight nine ten'.split(), 1)} | {'dozen': 12, 'twenty': 20}
GENERIC = {'comic', 'comics', 'manga', 'mangas', 'library', 'collection', 'books', 'files', 'stuff', 'main'}     # "in my comics" means all of them, even with a folder called Comics
NOT = set('not no without except excluding exclude minus isnt arent dont doesnt havent hasnt wasnt nor never skip remove drop hide non outside nothing none neither'.split())
CONTEXT = {**dict.fromkeys('by author authors artist artists writer writers drawn'.split(), 'by'), **dict.fromkeys('in inside from within into folder folders subfolder subfolders outside compare'.split(), 'in'),
           **dict.fromkeys('tagged tag tags'.split(), 'tag'), **dict.fromkeys('about with involving featuring having containing'.split(), 'about')}
LINKS = set('and or nor plus the my a an any both either these those all of also called named following is are only just then as well anything everything'.split())
GRAMMAR = NOT | set(CONTEXT) | LINKS | GENERIC | set(NUMBER) | set('''
i me you your we us it its he she him her his their them they this that there here who whom what whats which where wheres when why how do does did done have has had am be been being was were
will would could should can cant may might must need want wants wanted like likes liked love please pls thanks thank thx hi hey hello yo ok okay yes yeah yep nope sure so but if than too very really quite
to at on off for up out over under above below between around more less most least fewer fewest many much few lot lots some every each another other others else same different
show see give get find look looking looks tell list name names named title titles word words open pull bring grab gather collect group put copy move merge combine throw lump make made create build start set
sort sorted order ordered arrange arranged split count total average number numbers page pages long longer longest short shorter shortest length big bigger biggest largest large small smaller smallest fullest full
first second third last next previous latest newest newer oldest older new old recent recently added random series one ones off offs oneoff oneoffs oneshot oneshots standalone volume volumes vol chapter chapters ch issue issues
add adding gimme lemme wanna gonna feel feeling mood own owned incomplete complete completed finish finished unfinished missing gap gaps hole holes duplicate duplicates duplicated twice copies double doubles similar alike related belong belongs belonging together goes go going connected linked
thing things something nothing item items wat wats whichever whatever read reading unread tonight today now again still yet already actually instead rather mean meant change call back
good best great nice cool better better worst favourite favorite recommend recommended suggest suggestion pick choose surprise include including also maybe perhaps exactly roughly page paged half
anyone anybody someone everyone know think say said ask asked question kind kinds sort sorts type types way far long ago pictures tidy clean rename delete start starts starting begin begins beginning end ends
common top gb mb size sizes space time take hours download across lets let id ive im youre theres thats hows ill use using try own single separate collections place places subfolder subfolders results result rest only ever got getting
theyre those contents content inside stored keep kept there anywhere somewhere everywhere wait oh hmm no alphabetical alphabetically reverse reversed backwards descending ascending least most length bit'''.split())
FIXABLE = ['biggest', 'smallest', 'longest', 'shortest', 'folder', 'folders', 'series', 'incomplete', 'missing', 'duplicates', 'similar', 'pages', 'author', 'authors', 'except', 'without', 'random', 'comics', 'together', 'between']
SHORT_FORMS = {'and', 'just', 'only', 'the', 'one', 'ones', 'actually', 'what', 'how', 'about', 'wait', 'or', 'in'}
N = r'(\d[\d,]*)'
P = r'(?:[\s-]*(?:pages?|pgs?)\b)?'
NOT_COMICS = r'(?!\s*(?:comics|files|books|titles)\b)'
RANGES = [(rf'\b(?:between|from)\s+{N}\s*(?:and|to|-)\s*{N}{P}|{N}\s*(?:-|to)\s*{N}[\s-]*pages?\b', 'both'),
          (rf'\b(?:at least|minimum(?: of)?)\s+{N}{P}{NOT_COMICS}', 'low'), (rf'\b(?:over|above|more than|longer than|greater than|bigger than)\s+{N}{P}{NOT_COMICS}', 'above'),
          (rf'\b(?:at most|up to|maximum(?: of)?|no more than)\s+{N}{P}{NOT_COMICS}', 'high'), (rf'\b(?:under|below|less than|fewer than|shorter than|smaller than)\s+{N}{P}{NOT_COMICS}', 'below'),
          (rf'\b(?:about|around|roughly)\s+{N}{P}{NOT_COMICS}', 'near'), (rf'{N}\s*(?:\+[\s-]*(?:pages?\b)?|or more\b(?:\s+pages)?|or longer\b)|{N}[\s-]*pages?\s+(?:or more|or longer|and up|plus)\b', 'low'),
          (rf'{N}[\s-]*pages?\s+(?:or less|or fewer|or shorter|and under)\b', 'high'), (rf'(?:exactly\s+)?{N}[\s-]*pages?\b', 'same')]
COUNT = r'(\d+|' + '|'.join(NUMBER) + ')'
ORDERS = [('random', r'\brandom(?:ly)?\b|\bsurprise me\b|\b(?:pick|choose|recommend|suggest)\s+(?:me\s+)?(?:a|an|one|some|something|anything)\b|\bwhat (?:should|can|could) i read\b|\bsomething (?:\w+ )?to read\b'),
          ('fewest', r'\b(?:shortest|fewest pages|smallest first|short(?:er)? (?:ones?|comics?|stuff|reads?|things)|(?:by|sort\w*) (?:shortest|fewest)|(?:are|is|quite|really|very) short)(?: first)?\b'),
          ('most', r'\b(?:longest|most pages|biggest first|long(?:er)? (?:ones?|comics?|stuff|reads?|things)|(?:are|is|quite|really|very) long|how long (?:is|are|was|were)(?: they| these| those| it)?)(?: first)?\b'),
          ('author', r'\b(?:sort\w*|order\w*|arrange\w*|group\w*|list\w*)\b[^.]*?\bby (?:the )?(?:author|artist|writer)s?(?: names?)?\b|\bby (?:author|artist)s?\W*$'),
          ('folder', r'\b(?:sort\w*|order\w*|arrange\w*|group\w*|list\w*)\b[^.]*?\bby (?:the )?folders?(?: names?)?\b|^\W*by folders?\W*$'),
          ('newest', r'\b(?:newest|most recent|recently added|latest added|last added|added (?:recently|lately|last)|(?:sort\w*|order\w*) by (?:date|newest|latest|when \w+ \w+ added))(?: first)?\b'), ('oldest', r'\boldest(?: first)?\b'),
          ('name', r'\b(?:sort\w*|order\w*|arrange\w*|list\w*)\b[^.]*?\bby (?:the )?(?:names?|titles?|alphabet)\b|\balphabetical(?:ly)?(?: order)?\b|\ba (?:to|-) z\b|^\W*by (?:name|title)\W*$'),
          ('most', r'\bby (?:the |their )?(?:pages?(?: count| number)?|length|number of pages)\b|\bpage counts?\b'), ('-name', r'\bz (?:to|-) a\b'),
          ('reverse', r'\b(?:reversed?|backwards|the other way(?: (?:a?round))?|other way (?:a?round)|descending|opposite order)\b')]
FLIP = {'most': 'fewest', 'fewest': 'most', 'newest': 'oldest', 'oldest': 'newest'}
SAY_ORDER = {'most': 'Longest first', 'fewest': 'Shortest first', 'name': 'By name', '-name': 'By name, Z to A', 'author': 'By author', '-author': 'By author, Z to A', 'folder': 'By folder', '-folder': 'By folder, Z to A',
             'newest': 'Newest first', 'oldest': 'Oldest first', 'random': 'At random'}


@lru_cache(50_000)
def words(text):
    text = unicodedata.normalize('NFKD', re.sub("['’`]", '', text or '').casefold())
    return ' '.join(re.findall(r'[^\W_]+', ''.join(c for c in text if not unicodedata.combining(c))))


def fold(name):
    """"Action & Adventure" and "action and adventure" are the same folder."""
    return ' '.join(w for w in words(name).split() if w != 'and')


def has(text, wanted):
    return f' {wanted} ' in f' {text} '


@lru_cache(5_000)
def places(where):
    """Every name a folder answers to: "Read/Romance" is also "Read" and "Romance"."""
    parts = Path(where).parts
    return {fold(name): name for a in range(len(parts)) for b in range(a + 1, len(parts) + 1) if fold(name := str(Path(*parts[a:b])))}


def item_words(item):
    return ' | '.join((words(lib.plain(item.path)), words(item.where), words(item.credits)))


def credited(item):
    """Names from "[Artist]", "[Group (Artist)]" and the credits inside the comic."""
    names = [*re.split(r'[()\[\],、&]', item.tag), *(item.credits or '').split(',')]
    return {words(n): n.strip() for n in names if len(words(n)) > 1 and lib.key(n) not in lib.NOT_ARTISTS}


def authors(items):
    found, shown = Counter(), {}
    for item in items:
        for key, name in credited(item).items():
            found[key] += 1
            shown.setdefault(key, name)
    return [(shown[key], n) for key, n in sorted(found.items(), key=lambda pair: (-pair[1], pair[0]))]


@dataclass(frozen=True)
class Part:
    """One thing asked for. value holds alternatives: any of them will do."""
    kind: str
    value: tuple = ()
    want: bool = True
    say: str = ''

    @property
    def label(self):
        return self.say or ' or '.join(map(str, self.value))

    @property
    def id(self):
        return ('' if self.want else 'not ') + f'{self.kind}: {self.label if self.kind != "pages" else self.text}'

    @property
    def text(self):
        yes = self.want
        if self.kind == 'pages':
            low, high = self.value
            text = (f'{low:,} pages' if low == high else f'{low:,} to {high:,} pages') if low is not None and high is not None else f'Under {high + 1:,} pages' if low is None else f'Over {low - 1:,} pages'
            return text if yes else f'Not {text}'
        if self.kind == 'form':
            return {'series': 'Only series', 'one-off': 'Only one-offs', 'complete': 'Series without gaps', 'incomplete': 'Series with gaps'}[self.value[0]]
        if self.kind == 'sort':
            return SAY_ORDER[self.value[0]]
        plain = {'nopages': 'No page count', 'noauthor': 'No author', 'untagged': 'Not read yet', 'ids': self.say, 'limit': f'First {self.value[0]:,}' if self.kind == 'limit' else ''}
        if self.kind in plain:
            return plain[self.kind]
        yes_no = {'folder': ('Folder', 'Not in folder'), 'author': ('By', 'Not by'), 'tag': ('Tag', 'Not'), 'title': ('Name has', 'Name without'), 'series': ('Title', 'Not'), 'starts': ('Name starts with', 'Name does not start with')}
        return f'{yes_no[self.kind][not yes]}: {self.label}'


@dataclass
class Request:
    """What a message asks: which comics (parts), and what to do with them."""
    parts: list = field(default_factory=list)
    do: str = ''               # '' lists them. The others are the functions in chat.DO
    name: str = ''             # of the new folder
    number: int = None         # "do I have Steel Fang 4"
    smallest: bool = False
    counting: bool = False     # "how many"
    only: bool = False         # a new folder of exactly the comics on screen
    everything: bool = False   # asked for the whole library
    unknown: list = field(default_factory=list)      # words that meant nothing
    lost: bool = False         # one of them was what the question is about
    notes: list = field(default_factory=list)
    offers: list = field(default_factory=list)       # other messages worth trying
    removing: bool = False
    asked: str = ''            # the message
    source: str = ''           # a new folder of the copies, or of similar titles: the function in chat.DO that finds them

    def of(self, *kinds, want=True):
        return [p for p in self.parts if p.kind in kinds and p.want == want]


class Shelf:
    """The library's own names, to recognise in a sentence."""
    def __init__(self, library, taglist=None):
        self.library, self.taglist = library, taglist
        self.items = [i for t in library for i in t['items']]
        self.folders = {}
        for where in {t['where'] for t in library}:
            for key, name in places(where).items():
                self.folders.setdefault(key, name)
        self.authors = {words(name): name for name, _ in authors(self.items)}
        self.series = {words(t['name']): t['name'] for t in library if t['numbered']}
        self.titles = {words(t['name']): t['name'] for t in library}
        self.names = [words(lib.plain(i.path)) for i in self.items]
        self.tag_names = {words(n): n for n in [t.name for t in getattr(taglist, 'tags', None) or []] + [n for i in self.items for n in i.tags]}
        self.vocabulary = {w for text in (*self.names, *self.folders, *self.authors, *self.tag_names) for w in text.split()}
        self.read = sum(i.read for i in self.items)

    def tag(self, text):
        """(name, every tag name that counts as it) or None."""
        found = self.taglist.find(text) if self.taglist else None
        if found:
            return found.name, tuple(sorted({found.name} | set(self.taglist.wider(text) or ())))
        name = self.tag_names.get(words(text))
        return (name, (name,)) if name else None

    def author_of(self, item):
        """Shown in lists. "Rain by Kuro" counts when Kuro is a known name."""
        names = list(credited(item).values())
        after = re.search(r' by (.+)$', words(lib.plain(item.path)))
        if not names and after:
            names = [self.authors[after[1]]] if after[1] in self.authors else []
        return ', '.join(names)

    def titled(self, items, whole=False):
        """The titles these comics belong to. whole keeps every issue, which checking for gaps needs."""
        kept = {id(i) for i in items}
        out = [(t, [i for i in t['items'] if id(i) in kept]) for t in self.library]
        return [t if whole else {**t, 'items': inside} for t, inside in out if inside]


def holds(part, item, title):
    kind, value = part.kind, part.value
    if kind == 'folder':
        return any(fold(f) in places(item.where) for f in value)
    if kind == 'author':
        return any(has(item_words(item), words(a)) for a in value)
    if kind == 'tag':
        return bool(set(value) & set(item.tags))
    if kind == 'title':
        return any(has(words(lib.plain(item.path)), words(w)) for w in value)
    if kind == 'typed':                  # typed into the form's box, so half a word will do
        return any(words(w) in words(lib.plain(item.path)) for w in value)
    if kind == 'starts':
        return words(item.series).startswith(value)
    if kind == 'series':
        return title['key'] in map(lib.key, value)
    if kind == 'ids':
        return str(item.path) in value
    if kind == 'pages':
        return (value[0] or 0) <= item.pages <= (float('inf') if value[1] is None else value[1])
    if kind == 'nopages':
        return not item.pages
    if kind == 'untagged':
        return not item.read
    if kind == 'form':
        return title['numbered'] == (value[0] != 'one-off') and (value[0] in ('series', 'one-off') or (value[0] == 'incomplete') == any(s['missing'] for s in lib.strips(title)))
    raise ValueError('That search has something in it I do not know')


@dataclass
class Found:
    items: list
    no_length: int = 0        # left out because their length is unknown
    unread: int = 0           # left out because they have no tags yet
    read: int = 0             # comics the tags could be checked for


def pick(shelf, parts):
    """The comics that fit every part. Folders, authors and titles of the same kind are alternatives."""
    one_of, each = {}, []
    order, limit = order_of(parts), None
    for part in parts:
        if part.kind == 'sort':
            continue
        if part.kind == 'limit':
            limit = part.value[0]
        elif part.want and part.kind in ('folder', 'author', 'series', 'starts'):
            one_of.setdefault(part.kind, []).append(part)
        else:
            each.append(part)
    each.sort(key=lambda p: (p.kind == 'form', p.kind == 'pages', p.kind == 'tag'))      # what is left out is counted among comics that fit otherwise
    out = Found([])
    unsigned = any(p.kind == 'noauthor' for p in each)
    each = [p for p in each if p.kind != 'noauthor']
    for title in shelf.library:
        for item in title['items']:
            if not all(any(holds(p, item, title) for p in group) for group in one_of.values()):
                continue
            if unsigned and (credited(item) or shelf.author_of(item)):
                continue
            tagged = False
            for part in each:
                if part.kind == 'pages' and not item.pages:
                    out.no_length += 1
                    break
                if part.kind == 'tag':
                    if not item.read and not item.tags:
                        out.unread += 1
                        break
                    out.read += not tagged
                    tagged = True
                if holds(part, item, title) != part.want:
                    break
            else:
                out.items.append(item)
    out.items = arranged(shelf, out.items, order)[:limit]
    return out


def order_of(parts):
    """As asked, or else by length when lengths were asked about."""
    limits = next((p.value for p in parts if p.kind == 'pages'), None)
    return next((p.value[0] for p in parts if p.kind == 'sort'), '' if limits is None else 'fewest' if limits[0] is None else 'most')


def added(item):
    try:
        return item.path.stat().st_mtime
    except OSError:
        return 0


def arranged(shelf, items, order):
    items = sorted(items, key=lambda i: words(lib.plain(i.path)))
    if order == 'random':
        return random.sample(items, len(items))
    if order in ('most', 'fewest'):
        return sorted(items, key=lambda i: (not i.pages, (i.pages or 0) * (-1 if order == 'most' else 1)))
    if order in ('newest', 'oldest'):
        return sorted(items, key=added, reverse=order == 'newest')
    if order and order.strip('-') in ('name', 'author', 'folder'):
        key = {'name': lambda i: words(lib.plain(i.path)), 'author': lambda i: words(shelf.author_of(i)), 'folder': lambda i: words(i.where)}[order.strip('-')]
        items = sorted(items, key=key, reverse=order[0] == '-')
        return sorted(items, key=lambda i: not key(i))           # no author: last either way
    return items


def nested(shelf, first, second):
    """Folders that are in one of the first and one of the second: Romance and Unread give Unread/Romance."""
    wheres = {t['where'] for t in shelf.library}
    inside = lambda names: {w for w in wheres if any(fold(n) in places(w) for n in names)}
    a, b = inside(first), inside(second)
    whole = [n for n in second if inside([n]) <= a] or [n for n in first if inside([n]) <= b]
    return whole if whole and inside(whole) == a & b else sorted(a & b)


@dataclass
class Token:
    word: str
    start: int
    end: int
    comma: bool = False        # something like a comma stands before it
    used: object = None


@dataclass
class Match:
    first: int
    last: int
    choices: dict              # kind -> value
    part: Part = None
    context: str = None


class Reader:
    """Reads one message. Names from the library come first, then lengths, order and numbers, then words that nearly fit."""
    def __init__(self, text, shelf, base=None):
        self.shelf, self.base = shelf, base
        self.request = Request()
        self.matches = []
        text = re.sub(r'^\W*(?:no|nope)(?:,|(?=\W+(?:wait|the|i|actually|just|only)\b))', ' ', text, flags=re.I)
        text = re.sub(r'(?<!\d)\+|&', ' and ', re.sub(r'[“”]', '"', text))
        text = re.sub(r'\b(everything|anything|all|every\w*)\s+but\b(?!\s+(?:not|only|just|under|over))', r'\1 except', text, flags=re.I)
        text = re.sub(r'\b(?:other than|apart from|aside from|leav(?:e|ing) out|tak(?:e|ing) out|get rid of|rather than|instead of|besides)\b', 'except', text, flags=re.I)
        self.text = re.sub(r'\bnot (?:just|only)\b', ' ', text, flags=re.I)

    def split(self):
        fixed = lambda m: m[0] if len(words(m[0])) < 5 or words(m[0]) in GRAMMAR | self.shelf.vocabulary else next(iter(get_close_matches(words(m[0]), FIXABLE, 1, .85)), m[0])
        self.text = re.sub(r"[^\W_]+(?:['’`][^\W_]+)*", fixed, self.text)
        self.tokens, end = [], 0
        for m in re.finditer(r"[^\W_]+(?:['’`][^\W_]+)*", self.text):
            self.tokens.append(Token(words(m[0]).replace(' ', ''), m.start(), m.end(), bool(re.search(r'[,;:.!?\n](?:\s|$)', self.text[end:m.start()]))))
            end = m.end()

    # Which tokens are taken, and by what

    def take(self, first, last, choices, part=None):
        match = Match(first, last, choices, part)
        for token in self.tokens[first:last + 1]:
            token.used = match
        self.matches.append(match)
        return match

    def take_text(self, pattern, part):
        """Take whatever part(match) makes of the free words the pattern finds."""
        for m in re.finditer(pattern, self.masked(), re.I):
            inside = [n for n, t in enumerate(self.tokens) if t.start < m.end() and t.end > m.start() and not t.used]
            made = part(m) if inside else None
            if made:
                self.take(inside[0], inside[-1], {}, made)

    def masked(self):
        """The message with library names blanked out, so a comic called "Missing" does not look like a question."""
        text = list(self.text)
        for m in (m for m in self.matches if m.last >= m.first):
            a, b = self.tokens[m.first].start, self.tokens[m.last].end
            text[a:b] = '@' + ' ' * (b - a - 1)
        return ''.join(text)

    def context(self, first, last):
        n = last + 1
        while n < len(self.tokens) and (self.tokens[n].used and self.tokens[n].used.first > last or self.tokens[n].word in LINKS):
            n += 1
        ahead = n < len(self.tokens) and re.fullmatch(r'(?:sub)?folders?', self.tokens[n].word) and not self.tokens[n].comma
        n, linked = first - 1, self.tokens[first].comma
        while n >= 0:
            token = self.tokens[n]
            if token.used:
                if not linked and self.tokens[n].used.part:
                    break
                n, linked = token.used.first, False
            elif token.word.startswith('folder') and n and self.tokens[n - 1].used and not linked:
                break                                # "the Horror folder ghost": the folder has its name already
            elif token.word in CONTEXT:
                found = CONTEXT[token.word]
                return 'in' if ahead and found == 'about' else found
            elif token.word in LINKS:
                linked = linked or token.word in ('and', 'or', 'nor', 'plus')
            else:
                break
            linked = linked or token.comma
            n -= 1
        return 'in' if ahead else None

    # Names from the library

    def exact(self):
        shelf, tokens = self.shelf, self.tokens
        for size in range(min(9, len(tokens)), 0, -1):
            for first in range(len(tokens) - size + 1):
                last = first + size - 1
                span = tokens[first:last + 1]
                if any(t.used for t in span) or 'and' in (span[0].word, span[-1].word):
                    continue
                told, key = ' '.join(t.word for t in span), ' '.join(t.word for t in span if t.word != 'and')
                comma = any(t.comma for t in span[1:])
                choices = {}
                if key in shelf.folders and comma <= (',' in shelf.folders[key]) and not (span[0].word == 'read' and first and tokens[first - 1].word == 'to'):
                    choices['folder'] = shelf.folders[key]
                if not comma:
                    if told in shelf.authors:
                        choices['author'] = shelf.authors[told]
                    if told in shelf.series:
                        choices['series'] = shelf.series[told]
                    elif size > 1 and told in shelf.titles and not any(told.endswith(f' by {a}') for a in shelf.authors):
                        choices['title'] = shelf.titles[told]
                    if tag := shelf.tag(self.text[span[0].start:span[-1].end]):
                        choices['tag'] = tag
                if not choices:
                    continue
                if all(t.word in GRAMMAR or t.word.isdigit() and 'folder' not in choices for t in span):       # "new", "read", "short": only when it is plainly meant as a name
                    near = self.context(first, last)
                    kind = {'in': 'folder', 'by': 'author', 'tag': 'tag'}.get(near)
                    alone = all(t in span or self.base and t.word in SHORT_FORMS for t in tokens)
                    called = last + 1 < len(tokens) and tokens[last + 1].word in ('folder', 'subfolder') or first and tokens[first - 1].word in ('folder', 'called')
                    if size > 1 and ('tag' in choices or 'folder' in choices):
                        kind = next(k for k in ('folder', 'tag') if k in choices)
                    if kind not in choices and not (alone and 'folder' in choices) or key in GENERIC and not called or tokens[first].word == 'new' and re.search(r'\bnew (?:sub)?(?:folder|collection)\b', self.text, re.I):
                        continue
                    choices = {kind if kind in choices else 'folder': choices.get(kind) or choices['folder']}
                self.take(first, last, choices)

    def loosely(self):
        """Half a name, a typo, or a word that is in some comics' names."""
        tokens = self.tokens
        for size in (4, 3, 2, 1):
            for first in range(len(tokens) - size + 1):
                last = first + size - 1
                span = tokens[first:last + 1]
                near = self.context(first, last)
                plain = [t.word in GRAMMAR for t in span]           # "full colour folder": such words count only as part of a folder's name
                if any(t.used or t.word in LINKS or t.word in CONTEXT for t in span) or all(plain) or any(plain) and near != 'in' or any(t.comma for t in span[1:]) or size == 1 and span[0].word.isdigit():
                    continue
                told = ' '.join(t.word for t in span)
                choices = self.nearly(told, self.text[span[0].start:span[-1].end], near)
                if choices:
                    self.take(first, last, choices)

    def nearly(self, told, typed, near):
        shelf = self.shelf
        note = lambda name: self.request.notes.append(f'I read "{typed}" as {name}.')
        whole = lambda names: {k: v for k, v in names.items() if has(k, told)}
        parts = {k: v for k, v in whole(shelf.folders).items() if len(Path(v).parts) == 1}
        flat = told.replace(' ', '')
        if near != 'by' and parts and (near == 'in' or len(told) >= 4):
            if near != 'in':
                note('the ' + folder_text(list(parts.values())))
                self.request.offers.append(f'comics with {typed} in the name')
            return {'folder': tuple(parts.values())}
        for kind, names in (('folder', shelf.folders), ('author', shelf.authors), ('series', shelf.series), ('tag', shelf.tag_names)):
            if len(flat) >= 4 and (same := [v for k, v in names.items() if k.replace(' ', '') == flat]):
                return {kind: shelf.tag(same[0]) if kind == 'tag' else same[0]}
        if near == 'by' and any(has(k, told) for k in shelf.authors) or near is None and len(told) >= 4 and whole(shelf.authors) and not any(has(n, told) for n in shelf.names):
            return {'author': typed}
        if near not in ('by', 'in', 'tag') and any(has(n, told) for n in shelf.names):
            return {'title': typed}
        if len(told) < 4 or all(w in shelf.vocabulary for w in told.split()):
            return {}
        kinds = {'folder': (shelf.folders, .8), 'author': (shelf.authors, .8), 'tag': (shelf.tag_names, .85), 'series': (shelf.series, .8), 'title': (shelf.titles if ' ' in told else {w: w for n in shelf.names for w in n.split()}, .85)}
        for kind in {'in': ['folder'], 'by': ['author'], 'tag': ['tag']}.get(near, kinds):
            names, cutoff = kinds[kind]
            if close := get_close_matches(told, names, 1, cutoff):
                name = names[close[0]]
                note('the ' + folder_text([name]) if kind == 'folder' else name)
                return {kind: shelf.tag(name) if kind == 'tag' else name}
        return {}

    # Lengths, order, numbers

    def fixed(self):
        request = self.request

        def pages(kind):
            def make(m):
                n = [int(x.replace(',', '')) for x in m.groups() if x]
                low, high = {'both': (min(n), max(n)), 'low': (n[0], None), 'above': (n[0] + 1, None), 'high': (None, n[0]), 'below': (None, n[0] - 1), 'near': (int(n[0] * .85), int(n[0] * 1.15)), 'same': (n[0], n[0])}[kind]
                return Part('pages', (low, high))
            return make
        for pattern, kind in RANGES:
            self.take_text(pattern, pages(kind))

        def length(m):
            long = m[1].casefold().startswith('long')
            request.notes.append(f'I took {"long" if long else "short"} to mean {LONG if long else SHORT} pages or {"more" if long else "less"}.')
            return Part('pages', (LONG, None) if long else (None, SHORT))
        no = r'(?<=\bnot )|(?<=\bexcept )|(?<=\bwithout )|(?<=\bremove )|(?<=\bskip )|(?<=\bdrop )|(?<=\bno )|(?<=\bexcluding )'
        self.take_text(rf'(?:{no})(?:the |any |too |really |very |that )*(long|short)(?:er|est)?\b(?:\s+(?:ones?|comics?|stuff))?', length)
        self.take_text(r'(?:(?<=\bsomething )|(?<=\banything ))(?:really |very |nice and )?(short|long)\b', length)
        self.take_text(r'\b(?:no|without(?: an?y?)?|missing|unknown|have no|has no)\s+(?:known\s+)?page (?:counts?|numbers?)\b', lambda m: Part('nopages'))
        self.take_text(r'\b(?:no|without(?: an?y?)?|missing|unknown)\s+(?:known\s+|listed\s+)?(?:author|artist|writer)s?\b', lambda m: Part('noauthor'))
        self.take_text(r'\b(?:untagged|no tags|without(?: any)? tags|not tagged(?: yet)?(?=\W*$)|not (?:been )?read by you)\b', lambda m: Part('untagged'))
        self.take_text(r'\b(?:start|starts|starting|begin|begins|beginning) with (?:the letter )?["\']?(\w+)', lambda m: Part('starts', (words(m[1]),)))
        number = lambda m: Part('limit', (NUMBER.get(m[1].casefold()) or int(m[1]),)) if m[1] != '0' else None
        self.take_text(rf'\b(?:first|top)\s+{COUNT}\b(?!\s*pages)', number)
        self.take_text(rf'\b{COUNT}(?=\s+(?:random|shortest|longest|newest|oldest)\b)', number)
        self.take_text(rf'(?<=random )(?:\w+ )?{COUNT}\b', number)
        self.take_text(r'(?<!vol )(?<!chapter )\b(\d+)(?=\s+(?:\w+\s+|@\s+){0,3}(?:comics|ones|books)\b)', number)
        if re.search(r'\b(?:random (?:one|comic|manga)|(?:pick|choose|recommend|suggest) (?:me )?(?:a|an|one))\b', self.masked(), re.I) and not request_has(self.matches, 'limit'):
            self.matches.append(Match(0, -1, {}, Part('limit', (1,))))
        for name, pattern in ORDERS:
            if not request_has(self.matches, 'sort') or name == 'reverse':
                self.take_text(pattern, lambda m: Part('sort', (name,)))

    def typed_names(self):
        """"with ghost in the title", "called It" and quotes: exactly these words."""
        def named(text, folder=False):
            key = lib.key(text)
            if folder and fold(text) in self.shelf.folders:
                return Part('folder', (self.shelf.folders[fold(text)],))
            same = [t['name'] for t in self.shelf.library if t['key'] == key and key]
            return Part('series', (same[0],)) if same else Part('title', (text,))
        self.take_text(r'\b(?:(?:with|containing|have|has|having)\s+)?(?:the words?\s+)?["\']?((?:(?!\bwith |\bhave |\bhas |\bcomics |\bones |\bany(?:thing)? |\bnot |\bwithout |,)[^"])+?)["\']?\s+in (?:the |their |its )?(?:titles?|names?)\b',
                       lambda m: Part('title', tuple(w.strip() for w in re.split(r'\bor\b', m[1]) if words(w))) if words(m[1]) else None)
        self.take_text(r'\b(folder )?(?:called|named|titled)\s+["\']?([^"\'?!,]+?)["\']?\s*(?=$|[?!,]|\b(?:by|in|from|under|over)\b)', lambda m: named(m[2], m[1]) if words(m[2]) else None)
        self.take_text(r'"([^"]+)"', lambda m: Part('title', (m[1],)) if words(m[1]) and fold(m[1]) not in self.shelf.folders and words(m[1]) not in self.shelf.authors and not self.shelf.tag(m[1]) else None)
        if m := re.fullmatch(r'\W*do i have (?:the |a |an )?(.+?)\W*', self.text, re.I):
            if words(m[1]) in self.shelf.titles and words(m[1]) not in ('copies', 'duplicates', 'gaps'):
                self.take_text(re.escape(m[1]), lambda _: named(m[1]))

    # Putting it together

    def decide(self, match):
        """Which of the things a name could be, going by the words around it."""
        choices = match.choices
        order = {'in': ['folder', 'author', 'tag'], 'by': ['author', 'folder'], 'tag': ['tag', 'folder'], 'about': ['tag', 'title', 'folder']}.get(match.context, ['series', 'author', 'folder', 'tag', 'title'])
        if 'tag' in choices and 'author' in choices and match.context is None:
            order = ['tag', *order]
        kind = next((k for k in [*order, *choices] if k in choices))
        if kind == 'folder' and match.context is None and 'tag' in choices and self.shelf.read:
            base = self.base
            placed = [m.choices['folder'] for m in self.matches if m.context == 'in' and 'folder' in m.choices]
            placed = placed and not nested(self.shelf, [n for f in placed for n in ([f] if isinstance(f, str) else f)], [choices['folder']])
            beside = any(m is not match and 'tag' in m.choices and 'folder' not in m.choices and abs(self.matches.index(m) - self.matches.index(match)) == 1 and m.context is None for m in self.matches)
            earlier = base and (base.of('tag') and not base.of('folder') or base.of('folder') and not re.match(r'\W*(?:and|add|also|or|what about|how about|actually|no|i meant?|make|change|same)\b|.*\binstead\b', self.text, re.I)
                                and not nested(self.shelf, [v for p in base.of('folder') for v in p.value], [choices['folder']]))
            if placed or beside or earlier:
                kind = 'tag'
        value = choices[kind]
        if kind == 'folder' and match.context == 'by':
            kind = 'author'                          # her folder has her name, and looking for an author looks at folder names too
        if kind == 'tag' and any(has(n, words(value[0])) for n in self.shelf.names):
            self.request.offers.append(f'comics with {value[0]} in the name')
        if kind in ('folder', 'tag') and 'folder' in choices and 'tag' in choices and match.context != 'tag':
            place = choices['folder'] if isinstance(choices['folder'], str) else choices['folder'][0]
            other = f'comics tagged {choices["tag"][0]}' if kind == 'folder' else f'what is in the {place} folder'
            if match.context != 'in' and not (self.base and any(p.kind == kind and place in p.value for p in self.base.parts)):
                self.request.notes.append(f'I took "{choices["tag"][0]}" as the {kind}, not the {"tag" if kind == "folder" else "folder"}.')
            self.request.offers.append(other)
        if kind == 'tag':
            return Part('tag', value[1], True, value[0])
        return Part(kind, value if isinstance(value, tuple) else (value,))

    def strangers(self):
        """Whatever else follows "by" is a name too, even if no comic has it."""
        run = []
        for n, token in [*enumerate(self.tokens), (len(self.tokens), None)]:
            if token and not token.used and token.word not in GRAMMAR and not token.word.isdigit() and not (run and token.comma) and self.context(n, n) == 'by':
                run.append(n)
                continue
            if token and not token.used and run and not token.comma and (token.word not in GRAMMAR or self.text[token.start].isupper()) and not token.word.isdigit():
                run.append(n)
                continue
            if run:
                self.take(run[0], run[-1], {'author': self.text[self.tokens[run[0]].start:self.tokens[run[-1]].end]})
                run = [n] if token and not token.used and token.word not in GRAMMAR and self.context(n, n) == 'by' else []

    def prepare(self):
        self.split()
        self.typed_names()
        self.exact()
        self.fixed()
        self.loosely()
        self.strangers()

    def finish(self):
        request = self.request
        self.matches.sort(key=lambda m: m.first)
        for m in self.matches:
            m.context = self.context(m.first, m.last) if m.last >= m.first else None
        for m in self.matches:
            m.part = m.part or self.decide(m)
        self.read_through()
        for n, token in enumerate(self.tokens):
            if token.used or token.word in GRAMMAR or token.word.isdigit():
                continue
            request.unknown = list(dict.fromkeys([*request.unknown, self.text[token.start:token.end]]))
            before = self.tokens[n - 1].word if n else ''            # "missing from bleach": the question is about the word, so nothing else will do
            request.lost = request.lost or self.context(n, n) in ('in', 'by', 'tag') or before in ('from', 'of', 'for', 'is', 'does', 'have', 'like', 'about')
        for m in self.matches:                                       # "do I have Steel Fang 4"
            if m.part.kind == 'series':
                issue = r'(?:vol\w*|ch\w*|issue|number|#|no\.?)'
                after = re.match(rf'\s*{issue}?\s*(\d+)\b(?!\s*(?:pages|to|-))', self.text[self.tokens[m.last].end:], re.I) or re.search(rf'\b{issue}\s*(\d+)\b', self.masked(), re.I)
                request.number = int(after[1]) if after else None
        return request

    def read_through(self):
        """Left to right: what is wanted, what is not, and what "or" joins."""
        request, shelf = self.request, self.shelf
        negative, hits, link, prep, last = '', 0, '', '', None
        starts = {m.first: m for m in self.matches if m.last >= m.first}
        parts, n = [m.part for m in self.matches if m.last < m.first], 0
        while n < len(self.tokens):
            token = self.tokens[n]
            if token.comma:
                link = link or ','
            match = starts.get(n)
            if match is None:
                word = token.word
                if word in NOT:
                    negative, hits, prep = word, 0, 'in' if word == 'outside' else ''
                    request.removing = request.removing or word in ('remove', 'drop', 'hide')
                    link = ''
                elif word in ('and', 'plus', 'or', 'nor'):
                    link = 'or' if word in ('or', 'nor') else 'and'
                elif word in ('but', 'only', 'just', 'that', 'which', 'then', 'who'):
                    negative = '' if hits or word in ('but', 'only', 'just') else negative
                elif word in CONTEXT:
                    prep = CONTEXT[word]
                    if hits and not (link in ('and', 'or') and last and prep == last.context):
                        negative = ''
                n += 1
                continue
            part, more = match.part, ''
            if part.kind in ('sort', 'limit', 'form', 'nopages', 'noauthor', 'untagged'):
                negative = ''
            elif negative and hits:
                if part.kind == 'pages' and link != 'or' or link == ',' and negative in ('not', 'no', 'isnt', 'arent', 'dont') and not self.list_ends(match):
                    negative = ''
            if negative:
                low, high = part.value if part.kind == 'pages' else (0, 0)
                if part.kind == 'pages' and (low is None or high is None):
                    part = Part('pages', (None, low - 1) if high is None else (high + 1, None))
                else:
                    part = replace(part, want=False)
                hits += 1
            before = parts[-1] if parts and last else None
            if before and part.want and before.want:
                if link == 'or' and part.kind == before.kind and part.kind in ('tag', 'title'):
                    n_back = 1
                    while len(parts) > n_back and parts[-n_back - 1].kind == part.kind and parts[-n_back - 1].want and getattr(last, 'link', '') == ',':
                        n_back += 1
                        last = getattr(last, 'before', None)
                    group = [*parts[-n_back:], part]
                    parts[-n_back:] = []
                    part = Part(part.kind, tuple(dict.fromkeys(v for p in group for v in p.value)), True, ' or '.join(p.label for p in group))
                elif link == 'or' and part.kind != before.kind and part.kind not in ('sort', 'limit', 'pages'):
                    request.notes.append(f'I can only look for comics that fit both "{before.label}" and "{part.label}", not either one.')
                elif part.kind == before.kind == 'folder' and not link and prep == 'in' and re.search(r'\b(?:in|inside|within|from)\b', self.text[self.tokens[last.last].end:token.start], re.I) and (both := nested(shelf, before.value, part.value)):
                    parts.pop()                                  # "romance in unread"
                    part = Part('folder', tuple(both))
                elif part.kind == before.kind == 'folder' and link and len(Path(part.value[0]).parts) > 1:      # "read and unread romance"
                    twin = fold(f'{before.value[0]} {Path(part.value[0]).name}')
                    if twin in shelf.folders:
                        parts[-1] = Part('folder', (shelf.folders[twin],))
            match.link, match.before = link, last
            if part.kind == 'folder':
                parts += [Part('folder', (v,), part.want) for v in part.value]
            else:
                parts.append(part)
            last, link, prep = match, '', ''
            n = match.last + 1
        if m := re.search(r'\b(?:outside|not in|except) (?:of )?(?:her|his|their|its|that) (?:own )?folder\b', self.text, re.I):
            parts += [Part('folder', (shelf.folders[fold(v)],), False) for p in parts if p.kind == 'author' and p.want for v in p.value if fold(v) in shelf.folders]
        for part in parts:
            join(request.parts, part)

    def list_ends(self, match):
        """"not comedy, romance or horror": the list after "not" carries on to its "or"."""
        run = [m for m in self.matches if m.first >= match.first]
        between = [self.text[self.tokens[a.last].end:self.tokens[b.first].start] for a, b in zip(run, run[1:])]
        return bool(re.match(r'(?:\W*,\W*\|)*\W*\b(?:and|or)\W+(?:the\W+)?\|', '|'.join([*between, ''])))


def request_has(matches, kind):
    return any(m.part and m.part.kind == kind for m in matches)


def join(parts, part):
    """Add a part, giving way where only one can hold."""
    if part.kind == 'pages' and part.want:
        old = next((p for p in parts if p.kind == 'pages' and p.want), None)
        if old:                                                  # "over 20 but under 40"
            low, high = (b if a is None else a for a, b in zip(part.value, old.value))
            if low is None or high is None or low <= high:
                parts.remove(old)
                part = Part('pages', (low, high))
    if part.kind in ('sort', 'limit', 'form', 'pages') and part.want:
        parts[:] = [p for p in parts if p.kind != part.kind or not p.want]
    if part not in parts:
        parts.append(part)


def folder_text(names, last='and'):
    return listed(names, last) + (' folders' if len(names) > 1 else ' folder')


def listed(names, last='and'):
    names = list(names)
    return ', '.join(names[:-1]) + f' {last} ' + names[-1] if len(names) > 1 else ''.join(names)


def describe(parts):
    """" in the Horror folder by Kuro, not tagged comedy, under 40 pages": what a list holds, for the end of "12 comics"."""
    of = lambda want, *kinds: [p for p in parts if p.kind in kinds and p.want == want]
    values = lambda found: [v for p in found for v in p.value]
    close, after = [], []
    form = of(True, 'form')
    if found := of(True, 'series'):
        close.append('called ' + listed(values(found), 'or'))
    if found := of(True, 'folder'):
        close.append('in the ' + folder_text(values(found)))
    if found := of(True, 'author'):
        close.append('by ' + listed(values(found), 'or'))
    if found := of(True, 'tag'):
        close.append('tagged ' + listed(p.label for p in found))
    if found := of(True, 'title', 'typed'):
        close.append('with ' + listed(' or '.join(f'"{v}"' for v in p.value) for p in found) + ' in the name')
    if found := of(True, 'starts'):
        close.append(f'starting with {found[0].label}')
    if found := of(True, 'noauthor', 'nopages', 'untagged'):
        close.append(listed({'noauthor': 'without an author', 'nopages': 'without a page count', 'untagged': 'that I have not read yet'}[p.kind] for p in found))
    if found := of(True, 'ids'):
        close.append(f'({found[0].say})')
    if form:
        close.append({'series': 'in series', 'one-off': 'that are one-offs', 'complete': 'in series without gaps', 'incomplete': 'in series with gaps'}[form[0].value[0]])
    for kind, start in (('folder', 'not in the '), ('author', 'not by '), ('tag', 'not tagged '), ('title', 'without '), ('series', 'not '), ('starts', 'not starting with ')):
        if found := of(False, kind):
            after.append(start + (folder_text(values(found), 'or') if kind == 'folder' else listed((f'"{p.label}"' if kind == 'title' else p.label for p in found), 'or')) + (' in the name' if kind == 'title' else ''))
    for part in (p for p in parts if p.kind == 'pages'):
        text = part.text[0].lower() + part.text[1:]
        after.append(text if text[0] in 'uo' else f'with {text}')
    return ''.join(f' {c}' for c in close) + ''.join((', ' if close or n else ' ') + a for n, a in enumerate(after))


MAKE = (r'\b(?:make|create|build|gather|collect|set up|start)\b.*\b(?:folder|collection)\b|'
        r"^(?!\W*(?:what|which|do|does|did|are|is|show|pull up)\b)(?!.*\b(?:similar|alike|related|belong)\b).*\b(?:pull|bring|put|gather|collect|combine|merge|grab|throw|lump|group)\b.*\b(?:from|into one|together with|together|into one)\b|\b(?:in|into) one place\b|"
        r"\b(?:put|copy|move|sort|combine|merge|group)\b.*\b(?:in|into|to)\s+(?:an?|one|new|its own|their own|my)\b.*\b(?:folder|collection)\b")      # not "sort the Romance folder by pages"
CALLED = (r'\b(?:called|named|call (?:it|that)|name (?:it|that))\s+(?:"(.+?)"|\'(.+?)\'(?=\W|$)|(.+?)(?=\s+(?:with|for|from|containing|that|by|using|of (?:all|every\w*|the|my|comics|stuff|things)|and (?:put|add|copy|use))\b|[,.;!?](?:\s|$)|\s*$))')
SUPERLATIVE = r'(?:biggest|largest|smallest|fullest|most|fewest|least)'
SIZES = rf'\b{SUPERLATIVE}\b.*\b(?:sub)?folders?\b|\b(?:sub)?folders?\b.*\b{SUPERLATIVE}\b'
# What to do with the comics, most telling words first. "@" stands for a name from the library.
DOES = [('sizes', SIZES + r'|^(?:and |so |ok |okay )*(?:which|what) (?:sub)?folder(?: is it)?\W*$'),
        ('compare', r'\bcompare\b|\bwhich (?:one |folder |of them |of those )?(?:has|have) (?:more|the most)\b|\bwhich (?:one )?is bigger\b'),
        ('across', r'\b(?:same|dup\w*|copies|twice)\b.*\b(?:different|across|more than one|two|multiple|several)\b.*\bfolders?\b|\b(?:dup\w*|copies) across\b|\b(?:anything|any|which|what|comics|something)\b.*\bin both\b'),
        ('where', r'\bwhere(?:s| is| are| was)?\b|\b(?:which|what) (?:sub)?folders? (?:is|are|was|were|has|have) (?:it|that|this|they|these|those|@)|\bsplit (?:across|over|between)\b|\bfolders? (?:is|are) (?:it|they|that|those|these) in\b'),
        ('tags', r'\b(?:what|which|list|all|show|how many|my|most|see)\b(?:(?!\bby\b).)*\btags?\b|^\W*tags\W*$'),
        ('authors', r'\b(?:who|which|what|list|all|how many|most|common|my|top|see|show)\b(?:(?!\b(?:sort\w*|by|these|those|with)\b).)*\b(?:authors?|artists?|writers?)\b|\bwho (?:made|drew|wrote|writes|draws|is (?:it|that|this) by)\b|^\W*(?:authors|artists)\W*$'),
        ('size', r'\b(?:gb|gigabytes?|megabytes|mb|disk|space)\b|\bhow big (?:is|are)\b'),
        ('total', r'\baverage\b|\btotal\b.*\bpages?\b|\bpages in total\b|\bhow many pages\b|\bpage count (?:of|for)\b|\bhow long (?:would|will|does) it take\b|\bhow (?:much|many hours)\b.*\bread'),
        ('copies', r'\bduplicat|\btwice\b|\bcopies\b|\bcopy of\b|\bsame comics?\b|\bdoubles?\b|\b(?:are|is)\b.*\bthe same\b|\btwo of the same\b'),
        ('similar', r'\btogether\b|\bbelong|\bgoes? with\b|\brelated\b|\bsimilar\b|\balike\b|\bconnect|\blinked\b|\blike @'),
        ('complete', r'\bwithout (?:any )?gaps\b|\bno gaps\b|\bnot missing\b|^(?!.*\b(?:not|isnt|arent|incomplete|missing)\b).*\b(?:which|what|show|list|only|all|my|the)\b.*\b(?:complete|finished)\b'),
        ('gaps', r'\bincomplete|\bmissing\b|\bgaps?\b|\bholes?\b|\bunfinished|\bcomplete\b|\bfinish(?:ed|ing)?\b|\bclosest to\b'),
        ('folders', r'\b(?:which|what|list|show|all|how many|see)\b.*\b(?:sub)?folders\b|^\W*folders\W*$')]
EVERYTHING = r'\b(?:everything|overview|library|collection)\b|\bhow many (?:comics|manga|series|one.?offs)?\b|\b(?:all|list|show|see|my|every)\b.*\b(?:comics|manga|books|series|titles)\b|^\W*(?:all|comics|show all|list)\W*$|\bwhat (?:comics|manga|series) do i have\b'


def read(question, shelf, base=None):
    """The request in one message, on its own. base only helps when a word could be a folder or a tag."""
    name = ''
    making = re.search(MAKE, question, re.I) or base and base.do == 'make' and re.search(r'\b(?:call|name) (?:it|that)\b', question, re.I)
    if making:
        if m := re.search(CALLED, question, re.I):
            name = (m[1] or m[2] or m[3]).strip()
            question = question[:m.start()] + ' ' + question[m.end():]
        question = re.sub(r'\b(?:an?|the|one|my)?\s*(?:new|separate|single|different|own)?\s*(?:sub)?(?:folder|collection)\b', ' ; ', question, count=1, flags=re.I)
    reader = Reader(question, shelf, base)
    reader.prepare()
    plain = re.sub("['’]", '', reader.masked())
    do = 'make' if making else next((do for do, pattern in DOES if re.search(pattern, plain.strip(), re.I)), '')
    if do in ('sizes', 'folders', 'where') and re.search(r'\bcomics?\b.*\bfolder @|@ folder', plain) and not re.search(SIZES, plain, re.I) and do != 'where':
        do = ''
    no = r"\b(?:not|no|is ?n'?t|are ?n'?t|except|without|excluding)\s+(?:(?:an?|the|any|in|part|of|from)\s+)*"
    for pattern, form in ((no + r'series\b', 'one-off'), (no + r'(?:one.?off|one.?shot|standalone)s?\b', 'series'), (r'\b(?:one.?off|one.?shot|standalone)s?\b', 'one-off')):
        reader.take_text(pattern, lambda m: Part('form', (form,)))
    if do == 'complete' or making and re.search(r'\b(?:complete|finished)\b', plain, re.I):
        do = 'make' if making else ''
        reader.take_text(r'\b(?:complete|finished|without (?:any )?gaps|no gaps|not missing)\b', lambda m: Part('form', ('complete',)))
    elif making and re.search(r'\b(?:incomplete|unfinished)\b', plain, re.I):
        reader.take_text(r'\b(?:incomplete|unfinished)\b', lambda m: Part('form', ('incomplete',)))
    elif do in ('', 'make') and not request_has(reader.matches, 'form') and not any('series' in m.choices for m in reader.matches):
        reader.take_text(r'\bseries\b', lambda m: Part('form', ('series',)))
    request = reader.finish()
    request.do, request.name, request.asked = do, name, question
    if making:
        request.source = 'copies' if re.search(r'\bduplicates\b|(?<!full )(?<!saving )\bcopies\b', plain, re.I) else 'similar' if re.search(r'\b(?:similar|related|alike)\b', plain, re.I) else ''
    request.smallest = bool(re.search(r'\b(?:smallest|fewest|least)\b', plain, re.I))
    if do in ('sizes', 'folders', 'compare', 'authors', 'tags', 'total', 'similar'):                  # "most" and "biggest" are about the folders here
        request.parts = [p for p in request.parts if p.kind not in ('sort', 'limit')]
    request.counting = bool(re.search(r'\bhow many\b|\bcount\b', plain, re.I))
    request.everything = bool(re.search(EVERYTHING, plain, re.I))
    return request
