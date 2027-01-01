"""Keep a graph in line with its documents, without anyone there.

`Watcher` looks at the folder and says if it is time to update. It changes nothing in the graph. `graphsure watch`
runs your own build command when it says so, and `follow` in the LightRAG connector updates the graph itself.
"""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .folder import Folder
from .report import count

EVERY = 60          # seconds between looks at the folder
SETTLE = 10         # seconds a file must be left alone first, so that one still being copied isn't read half way
FEW = 3             # this many deleted files or more, and over this share of the documents, needs a person:
SHARE = 0.25        # it can be a drive that isn't there today, and not a decision
WAITS = (60, 300, 1800, 3600)   # seconds before trying again after a failure. The last one repeats

SAME, SETTLING, READY, ASK = "same", "settling", "ready", "ask"


class Paused(Exception):
    """It can't go on by itself, and the message says what a person has to do. Nothing was changed."""


class Look:
    def __init__(self, status, why="", changes=None, state=None):
        self.status, self.why, self.changes, self.state = status, why, changes, state


class Watcher:
    def __init__(self, documents, memory, versions, settle=SETTLE, clock=time.time):
        """`versions()` gives {source: a fingerprint of the text the graph holds for it}, as it is now."""
        self.path, self.memory, self.versions, self.settle, self.clock = documents, memory, versions, settle, clock
        self.allow = 0      # how many deleted files a person has said are fine, for one update
        self._last = None

    def look(self):
        try:
            folder = Folder(self.path)
        except (ValueError, OSError):
            return Look(ASK, f"The folder {self.path} isn't there. Nothing was changed. If it is on a drive or a server, "
                             "connect it. This carries on by itself once it is back.")
        state, versions = folder.state(self.memory), self.versions()
        changes = folder.changes(self.memory, versions, state)
        tried = self._tried()
        news = {name for name in (*changes.added, *changes.edited, *changes.deleted, *changes.renamed)
                if tried.get(name, 0) != state.get(name, {}).get("bytes")}
        print_now = {name: (x["size"], x["time"]) for name, x in state.items()}
        still, self._last = self._last == print_now, print_now
        if not (news or self._broke_off()):
            folder.remember(self.memory, versions, state)
            return Look(SAME, changes=changes, state=state)
        newest = max((state[name]["time"] for name in news if name in state), default=0) / 1e9
        if not still or self.clock() - newest < self.settle:
            return Look(SETTLING, "Waiting until the files are left alone.", changes, state)
        gone, known = len(changes.deleted), sum(bool(row["source"]) for row in self.memory.files())
        if gone > self.allow and (gone >= FEW and gone > SHARE * known or not state):
            return Look(ASK, f"{count(gone, 'document has', 'documents have')} gone from {self.path}, of {known:,}. That many "
                             "at once can be a mistake, so nothing was changed. Put them back, or say they are meant to go "
                             f"with --deletes {gone}.", changes, state)
        return Look(READY, changes=changes, state=state)

    def updated(self, look, leave=()):
        """After an update that finished: save what it had to read. Returns what is still as it was, as Changes.

        What an update leaves as it was isn't tried again until the file changes, or it would run for ever. `leave`
        is what it couldn't do this time, which is tried again.
        """
        self.allow = 0
        folder, versions = Folder(self.path), self.versions()
        folder.remember(self.memory, versions, look.state, seen=True, leave=leave)
        left = folder.changes(self.memory, versions, look.state)
        names = {*left.edited, *left.deleted, *left.renamed} - set(leave)
        self.memory.log("updated", added=len(look.changes.added), edited=len(look.changes.edited),
                        deleted=len(look.changes.deleted), renamed=len(look.changes.renamed),
                        left={name: look.state.get(name, {}).get("bytes") for name in sorted(names)})
        return sorted(names)

    def failed(self, why):
        """The update stopped part way, so it is run again even if the graph looks as if it is in line."""
        self.memory.log("update failed", why=why)

    def _broke_off(self):
        return next((row["what"] == "update failed" for row in reversed(self.memory.changes())
                     if row["what"] in ("updated", "update failed")), False)

    def _tried(self):
        return next((row["detail"]["left"] for row in reversed(self.memory.changes()) if row["what"] == "updated"), {})


def say_state(memory, state, why=""):
    """Write down if this is "running", "paused" or "stopped", for the report. Only when it changes. True if it did."""
    last = watching(memory)
    if last and (last["state"], last["why"]) == (state, why):
        return False
    memory.log("watching", state=state, why=why)
    return True


def watching(memory):
    """{"state", "why", "at"} of the automatic updates, or None if there never were any."""
    return next(({**row["detail"], "at": row["at"]} for row in reversed(memory.changes()) if row["what"] == "watching"), None)


def said(changes):
    """What came, changed and went, in a few words."""
    parts = [f"{len(found):,} {word}" for word, found in (("new", changes.added), ("edited", changes.edited),
             ("deleted", changes.deleted), ("renamed", changes.renamed)) if found]
    return ", ".join(parts) or "nothing"


def the_yes(folder, command, host, limit):
    """What a person agrees to. A different folder, command, service or limit needs a new yes."""
    return {"folder": str(folder), "command": command or "", "host": host, "limit": limit}


def agreed_to_watch(memory, wanted):
    return any(row["what"] == "agreed" and json.dumps(row["detail"].get("watch"), sort_keys=True)
               == json.dumps(wanted, sort_keys=True) for row in memory.changes())


def looked_after(path):
    """Is a program holding that lock now?"""
    if not Path(f"{path}.watching").exists():
        return False
    try:
        with only_one(path):
            return False
    except Paused:
        return True


@contextmanager
def only_one(path):
    """Two of these on one graph would both build it. The lock lets go by itself, also after a crash."""
    lock = sqlite3.connect(f"{path}.watching", timeout=0, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        lock.close()
        raise Paused(f"Another graphsure program is already looking after {path}.") from None
    try:
        yield
    finally:
        lock.close()
