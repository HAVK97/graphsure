"""The questions screen: a page on this computer where a person settles the merges the check wasn't sure about.

    ask(Checker("trust.db"))

It opens in the browser and returns when they finish, close the page or press Ctrl+C. Every answer is saved as
it is given. Nothing leaves the computer: the page loads nothing from the internet and only this computer can
open it.
"""

import json
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from .memory import AND, NOT_SURE, YOU
from .questions import MOST, Questions

CLOSED_FOR = 4  # seconds a closed page may take to come back, as it does when it is reloaded


def ask(checker, facts=None, most=MOST, joined_already=False, open_browser=True, port=0):
    """Ask up to `most` questions. Returns {old name: new name} for everything the answers joined.

    facts           {(node, identity): how many facts it has}, so the questions that matter most come first
    joined_already  True for a graph that is already built, where answers change labels and not names
    """
    questions = Questions(checker, facts)
    before = {(m["node"], m["source"]): m["identity"] for m in checker.memory.mentions()}
    sitting = Sitting(questions, most, joined_already)
    if not sitting.waiting and not questions.answered():
        print("graphsure: there is nothing to ask. No merge is in doubt.", file=sys.stderr)
        return {}
    server = Server(sitting, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"graphsure: questions waiting: {len(sitting.waiting)}. Open {server.address}", file=sys.stderr)
    try:
        if open_browser:
            webbrowser.open(server.address)
        server.finished.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    after = {(m["node"], m["source"]): m["identity"] for m in checker.memory.mentions()}
    # A name still in use was split by undoing an earlier answer, not joined.
    in_use = set(after.values())
    return {old: after[key] for key, old in before.items() if key in after and old not in in_use}


class Sitting:
    """One go at the questions: which are waiting, and which have been answered."""

    def __init__(self, questions, most=MOST, joined_already=False, waiting=None):
        """`waiting` is the questions to ask, if they have been found already."""
        self.questions, self.most, self.joined_already = questions, most, joined_already
        self.waiting = questions.open(most) if waiting is None else list(waiting)[:most]
        self.given = []
        self._lock = threading.RLock()

    def state(self):
        with self._lock:
            q = self.waiting[0] if self.waiting else None
            return {
                "number": len(self.given) + 1, "total": len(self.given) + len(self.waiting),
                "left": 0 if q else self._left(), "joinedAlready": self.joined_already,
                "question": q and {
                    "id": q.id, "name": q.name, "twoNames": q.two_names, "affects": q.affects, "countsFacts": q.counts_facts,
                    "sides": [{"id": s.identity, "name": s.name, "file": s.file, "files": s.files, "quote": s.quote, "more": s.more,
                               "starts": s.starts, "named": s.named} for s in q.sides]},
                "file": self.questions.checker.domain.file and self.questions.checker.domain.file.name,
                "answered": [self._shown(row) for row in self.questions.answered()]}

    def _left(self):
        return len(self.questions.open(None))

    def _shown(self, row):
        return {"id": row["id"], "name": self._name(row), "choice": row["choice"], "joined": len(row["joined"]),
                "of": len(row["sides"]), "now": row["id"] in self.given, "asked": row["who"] == YOU, "why": row["why"]}

    def _name(self, row):
        if AND in row["node"]:
            return " = ".join(sorted(row["sides"], key=len))
        mentions = self.questions.memory.mentions(row["node"])
        return mentions[0]["name"] if mentions else next(iter(row["sides"]))

    def answer(self, id, choice, same=()):
        with self._lock:
            q = next((q for q in self.waiting if q.id == id), None)
            if q is None:
                return  # answered already, for example by a second press
            saved = self.questions.answer(q, choice, same)
            place = self.waiting.index(q)
            self.waiting.remove(q)
            if saved is not None:
                self.given.append(saved)
            if choice != NOT_SURE:
                # Things left out of a join can still be in doubt with each other, so ask about those next.
                known = {w.id for w in self.waiting}
                more = [x for x in self.questions.about(q.node) if x.id not in known]
                room = self.most - len(self.given) - len(self.waiting)
                self.waiting[place:place] = more[:max(room, 0)]
                self._refresh()

    def undo(self, asked_id):
        with self._lock:
            node = next((r["node"] for r in self.questions.answered() if r["id"] == asked_id), None)
            if node is None:
                return
            self.questions.undo(asked_id)
            standing = {r["id"] for r in self.questions.answered()}
            self.given = [id for id in self.given if id in standing]
            self.waiting = self.questions.about(node) + [q for q in self.waiting if q.node != node]
            self._refresh()

    def _refresh(self):
        """An answer can rename the things in the other questions, or settle them."""
        fresh = {}
        for q in self.waiting:
            fresh.setdefault(q.node, {x.id: x for x in self.questions.about(q.node)})
        kept = {}
        for q in self.waiting:
            if q.id in fresh[q.node]:
                kept[q.id] = fresh[q.node][q.id]
            else:
                kept.update(fresh[q.node])
        self.waiting = list(kept.values())


