"""A made-up library and what people type at it, each with the comics that should come back. Used by test_search.py.

An expectation is a rule for which comics belong (checked against every comic), words the answer must have, or both.
"""
from pathlib import Path
import random
import re

from comichelper import library as lib

ADJECTIVES = 'Quiet Crimson Last Broken Midnight Paper Hollow Gentle Iron Lost Silver Secret Distant Burning Endless Frozen'.split()
NOUNS = 'Garden Station Letter Window Teacher River Clock Summer Kitchen Ghost Bride Lantern Forest Violin Cat Train'.split()
AUTHORS = ['Kuro', 'Ann Lee', 'Mina Ito', 'Bob Ray', 'Studio Zed', 'Junji Ito', 'Tanaka']
FOLDERS = {'Read/.singles': 640, 'Read/Romance': 210, 'Read/Horror': 130, 'Read/Slice of Life': 44, 'Read/Sci-Fi': 60, 'Unread/Romance': 90, 'Unread/Action & Adventure': 165, 'Unread/Horror': 38,
           'Unread/Mina Ito': 25, 'Unread/2023': 30, 'Unread/New': 12, 'Unread/Full Color': 20}
TAGS = ['horror', 'romance', 'comedy', 'school', 'high school', 'time travel', 'monster', 'maid']


def items(tagged=True):
    dice, other, found, used = random.Random(7), random.Random(3), [], set()

    def add(where, name, pages=None, credits=''):
        path = next(p for p in (Path('/Comics Main', where, name + end) for end in ('.zip', '.cbz', '.cbr', '.cb7', '.rar', '.7z')) if p not in used)
        used.add(path)
        series, volume, chapter, unsure = lib.parse(name)
        series = series or lib._folder_series(path.parent)[0]
        item = lib.Item(path, path.parent, where, series or name, volume, chapter, unsure, lib._tag(name), pages, credits)
        if tagged and other.random() < .6:
            item.read, item.tags = True, tuple(t for t in TAGS if other.random() < .3)
        found.append(item)
    for where, n in FOLDERS.items():
        for _ in range(n):
            author = dice.choice(AUTHORS)
            title = f'{dice.choice(ADJECTIVES)} {dice.choice(NOUNS)}' + dice.choice(['', ' After Dark', ' Again', ' Club', ' in the Rain'])
            k = dice.random()
            add(where, f'[{author}] {title}' if k < .6 else f'{title} by {author}' if k < .7 else title, None if dice.random() < .04 else dice.choice([8, 16, 18, 20, 24, 28, 32, 40, 60, 120, 200, 220]), author if k > .9 else '')
    for i in (1, 2, 3, 5, 6, 9):
        add('Unread/Action & Adventure', f'Steel Fang Vol {i}', 180)
    for i in range(1, 13):
        add('Unread/Action & Adventure', f'Night Patrol Ch {i:03}', 20)
    for i in (1, 2, 4):
        add('Read/Romance', f'Snow Letters {i}', 30)
    for i in (1, 2, 3):
        add('Unread/Romance', f'Snow Letters {i + 3}', 30)
    for name in ('Missing', 'It', 'Copies', 'Bigger', 'ゆき の はな', 'Café Été', "Don't Look"):
        add('Read/.singles', name, 24)
    for name in ('Owl Song', 'Owl Song (1)', '[Kuro] Owl Song [English]'):
        add('Read/Horror', name, 22)
    return found


# Rules, written without any of the program's own code

class Rule:
    def __init__(self, test, count=None, order=None):
        self.test, self.count, self.order = test, count, order

    def __call__(self, item):
        return self.test(item)

    def __and__(self, other):
        return Rule(lambda i: self(i) and other(i))

    def __or__(self, other):
        return Rule(lambda i: self(i) or other(i))

    def __invert__(self):
        return Rule(lambda i: not self(i))

    def first(self, count, order):
        return Rule(self.test, count, order)


def folder(name):
    return Rule(lambda i: name in i.where.split('/') or name == i.where)


def by(name):
    return Rule(lambda i: name in f'{i.path.name} {i.where} {i.credits}')


def tag(*names):
    return Rule(lambda i: i.read and bool(set(names) & set(i.tags)))


def name(word):
    return Rule(lambda i: word.casefold() in re.split(r'[\W_]+', i.path.stem.casefold()))


def pages(low, high=10 ** 6):
    return Rule(lambda i: bool(i.pages) and low <= i.pages <= high)


