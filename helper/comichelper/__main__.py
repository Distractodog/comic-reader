"""The part of Dokusha that answers questions, reads comics and finds tags. Serves this computer only.

Dokusha starts it with Manga Drop's Python, because that one has the tools for reading pages."""
import http.server
import json
import os
from pathlib import Path
import sys
import sqlite3
import threading
import time

from dataclasses import replace

from . import chat, collect, dokusha, library as lib, memory, pages, tagging, tidy

PORTS = (8737, 18737, 28737)      # Windows sometimes reserves a port
PORT = PORTS[0]
HERE = Path(__file__).resolve().parent
SETTINGS = Path(os.environ.get('COMICHELPER_SETTINGS') or HERE.parent / 'settings.json')
IDLE_MINUTES = 30


class Library:
    def __init__(self):
        self.lock = threading.Lock()
        self.idle, self.alone = 0, False
        try:
            self.folders = json.loads(SETTINGS.read_text(encoding='utf-8-sig'))['folders']
        except (OSError, ValueError, KeyError):
            self.folders = []
        self.series, self.problems, self.scanned = [], [], 0
        self.busy, self.ready = True, threading.Event()
        self.tidy = tidy.Tidy(SETTINGS.with_name('tidy.json'))
        self.collector = collect.Collector()
        self.memory = memory.Memory()
        self.tagging = tagging.Tagging(SETTINGS.parent)
        self.dokusha = dokusha.Dokusha(SETTINGS.parent)
        if self.tagging.job:
            self.tagging.job.after = self.job_done
            self.tagging.job.each = self.job_done
        self.pages = pages.Pages(SETTINGS.with_name('pages.json'))
        threading.Thread(target=self.first_scan, daemon=True).start()     # a big library must not hold up the window

    def first_scan(self):
        with self.lock:
            try:
                self.scan()
            finally:
                self.busy = False
                self.ready.set()

    def scan(self):
        items, self.problems = lib.scan(self.folders, self.made())
        self.series, self.scanned = lib.group(items), time.time()
        self.pages.start(items)

    def made(self):
        """Folders this program made. Counting them would list every comic twice."""
        return {collect.home([f]) for f in self.folders} | ({Path(self.tidy.saved['to'])} if self.tidy.saved else set())

    def with_pages(self):
        for title in self.series:
            for item in title['items']:
                item.pages, item.credits = self.pages.get(item.path)
        items = self.items()
        self.tagging.fill(items)
        theirs = self.dokusha_tags()
        for item in items:                   # what Dokusha shows counts, with every tag put on by hand
            if (tags := theirs.get(os.path.normcase(item.path))) is not None:
                item.tags = tuple(dict.fromkeys(listed.name if (listed := self.tagging.list.find(t)) else t for t in tags))      # "Horror" is "horror" on the list
        return self.series

    @staticmethod
    def dokusha_tags():
        """{path: tags} for every comic in Dokusha's library. Only reads it."""
        place = os.environ.get('DOKUSHA_DB')
        if not place or not Path(place).is_file():
            return {}
        try:
            db = sqlite3.connect(Path(place).as_uri() + '?mode=ro', uri=True, timeout=5)
            try:
                found = {path: [] for path, in db.execute('SELECT file_path FROM comics')}
                for path, tag in db.execute('SELECT c.file_path, t.name FROM comic_tags x JOIN comics c ON c.id = x.comic_id JOIN tags t ON t.id = x.tag_id ORDER BY t.name'):
                    found[path].append(tag)
            finally:
                db.close()
        except sqlite3.Error:
            return {}
        return {os.path.normcase(path): tuple(tags) for path, tags in found.items()}

    def items(self):
        return [item for title in self.series for item in title['items']]

    def send_tags(self):
        """After reading and corrections, so Dokusha shows the same tags. Without Dokusha this does nothing."""
        if not self.dokusha.installed:
            return {'changed': 0, 'missing': 0}
        with self.lock:
            items = [replace(i) for i in self.items()]
        self.tagging.fill(items)             # only the tags found here, so none put on by hand is sent or taken off
        return self.dokusha.sync(items)

    def job_done(self):
        """Gives back why the tags are not in Dokusha, or nothing when they are."""
        if not self.dokusha.installed:
            return 'Dokusha is not installed on this computer'
        try:
            self.send_tags()
        except (ValueError, OSError, KeyError) as error:
            return str(error) or type(error).__name__       # the button on the page says it too
        return ''

    def set_folders(self, folders):
        SETTINGS.write_text(json.dumps({'folders': folders}, indent=2, ensure_ascii=False), encoding='utf-8')
        self.folders = folders
        self.scan()

    def state(self):
        return {'home': str(SETTINGS), 'folders': self.folders, 'summary': chat.summary(self.series), 'problems': self.problems, 'busy': self.busy, 'counting': self.pages.left}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind='application/json', status=200, keep='no-store'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', keep)
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        # Other websites open in the browser must not be able to read or change anything here.
        own = self.headers.get('Host') == f'127.0.0.1:{PORT}'
        if own and (self.command == 'GET' or self.headers.get('Origin') == f'http://127.0.0.1:{PORT}'):
            return True
        if self.command == 'POST':
            try:
                length = int(self.headers.get('Content-Length', 0))
            except ValueError:
                length = 0
            if 0 < length <= 65_536:
                self.rfile.read(length)
        self.reply({'error': 'not allowed'}, status=403)
        return False

    def do_GET(self):
        if not self.allowed():
            return
        self.server.library.idle = 0
        if self.path == '/state':
            self.reply(self.server.library.state())
        elif self.path == '/tidy':
            self.reply(self.server.library.tidy.state())
        elif self.path == '/tags':
            self.reply({**self.server.library.tagging.progress(), 'dokusha': self.server.library.dokusha.installed})
        elif self.path == '/collect':
            self.reply(self.server.library.collector.state())
        else:
            self.reply({'error': 'not found'}, status=404)

    def do_POST(self):
        if not self.allowed():
            return
        library = self.server.library
        library.idle = 0
        library.ready.wait()                 # a question must not be answered from an empty list
        try:
            sent = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or '{}')
            if self.path == '/ask':
                question = str(sent['question']).strip()[:500]
                with library.lock:
                    if time.time() - library.scanned > 300:
                        library.scan()
                    series = library.with_pages()
                if sent.get('fresh'):            # the page was just opened, so nothing earlier is on screen
                    library.memory.forget()
                if library.dokusha.wants(question):
                    shown = library.memory.listed(series, library.tagging.list)
                    self.reply(library.dokusha.ask(question, shown))
                    return
                self.reply(library.memory.ask(question, series, library.tagging.list))
                return
            if self.path == '/talk':
                self.reply(library.memory.talk.so_far(int(sent.get('seen', 0))))
                return
            if self.path == '/drop':
                with library.lock:
                    series = library.with_pages()
                self.reply(library.memory.drop(sent['id'], series, library.tagging.list))
                return
            if self.path == '/dokusha/do':
                self.reply(library.dokusha.carry_out(sent['id']))
                return
            if self.path == '/dokusha/tags':
                if not library.dokusha.installed:
                    raise ValueError('Dokusha is not installed on this computer')
                self.reply(library.send_tags())
                return
            if self.path.startswith('/tags/'):
                self.reply(self.tags(self.path[6:], sent, library))
                return
            if self.path.startswith('/tidy/'):
                self.reply(self.tidy_up(self.path[6:], sent, library))
                return
            if self.path.startswith('/collect/'):
                self.reply(self.collect(self.path[9:], sent, library))
                return
            with library.lock:
                if self.path == '/folders':          # the folders in Dokusha's library, without the copies made here
                    inside = [Path(f) for f in sent['folders']]
                    wanted = sorted(str(f) for f in inside if f.name != collect.HOME and not any(p.name == collect.HOME or p in inside for p in f.parents))
                    if wanted != library.folders:
                        library.set_folders(wanted)
                elif self.path == '/scan':
                    library.scan()
            self.reply(library.state())
        except ValueError as error:
            self.reply({'error': f'{error}.'}, status=400)
        except Exception as error:
            self.reply({'error': f'That did not work: {error}'}, status=500)

    @staticmethod
    def tags(action, sent, library):
        work = library.tagging
        if action == 'backup':
            return work.backup(Path(sent['to']))
        if action in ('rename', 'unname'):
            if work.running or library.tidy.running or library.collector.running:
                raise ValueError('Wait until the reading or copying is finished, or stop it first')
            with library.lock:
                try:
                    return work.rename(sent['rows'], library.items()) if action == 'rename' else work.names.undo()
                finally:
                    library.scan()
        with library.lock:
            if action == 'these' and not {os.path.normcase(str(c)) for c in sent['comics']} <= {os.path.normcase(i.path) for i in library.items()}:
                library.scan()               # added since the last look
            library.with_pages()
            items = library.items()
        result = work.act(action, sent, items)
        if action == 'hand':
            threading.Thread(target=library.job_done, daemon=True).start()
        return result

    @staticmethod
    def collect(action, sent, library):
        with library.lock:
            titles = library.with_pages()
            folders = list(library.folders)
        if not folders:
            raise ValueError('Add the folder where your comics are first')
        items = [i for t in titles for i in t['items']]
        if action == 'find':
            found, strangers, unknown = collect.find(titles, {**sent, 'paths': library.memory.lists.get(sent.get('only'))})
            return {'rows': [{'id': str(i.path), 'name': i.path.name, 'pages': i.pages, 'where': i.where, 'author': i.credits or i.tag, 'tags': list(i.tags), 'size': collect.size(i.path)} for i in found],
                    'nowhere': [f for f in collect.split_folders(sent.get('folder') or '', titles) if not collect.find(titles, {'folder': f})[0]], 'strangers': strangers, 'unknown': unknown, 'home': str(collect.home(folders))}
        if action == 'choices':
            return {'authors': collect.authors(items), 'folders': chat.folder_sizes(titles)}
        if action == 'make':
            wanted = set(sent['ids'])                # only comics from the listed folders can be copied
            library.collector.start([i for i in items if str(i.path) in wanted], collect.home(folders), str(sent['name']), bool(sent.get('linked')))
        elif action == 'stop':
            library.collector.stop = True
        return library.collector.state()

    @staticmethod
    def tidy_up(action, sent, library):
        work = library.tidy
        if action in ('measure', 'copy') and sent['folder'] not in library.folders:
            raise ValueError('Add that folder to the list first')
        if action == 'measure':
            return work.measure(sent['folder'])
        if action == 'copy':
            work.start(sent['folder'], bool(sent.get('linked')))
        elif action == 'stop':
            work.stop = True
        elif action == 'plan':
            return {'groups': work.groups()}
        elif action == 'rename':
            return work.rename(dict(sent['groups']))
        elif action == 'undo':
            return work.undo()
        return work.state()


