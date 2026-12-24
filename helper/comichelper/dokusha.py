"""Talks to Dokusha, the comic reader, through its MCP connection: sends it the tags, and changes its library when asked.

Dokusha's setup writes down how to start the connection. The small AI only turns a request into a filled-in form;
Dokusha finds the comics, and nothing changes until the person has seen them and pressed the button.
"""
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading

from . import chat

LEAD = r'^\W*(?:(?:please|can you|could you|and|now|then|ok|okay)\s+)*'
ASKS = (rf'\bdokusha\b|\b(?:shelf|shelves)\b|{LEAD}(?:tag|untag)\s|{LEAD}mark\b.*\b(?:un)?(?:read|finished)\b|'
        rf'{LEAD}(?:add|put|remove|take|give)\b.*\btags?\b.*\b(?:to|on|from|off)\b|{LEAD}(?:remove|take)\b.*\b(?:from|off)\b.*\btags?\b')
THESE = r'\b(?:these|those|them|this list|that list|the list)\b'
FORM = {'type': 'object', 'required': ['do', 'text', 'having_tags', 'without_tags', 'status', 'untagged', 'tags', 'shelf', 'mark'], 'properties': {
    'do': {'type': 'string', 'enum': ['list', 'add_tags', 'remove_tags', 'put_on_shelf', 'mark', 'unclear']},
    'text': {'type': 'string'}, 'having_tags': {'type': 'array', 'items': {'type': 'string'}}, 'without_tags': {'type': 'array', 'items': {'type': 'string'}},
    'status': {'type': 'string', 'enum': ['', 'unread', 'in_progress', 'read', 'favorite']}, 'untagged': {'type': 'boolean'},
    'tags': {'type': 'array', 'items': {'type': 'string'}}, 'shelf': {'type': 'string'}, 'mark': {'type': 'string', 'enum': ['', 'unread', 'in_progress', 'read']}}}
GUIDE = '''You fill in a form for a request about a comic library. Reply in JSON.
do: list (only show comics), add_tags, remove_tags, put_on_shelf, mark (set read or unread), or unclear.
Which comics are meant:
- text: words in the title, series or author, else ""
- having_tags: only comics that already have these tags
- without_tags: leave out comics with these tags
- status: unread, in_progress, read or favorite if the request picks comics by that, else ""
- untagged: true only for comics without any tags
What to do with them:
- tags: the tags to add or remove
- shelf: the name of the shelf
- mark: the new status
Leave everything the request does not mention empty. Never invent words.'''
EXAMPLES = [
    ('tag everything by Kuro as horror', {'do': 'add_tags', 'text': 'Kuro', 'tags': ['horror']}),
    ('put my unread comedy comics on a shelf called Weekend', {'do': 'put_on_shelf', 'having_tags': ['comedy'], 'status': 'unread', 'shelf': 'Weekend'}),
    ('mark Steel Fang as read', {'do': 'mark', 'text': 'Steel Fang', 'mark': 'read'}),
    ('take the tag school off these', {'do': 'remove_tags', 'tags': ['school']}),
    ('which horror comics in dokusha have no romance', {'do': 'list', 'having_tags': ['horror'], 'without_tags': ['romance']})]
EMPTY = {'do': 'unclear', 'text': '', 'having_tags': [], 'without_tags': [], 'status': '', 'untagged': False, 'tags': [], 'shelf': '', 'mark': ''}
STATUS = {'unread': 'unread', 'in_progress': 'being read', 'read': 'read', 'favorite': 'a favorite'}