SERIES = ('Steel Fang', 'Night Patrol', 'Snow Letters')
titled = lambda title: Rule(lambda i: title in i.path.name)
series = Rule(lambda i: i.path.name.startswith(SERIES))
every, been_read, unknown = Rule(lambda i: True), Rule(lambda i: i.read), Rule(lambda i: not i.pages)
unsigned = Rule(lambda i: not any(a in f'{i.path.name} {i.credits}' for a in AUTHORS))
ROMANCE, HORROR, SINGLES, ACTION, READ, UNREAD = map(folder, ('Romance', 'Horror', '.singles', 'Action & Adventure', 'Read', 'Unread'))
SCHOOL = tag('school', 'high school')
KURO, TANAKA, ANN, MINA = by('Kuro'), by('Tanaka'), by('Ann Lee'), by('Mina Ito')
STEEL, SNOW, PATROL = titled('Steel Fang'), titled('Snow Letters'), titled('Night Patrol')
HELP = r'^(?!.*Broken).*(?:could try|I can list)'
CANNOT = 'cannot'
shortest, longest = (lambda i: i.pages or 10 ** 6), (lambda i: -(i.pages or 0))

# The 149 awkward messages. Every inner list is one conversation.
FIRST = [
    [('hey', HELP)], [('thanks', r'^(?!.*Broken)')], [('help', HELP)], [('what can you do?', HELP)], [('wat is my bigest folder', r'\.singles, with 647')], [('how big is my library in gb', r'GB|file sizes')],
    [('how many comics by junji ito', by('Junji Ito'))], [('junji ito', by('Junji Ito'))], [('kuro', KURO)], [('who is my most common author', 'MOST COMMON')], [('which author do i have the most of', 'MOST COMMON')], [('list all authors', '7 authors')],
    [('comics by kuro or tanaka in horror', (KURO | TANAKA) & HORROR)], [('comics by kuro but not in romance', KURO & ~ROMANCE)], [('everything except romance', ~ROMANCE)], [('comics not by kuro in horror', HORROR & ~KURO)], [('comics without an author', unsigned)],
    [('one-offs in horror', HORROR)], [('only series in action', STEEL | PATROL)], [('which series are complete', PATROL)], [('what series do i have', series)], [('how many series are there', series)],
    [('latest volume of steel fang', (STEEL, r'\b9\b'))], [('what volume am i on for steel fang', (STEEL, r'\b9\b'))], [('next volume of night patrol to download', (PATROL, r'\b13\b'))], [('is snow letters split across folders', r'Read/Romance.*Unread/Romance|Unread/Romance.*Read/Romance')],
    [('do i have snow letters 5', (SNOW, '^Yes'))], [('do i have steel fang 4', (STEEL, '^No'))], [('snow letters', SNOW)], [('steal fang', STEEL)], [('do i have the comic called it', Rule(lambda i: i.path.stem == 'It'))], [('do i have missing', Rule(lambda i: i.path.stem == 'Missing'))],
    [('any with cat in the title', name('cat'))], [('ghost', name('ghost'))], [('titles that start with q', Rule(lambda i: re.sub(r'^\[.*?\] ', '', i.path.name)[0] == 'Q'))],
    [('comics between 20 and 30 pages in horror', HORROR & pages(20, 30))], [('20 to 30 pages romance', ROMANCE & pages(20, 30))], [('exactly 24 pages', pages(24, 24))], [('short comics', every.first(None, shortest))], [('really long comics by ann lee', ANN.first(None, longest))],
    [('over 100 pages but not a series', pages(101) & ~series)], [('average page count', 'AVERAGE')], [('total pages in horror', 'TOTAL HORROR')], [('how long would it take to read horror', 'TOTAL HORROR')], [('which comics have no page count', unknown)],
    [('whats in read', READ)], [("what's in unread romance", UNREAD & ROMANCE)], [('romance in unread', UNREAD & ROMANCE)], [('compare read and unread', r'1,097 comics.*401')], [('is anything in both read and unread romance', 'BOTH ROMANCE')], [('same comic in different folders', 'more than one folder|different folders')],
    [('duplicates across folders', 'more than one folder')], [('find copies in horror', r'\b4 comics.* more than once')], [('2023', folder('2023'))], [('whats in the 2023 folder', folder('2023'))], [('whats in new', folder('New'))], [('action and adventure', ACTION)], [('whats in action', ACTION)],
    [('sci fi', folder('Sci-Fi'))], [('scifi folder', folder('Sci-Fi'))], [('full colour folder', folder('Full Color'))], [('comics by mina ito', MINA)], [('whats in the mina ito folder', folder('Mina Ito'))], [('mina ito comics outside her folder', MINA & ~folder('Mina Ito'))],
    [('recently added', (every, 'newest first'))], [('newest comics', (every, 'newest first'))], [('random comic', 1)], [('pick me something short to read tonight', pages(1, 20).first(3, None))], [('recommend something like steel fang', r'similar titles')], [('what should i read next', 3)],
    [('delete the copies', CANNOT)], [('move romance into horror', CANNOT)], [('rename steel fang to iron fang', 'better names')], [('mark horror as read', CANNOT)], [('open owl song', titled('Owl Song'))],
    [('make a folder of the 10 shortest horror comics', HORROR.first(10, shortest))], [('make a folder with 5 random romance comics', ROMANCE.first(5, None))], [('make 2 folders, one for kuro and one for tanaka', 'one folder at a time')], [('make a folder for each author', 'one folder at a time')],
    [('make a folder of all series', series)], [('make a folder of complete series', PATROL)], [('make a folder of comics under 30 pages except romance', pages(1, 29) & ~ROMANCE)], [('make a folder called Horror Shorts from horror under 25 pages', (HORROR & pages(1, 24), 'NAME Horror Shorts'))],
    [('make a new folder with everything by kuro and tanaka between 20 and 40 pages from horror, romance and .singles called Best Of', ((KURO | TANAKA) & pages(20, 40) & (HORROR | ROMANCE | SINGLES), 'NAME Best Of'))],
    [('split .singles into folders by author', 'one folder at a time')], [('put all kuro stuff together', KURO)], [('', HELP)], [('<b>hi</b>', r'^(?!.*Broken).*could try')], [('🙂', r'^(?!.*Broken).*could try')], [('ゆき', titled('ゆき'))], [('café', titled('Café'))],
    [('asdfghjkl', 'asdfghjkl.*could try')], [('what is the weather', r'could try')], [("you're wrong", r'^(?!.*Broken).*(?:could try|come from|came from)')], [('WHAT IS MY BIGGEST FOLDER???', r'\.singles, with 647')], [('whats my biggest folder and how many are by kuro', (SINGLES & KURO, r'\.singles, with 647'))],
    [('show romance and then sort by pages and only kuro', (ROMANCE & KURO).first(None, longest))],
    [('what is in horror', HORROR), ('only kuro', HORROR & KURO), ('actually tanaka', HORROR & TANAKA), ('sort by name', HORROR & TANAKA), ('longest one', (HORROR & TANAKA).first(None, longest)), ('make a folder of the first 10', (HORROR & TANAKA).first(10, longest))],
    [('comics by kuro', KURO), ('in romance', KURO & ROMANCE), ('under 30 pages', KURO & ROMANCE & pages(1, 29)), ('no wait, over 30 pages', KURO & ROMANCE & pages(31)), ('how many', KURO & ROMANCE & pages(31)), ('put those in a folder called Test', (KURO & ROMANCE & pages(31), 'NAME Test'))],
    [('biggest folder', r'\.singles, with 647'), ('second biggest', 'Read/Romance folder has 213'), ('how about the smallest', 'Unread/New, with 12'), ('whats in that one', folder('New'))],
    [('what series are incomplete', (STEEL | SNOW, '^3 of 4')), ('the first one', SNOW & READ), ('what is missing', SNOW & READ), ('show me the second one', SNOW & UNREAD)],
    [('what belongs together', 'groups? of similar titles'), ('in horror', '(?i)horror.*similar'), ('make a folder of those', 'THOSE HORROR')],
    [('show me .singles', SINGLES), ('any by ann lee', SINGLES & ANN), ('and tanaka', SINGLES & (ANN | TANAKA)), ('both of them', SINGLES & (ANN | TANAKA)), ('except the long ones', SINGLES & (ANN | TANAKA) & pages(1, 59))],
    [('do i have snow letters', SNOW), ('and night patrol', SNOW | PATROL), ('which one has more', 'Night Patrol has more'), ('is it complete', (SNOW | PATROL, 'issing'))],
    [('what is in romance', ROMANCE), ('no the unread one', ROMANCE & UNREAD), ('go back', ROMANCE), ('yes', r'could try')],
    [('how many comics do i have', '1,498 comics'), ('how many are in read', READ), ('and unread', UNREAD), ('which has more', '^Read has more')],
    [('make a folder of horror under 30 pages', HORROR & pages(1, 29)), ('add romance too', (HORROR | ROMANCE) & pages(1, 29)), ('change it to under 20', (HORROR | ROMANCE) & pages(1, 19)), ('call it Shorts', ((HORROR | ROMANCE) & pages(1, 19), 'NAME Shorts'))],
    [('what is in horror and romance', HORROR | ROMANCE), ('just horror', HORROR), ('are any of these the same', r'\b4 comics.* more than once')],
    [('whats in slice of life', folder('Slice of Life')), ('why', 'came from'), ('are you sure', 'came from'), ('show me more', 'everything that fits'), ('what did we talk about before', 'show me more')],
]