def stop_when_idle(server):
    while server.library.idle < (2 if server.library.alone else IDLE_MINUTES):    # counts minutes awake, so a sleeping laptop does not end it
        time.sleep(60)
        server.library.idle = 0 if server.library.tidy.running or server.library.collector.running or server.library.tagging.running or server.library.pages.left else server.library.idle + 1
    server.shutdown()


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = os.name != 'nt'        # on Windows this would let two copies share the port
    daemon_threads = True


def running(port):
    """True when this same program, with the same data, is what answers on this port."""
    try:
        with chat.OPENER.open(f'http://127.0.0.1:{port}/state', timeout=3) as reply:
            return json.load(reply).get('home') == str(SETTINGS)
    except (OSError, ValueError, AttributeError):
        return False


def wait_for_dokusha(library):
    """Dokusha holds the other end of this pipe. Once it closes, finish the work at hand and stop."""
    if os.name == 'nt':       # a waiting read would keep Windows from loading numpy and the rest, and freeze everything
        import ctypes
        import msvcrt
        pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        while ctypes.windll.kernel32.PeekNamedPipe(pipe, None, 0, None, None, None):
            time.sleep(1)
    else:
        sys.stdin.read()
    library.alone = True


def main():
    """Prints the port to use. If it is running already, that is the port of the running one."""
    global PORT
    for PORT in PORTS:
        try:
            server = Server(('127.0.0.1', PORT), Handler)
            break
        except OSError:
            if running(PORT):
                print(PORT, flush=True)
                return
    else:
        raise SystemExit('No free port')
    server.library = Library()
    print(PORT, flush=True)
    threading.Thread(target=chat.start_ollama, daemon=True).start()
    threading.Thread(target=stop_when_idle, args=(server,), daemon=True).start()
    threading.Thread(target=wait_for_dokusha, args=(server.library,), daemon=True).start()
    server.serve_forever()


if __name__ == '__main__':
    main()
