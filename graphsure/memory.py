"""Every decision, answer and change, in one SQLite file. Keep one file for each graph.

The file holds passages from the documents, so treat it as you treat the documents.
"""

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

TABLES = """
CREATE TABLE IF NOT EXISTS mentions (
    node TEXT, source TEXT, name TEXT, type TEXT, title TEXT, definition TEXT, passage TEXT,
    fingerprint TEXT, identity TEXT, label TEXT, why TEXT, changed INTEGER DEFAULT 0,
    PRIMARY KEY (node, source));
CREATE INDEX IF NOT EXISTS mentions_identity ON mentions (identity);
CREATE INDEX IF NOT EXISTS mentions_source ON mentions (source);
CREATE TABLE IF NOT EXISTS passages (
    source TEXT, passage TEXT, fingerprint TEXT, PRIMARY KEY (source, passage));
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY, node TEXT, source TEXT, other_source TEXT, simple REAL, definition REAL,
    answer TEXT, judge TEXT, fingerprint TEXT, other_fingerprint TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS answers_node ON answers (node);
CREATE TABLE IF NOT EXISTS asked (
    id INTEGER PRIMARY KEY, node TEXT, choice TEXT, sides TEXT, joined TEXT, into_identity TEXT, before TEXT,
    applied INTEGER DEFAULT 0, undone INTEGER DEFAULT 0, graph TEXT DEFAULT 'null', at TEXT, who TEXT DEFAULT 'you',
    why TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS asked_node ON asked (node);
CREATE TABLE IF NOT EXISTS spelled (
    source TEXT, fingerprint TEXT, short TEXT, full TEXT, title TEXT, short_definition TEXT, full_definition TEXT,
    passage TEXT, PRIMARY KEY (source, short));
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, source TEXT, version TEXT, size INTEGER, time INTEGER, bytes TEXT, words TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS spent (id INTEGER PRIMARY KEY, what TEXT, host TEXT, tokens INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS fixes (kind TEXT, about TEXT, part TEXT, choice TEXT, at TEXT, PRIMARY KEY (kind, about, part));
CREATE TABLE IF NOT EXISTS fixed_copies (id INTEGER PRIMARY KEY, before INTEGER, copy TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS fixed_now (one INTEGER PRIMARY KEY CHECK (one = 1), id INTEGER, back INTEGER, held INTEGER);
CREATE TABLE IF NOT EXISTS learned (about TEXT PRIMARY KEY, block TEXT);
CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, what TEXT, detail TEXT, at TEXT);
"""
MENTION = ("node", "source", "name", "type", "title", "definition", "passage", "fingerprint", "identity", "label",
           "why", "changed")