# Tags, leaving things out, and longer conversations
SECOND = [
    [('comedy', (tag('comedy'), r'have read so far'))], [('comics tagged horror', tag('horror'))], [('horror and school, not comedy, under 40 pages, except the Kuro ones, in singles and romance', tag('horror') & SCHOOL & ~tag('comedy') & pages(1, 39) & ~KURO & (SINGLES | ROMANCE))],
    [('school comics', SCHOOL)], [('school or comedy', SCHOOL | tag('comedy'))], [('time-travel in .singles', tag('time travel') & SINGLES)], [('monsters by kuro', tag('monster') & KURO)], [('maid comics without romance in horror', tag('maid') & HORROR & ~tag('romance'))],
    [('horror', (HORROR, 'as the folder, not the tag'))], [('comics about time travel under 25 pages', tag('time travel') & pages(1, 24))], [('comedy, school or monster', tag('comedy', 'school', 'high school', 'monster'))], [('not comedy in horror', HORROR & been_read & ~tag('comedy'))],
    [('.singles without comedy or monsters', SINGLES & been_read & ~tag('comedy', 'monster'))], [('everything in horror except kuro and tanaka', HORROR & ~KURO & ~TANAKA)], [('comics by ann lee, not in romance, horror or .singles', ANN & ~ROMANCE & ~HORROR & ~SINGLES)],
    [('all but .singles', ~SINGLES)], [('romance not by kuro under 30 pages', ROMANCE & ~KURO & pages(1, 29))], [('comics with ghost in the title but not club', name('ghost') & ~name('club'))], [('ghost comics that are not in .singles', name('ghost') & ~SINGLES)],
    [('comics that arent by kuro, ann lee or tanaka in sci-fi', folder('Sci-Fi') & ~KURO & ~ANN & ~TANAKA)], [('horor comics by tanka', HORROR & TANAKA)], [('comics in slice', folder('Slice of Life'))], [('by junji in the action folder', by('Junji') & ACTION)],
    [('first 10 romance comics by author', 10)], [('5 longest comics by kuro', KURO.first(5, longest))], [('horror sorted by author', HORROR)], [('funny horror comics', (HORROR, 'funny'))], [('whats in the cooking folder', r'cooking.*could try')], [('do i have bleach', r'bleach.*could try')],
    [('anything by nobody at all', r'nobody|could try')], [('one-offs by kuro over 100 pages not in .singles', KURO & pages(101) & ~SINGLES)], [('what tags do i have', '8 tags')], [('is steel fang in the horror folder', r'(?s)no comics.*Unread/Action')],
    [('make a folder of comedy and school comics not in romance called Fun', (tag('comedy') & SCHOOL & ~ROMANCE, 'NAME Fun'))], [('make a folder of everything by kuro except horror and .singles under 50 pages', KURO & ~HORROR & ~SINGLES & pages(1, 49))],
    [('comics in .singles', SINGLES), ('only comedy', SINGLES & tag('comedy')), ('not the long ones', SINGLES & tag('comedy') & pages(1, 59)), ('and by ann lee', SINGLES & tag('comedy') & pages(1, 59) & ANN), ('go back', SINGLES & tag('comedy') & pages(1, 59)),
     ('sort by author', SINGLES & tag('comedy') & pages(1, 59)), ('how many', SINGLES & tag('comedy') & pages(1, 59)), ('make a folder of these', SINGLES & tag('comedy') & pages(1, 59))],
    [('horror and school', tag('horror') & SCHOOL), ('without comedy', tag('horror') & SCHOOL & ~tag('comedy')), ('start over', 'fresh'), ('comics by kuro', KURO)],
    [('comedy comics', tag('comedy')), ('add monster too', tag('comedy', 'monster')), ('without monster', tag('comedy') & ~tag('monster'))],
    [('what is in romance and horror', ROMANCE | HORROR), ('remove horror', ROMANCE), ('only kuro', ROMANCE & KURO), ('and tanaka', ROMANCE & (KURO | TANAKA)), ('without tanaka', ROMANCE & KURO), ('what about .singles', SINGLES & KURO), ('the second one', 1), ('go back', SINGLES & KURO)],
    [('show me horror by page count', HORROR.first(None, longest)), ('reverse', HORROR.first(None, shortest)), ('first 5', HORROR.first(5, shortest)), ('make a folder of those', HORROR.first(5, shortest))],
    [('comics by kuro in horror', KURO & HORROR), ('comics by tanaka', TANAKA), ('in any folder under 20', TANAKA & pages(1, 19)), ('what is in sci-fi', folder('Sci-Fi'))],
    [('do i have any copies', 'more than once'), ('in horror', r'\b4 comics.* more than once'), ('make a folder of those', 'COPIES HORROR')],
]

