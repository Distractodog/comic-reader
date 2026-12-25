"""Remembers the conversation, so "only Kuro", "the second one" and "go back" change the list on screen.

The last request is kept as parts (see search.py). A short follow-up changes those parts; a full question starts new ones.
"""
from dataclasses import replace
import re

from . import chat, collect, search, talk
from .search import Part

RESET = r'^\W*(?:start over|start again|start fresh|new topic|new chat|new search|reset|clear|clear all|forget (?:it|that|all that|everything)|never ?mind)\W*$'
BACK = r'^\W*(?:(?:no|ok|okay|please|wait)\W+)*(?:go back|back|undo(?: that)?|previous(?: one| list)?|the one before)\W*$'
DOUBT = r"^\W*(?:why|how come|are you sure|really|you'?re wrong|you are wrong|that'?s (?:wrong|not right)|that is (?:wrong|not right)|wrong|how do you know)\W*$"
MORE = r'^\W*(?:show me more|show more|more|more please|any more|anything else|is that all|what else)\W*$'
BEFORE = r'\bwhat (?:did|have) (?:we|i|you) (?:just )?(?:talk|ask|say|said|talked|asked)\b'
THOSE = r'\b(?:those|these|them|they|the ones|which ones?|that list|this list|the list|the results?|how many (?:are|is) (?:there|that))\b(?! (?:authors?|artists?|writers?|names?|words?|folders?)\b)'
IT = r"\b(?:it|its|here)\b|\b(?:in|inside|from|within|out of) (?:there|here|that|this)\b|\b(?:that|this|the same) (?:one|(?:sub)?folder|series|author)\b|\b(?:made|drew|wrote|of|with|is|what'?s in|for) (?:that|this|all that|all of (?:it|that))\W*$"
THAT_FOLDER = r"\b(?:in|inside|from|within) (?:there|here|it|that|this|that one|this one)\b|\b(?:that|this|the same) (?:sub)?folder\b|\babout it\b"
SWAP = (r"^\W*(?:(?:wait|sorry|oh|ok|okay|and|so|then|but|now|hmm)\W+)*(?:(?:what|how) about\b|actually\b|i meant?\b|make (?:it|that)\b(?! an?\b)|change (?:it|that)\b|same (?:thing )?(?:for|with|in|but)\b|do the same\b|no,|(?:no|nope) (?:wait|the|i|actually|just|only|in|by|over|under)\b)|\binstead\W*$")
ADD = r'^\W*(?:(?:ok|okay|now)\W+)*(?:and|also|plus|add|include|or)\b|\b(?:too|as well)\W*$'
LEAD = r'^\W*(?:(?:ok|okay|so|then|now|but|and|cool|nice|alright)\W+)*(?:and|or|also|plus|add|include|but|only|just|not|no|without|except|excluding|exclude|remove|drop|hide|leave out|take out|in|from|by|under|over|with|tagged|between|longest|shortest|newest|oldest|reverse)\b'
FRESH = (r'\b(?:comics?|manga|books?|series|titles|everything|anything|all|library|collection|my|folders?|authors?|artists?|tags?|do i have|have i got|what(?: i|\')?s in|show me|tell me|list|find|get me|pull|search|compare)\b')
WHOLE = r'\b(?:my|everything|all (?:the |my )?comics|how many comics|(?:do|did|have) i (?:have|got)|whole|entire)\b'
NARROW = r'\b(?:only|just|too|as well|also|instead)\b|(?<!which )\bones?\b(?!.?off|.?shot)'
WIDER = [(r'\b(?:any|every|all) (?:length|pages?)\b', 'pages'), (r'\b(?:any|every|all) (?:folders?)\b|\beverywhere\b', 'folder'), (r'\b(?:any|every) (?:author|artist)\b|\banyone\b', 'author'), (r'\bany tags?\b', 'tag')]
NTH = r'^\W*(?:(?:and|ok|show(?: me)?|open|what about|how about|tell me about|give me|whats in|what\'?s in|what is in)\s+)*(?:the\s+)?(first|second|third|fourth|fifth|last|\d+(?:st|nd|rd|th)|number \d+)(?:\s+(?:one|series|folder|group|comic|author|tag|(?:biggest|smallest|largest)(?:\s+(?:one|folder))?))?\W*$'
STICKY = ('gaps', 'copies', 'across', 'similar', 'make', 'total', 'authors', 'tags', 'size')      # "what about romance" asks the same thing again
ASIDE = ('where', 'compare', 'size')                                                              # an answer about the list, not a new list