SPELLED = ("source", "fingerprint", "short", "full", "title", "short_definition", "full_definition", "passage")
AND = "\x1f"  # between two names in the `node` of an answer about whether they are one thing
SAME, DIFFERENT, NOT_SURE = "same", "different", "not sure"
YOU = "you"  # who answered, if it was a person
CARRIED = 2  # undone along with an earlier answer, not on its own
SAVE_EVERY = 1.0  # seconds. Within `together`, the most that a crash can lose


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Memory:
    def __init__(self, path=":memory:"):
        self.path = str(path)
        self.trial = False    # a copy to try something out on, which must not write to any file
        # A build and the dashboard can have the file open together, so each waits for the other to finish a change.
        self._db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._together, self._saved = 0, 0.0
        with self._lock, self._db:
            self._db.execute("PRAGMA secure_delete = ON")  # forgotten passages are wiped, not just unlisted
            self._db.executescript(TABLES)
            if "who" not in {row["name"] for row in self._db.execute("PRAGMA table_info(asked)")}:
                self._db.execute("ALTER TABLE asked ADD COLUMN who TEXT DEFAULT 'you'")
                self._db.execute("ALTER TABLE asked ADD COLUMN why TEXT DEFAULT ''")

    def copy(self):
        """The same memory, held only while the program runs, to try something out on."""
        other = Memory()
        with self._lock:
            self._db.backup(other._db)
        other.path, other.trial = self.path, True
        return other

    @contextmanager
    def together(self):
        """Save to disk about once a second while this lasts, and at the end even if it fails.

        Waiting for the disk after every small change was most of the time spent on a big graph.
        """
        with self._lock:
            self._together += 1
        try:
            yield
        finally:
            with self._lock:
                self._together -= 1
                if not self._together:
                    self._db.commit()

    @contextmanager
    def _saving(self):
        """One change: all of it is made or none of it."""
        with self._lock:
            if self._together and not self._db.in_transaction:
                self._db.execute("BEGIN")
                self._saved = time.monotonic()
            self._db.execute("SAVEPOINT change")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK TO change")
                raise
            finally:
                self._db.execute("RELEASE change")
            if self._together and time.monotonic() - self._saved > SAVE_EVERY:
                self._db.commit()

    def _read(self, sql, values=()):
        """Rows as dicts. Equal texts are held once: every thing in a document repeats its passage."""
        one = {}
        with self._lock:
            return [{key: one.setdefault(value, value) if type(value) is str else value
                     for key, value in zip(row.keys(), row)} for row in self._db.execute(sql, values)]

    def _write(self, sql, values=()):
        with self._saving():
            self._db.execute(sql, values)

    def mentions(self, node=None):
        """Mentions in the order they were first checked. `node` may be two names with AND between them."""
        if node is None:
            return self._read("SELECT * FROM mentions ORDER BY rowid")
        nodes = node.split(AND)
        return self._read(f"SELECT * FROM mentions WHERE node IN ({', '.join('?' * len(nodes))}) ORDER BY rowid", nodes)

    def of_identity(self, identity):
        return self._read("SELECT * FROM mentions WHERE identity = ? ORDER BY rowid", (identity,))

    def save_mention(self, mention):
        updates = ", ".join(f"{c} = excluded.{c}" for c in MENTION[2:])
        self._write(f"INSERT INTO mentions ({', '.join(MENTION)}) VALUES ({', '.join('?' * len(MENTION))}) "
                    f"ON CONFLICT (node, source) DO UPDATE SET {updates}", [mention[c] for c in MENTION])

    def identity(self, node, source):
        """The thing that a document means by a name now, or None."""
        rows = self._read("SELECT identity FROM mentions WHERE node = ? AND source = ?", (node, source))
        return rows[0]["identity"] if rows else None

    def of_source(self, source):
        return self._read("SELECT * FROM mentions WHERE source = ? ORDER BY rowid", (source,))

    def changed_sources(self):
        return {row["source"] for row in self._read("SELECT DISTINCT source FROM mentions WHERE changed")}

    def sources(self):
        return {row["source"] for row in self._read("SELECT DISTINCT source FROM mentions")}

    def forget(self, pairs=(), sources=()):
        """Drop mentions, by (node, source) or by whole source. Answers stay, as a record of what was decided."""
        with self._saving():
            self._db.executemany("DELETE FROM mentions WHERE node = ? AND source = ?", list(pairs))
            for table in ("mentions", "passages", "spelled"):
                self._db.executemany(f"DELETE FROM {table} WHERE source = ?", [(s,) for s in sources])

    def move_source(self, old, new):
        """A document came back under a new name or id. Keep what is known about it."""
        with self._saving():
            for table in ("mentions", "passages", "spelled"):
                self._db.execute(f"UPDATE OR REPLACE {table} SET source = ? WHERE source = ?", (new, old))
            for column in ("source", "other_source"):
                self._db.execute(f"UPDATE answers SET {column} = ? WHERE {column} = ?", (new, old))
            for row in self.asked():
                sides = {i: [new if s == old else s for s in sources] for i, sources in row["sides"].items()}
                before = [{**m, "source": new if m["source"] == old else m["source"]} for m in row["before"]]
                if sides != row["sides"]:
                    self._db.execute("UPDATE asked SET sides = ?, before = ? WHERE id = ?",
                                     (*(json.dumps(x, ensure_ascii=False) for x in (sides, before)), row["id"]))

    def passage(self, source, passage):
        rows = self._read("SELECT fingerprint FROM passages WHERE source = ? AND passage = ?", (source, passage))
        return rows[0]["fingerprint"] if rows else None

    def save_passage(self, source, passage, fingerprint):
        self._write("INSERT OR REPLACE INTO passages VALUES (?, ?, ?)", (source, passage, fingerprint))

    def spelled(self):
        """Where documents say that two names are one thing."""
        return self._read("SELECT * FROM spelled WHERE short != '' ORDER BY rowid")

    def has_spelled(self, source, fingerprint):
        return bool(self._read("SELECT 1 FROM spelled WHERE source = ? AND fingerprint = ?", (source, fingerprint)))

    def save_spelled(self, source, fingerprint, found):
        """What one document spells out. An empty row says that it was read and spells out nothing."""
        with self._saving():
            self._db.execute("DELETE FROM spelled WHERE source = ?", (source,))
            self._db.executemany(f"INSERT INTO spelled VALUES ({', '.join('?' * len(SPELLED))})", [
                [{**x, "source": source, "fingerprint": fingerprint}[c] for c in SPELLED]
                for x in found or [dict.fromkeys(SPELLED, "")]])

    def save_answer(self, node, a, b, simple, definition, answer, judge):
        self._write("INSERT INTO answers (node, source, other_source, simple, definition, answer, judge, "
                    "fingerprint, other_fingerprint, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (node, a["source"], b["source"], simple, definition, answer, judge,
                     a["fingerprint"], b["fingerprint"], now()))

    def answers(self, node=None):
        if node is None:
            return self._read("SELECT * FROM answers ORDER BY id")
        return self._read("SELECT * FROM answers WHERE node = ? ORDER BY id", (node,))

    def last_answer(self):
        return self._read("SELECT coalesce(max(id), 0) AS id FROM answers")[0]["id"]

    def asked_about(self, after, judge):
        """The documents whose passages this judge has been shown since that answer."""
        return {row["source"] for row in self._read(
            "SELECT source FROM answers WHERE id > ? AND judge = ? UNION SELECT other_source FROM answers "
            "WHERE id > ? AND judge = ?", (after, judge) * 2)}

    def scores(self, judge):
        """This judge's scores, for finding one by what it was shown."""
        return self._read("SELECT node, source, other_source, fingerprint, other_fingerprint, simple, definition "
                          "FROM answers WHERE simple IS NOT NULL AND judge = ? ORDER BY id", (judge,))

    def has_doubt(self, node, source, other_source):
        return bool(self._read("SELECT 1 FROM answers WHERE node = ? AND source = ? AND other_source = ? AND "
                               "answer = 'unsure' LIMIT 1", (node, source, other_source)))

    def doubted_names(self):
        """Answers that weren't sure whether two names are one thing."""
        return self._read("SELECT * FROM answers WHERE answer = 'unsure' AND instr(node, ?) ORDER BY id", (AND,))

    def save_asked(self, node, choice, sides, joined, into, before, who="you", why=""):
        """An answer: what it was about, what it joined, and how it was before. Holds no passages.

        `who` is "you", or what gave the answer when two names were joined without asking.
        """
        with self._saving():
            return self._db.execute(
                "INSERT INTO asked (node, choice, sides, joined, into_identity, before, at, who, why) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (node, choice, *(json.dumps(x, ensure_ascii=False) for x in (sides, joined)), into,
                 json.dumps(before, ensure_ascii=False), now(), who, why)).lastrowid

    def asked(self, node=None):
        return self._asked("" if node is None else "WHERE node = ?", () if node is None else (node,))

    def asked_row(self, id):
        return self._asked("WHERE id = ?", (id,))[0]

    def _asked(self, where, values):
        rows = self._read(f"SELECT * FROM asked {where} ORDER BY id", values)
        return [{**row, **{key: json.loads(row[key]) for key in ("sides", "joined", "before", "graph")}} for row in rows]

    def mark_asked(self, id, **values):
        """Set `undone`, `applied` (a connector has changed the graph), or `graph` (what it needs to undo that)."""
        if "graph" in values:
            values["graph"] = json.dumps(values["graph"], ensure_ascii=False)
        self._write(f"UPDATE asked SET {', '.join(f'{key} = ?' for key in values)} WHERE id = ?", [*values.values(), id])

    def files(self):
        """What each file in the folder held when the graph was last in line with it."""
        return self._read("SELECT * FROM files ORDER BY path")

    def save_files(self, rows, gone=()):
        keys, at = ("path", "source", "version", "size", "time", "bytes", "words"), now()
        saved = {row["path"]: [row[k] for k in keys] for row in self.files()}
        rows = [values for row in rows if saved.get(row["path"]) != (values := [row[k] for k in keys])]
        if rows or gone:
            with self._saving():
                self._db.executemany("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [[*r, at] for r in rows])
                self._db.executemany("DELETE FROM files WHERE path = ?", [(path,) for path in gone])

    def spend(self, what, host, tokens):
        """`what` is "build" or "check". Kept so that a limit holds across programs that come and go."""
        self._write("INSERT INTO spent (what, host, tokens, at) VALUES (?, ?, ?, ?)", (what, host, tokens, now()))

    def spent(self, host=None, since="", what=None):
        """Tokens read by a hosted judge."""
        return self._read("SELECT coalesce(sum(tokens), 0) AS n FROM spent WHERE at >= ? AND (? IS NULL OR host = ?) "
                          "AND (? IS NULL OR what = ?)", (since, host, host, what, what))[0]["n"]

    def spent_on(self, what):
        """[{"host", "tokens"}], one for each service."""
        return self._read("SELECT host, sum(tokens) AS tokens FROM spent WHERE what = ? GROUP BY host", (what,))

    def fixes(self):
        """{(kind, about, part): "yes" or "left"}, what a person decided about each fix to a finished graph."""
        return {(row["kind"], row["about"], row["part"]): row["choice"] for row in self._read("SELECT * FROM fixes")}

    def save_fixes(self, choice, keys):
        """Save one decision for several fixes. No choice takes the decision back."""
        keys = list(keys)
        with self._saving():
            self._db.executemany("DELETE FROM fixes WHERE kind = ? AND about = ? AND part = ?", keys)
            if choice:
                self._db.executemany("INSERT INTO fixes VALUES (?, ?, ?, ?, ?)", [(*key, choice, now()) for key in keys])

    def copies(self):
        """Every corrected copy that was made, oldest first: {"id", "before": the one it followed, "copy": what was in it}."""
        return [{**row, "copy": json.loads(row["copy"])} for row in map(dict, self._read("SELECT * FROM fixed_copies ORDER BY id"))]

    def copy_now(self):
        """{"id": which one is in use, or None, "back": the one that going back leads to, "held": is it an earlier one?}"""
        rows = self._read("SELECT id, back, held FROM fixed_now")
        return dict(rows[0]) if rows else {"id": None, "back": None, "held": 0}

    def save_copy(self, copy, id=None, before=None):
        """Remember what is in a corrected copy, in place of `id` if it is the same one kept up to date. Returns its id."""
        with self._saving():
            text = json.dumps(copy, ensure_ascii=False)
            if id is not None:
                self._db.execute("UPDATE fixed_copies SET copy = ?, at = ? WHERE id = ?", (text, now(), id))
                return id
            return self._db.execute("INSERT INTO fixed_copies (before, copy, at) VALUES (?, ?, ?)", (before, text, now())).lastrowid

    def use_copy(self, id, back=None, held=False):
        self._write("INSERT OR REPLACE INTO fixed_now VALUES (1, ?, ?, ?)", (id, back, int(held)))

    def learned(self):
        """{about: the lines}, what was last written in the domain file, to notice what a person has changed there."""
        return {row["about"]: row["block"] for row in self._read("SELECT * FROM learned ORDER BY rowid")}

    def learn(self, about, block):
        """Save that. No block means that it was taken out."""
        if block is None:
            self._write("DELETE FROM learned WHERE about = ?", (about,))
        else:
            self._write("INSERT INTO learned VALUES (?, ?) ON CONFLICT (about) DO UPDATE SET block = excluded.block", (about, block))

    def log(self, what, **detail):
        self._write("INSERT INTO changes (what, detail, at) VALUES (?, ?, ?)",
                    (what, json.dumps(detail, ensure_ascii=False), now()))

    def version(self):
        """A number that moves when another program has saved something here."""
        with self._lock:
            return self._db.execute("PRAGMA data_version").fetchone()[0]

    def changes(self):
        return [{**row, "detail": json.loads(row["detail"])}
                for row in self._read("SELECT * FROM changes ORDER BY id")]

    def close(self):
        with self._lock:
            self._db.close()
