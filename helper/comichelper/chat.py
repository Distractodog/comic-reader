"""Answers a request in words and lists. search.py works out what was asked, library.py supplies every fact.

The small local AI only sorts questions the rules cannot place, to suggest one they can. It never states facts.
"""
from collections import Counter
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.request

from . import collect, library as lib, search, tidy
from .search import Part, describe, folder_text, listed

API = 'http://127.0.0.1:11434/api/chat'
MODEL = 'qwen2.5:3b'
KINDS = {'incomplete': 'Which series are incomplete?', 'together': 'What belongs together?', 'duplicates': 'Do I have any copies?', 'folders': 'What folders do I have?', 'authors': 'List all authors', 'other': ''}
ROUTER = '''You sort questions about a person's comic collection. Reply in JSON with one kind.
- incomplete: gaps, holes, missing chapters or volumes, unfinished series
- together: comics that belong together, similar or related titles, how to group or tidy
- duplicates: the same comic twice, copies, doubles
- folders: which folders there are, which folder is biggest
- authors: who made the comics
- other: anything else, such as greetings, opinions or things no list of file names can answer'''
SCHEMA = {'type': 'object', 'required': ['kind'], 'properties': {'kind': {'type': 'string', 'enum': list(KINDS)}}}
BUTTONS = {'Sort by pages', 'Which series are incomplete?', 'What belongs together?', 'Do I have any copies?'}      # always about the whole library
RENAME = r'\b(?:rename|renames|renaming|tidy|clean up)\b'
CHANGE = r'^\W*(?:(?:please|can you|could you|and|now|then)\s+)*(?:delete|remove|move|merge|combine|put|mark|edit|unzip|convert)\b'
SEVERAL = (r'\b(?:make|create|build|start)\s+(?:\d+|two|three|four|five|several|separate|some)\s+(?:new |separate |different )?folders\b|\bfolders? (?:for|per) (?:each|every)\b|'
           r'\b(?:split|sort|divide|separate|organi[sz]e|put)\b.*\binto (?:\w+ )?folders\b|\b(?:own|separate) folders\b')
HELLO = r'^\W*(?:hi|hey|hello|hiya|yo|good (?:morning|afternoon|evening))(?: there)?\W*$'
THANKS = r'^\W*(?:thanks?|thank you|thx|ty|cheers|great|perfect|nice|cool|awesome|ok|okay|got it)(?: (?:so|very) much| you)?\W*$'
HELP = r'^\W*(?:help(?: me)?|\?|what (?:can|do) (?:you|i) (?:do|ask|say|type)(?: here)?|how (?:does this|do you|do i use this) ?(?:work)?|commands)\W*$'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # a system proxy must not get in the way
UNREAD = 'I have not read any comics yet, so I cannot tell what is in them. Press "Read and tag" to start.'


def ask_model(messages, schema=None, timeout=180):
    body = {'model': MODEL, 'stream': False, 'messages': messages, 'keep_alive': '30m', 'options': {'temperature': 0, 'num_predict': 400}}
    if schema:
        body['format'] = schema
    request = urllib.request.Request(API, json.dumps(body).encode(), {'Content-Type': 'application/json'})
    with OPENER.open(request, timeout=timeout) as reply:
        return json.load(reply)['message']['content']