# Written after the rest already worked, to see how it copes with wording it had not met
THIRD = [
    [('gimme all the horror stuff that isnt by kuro', HORROR & ~KURO)], [('do you have anything by ann lee thats under 20 pages', ANN & pages(1, 19))], [('everything thats not romance or horror', ~ROMANCE & ~HORROR)], [('romance except the ones by mina ito', ROMANCE & ~MINA)],
    [('i want to read something with time travel', tag('time travel'))], [('which comics in .singles are over 100 pages', SINGLES & pages(101))], [('list sci-fi and slice of life comics by bob ray', (folder('Sci-Fi') | folder('Slice of Life')) & by('Bob Ray'))],
    [('are there any monster comics by tanaka or kuro in romance', tag('monster') & (TANAKA | KURO) & ROMANCE)], [('comics by ann lee that dont have monsters', ANN & been_read & ~tag('monster'))], [('comics with a maid', tag('maid'))], [('maid AND comedy', tag('maid') & tag('comedy'))],
    [('no romance, no horror, by tanaka', TANAKA & ~ROMANCE & ~HORROR)], [('how many horror comics are longer than 50 pages', HORROR & pages(51))], [('shortest 3 comics in sci-fi', folder('Sci-Fi').first(3, shortest))], [('top 20 longest', every.first(20, longest))], [('whats the longest comic in romance', ROMANCE.first(None, longest))],
    [('lantern comics', name('lantern'))], [('violin or cat in the title', name('violin') | name('cat'))], [('paper ghost', titled('Paper Ghost'))], [('anything called broken train', titled('Broken Train'))], [('missing chapters of snow letters', (SNOW, 'issing'))], [('is night patrol finished', (PATROL, 'No gaps'))],
    [('do i own steel fang volume 6', (STEEL, '^Yes'))], [('who made owl song', 'Kuro')], [('which folder is night patrol in', r'Action & Adventure')], [('where are the snow letters comics', 'Read/Romance')], [('how many pages is steel fang', '1,080')], [('how many authors do i have', '7 authors')],
    [('which author has the most horror comics', 'In the Horror folder.*most common')], [('biggest folder in unread', r'Unread/Action & Adventure, with 183')], [('what is my smallest folder', r'Unread/New, with 12')], [('list my folders', r'12 folders')], [('do i have any duplicates by kuro', r'(?i)by kuro.*more than once')],
    [('similar titles in action', r'(?i)similar')], [('make me a folder with all the school stuff except comedy', SCHOOL & ~tag('comedy'))], [('copy everything by tanaka in sci-fi into a new folder named Tanaka SF', (TANAKA & folder('Sci-Fi'), 'NAME Tanaka SF'))], [('make a folder of the duplicates in horror', 'COPIES HORROR')],
    [('make a folder of high school comics under 40 pages, not by ann lee', tag('high school') & pages(1, 39) & ~ANN)], [('i feel like reading something scary', r'scary')], [('what is the best comic ever', r'could try')], [('tell me a joke', r'could try')], [('can you download more comics', r'could try|cannot')], [('kurro', KURO)], [('actoin and adventure', ACTION)],
    [('comics by kuro and in horror', KURO & HORROR)], [('between 100 and 250 pages by ann lee or bob ray, not romance', pages(100, 250) & (ANN | by('Bob Ray')) & ~ROMANCE)], [('comics in unread but not in romance', UNREAD & ~ROMANCE)], [('unread horror', UNREAD & HORROR)], [('horror in the read folder', HORROR & READ)],
    [('show me the horror folder', HORROR), ('which ones are by kuro', HORROR & KURO), ('and which of those are short', (HORROR & KURO).first(None, shortest)), ('ok now without the ones by kuro', None), ('clear', 'fresh')],
    [('romance', ROMANCE), ('hide the ones by kuro', ROMANCE & ~KURO), ('and the ones by tanaka', None), ('shorter than 30', None), ('oldest first', None)],
    [('comics by ann lee', ANN), ('what about bob ray', by('Bob Ray')), ('in horror instead', by('Bob Ray') & HORROR), ('which is the longest', (by('Bob Ray') & HORROR).first(None, longest)), ('any with school', by('Bob Ray') & HORROR & SCHOOL)],
    [('tagged comedy', tag('comedy')), ('and school', tag('comedy') & SCHOOL), ('in .singles', tag('comedy') & SCHOOL & SINGLES), ('what about monster', tag('monster') & SINGLES), ('list by folder', tag('monster') & SINGLES), ('what other tags do these have', r'tags? on')],
    [('what series do i have', series), ('which ones have gaps', STEEL | SNOW), ('the last one', STEEL), ('where is it', 'Action & Adventure'), ('how long is it', '180|1,080')],
    [('who are my authors', '7 authors'), ('the first one', ANN), ('only the horror ones', ANN & HORROR), ('make a folder of them called Ann', (ANN & HORROR, 'NAME Ann')), ('comics by kuro', KURO)],
    [('what folders do i have', '12 folders'), ('the third one', ACTION), ('only the longer ones', ACTION.first(None, longest)), ('what is in slice of life', folder('Slice of Life')), ('and sci-fi', folder('Slice of Life') | folder('Sci-Fi'))],
    [('comics under 20 pages', pages(1, 19)), ('make it 40', pages(1, 39)), ('by kuro please', pages(1, 39) & KURO), ('undo', pages(1, 39))],
    [('got any romance under 25 pages by tanaka?',ROMANCE&TANAKA&pages(1,24))],[('find me monster stuff thats longer than 100 pages',tag('monster')&pages(101))],[('horror but nothing by bob ray',HORROR&~by('Bob Ray'))],
    [('everything from horror and sci-fi apart from kuro',(HORROR|folder('Sci-Fi'))&~KURO)],[('comics tagged both school and comedy',SCHOOL&tag('comedy'))],[('neither horror nor romance, by kuro',KURO&~HORROR&~ROMANCE)],
    [('kuro, tanaka and ann lee in full color',(KURO|TANAKA|ANN)&folder('Full Color'))],[('comics with no tags',~been_read)],[('comics that have comedy but no school',tag('comedy')&~SCHOOL)],[('anything in .singles that has train in the name and is by kuro',SINGLES&name('train')&KURO)],
    [('30 pages or less in slice of life',folder('Slice of Life')&pages(1,30))],[('give me ten random horror comics',HORROR.first(10,None))],[('which comics are not in a series',~series)],[('comics by mina',by('Mina Ito'))],
    [('put the horror comics under 20 pages into a folder called Quick Scares',(HORROR&pages(1,19),'NAME Quick Scares'))],[('can you make a folder with school and maid comics but no romance',SCHOOL&tag('maid')&~ROMANCE)],
    [('what do i have by junji ito',by('Junji Ito')),('leave out the romance ones',by('Junji Ito')&~ROMANCE),('only comedy or monster',by('Junji Ito')&~ROMANCE&tag('comedy','monster')),('drop the comedy',by('Junji Ito')&~ROMANCE&tag('monster')),('sort them by length',(by('Junji Ito')&~ROMANCE&tag('monster')).first(None,longest))],
    [('horror',HORROR),('i meant romance',ROMANCE),('over 50 pages',ROMANCE&pages(51)),('that are not by ann lee',ROMANCE&pages(51)&~ANN),('put them in a folder',ROMANCE&pages(51)&~ANN)],
    [('comics in sci-fi',folder('Sci-Fi')),('who made these','most common'),('go back',folder('Sci-Fi')),('are there any by kuro',folder('Sci-Fi')&KURO),('no, tanaka',folder('Sci-Fi')&TANAKA)],
]
