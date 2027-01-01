"""Check a graph of many documents, and time it.

    python3 run.py real corpus.json 1000 real.db            # the real judge: 1,000 documents cost $1.33
    python3 run.py standin corpus.json 4956 big.db real.db  # a stand-in fitted to that run: free
    python3 run.py later corpus.json 4950 big.db real.db    # then: add, delete, questions, plan, report

MOST=all compares a name with every separate thing it stands for, as the runs in the README did unless they say
otherwise. A number sets another limit than the usual 10.
"""

import json
import os
import resource
import sqlite3
import sys
import time

from graphsure import Checker, Judge, Questions, Thing
from graphsure.connectors.sql import SQLite
from graphsure.cost import plan
from graphsure.report import look
from standin import Standin

MOST = os.environ.get("MOST", "10")
MOST = None if MOST == "all" else int(MOST)


def corpus(path, start, end):
    with open(path) as file:
        found = json.load(file)[start:end]
    return {x["source"]: x["text"] for x in found}, [Thing(n, x["source"], x["text"], k) for x in found for n, k in x["things"]]


def timed(what, run):
    start = time.monotonic()
    result = run()
    print(f"{what:45}{time.monotonic() - start:8.1f} s, peak {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024:,} MB",
          flush=True)
    return result


def first(path, documents, memory, judge):
    if os.path.exists(memory):
        sys.exit(f"{memory} is already here.")
    checker = Checker(memory, judge, quiet=True, most_things=MOST)
    sources, things = corpus(path, 0, documents)
    report = timed(f"first check, {len(sources):,} documents", lambda: checker.check([], sources, things))
    print(f"{len(things):,} mentions, {report.comparisons:,} comparisons, {report.tokens:,} tokens, "
          f"${report.tokens * 0.042 / 1e6:.2f}")
    return checker


def later(path, documents, memory, judge):
    checker = first(path, documents, memory, judge)
    new = corpus(path, documents, documents + 5)
    print(timed("add 5 documents", lambda: checker.check([], *new)).comparisons, "comparisons")
    one = corpus(path, documents + 5, documents + 6)
    timed("add 1 document, names joined later", lambda: checker.check([], *one, names=False))
    timed("delete 1 document", lambda: checker.forget_source(next(iter(new[0]))))
    print(len(timed("find the questions", lambda: Questions(checker).open(None))), "questions")
    rows = [(t.name, t.name, t.type, t.source, t.text) for t in corpus(path, 0, documents + 6)[1]]
    with sqlite3.connect(memory + ".graph") as db:
        db.execute("CREATE TABLE m (id, name, type, source, text)")
        db.executemany("INSERT INTO m VALUES (?, ?, ?, ?, ?)", rows)
    store = SQLite(memory + ".graph", {"from": "m", **{c: c for c in ("id", "name", "type", "source", "text")}})
    timed("plan an update", lambda: plan(judge, checker.memory, store.check, documents, most_things=MOST))
    timed("check the whole graph again", lambda: store.check(checker))
    timed("report", lambda: look(checker, store).summary())


if __name__ == "__main__":
    what, path, documents, memory, *fit = sys.argv[1:]
    run = later if what == "later" else first
    run(path, int(documents), memory, Judge() if what == "real" else Standin(*fit))
