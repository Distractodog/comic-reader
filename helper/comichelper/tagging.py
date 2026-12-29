"""What the page can do with tags: the list, reading comics, correcting tags, and tags in file names."""
from collections import Counter
import os
import shutil
import time

from . import library as lib
from .job import Job
from .names import Names
from .store import Store
from .tags import TagList

FILES = ('tags.json', 'tags-suggested.json', 'names.json')


class Tagging:
    def __init__(self, folder):
        self.folder = folder
        self.list = TagList(folder / 'tags.json')
        self.names = Names(folder / 'names.json')
        self.store = self.job = None
        try:
            self.store = Store(folder / 'reading.db')
            self.problem = self.store.problem
            self.job = Job(self.store, self.list)
        except ValueError as error:          # everything else still works without it
            self.problem = f'{error}.'

    @property
    def running(self):
        return bool(self.job and self.job.running)

    def fill(self, items):
        """Put what is known about each comic's tags on it."""
        known = self.store.known(items, self.list) if self.store else {}
        for item in items:
            status, item.tags = known.get(item.path, ('', ()))
            item.read = status == 'tagged'

    def progress(self):
        return {**(self.job.state() if self.job else {'running': False}), 'asked': self.job.asked_state() if self.job else {}, 'problem': self.problem}

    def tag_list(self, **more):
        return {'text': self.list.text(), 'count': len(self.list.tags), 'stars': sum(t.star for t in self.list.tags), 'undo': self.list.can_undo(),
                'suggested': self.list.suggested(), 'alike': self.list.lookalikes(), **more}

    def act(self, action, sent, items):
        tags = self.list
        if action == 'list':
            return self.tag_list()
        if action == 'load':
            return self.tag_list(loaded=tags.load(str(sent['text']), add=bool(sent.get('add')), split=sent.get('split')))
        if action == 'merge':
            tags.merge(sent['keep'], sent['gone'])
        elif action == 'separate':
            tags.separate(sent['a'], sent['b'])
        elif action == 'rename':
            tags.rename(sent['old'], sent['new'])
        elif action == 'accept':
            tags.accept(sent['word'])
        elif action == 'dismiss':
            tags.dismiss(sent['word'])
        elif action == 'undo':
            return self.tag_list(undone=tags.undo())
        else:
            return self._comics(action, sent, items)
        return self.tag_list()

    def _comics(self, action, sent, items):
        if not self.store:
            raise ValueError(self.problem.rstrip('.'))
        if action == 'folders':
            return self._folders(items)
        if action == 'these':                # comics picked in Dokusha, by their place on the disk
            here = {os.path.normcase(i.path): i for i in items}
            found = [(name, here[at]) for name in map(str, sent['comics']) if (at := os.path.normcase(name)) in here]
            self.job.ask(found)
            for name in {str(c) for c in sent['comics']} - {name for name, _ in found}:
                self.job.answers[name] = {'state': 'failed', 'why': 'It is not in the folders Dokusha reads'}
            return self.progress()
        if action in ('read', 'names'):
            wanted = set(sent['folders'])
            items = [i for i in items if i.where in wanted]
            if not items:
                raise ValueError('Tick at least one folder')
        if action == 'read':
            if sent.get('limit'):
                known = self.store.known(items, self.list)
                items = [i for i in items if bool(known.get(i.path, ('',))[0]) == bool(sent.get('retag'))][:int(sent['limit'])]
                if not items:
                    raise ValueError('Every comic in those folders is read already')
            self.job.start(items, bool(sent.get('retag')))
            return self.progress()
        if action == 'stop':
            self.job.halt()
            return self.progress()
        if action == 'names':
            return self._new_names(items, bool(sent.get('remove')))
        item = next((i for i in items if str(i.path) == sent['id']), None)
        if not item:
            raise ValueError('That comic is no longer there, press "Check folders again"')
        key = self.store.key(item.path)
        if action == 'hand':
            tag = self.list.find(str(sent['name']))
            if not tag:
                raise ValueError(f'"{sent["name"]}" is not on your tag list. Add it there first')
            self.store.hand(key, tag.name, sent['yes'])
        elif action != 'comic':
            raise ValueError('Unknown request')
        return {'id': sent['id'], 'name': item.path.name, 'where': item.where, 'status': self.store.status(key), 'tags': self.store.tags(key, self.list),
                'text': self.store.text(key) or [], 'choices': [t.name for t in self.list.tags]}

    def _folders(self, items):
        self.fill(items)
        total, done = Counter(i.where for i in items), Counter(i.where for i in items if i.read)
        return {'folders': [{'where': w, 'total': total[w], 'done': done[w]} for w in sorted(total, key=str.casefold)], 'tags': len(self.list.tags),
                'stars': sum(t.star for t in self.list.tags), 'names': self.names.state(),
                'rows': [{'id': str(i.path), 'name': i.path.name, 'pages': i.pages, 'where': i.where, 'author': i.credits or i.tag, 'tags': list(i.tags)} for i in items if i.read]}

    def _new_names(self, items, remove):
        stars = {t.name for t in self.list.tags if t.star}
        if not stars and not remove:
            raise ValueError('No tag on your list has a * yet. Put a * after the tags you want in file names')
        self.fill(items)
        rows = self.names.plan([(i.path, [] if remove else [t for t in i.tags if t in stars]) for i in items if i.read or remove])
        return {'rows': [{**r, 'path': str(r['path'])} for r in rows], 'read': sum(i.read for i in items), 'total': len(items), 'no_room': [str(n) for n in self.names.no_room]}

    def rename(self, rows, items):
        """Only comics in the list can be renamed, whatever the page sends."""
        mine = {str(i.path): i.path for i in items}
        return self.names.apply([{**r, 'path': mine[r['path']]} for r in rows if r['path'] in mine])

    def backup(self, folder):
        to = folder / time.strftime('Comic Helper backup %Y-%m-%d %H%M')
        to.mkdir()
        self.store.backup(to / 'reading.db')
        for name in FILES:
            if (self.folder / name).exists():
                shutil.copy2(self.folder / name, to / name)
        return {'to': str(to)}