class Memory:
    def __init__(self):
        self.lists = {}          # the comics behind each "Make a folder" form, so later questions do not change it
        self.talk = talk.Talk()
        self.forget()

    def forget(self):
        self.request, self.shown, self.past, self.asked = None, [], [], ''
        self.talking = False     # the last answer came from the AI, so "why" is about that
        self.talk.forget()

    def ask(self, question, library, taglist=None):
        shelf, last = search.Shelf(library, taglist), self.request
        if halves := re.fullmatch(r'(.*\bfolders?\b.*?)\W+(?:and|then)\s+((?:how many|which|who|where)\b.*)', question, re.I):       # "my biggest folder and how many are by Kuro"
            if re.search(search.SIZES, halves[1], re.I):
                first, second = self.ask(halves[1], library, taglist), self.ask(halves[2], library, taglist)
                return {**second, 'text': f'{first["text"].split(" All ")[0]} {second["text"]}'}
        asked, self.asked = self.asked, question
        if re.search(RESET, question, re.I):
            self.forget()
            return chat.reply('Okay, starting fresh.')
        if re.search(BACK, question, re.I):
            if not self.past:
                return chat.reply('There is nothing to go back to.')
            self.request = None                      # so the list being left is not kept
            return self.show(self.past.pop(), shelf)
        if re.search(BEFORE, question, re.I):
            return chat.reply(f'You last asked: "{asked}".' if asked else 'You have not asked anything yet.', parts=last.parts if last else ())
        if sum_ := talk.worked_out(question):
            return chat.reply(sum_)
        talking, self.talking = self.talking, False
        new = search.read(question, shelf, last)
        if (talking and re.search(f'{DOUBT}|{MORE}', question, re.I) or talk.about_life(question, new, talking)) and not self.plain(question, talking):
            if not talk.awake():
                return {**chat.lost(question, new.unknown, shelf, False), 'offline': True}
            self.talking = True
            self.talk.ask(question)
            return chat.reply('', talk=True)
        if re.search(DOUBT, question, re.I):
            looked = '; '.join(p.text for p in last.parts) if last and last.parts else 'everything in your folders'
            return chat.reply(f'That came from your file names, folder names and page counts. I looked for: {looked}. If that is not what you meant, tell me what to change.', parts=last.parts if last else ())
        if last and re.search(MORE, question, re.I):
            return chat.reply('That was everything that fits. To see more, take something off the search or ask something wider.', parts=last.parts)
        editing = last and last.parts and re.match(r'\W*(?:remove|drop)\b', question, re.I) and not re.search(r'\b(?:files?|cop(?:y|ies)|duplicates?|from (?:my|the))\b', question, re.I)
        if not editing and (said := chat.small_talk(question, shelf)):
            return said
        if self.shown and (nth := re.search(NTH, question, re.I)):
            return self.nth(nth[1].casefold(), shelf)
        if last and not new.parts and (limits := last.of('pages')) and (n := re.search(r'\b(?:it|that|to|about)\s+(\d+)\W*$', question, re.I)):      # "make it 40" after "under 20 pages"
            low, high = limits[0].value
            new.parts = [Part('pages', (low and int(n[1]) + (low != high and high is None), high and int(n[1]) - (low is None)))]
        kinds = [] if not last else [kind for pattern, kind in WIDER if re.search(pattern, question, re.I) and any(p.kind == kind for p in last.parts)]
        if self.shown and all(p.kind == 'folder' for p in self.shown) and not new.do and re.search(rf'\b{search.SUPERLATIVE}\b', question, re.I) and not re.search(FRESH, question, re.I):
            new = search.Request(do='sizes', smallest=bool(re.search(r'\b(?:smallest|fewest|least)\b', question, re.I)))
            return self.show(new, shelf)
        meant = bool(new.parts or new.do or new.name or kinds)
        follows = last is not None and question not in chat.BUTTONS and self.follows(question, new)
        if new.lost or not meant and not (follows and not new.unknown and (new.counting or re.search(f'{THOSE}|{IT}', question, re.I))) and not (new.everything and not new.unknown):
            return chat.lost(question, new.unknown, shelf)
        if not follows:
            return self.show(new, shelf)
        together = self.follow(question, new, kinds, shelf)
        if not re.search(f'{LEAD}|{SWAP}|{ADD}|{THOSE}|{IT}', question, re.I) and new.parts and not search.pick(shelf, together.parts).items and search.pick(shelf, new.parts).items:
            together = new                           # just a name, and it does not fit what is on screen
        return self.show(together, shelf)

    def plain(self, question, talking):
        """Hello, thanks, help, and what is said about the comics on screen have their own answers."""
        return re.search(f'{chat.HELLO}|{chat.THANKS}|{chat.HELP}', question, re.I) or self.shown and re.search(NTH, question, re.I) or self.request and not talking and re.search(f'{THOSE}|{IT}|{SWAP}|{LEAD}|{DOUBT}|{MORE}', question, re.I) and not re.search(talk.ALWAYS, question, re.I)

    def listed(self, library, taglist=None):
        """The files of the comics on screen."""
        if not self.request:
            return []
        if self.request.do in ('gaps', 'copies', 'across', 'similar'):
            return list(dict.fromkeys(v for p in self.shown for v in p.value))
        return [str(i.path) for i in search.pick(search.Shelf(library, taglist), self.request.parts).items]

    def drop(self, part, library, taglist=None):
        """Take one part off the search and answer again. part is an id from the reply's 'parts'."""
        shelf, last = search.Shelf(library, taglist), self.request
        if last is None:
            return chat.reply('That search is gone. Ask again.')
        return self.show(replace(last, parts=[p for p in last.parts if p.id != part], number=None, notes=[], offers=[], unknown=[], only=last.only), shelf)

    def follows(self, question, new):
        """Is this about what is on screen, or a new question?"""
        if new.do == 'make':
            return bool(re.search(f'{THOSE}|{IT}', question, re.I)) or not [p for p in new.parts if p.kind not in ('sort', 'limit')] and not new.everything or bool(re.search(r'\b(?:call|name) (?:it|that)\b', question, re.I)) and not new.parts
        if re.search(f'{THOSE}|{IT}', question, re.I):
            return True
        if re.search(WHOLE, question, re.I) or new.do == 'sizes':
            return False
        if new.parts and not new.do and all(p.kind in ('sort', 'limit') for p in new.parts) and not re.search(r'\b(?:comics?|manga)\b', question, re.I):
            return True
        return bool(re.search(f'{LEAD}|{SWAP}|{ADD}|{NARROW}', question, re.I)) or not re.search(FRESH, question, re.I)

    def nth(self, which, shelf):
        """"The second one" of whatever was listed last."""
        number = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5, 'last': len(self.shown)}.get(which) or int(re.sub(r'\D', '', which))
        if not 0 < number <= len(self.shown):
            return chat.reply(f'There are only {len(self.shown):,} in that list.', parts=self.request.parts)
        shown = self.shown
        result = self.show(search.Request([shown[number - 1]]), shelf)
        self.shown = shown                           # "and the third one" counts in the same list
        return result

    def follow(self, question, new, wider, shelf):
        last = self.request
        base = [p for p in last.parts if p.kind not in wider]
        sticky = last.do if last.do in STICKY and not (last.do in ('total', 'authors', 'tags') and re.search(NARROW, question, re.I)) else ''
        do = new.do or sticky
        those = bool(re.search(THOSE, question, re.I))
        lists = last.do in ('gaps', 'copies', 'across', 'similar')
        if lists and self.shown and (those or new.do and new.do != last.do):              # "make a folder of those": the comics in the groups, not all that were searched
            base, do = [Part('ids', tuple(dict.fromkeys(v for p in self.shown for v in p.value)), True, 'The ones from before')], new.do
        elif last.do == 'make' and (new.do in ('', 'make')):
            do = 'make'
        if re.search(THAT_FOLDER, question, re.I) and any(p.kind == 'folder' and p.want for p in base) and not new.parts and not new.do and not those:
            base = [p for p in base if p.kind == 'folder' and p.want]                     # "what is in that folder": all of it
        limit = next((p for p in base if p.kind == 'limit'), None)
        if limit and any(p.kind not in ('sort', 'limit') for p in new.parts):             # the ten on screen, not ten others
            base = [chat.ids(search.pick(shelf, base).items, f'{limit.text} from before')]
        if new.do == 'compare' and not new.parts and self.past and not any(len(last.of(k)) > 1 for k in ('folder', 'author', 'series', 'tag')):
            base = [*self.past[-1].parts, *base]                                          # "how many in read", "and unread", "which has more"
        asks = question.rstrip().endswith('?') and not re.search(r'\b(?:too|as well|add|include)\b', question, re.I) or last.counting and not re.search(r'\badd\b|\btoo\b', question, re.I)
        adds = bool(re.search(ADD, question, re.I))
        how = 'swap' if re.search(SWAP, question, re.I) or adds and asks else 'add' if adds else 'narrow'
        parts = merge(base, new, how, shelf)
        only = new.do == 'make' and (those or bool(re.search(IT, question, re.I))) or last.only and do == 'make'
        return replace(new, parts=parts, do=do, name=new.name or last.name * (do == 'make'), only=only, counting=new.counting or last.counting and how != 'narrow',
                       smallest=new.smallest, number=new.number)

    def show(self, request, shelf):
        if request.source:
            some = chat.DO[request.source](request, shelf, search.pick(shelf, request.parts)).get('shown', [])
            request = replace(request, source='', parts=[Part('ids', tuple(dict.fromkeys(v for p in some for v in p.value)), True, f'{request.source.capitalize()}{search.describe(request.parts)}')])
        if request.do == 'make':
            result = self.make(request, shelf)
        else:
            if any(p.kind == 'sort' and p.value == ('random',) for p in request.parts):       # picked once, so they stay the same afterwards
                items = search.pick(shelf, [*request.parts, *([] if request.of('limit') else [Part('limit', (3,))])]).items
                request = replace(request, parts=[chat.ids(items, f'picked at random{search.describe([p for p in request.parts if p.kind not in ("sort", "limit")])}')] if items else request.parts)
            result = chat.answer(request, shelf)
        shown = result.pop('shown', [])
        if request.do in ASIDE and self.request:
            return result
        if self.request:
            self.past = [*self.past[-19:], self.request]
        if request.do == 'sizes' and shown:          # "what's in it" is the folder just named
            request = replace(request, parts=[shown[0]])
        if not (len(shown) == 1 and shown[0] in self.shown):      # still looking at one of the list before
            self.shown = shown
        self.request = replace(request, notes=[], offers=[], unknown=[])
        return result

    def make(self, request, shelf):
        text = 'Here is what I understood. Change anything that is off, check the list, then make the folder.'
        if not request.parts and not request.everything:
            text = 'I did not catch which comics you want, so this has all of them. Fill in the boxes to choose.'
        if request.unknown:
            text += f' I did not understand {search.listed(chr(34) + w + chr(34) for w in request.unknown)}.'
        found = search.pick(shelf, request.parts)
        text += f' {chat.UNREAD}' if found.unread and not shelf.read else chat.not_read(request.parts, found)
        form = collect.form(request)
        items = found.items if request.only or any(p.kind == 'sort' and p.value == ('random',) for p in request.parts) else None
        if items is not None:
            self.lists[len(self.lists) + 1] = {str(i.path) for i in items}
            form = {**collect.form(search.Request(name=request.name)), 'only': len(self.lists), 'onlyCount': len(items)}
        return chat.reply(' '.join([*dict.fromkeys(request.notes), text]), parts=request.parts, offers=request.offers, make=form)


