"""A judge that costs nothing and disagrees about as often as Jev did, to try sizes that would cost too much.

It is fitted to the memory file of one real run. For each name it takes how often a document meant the usual thing by
it, and falls back on other names of the same type. Fitted to 500 documents it foresaw 15,021 comparisons for 1,000,
and Jev really needed 13,657.
"""

import sqlite3
import threading
import zlib
from collections import Counter, defaultdict

from graphsure import Limits

TYPICAL = 2          # how many other documents a guess from the type counts for
SECOND_LOOK = 0.04   # how often two mentions of one thing still look doubtful


class Standin:
    model, host, url, is_local, limits = "jev-1.16.0", "localhost", "http://localhost", True, Limits(0.70, 0.90)

    def __init__(self, memory_file):
        self.asked, self._lock = 0, threading.Lock()
        db = sqlite3.connect(memory_file)
        groups, types = defaultdict(Counter), {}
        for node, identity, kind in db.execute("SELECT node, identity, type FROM mentions"):
            groups[node][identity] += 1
            types.setdefault(node, kind)
        rare = defaultdict(lambda: [0, 0])
        for node, found in groups.items():
            if 2 <= sum(found.values()) <= 6:
                rare[types[node]][0] += max(found.values()) - 1
                rare[types[node]][1] += sum(found.values()) - 1
        self._all = sum(x[0] for x in rare.values()) / sum(x[1] for x in rare.values())
        self._type = {kind: (same + 3 * self._all) / (n + 3) for kind, (same, n) in rare.items()}
        self._name = {
            node: (max(found.values()) - 1 + TYPICAL * self._type.get(types[node], self._all))
            / (sum(found.values()) - 1 + TYPICAL) for node, found in groups.items() if sum(found.values()) > 1}
        said = Counter(self.limits.answer_names(*row) for row in db.execute(
            "SELECT simple, definition FROM answers WHERE instr(node, char(31)) AND simple IS NOT NULL"))
        self._two_names = [said[x] / (sum(said.values()) or 1) for x in ("same", "unsure")]

    def same_thing(self, a, b):
        with self._lock:
            self.asked += 1
        used = (sum(len(m["passage"]) + len(m["definition"]) + len(m["title"]) for m in (a, b)) + 1000) // 4 + 300
        titles = sorted((a["title"], b["title"]))
        chance = _chance("p", a["name"], b["name"], *titles)
        if a["name"] != b["name"]:
            same, unsure = self._two_names
            return *((0.99, 0.99) if chance < same else (0.6, 0.6) if chance < same + unsure else (0.05, 0.3)), used
        usual = self._name.get(a["name"], self._type.get(a["type"], self._all))
        if all(_chance("m", a["name"], title) < usual for title in titles):
            return *((0.99, 0.99) if chance > SECOND_LOOK else (0.6, 0.95)), used
        return *((0.5, 0.95) if chance < 0.6 else (0.05, 0.5)), used


def _chance(*parts):
    return zlib.crc32("|".join(parts).encode()) / 2**32