def config():
    place = os.environ.get('DOKUSHA_MCP') or Path(os.environ.get('LOCALAPPDATA', ''), 'Dokusha', 'mcp.json')
    try:
        server = json.loads(Path(place).read_text(encoding='utf-8-sig'))['mcpServers']['dokusha']
        return [server['command'], *server.get('args', [])] if Path(server['command']).is_file() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Connection:
    """The client side of MCP over a pipe: one line of JSON each way."""
    def __init__(self):
        self.lock, self.process, self.turn = threading.Lock(), None, 0

    def _start(self):
        command = config()
        if not command:
            raise ValueError('Dokusha is not installed on this computer')
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        self.lines = queue.Queue()
        threading.Thread(target=self._listen, args=(self.process.stdout, self.lines), daemon=True).start()
        self._request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'comic-helper', 'version': '1'}})
        self._send({'method': 'notifications/initialized'})

    @staticmethod
    def _listen(pipe, lines):
        for line in pipe:
            lines.put(line)
        lines.put(None)

    def _send(self, message):
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', **message}).encode() + b'\n')
        self.process.stdin.flush()

    def _request(self, method, params):
        self.turn += 1
        self._send({'id': self.turn, 'method': method, 'params': params})
        while True:
            line = self.lines.get(timeout=90)
            if line is None:
                raise OSError('closed')
            message = json.loads(line)
            if message.get('id') == self.turn and 'method' not in message:
                if 'error' in message:
                    raise ValueError(f'Dokusha said: {message["error"].get("message")}')
                return message['result']

    def call(self, tool, **arguments):
        with self.lock:
            try:
                if not self.process or self.process.poll() is not None:
                    self._start()
                result = self._request('tools/call', {'name': tool, 'arguments': arguments})
            except (OSError, queue.Empty):
                self.close()
                raise ValueError('Dokusha did not answer. Try again') from None
        text = ''.join(part.get('text', '') for part in result.get('content', []))
        if result.get('isError'):
            raise ValueError(f'Dokusha said: {text}')
        return json.loads(text)

    def close(self):
        if self.process:
            self.process.kill()
            self.process.wait()
            for pipe in (self.process.stdin, self.process.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            self.process = None


class Dokusha:
    def __init__(self, folder):
        self.file = folder / 'dokusha.json'      # {path: tags sent}, so only tags from here are ever taken off again
        self.link, self.lock, self.plans = Connection(), threading.Lock(), {}

    @property
    def installed(self):
        return bool(config())

    # tags found here

    def sync(self, items):
        """Send tags that are new since last time, and take off the ones sent before that no longer fit."""
        with self.lock:
            try:
                sent = json.loads(self.file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                sent = {}
            add, remove, now = {}, {}, {}
            for item in items:
                if not item.read and not item.tags:
                    continue
                path, before = str(item.path), sent.get(str(item.path), [])
                now[path] = list(item.tags)
                if new := [t for t in item.tags if t not in before]:
                    add[path] = new
                if gone := [t for t in before if t not in item.tags]:
                    remove[path] = gone
            changed, missing, paths = 0, 0, list(dict.fromkeys([*add, *remove]))
            for start in range(0, len(paths), 200):
                some = paths[start:start + 200]
                result = self.link.call('change_tags_by_file', add={p: add[p] for p in some if p in add}, remove={p: remove[p] for p in some if p in remove})
                absent = set(result['not_in_library'])
                changed, missing = changed + result['comics_changed'], missing + len(absent)
                sent.update({p: now[p] for p in some if p not in absent})
                temp = self.file.with_suffix('.tmp')
                temp.write_text(json.dumps(sent, ensure_ascii=False), encoding='utf-8')
                temp.replace(self.file)
            return {'changed': changed, 'missing': missing}

    # requests in the chat

    def wants(self, question):
        return bool(re.search(ASKS, question, re.I)) and self.installed

    def ask(self, question, shown):
        """shown: the comics listed last, for "these"."""
        messages = [{'role': 'system', 'content': GUIDE}]
        for said, form in EXAMPLES:
            messages += [{'role': 'user', 'content': said}, {'role': 'assistant', 'content': json.dumps({**EMPTY, **form})}]
        try:
            form = {**EMPTY, **json.loads(chat.ask_model([*messages, {'role': 'user', 'content': question}], FORM, 120))}
        except (OSError, ValueError, KeyError, TypeError):
            return chat.reply('The local AI did not answer, so I changed nothing. Try again in a minute.')
        return self.propose(question, form, shown)

    def propose(self, question, form, shown):
        do = form['do']
        said = question.casefold()
        # The small AI sometimes makes words up. Only what the person typed counts.
        typed = lambda words: [w.strip() for w in words if w.strip() and w.strip().casefold() in said]
        tags, shelf, text = typed(form['tags']), ''.join(typed([form['shelf']])), ''.join(typed([form['text']]))
        having, leave = [t for t in typed(form['having_tags']) if t not in tags], typed(form['without_tags'])
        these = bool(re.search(THESE, question, re.I))
        if do == 'unclear' or do in ('add_tags', 'remove_tags') and not tags or do == 'put_on_shelf' and not shelf or do == 'mark' and not form['mark']:
            return chat.reply('I did not understand what to change in Dokusha. You could say "tag these as horror", "put these on a shelf called Weekend" or "mark these as read".')
        if these and not shown:
            return chat.reply('Ask for some comics first, then say what to do with them.')
        everything = re.search(r'\b(?:everything|all)\b', question, re.I)
        status = form['status'] if do != 'mark' or form['status'] != form['mark'] else ''
        if do != 'list' and not (these or text or having or leave or status or form['untagged'] or everything):
            return chat.reply('Which comics do you mean? Name them, or ask for a list first and then say "these".')
        search = {'text': '' if these else text, 'tags': having, 'without_tags': leave, 'status': status, 'untagged': form['untagged'] and 'tag' in said,
                  'files': shown if these else None}
        found, total = [], 1
        while len(found) < total:
            result = self.link.call('find_comics', **search, limit=100, skip=len(found))
            if 'error' in result:
                near = [n for names in result.get('did_you_mean', {}).values() for n in names]
                return chat.reply(result['error'] + (f' Did you mean {", ".join(near)}?' if near else ''))
            total = result['total']
            if not result['comics']:
                break
            found += result['comics']
        about = [f'"{text}"'] * bool(search['text']) + [f'tagged {t}' for t in having] + [f'not tagged {t}' for t in leave] + ([STATUS[status]] if status else []) + ['without tags'] * search['untagged']
        which = f' ({", ".join(about)})' if about else ''
        if not found:
            return chat.reply('None of those comics are in Dokusha. Add their folder there first.' if these else f'I found no comics in Dokusha{which}.')
        members = [c['title'] + (f' ({", ".join(c["tags"])})' if c['tags'] else '') for c in found]
        amount = chat.plural(len(found), 'comic')
        absent = f' {len(shown) - len(found):,} of the ones listed {"is" if len(shown) - len(found) == 1 else "are"} not in Dokusha.' if these and not about and len(shown) > len(found) else ''
        if do == 'list':
            return chat.reply(f'{amount} in Dokusha{which}.', [{'title': 'In Dokusha', 'members': members}])
        what = {'add_tags': f'Add {chat.listed(tags)} to', 'remove_tags': f'Take {chat.listed(tags)} off', 'put_on_shelf': f'Put on the shelf "{shelf}":', 'mark': f'Mark as {STATUS.get(form["mark"], "")}:'}[do]
        key = str(len(self.plans) + 1)
        self.plans[key] = {'do': do, 'ids': [c['id'] for c in found], 'tags': tags, 'shelf': shelf, 'mark': form['mark']}
        return chat.reply(f'{what} {amount}{which}. Check the list, then press the button.{absent}', [{'title': 'In Dokusha', 'members': members}], dokusha={'id': key, 'label': f'Change {amount}'})

    def carry_out(self, key):
        plan = self.plans.get(key)
        if not plan:
            raise ValueError('That is done already, or too long ago. Ask again')
        ids, do = plan['ids'], plan['do']
        if do == 'mark':
            results = (self.link.call('set_read_status', comic_id=i, status=plan['mark']) for i in ids)
        else:
            tool, more = {'add_tags': ('add_tags', {'tags': plan['tags'], 'allow_new': True}), 'remove_tags': ('remove_tags', {'tags': plan['tags']}),
                          'put_on_shelf': ('add_comics_to_shelf', {'shelf_name': plan['shelf']})}[do]
            results = (self.link.call(tool, comic_ids=ids[n:n + 200], **more) for n in range(0, len(ids), 200))
        for result in results:
            if 'error' in result:
                raise ValueError(result['error'].rstrip('.'))
        self.plans[key] = None
        return {'text': f'Done. {chat.plural(len(ids), "comic")} changed in Dokusha.'}