def without(part, gone):
    """What is left of "comedy or monster" when monster has to go."""
    labels = [w for w in part.label.split(' or ') if w != gone.label]
    values = tuple(v for v in part.value if v not in gone.value)
    return [replace(part, value=values, say=' or '.join(labels) if part.say else '')] if values and labels and len(part.label.split(' or ')) > 1 else []


def merge(base, new, how, shelf):
    """The parts on screen, changed by the parts of a follow-up."""
    parts = list(base)
    if any(p.kind == 'series' and p.want for p in new.parts) and how != 'narrow':
        parts = [p for p in parts if p.kind == 'series' and how == 'add']                 # a title is a subject of its own
    for kind in dict.fromkeys(p.kind for p in new.parts if p.want):
        fresh = [p for p in new.parts if p.want and p.kind == kind]
        old = [p for p in parts if p.want and p.kind == kind]
        values = lambda some: [v for p in some for v in p.value]
        # Asking for something after leaving it out
        parts = [p for p in parts if p.want or p.kind != kind or not set(p.value) & set(values(fresh))]
        if kind == 'sort' and fresh[0].value == ('reverse',):
            now = old[0].value[0] if old else 'name'
            fresh = [Part('sort', (search.FLIP.get(now) or (now[1:] if now[0] == '-' else f'-{now}'),))]
        if how == 'swap' and kind in ('folder', 'author', 'tag', 'title', 'starts', 'series'):
            both = search.nested(shelf, values(old), values(fresh)) if kind == 'folder' and old and re.search(r'\bones?\b', new.asked, re.I) else []
            parts = [p for p in parts if p not in old]
            fresh = [Part('folder', (v,)) for v in both] or fresh
        elif how == 'narrow' and kind == 'folder' and old:                                # "just horror" of two folders, "the unread one"
            parts = [p for p in parts if p not in old]
            fresh = [Part('folder', (v,)) for v in search.nested(shelf, values(old), values(fresh))] or fresh
        elif how == 'narrow' and kind in ('author', 'series', 'starts'):
            parts = [p for p in parts if p not in old]
        elif how == 'add' and kind == 'tag' and old and re.search(r'\b(?:or|add|include|too|as well|also)\b', new.asked, re.I):       # "add comedy too": either will do
            parts = [p for p in parts if p not in old]
            some = [*old, *fresh]
            fresh = [Part('tag', tuple(dict.fromkeys(values(some))), True, ' or '.join(p.label for p in some))]
        for part in fresh:
            if part.kind == 'pages':
                parts = [p for p in parts if p.kind != 'pages']
            search.join(parts, part)
    for part in (p for p in new.parts if not p.want):
        same = [p for p in parts if p.want and p.kind == part.kind and set(p.value) & set(part.value)]
        left = [q for p in parts for q in ([p] if p not in same else without(p, part))]
        parts = left
        if same and (new.removing or part.kind in ('folder', 'author', 'series') and any(p.want and p.kind == part.kind for p in left)):
            continue                                                                      # taking it off is enough
        search.join(parts, part)
    return parts