def start_ollama():
    """Windows only: start the local AI if it is installed but not running."""
    exe = Path(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Ollama', 'ollama.exe')
    if os.name != 'nt' or not exe.is_file():
        return
    try:
        OPENER.open('http://127.0.0.1:11434/api/version', timeout=3).close()
    except OSError:
        subprocess.Popen([str(exe), 'serve'], creationflags=subprocess.CREATE_NO_WINDOW)


def plural(n, word):
    return f'{n:,} {word}' if n == 1 or word == 'series' else f'{n:,} {word}s'


def series_card(title):
    strips = lib.strips(title)
    pages = [i.pages for i in title['items']]
    first = sorted(title['items'], key=lambda i: (i.volume or (0,), i.chapter or (0,)))       # the page shows the first one's cover
    return {'title': title['name'], 'where': title['where'], 'ids': [str(i.path) for i in first],
            'count': plural(len(title['items']), 'file') + (f', {plural(sum(pages), "page")}' if all(pages) else ''),
            'strips': [{**s, 'missing': lib.runs_text(s['missing'])} for s in strips]}


def summary(library):
    series = [t for t in library if t['numbered']]
    comics = sum(len(t['items']) for t in library)
    return f'{plural(comics, "comic")}: {plural(len(series), "series")} and {plural(len(library) - len(series), "one-off")}'


def folder_sizes(library):
    sizes = {}
    for t in library:
        sizes[t['where']] = sizes.get(t['where'], 0) + len(t['items'])
    return sorted(sizes.items(), key=lambda pair: (-pair[1], pair[0].casefold()))


def rows(items, shelf):
    return [{'id': str(i.path), 'name': i.path.name, 'where': i.where, 'pages': i.pages, 'author': shelf.author_of(i), 'tags': list(i.tags)} for i in items]


def table(items, shelf, title='Found', order=''):
    """order is what the page may sort by itself. "given" means: leave them as they are."""
    return {'title': title, 'table': rows(items, shelf), 'sort': order if order in ('most', 'fewest', 'author', 'folder') else 'name' if order in ('', 'name') else 'given'}


# What each kind of question shows. All take (request, shelf, found) and may give 'shown': the parts that "the second one" picks from.

def show(request, shelf, found):
    """The comics themselves."""
    parts, items = request.parts, found.items
    kinds = {p.kind for p in parts}
    order = next((p.value[0] for p in parts if p.kind == 'sort'), '')
    titles = shelf.titled(items)
    if not items:
        return {'text': nothing(request, shelf, found)}
    if titles and all(t['numbered'] for t in titles) and (kinds & {'series'} or kinds & {'form'} or len(titles) == 1 and kinds == {'ids'} and len(items) in (len(titles[0]['items']), sum(len(t['items']) for t in shelf.library if t['folder'] == titles[0]['folder'] and t['key'] == titles[0]['key']))):
        whole = [t for t in shelf.library if any(t['items'][0] is i or t['folder'] == n['folder'] and t['key'] == n['key'] for n in titles for i in n['items'][:1])]
        text = ' '.join(numbers(t, len(whole) > 1) for t in whole) if len(whole) <= 3 else f'{len(whole):,} series{describe([p for p in parts if p.kind != "form"])}' + {'complete': ', all without gaps', 'incomplete': ', all with gaps'}.get(next((p.value[0] for p in parts if p.kind == 'form'), ''), '') + '.'
        if request.number is not None:
            have = [t for t in whole if any(r['have'] and r['from'] <= request.number <= r['to'] for s in lib.strips(t) for r in s['runs'])]
            text = (f'Yes, you have number {request.number}' + f' in {have[0]["where"]}. ' if have else f'No, you do not have number {request.number}. ') + text
        return {'text': text, 'cards': [series_card(t) for t in whole], 'shown': [ids(t['items'], t['name']) for t in whole]}
    if not parts:
        return {'text': summary(shelf.library) + '.', 'cards': [series_card(t) for t in shelf.library if t['numbered']]}
    if kinds == {'folder'} and all(p.want for p in parts):
        return contents(parts, titles, shelf)
    text = f'{plural(len(items), "comic")}{describe(parts)}'
    if order:
        text += f', {search.SAY_ORDER[order][0].lower()}{search.SAY_ORDER[order][1:]}'
    text += '.'
    if order in ('most', 'fewest') and items[0].pages:
        text += f' The {"longest" if order == "most" else "shortest"} is {lib.plain(items[0].path)}, with {plural(items[0].pages, "page")}.'
    if order in ('newest', 'oldest') and not search.added(items[0]):
        text += ' I could not read when they were added.'
    if order in ('most', 'fewest') and (unknown := sum(not i.pages for i in items)):
        text += f' {plural(unknown, "comic")} at the end {"has" if unknown == 1 else "have"} no page count.'
    return {'text': text + left_out(parts, shelf, found), 'cards': [table(items, shelf, order=search.order_of(parts))], 'shown': [ids([i], lib.plain(i.path)) for i in items]}


def left_out(parts, shelf, found):
    text = ''
    for part in parts:
        if part.kind == 'author' and part.want and not any(search.holds(part, i, None) for i in shelf.items):
            text += f' I found nothing by {part.label}.'
    if found.no_length:
        text += f' {plural(found.no_length, "more comic")} {"has" if found.no_length == 1 else "have"} no page count, so I left {"it" if found.no_length == 1 else "them"} out.'
    return text + not_read(parts, found)


def not_read(parts, found):
    """A comic nobody has read yet has no tags, which says nothing about what is in it."""
    if not found.unread or not any(p.kind == 'tag' for p in parts):
        return ''
    return f' That is from the {found.read:,} I have read so far. {plural(found.unread, "other")} {"is" if found.unread == 1 else "are"} not read yet, so I left {"it" if found.unread == 1 else "them"} out.'


def nothing(request, shelf, found):
    """Say which part is in the way, when it is just one."""
    parts = [p for p in request.parts if p.kind not in ('sort', 'limit')]
    if any(p.kind == 'tag' for p in parts) and not shelf.read and not any(i.tags for i in shelf.items):
        words = [p.label for p in parts if p.kind == 'tag']
        request.offers += [f'comics with {w} in the name' for w in words[:1] if any(search.has(n, search.words(w)) for n in shelf.names)]
        return f'You asked for {listed(words)}, which is a tag. {UNREAD}'
    text = f'I found no comics{describe(parts)}.'
    if len(parts) > 1:
        text += left_out(parts, shelf, found)
        for part in sorted(parts, key=lambda p: p.kind == 'series'):
            others = search.pick(shelf, [p for p in parts if p is not part]).items
            if others:
                text += f' Without "{part.text}" there {"is" if len(others) == 1 else "are"} {len(others):,}.'
                if part.kind == 'folder' and any(p.kind == 'series' for p in parts):
                    text += ' ' + where(replace(request, parts=[p for p in parts if p is not part]), shelf, search.Found(others))['text']
                break
    return text


def numbers(title, placed=False):
    """Steel Fang: 6 files, volume 1 to 9. Missing volume 4, 7-8. The next one would be 10."""
    strips = lib.strips(title)
    text = f'{title["name"]}{" in " + title["where"] if placed else ""}: {plural(len(title["items"]), "file")}'
    for strip in strips:
        first, last = min(r['from'] for r in strip['runs'] if r['have']), strip['runs'][-1]['to']
        text += f', {strip["unit"]} {first}' + (f' to {last}' if last > first else '')
    gaps = [f'{s["unit"]} {lib.runs_text(s["missing"])}' for s in strips if s['missing']]
    text += f'. Missing {" and ".join(gaps)}.' if gaps else '. No gaps.'
    return text + (f' The next one would be {strips[-1]["runs"][-1]["to"] + 1}.' if strips else '')


def ids(items, say):
    return Part('ids', tuple(str(i.path) for i in items), True, say)


def contents(parts, titles, shelf):
    names = [v for p in parts for v in p.value]
    cards = [series_card(t) for t in titles if t['numbered']]
    shown = [ids(t['items'], t['name']) for t in titles if t['numbered']]
    sizes = folder_sizes(titles)
    for where, _ in sizes:
        items = search.arranged(shelf, [i for t in titles if t['where'] == where and not t['numbered'] for i in t['items']], 'name')
        if items:
            cards.append(table(items, shelf, f'One-offs in {where}'))
            shown += [ids([i], lib.plain(i.path)) for i in items]
    together = ', '.join(f'{where} ({n:,})' for where, n in sizes[:8]) + (f' and {len(sizes) - 8:,} more' if len(sizes) > 8 else '')
    return {'text': f'The {folder_text(names)} {"have" if len(names) > 1 else "has"} {summary(titles)}.' + (f' That is {len(sizes):,} folders together: {together}.' if len(sizes) > 1 else ''), 'cards': cards, 'shown': shown}


def of_which(request):
    """"In the Horror folder: " in front of an answer about part of the library."""
    text = describe([p for p in request.parts if p.kind not in ('sort', 'limit')]).strip(' ,')
    return f'{text[0].upper()}{text[1:]}: ' if text else ''


def gaps(request, shelf, found):
    titles = [t for t in shelf.titled(found.items, True) if t['numbered']]
    if any(p.kind in ('series', 'ids') for p in request.parts) and 0 < len(titles) <= 3:
        return {'text': ' '.join(numbers(t, len(titles) > 1) for t in titles), 'cards': [series_card(t) for t in titles], 'shown': [ids(t['items'], t['name']) for t in titles]}
    some = lib.incomplete(titles)
    if not titles:
        text = 'There are no numbered series here, so nothing to count as missing.'
    elif not some:
        text = 'No gaps found. Every numbered series runs without a break up to the last one you have.'
    else:
        text = f'{len(some):,} of {len(titles):,} series {"has" if len(some) == 1 else "have"} gaps.' + (' The ones closest to complete come first.' if len(some) > 1 else '')
    return {'text': of_which(request) + text, 'cards': [series_card(t) for t in some], 'shown': [ids(t['items'], t['name']) for t in some]}


def copy_card(name, items, why, where=''):
    return {'title': name, 'why': why, **({'where': where} if where else {}), 'ids': [str(i.path) for i in items],
            'members': [('' if where else f'{i.where}: ') + i.path.name + (f' ({plural(i.pages, "page")})' if i.pages else '') for i in items]}


def copies(request, shelf, found):
    some = lib.duplicates(shelf.titled(found.items))
    if not some:
        return {'text': of_which(request) + 'No copies found.'}
    return {'text': of_which(request) + f'{plural(len(some), "comic")} {"appears" if len(some) == 1 else "appear"} more than once in the same folder. They may be different versions, so compare them before deleting any.',
            'cards': [copy_card(t['name'], items, 'Same name and number, more than one file', t['where']) for t, items in some], 'shown': [ids(items, t['name']) for t, items in some]}


def across(request, shelf, found):
    same = {}
    for title in shelf.titled(found.items):
        for item in title['items']:
            same.setdefault((title['key'], item.volume, item.chapter), []).append(item)
    some = [items for items in same.values() if len({i.where for i in items}) > 1]
    if not some:
        return {'text': of_which(request) + 'Nothing is in more than one folder.'}
    return {'text': of_which(request) + f'{plural(len(some), "comic")} {"is" if len(some) == 1 else "are"} in more than one folder, going by the name.',
            'cards': [copy_card(items[0].series, items, 'Same name in different folders') for items in some], 'shown': [ids(items, items[0].series) for items in some]}


def similar(request, shelf, found):
    library, scope = shelf.library, shelf.titled(found.items, True)
    folders = {t['folder'] for t in scope}
    names = {t['folder']: t['where'] for t in scope}
    sizes = {folder: sum(len(t['items']) for t in titles) for folder, titles in lib.by_folder(library).items() if folder in folders}
    start, titled = of_which(request), any(p.kind in ('series', 'title', 'ids') for p in request.parts)
    if max(sizes.values(), default=0) <= lib.SIMILAR_OVER:
        text = f'{start}I only look for similar titles in folders with more than {lib.SIMILAR_OVER} comics. '
        return {'text': text + ('That folder is smaller.' if titled or len(sizes) < 2 else f'The biggest one here is {names[max(sizes, key=sizes.get)]}, with {max(sizes.values())}.')}
    wanted = {id(t) for t in scope}
    alike = [(why, group) for why, group in lib.lookalikes(library) if wanted & {id(t) for t in group}]
    if not alike:
        return {'text': f'{start}No similar titles found. I checked {plural(sum(n > lib.SIMILAR_OVER for n in sizes.values()), "folder")} with more than {lib.SIMILAR_OVER} comics.'}
    cards = [{'title': ' + '.join(t['name'] for t in group[:3]) + (f' + {len(group) - 3} more' if len(group) > 3 else ''), 'why': why, 'where': group[0]['where'], 'ids': [str(i.path) for t in group for i in t['items']],
              'members': [f"{t['name']} ({plural(len(t['items']), 'file')})" for t in group]} for why, group in alike]
    return {'text': f'{start}{plural(len(alike), "group")} of similar titles. These are matched by name, so check them before moving anything.', 'cards': cards,
            'shown': [ids([i for t in group for i in t['items']], card['title']) for card, (_, group) in zip(cards, alike)]}


def sizes(request, shelf, found):
    """Every folder that holds comics directly, which is also how comics are grouped."""
    some = folder_sizes(shelf.titled(found.items))
    if request.smallest:
        some.reverse()
    if not some:
        return {'text': 'I see no comics yet.' if not shelf.items else nothing(request, shelf, found)}
    order = 'smallest' if request.smallest else 'biggest'
    return {'text': of_which(request) + f'The {order} is {some[0][0]}, with {plural(some[0][1], "comic")}.' + (f' All {len(some):,} folders with comics in them, {order} first:' if len(some) > 1 else ''),
            'cards': [{'title': name, 'count': plural(n, 'comic')} for name, n in some], 'shown': [Part('folder', (name,)) for name, _ in some]}


def where(request, shelf, found):
    titles = shelf.titled(found.items)
    some = folder_sizes(titles)
    named = [t['name'] for t in titles]
    if len(set(named)) == 1:
        return {'text': f'{named[0]} is in {listed(f"{w} ({plural(n, 'file')})" for w, n in some)}.'}
    if len(some) == 1:
        return {'text': f'{some[0][0]}, with {plural(some[0][1], "comic")}.'}
    return {'text': of_which(request) + f'They are in {len(some):,} folders.', 'cards': [{'title': name, 'count': plural(n, 'comic')} for name, n in some]}


def compare(request, shelf, found):
    """How many comics each thing asked for has, most first."""
    for kind in ('folder', 'author', 'series', 'tag'):
        some = request.of(kind)
        if len(some) > 1:
            rest = [p for p in request.parts if p not in some]
            counts = sorted(((len(search.pick(shelf, [*rest, p]).items), p) for p in some), key=lambda pair: -pair[0])
            first, second = counts[0], counts[1]
            text = f'{first[1].label} has more' if first[0] > second[0] else f'{first[1].label} and {second[1].label} have the same number'
            return {'text': of_which(replace(request, parts=rest)) + text + ': ' + ', '.join(f'{p.label} has {plural(n, "comic")}' for n, p in counts) + '.',
                    'cards': [{'title': p.label, 'count': plural(n, 'comic')} for n, p in counts], 'shown': [p for _, p in counts]}
    return sizes(request, shelf, found)


def who(request, shelf, found):
    some = Counter(name.strip() for i in found.items for name in (shelf.author_of(i) or '').split(', ') if name).most_common()
    unsigned = sum(not shelf.author_of(i) for i in found.items)
    note = f' {plural(unsigned, "comic")} {"names" if unsigned == 1 else "name"} no author.' if unsigned else ''
    if not some:
        return {'text': of_which(request) + 'None of the names or details mention an author.'}
    text = f'{some[0][0]}.' if len(some) == 1 else f'{len(some):,} authors. The most common is {some[0][0]}, with {plural(some[0][1], "comic")}.'
    return {'text': of_which(request) + text + note, 'cards': [{'title': name, 'count': plural(n, 'comic')} for name, n in some], 'shown': [Part('author', (name,)) for name, _ in some]}


def tags(request, shelf, found):
    some = Counter(name for i in found.items for name in i.tags).most_common()
    checked = sum(i.read or bool(i.tags) for i in found.items)
    if not some:
        return {'text': of_which(request) + ('No tags on the ones I have read.' if checked else UNREAD if not shelf.read else 'I have not read these yet.')}
    return {'text': of_which(request) + f'{plural(len(some), "tag")} on the {plural(checked, "comic")} I have read' + (f', out of {len(found.items):,}' if checked < len(found.items) else '') + '.',
            'cards': [{'title': name, 'count': plural(n, 'comic')} for name, n in some], 'shown': [Part('tag', (name,), True, name) for name, _ in some]}


def total(request, shelf, found):
    known = [i for i in found.items if i.pages]
    if not known:
        return {'text': of_which(request) + 'I have no page counts yet. They are counted in the background, so try again shortly.'}
    pages, unknown = sum(i.pages for i in known), len(found.items) - len(known)
    text = f'{plural(pages, "page")} in {plural(len(known), "file")}' + (f', {round(pages / len(known)):,} on average' if len(known) > 1 else '') + f'. At 15 seconds a page that is about {plural(max(1, round(pages * 15 / 3600)), "hour")} of reading.' * (len(known) > 1)
    return {'text': of_which(request) + text + (f' {plural(unknown, "other")} {"has" if unknown == 1 else "have"} no page count yet, or could not be read.' if unknown else ''),
            'cards': [table(search.arranged(shelf, found.items, 'most'), shelf, 'By page count', 'most')], 'shown': [ids([i], lib.plain(i.path)) for i in search.arranged(shelf, found.items, 'most')]}


def size(request, shelf, found):
    amount = sum(collect.size(tidy.long(i.path)) for i in found.items)
    return {'text': of_which(request) + (f'{amount / 1e9:,.1f} GB in {plural(len(found.items), "comic")}.' if amount else 'I could not read the file sizes.')}


DO = {'': show, 'gaps': gaps, 'copies': copies, 'across': across, 'similar': similar, 'sizes': sizes, 'folders': sizes, 'where': where, 'compare': compare, 'authors': who, 'tags': tags, 'total': total, 'size': size}


def answer(request, shelf):
    """The reply for the page. 'shown' is for memory.py, which takes it out."""
    found = search.pick(shelf, request.parts)
    if not shelf.items:
        result = {'text': 'I see no comics yet. Add the folder where they are first.'}
    elif not found.items and request.do not in ('', 'compare'):
        result = {'text': nothing(request, shelf, found)}
    else:
        result = DO[request.do](request, shelf, found)
    text = result['text']
    if request.do and any(p.kind == 'tag' for p in request.parts) and found.items:
        text += not_read(request.parts, found)
    if request.unknown:
        text += f' I did not understand {listed(chr(34) + w + chr(34) for w in request.unknown)}, so I left that out.'
    result['text'] = ' '.join([*dict.fromkeys(request.notes), text])
    return reply(**{'cards': [], **result}, parts=request.parts, offers=request.offers)


def reply(text, cards=(), parts=(), offers=(), offline=False, title='', **more):
    return {'text': text, 'cards': list(cards), 'parts': [{'id': p.id, 'text': p.text} for p in parts], 'try': list(dict.fromkeys(offers))[:3], 'offline': offline, 'title': title, **more}


def examples(shelf):
    """Questions that work in this library."""
    big = [Path(name).name for name, _ in folder_sizes(shelf.library)]
    people = [name for name, _ in search.authors(shelf.items)[:1]]
    some = ([f'{people[0]} in the {big[0]} folder'] if people and search.pick(shelf, [Part('folder', (big[0],)), Part('author', (people[0],))]).items else []) + [f'the {name} folder under 30 pages' for name in big[1:2] or big[:1]]
    if tag := next(iter(Counter(n for i in shelf.items for n in i.tags).most_common(1)), None):
        some.append(f'comics tagged {tag[0]}')
    return (some + ['which series are incomplete'])[:3]


def lost(question, unknown, shelf, sort=True):
    """Nothing in the message meant anything here: say so, and show what would."""
    offline, near = False, ''
    if sort and len(search.words(question).split()) >= 4 and not unknown:
        try:
            near = KINDS[json.loads(ask_model([{'role': 'system', 'content': ROUTER}, {'role': 'user', 'content': question}], SCHEMA, 30))['kind']]
        except (OSError, ValueError, KeyError, TypeError):
            offline = True
    offers = ([near] if near else [f'Tell me about {unknown[0]}'] if unknown and sort else []) + examples(shelf)
    text = f'I found nothing called {listed((chr(34) + w + chr(34) for w in unknown), "or")}: no folder, author, tag or comic name has it.' if unknown else 'I did not understand that.'
    return reply(f'{text} You could try: {"; ".join(offers[:3])}.', offers=offers, offline=offline)


def small_talk(question, shelf):
    """Messages that are not about finding comics, or None."""
    if re.search(HELLO, question, re.I) or re.search(HELP, question, re.I) or not question.strip():
        offers = examples(shelf)
        return reply(('Hello. ' if re.search(HELLO, question, re.I) else '') + 'Ask me anything. I can also list comics by folder, author, length, tag or words in the name, find gaps in series, copies and similar titles, and copy a list into a new folder. '
                     f'You could try: {"; ".join(offers)}.', offers=offers)
    if re.search(THANKS, question, re.I):
        return reply('You are welcome.')
    if re.search(SEVERAL, question, re.I):
        return reply('I can make one folder at a time. Say which comics go in the first one, for example "make a folder of everything by" and a name.')
    if re.search(search.MAKE, question, re.I):
        return None
    if re.search(RENAME, question, re.I):
        return reply('I can suggest better names. That works on a copy, so your originals stay as they are.', tidy=True)
    if re.match(CHANGE, question, re.I):
        return reply('I cannot move, mark or delete your comics. I can copy them into a new folder ("make a folder of everything under 30 pages by ..."), or suggest better names on a copy.')
    return None