class LocalServer(ThreadingHTTPServer):
    """Shows one page to this computer only, at an address that can't be guessed."""

    daemon_threads = True
    closed_for = None  # seconds, or None for the usual CLOSED_FOR

    def __init__(self, handler, port=0):
        super().__init__(("127.0.0.1", port), handler)
        self.finished = threading.Event()
        self.key = secrets.token_urlsafe(16)  # other pages and people on this computer can't guess the address
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}
        self.address = f"http://127.0.0.1:{self.server_port}/{self.key}/"
        self._closing = None

    def closed(self):
        self._closing = threading.Timer(self.closed_for or CLOSED_FOR, self._gone)
        self._closing.daemon = True
        self._closing.start()

    def _gone(self):
        self.finished.set()

    def still_open(self):
        if self._closing:
            self._closing.cancel()


class LocalHandler(BaseHTTPRequestHandler):
    """`PAGE` is the file to show. `state(since)` is what it shows, and `act(what, sent)` does one of its `ACTIONS`."""

    PAGE, ACTIONS = "", ()

    def state(self, since=None):
        raise NotImplementedError

    def act(self, what, sent):
        raise NotImplementedError

    def do_GET(self):
        what = self._what()
        if what == "":
            nonce = secrets.token_urlsafe(16)
            page = files("graphsure").joinpath(self.PAGE).read_text("utf-8").replace("NONCE", nonce)
            self._send(200, page, "text/html", f"default-src 'none'; connect-src 'self'; img-src data:; style-src 'nonce-{nonce}'; "
                                               f"script-src 'nonce-{nonce}'; frame-ancestors 'none'; base-uri 'none'")
        elif what and what.split("?")[0] == "state":
            since = what.partition("?since=")[2]
            self._reply(since if since else None)
        else:
            self._send(404, "Not found.")

    def do_POST(self):
        what = self._what()
        if what not in (*self.ACTIONS, "finish", "closed"):
            return self._send(404, "Not found.")
        if what == "closed":
            self.server.closed()
            return self._send(200, "")
        try:
            sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if what in self.ACTIONS:
                self.act(what, sent)
        except (ValueError, KeyError, TypeError) as error:
            return self._send(400, str(error))
        self._reply()
        if what == "finish":
            self.server.finished.set()

    def _what(self):
        """The part of the address after the key, or None if this isn't our own page asking."""
        start = f"/{self.server.key}/"
        if self.headers.get("Host") not in self.server.hosts or not self.path.startswith(start):
            return None
        self.server.still_open()
        return self.path[len(start):]

    def _reply(self, since=None):
        self._send(200, json.dumps(self.state(since)), "application/json")

    def _send(self, status, body, kind="text/plain", policy="default-src 'none'"):
        body = body.encode()
        self.send_response(status)
        for name, value in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(body))),
                            ("Content-Security-Policy", policy), ("Referrer-Policy", "no-referrer"),
                            ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(LocalServer):
    def __init__(self, sitting, port=0):
        super().__init__(Handler, port)
        self.sitting = sitting


class Handler(LocalHandler):
    PAGE, ACTIONS = "screen.html", ("answer", "undo")

    def state(self, since=None):
        return self.server.sitting.state()

    def act(self, what, sent):
        if what == "answer":
            self.server.sitting.answer(sent["id"], sent["choice"], sent.get("same") or ())
        else:
            self.server.sitting.undo(sent["id"])
