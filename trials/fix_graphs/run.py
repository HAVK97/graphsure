"""Marks the fixes on the trial graph.

    python run.py list              what has to be decided first: entries in several documents, and joins the check could make
    python run.py check READING FORM    load that graph, check it, make every clear fix, and mark the copy
    python run.py mark              the marks again, from data/ alone

The rules are in README.md. `check` needs TRIAL_URL and TRIAL_COPY_URL, two empty Neo4j databases, and the judge's key.
"""

import hashlib
import itertools
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import build

from graphsure import Checker, Memory
from graphsure.connectors import connect
from graphsure.fixes import Fixes
from graphsure.judge import TESTED

DATA = build.DATA
user, os.environ["TRIAL_PASSWORD"] = build.AUTH
PLACE = {"url": os.environ.get("TRIAL_URL", ""), "user": user, "password": "${TRIAL_PASSWORD}"}


def open_graph(form):
    mapping = {"tool": "neo4j", "layout": "neo4j-graphrag", **PLACE,
               "copy": {"url": os.environ.get("TRIAL_COPY_URL", "")}}
    if form == "sourced":
        mapping["links"] = {"match": "(thing:__Entity__)-[link]->(other:__Entity__)", "thing": "thing.name",
                            "other": "other.name", "source": "link.document"}
    return connect(mapping)


class Agrees:
    """Says "same" to everything, and remembers which names it was asked about."""

    model, host, is_local, limits = "none", "", True, TESTED["jev-1.16.0"]

    def __init__(self):
        self.asked = []

    def same_thing(self, a, b):
        self.asked.append((a, b))
        return 1.0, 1.0, 0


def entries(items):
    """{entry: (name, type, its documents)}, for entries in several documents."""
    found = defaultdict(lambda: [None, None, {}])
    for t in items:
        found[t.key][:2] = t.name, t.type
        found[t.key][2][t.source] = t.text
    return {k: (n, kind, d) for k, (n, kind, d) in found.items()}


def could_join(checker):
    """Every pair of names that a document spells out as one, or that the check would ask the judge about."""
    pairs = {tuple(sorted((a["name"], b["name"]))) for a, b in checker.judge.asked if a["name"] != b["name"]}
    called = {m["node"]: m["name"] for m in checker.memory.mentions()}
    for row in checker.memory.asked():
        names = {called[b.get("node", row["node"])] for b in row["before"]}
        pairs |= {tuple(sorted(p)) for p in itertools.combinations(names, 2)}
    return sorted(pairs)



def to_decide(form):
    store = open_graph(form)
    _, _, items = store.read()
    shared = {k: v for k, v in entries(items).items() if len(v[2]) > 1}
    checker = Checker(Memory(), Agrees(), quiet=True)
    store.check(checker)
    return shared, could_join(checker)


# Marking. A story is written without ".txt", as in documents.tsv.

ANSWERS = json.loads((DATA / "answers.json").read_text()) if (DATA / "answers.json").exists() else {}


def truth(name, one, two, between=False):
    """True for the same thing, False for different things, None if it is unclear. `between` two entries with this name."""
    row = ANSWERS["names"].get(name)
    if row is None:
        return True
    a, b = (next((i for i, g in enumerate(row["groups"]) if d in g), None) for d in (one, two))
    if a is None or b is None:
        return None
    apart = row.get("between" if between and "between" in row else "within", "different")
    return True if a == b else None if apart == "unclear" else False


def pairs_of(name, documents, most=10):
    """Up to ten pairs, in an order that has nothing to do with the answers."""
    pairs = itertools.combinations(sorted(documents), 2)
    return sorted(pairs, key=lambda p: hashlib.sha256(f"{name}|{p}".encode()).hexdigest())[:most]


def share(n, of):
    return f"{n} of {of}" + (f" ({100 * n / of:.1f}%)" if of else "")


def mark(result):
    """`result` is what `check` saved: for each entry, which thing of the copy each document went to."""
    for most, title in ((10, "marked"), (None, "all pairs")):
        apart, together, mixed = Counter(), Counter(), set()
        wrong, missed = [], []
        for e in result["entries"]:
            for one, two in pairs_of(e["name"], e["to"], most):
                same, split = truth(e["name"], one, two), e["to"][one] != e["to"][two]
                if same is False:
                    apart[split] += 1
                    mixed.add((e["name"], e["type"]))
                    split or missed.append(f"{e['name']}: {one}, {two}")
                elif same:
                    together[split] += 1
                    split and wrong.append(f"{e['name']}: {one}, {two}")
        print(f"  {title}: bad merges fixed {share(apart[True], sum(apart.values()))} in {len(mixed)} entries; "
              f"good merges broken {share(together[True], sum(together.values()))}")
        if most:
            print("    not fixed:", "; ".join(missed) or "none", "\n    broken:", "; ".join(wrong) or "none")
    joins, unknown = Counter(), []
    for a, b in result["joined"]:
        one, two = sorted((a, b), key=lambda e: e["name"])
        if one["name"] == two["name"]:
            found = [truth(one["name"], x, y, True) for x in one["documents"] for y in two["documents"]]
            said = False if False in found else True if True in found else None
        else:
            said = {"same": True, "different": False, "unclear": None}.get(
                ANSWERS["joins"].get(f"{one['name']} || {two['name']}"), "?")
        if said == "?":
            unknown.append(f"{one['name']} || {two['name']}")
        else:
            joins[said] += 1
            said is False and print("    wrong join:", one["name"], "||", two["name"])
    print(f"  joins that are wrong: {share(joins[False], joins[False] + joins[True])}, unclear {joins[None]}",
          f"NOT DECIDED: {unknown}" if unknown else "")
    if result.get("links"):
        right = result["links"]
        print(f"  links put in the right place: {share(right['right'], right['right'] + len(right['wrong']))}", right["wrong"][:5])
    print("  fixes:", result["fixes"], "| original unchanged:", result["unchanged"], "| cost:", result["cost"])


def snapshot():
    with build.driver() as db:
        rows = [repr(sorted(map(repr, db.execute_query(q).records))) for q in (
            "MATCH (n) RETURN elementId(n), labels(n), apoc.map.sortedProperties(properties(n))",
            "MATCH (a)-[r]->(b) RETURN elementId(a), type(r), apoc.map.sortedProperties(properties(r)), elementId(b)")]
    return hashlib.sha256("".join(rows).encode()).hexdigest()


def result_of(fixes, items):
    """Where each document of each entry went, and which entries became one."""
    work = fixes.approved()
    ids = {id(e): n for n, e in enumerate(work.entries)}
    old = entries(items)
    where = {k: {s.removesuffix(".txt"): ids[id(work.of(k, s))] for s in d} for k, (_, _, d) in old.items()}
    held = defaultdict(list)
    for k, to in where.items():
        for place in set(to.values()):
            held[place].append({"name": old[k][0], "documents": sorted(s for s, p in to.items() if p == place)})
    plan = fixes.plan()
    return work, {
        "entries": [{"name": old[k][0], "type": old[k][1], "to": to} for k, to in where.items() if len(to) > 1],
        "joined": [pair for es in held.values() for pair in itertools.combinations(es, 2)],
        "fixes": {place: Counter(x["kind"] for x in found) for place, found in plan.items()}}


def links_right(reading, work, items):
    """For links that a split could move: did each go where the documents that gave it say? data/ knows which those are."""
    import gzip

    graph = json.load(gzip.open(DATA / f"{reading}.json.gz", "rt"))
    chunk = {r["a"]: r["b"] for r in graph["links"] if r["type"] == "FROM_CHUNK"}
    document = {r["a"]: r["b"] for r in graph["links"] if r["type"] == "FROM_DOCUMENT"}
    nodes = {n["id"]: n for n in graph["nodes"]}
    kind = lambda n: next(x for x in n["labels"] if x not in ("__Entity__", "__KGBuilder__"))  # noqa: E731
    gave = defaultdict(set)
    for r in graph["links"]:
        if r["a"] in chunk and r["b"] in chunk:
            a, b = nodes[r["a"]], nodes[r["b"]]
            source = nodes[document[chunk[r["a"]]]]["p"]["path"]
            gave[(a["p"].get("name"), kind(a)), r["type"], (b["p"].get("name"), kind(b))].add(source)
    old, out = entries(items), {"right": 0, "wrong": []}
    for id, joint in work.joints.items():
        if joint.what == "passage" or len(joint.ends[0]) != 1 or len(joint.ends[1]) != 1:
            continue
        (a,), (b,) = joint.ends
        if len(work.all_of(a)) == len(work.all_of(b)) == 1 or a not in old or b not in old:
            continue
        sources = gave.get((tuple(old[a][:2]), joint.what, tuple(old[b][:2])))
        if sources is None:
            continue
        should = {(work.of(a, s), work.of(b, s)) for s in sources}
        if should == {(x, y) for x, y, _ in work.goes[id]}:
            out["right"] += 1
        else:
            out["wrong"].append(f"{old[a][0]} {joint.what} {old[b][0]}: {sorted(sources)}")
    return out


def check(reading, form):
    from graphsure.judge import Judge

    build.load(reading, form)
    store, before = open_graph(form), snapshot()
    memory = f"/tmp/trial-{reading}-{form}.db"
    Path(memory).unlink(missing_ok=True)
    checker = Checker(memory, Judge(), quiet=True)
    report = store.check(checker)
    fixes = Fixes(store, checker)
    done = fixes.make()
    _, _, items = store.read()
    work, result = result_of(fixes, items)
    result.update(unchanged=snapshot() == before, copy={k: done[k] for k in ("split", "joined", "things", "things_before")},
                  cost={"comparisons": report.comparisons, "tokens": report.tokens})
    if form == "built":
        result["links"] = links_right(reading, work, items)
    (DATA / f"result-{reading}-{form}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "list":
        shared, pairs = to_decide("built")
        for name, kind, documents in sorted(shared.values(), key=lambda x: x[0]):
            print(name, "|", kind, "|", *sorted(documents))
        print(*(" || ".join(p) for p in pairs), sep="\n")
    elif sys.argv[1] == "check":
        check(*sys.argv[2:4])
    for path in sorted(DATA.glob("result-*.json")):
        print(path.stem)
        mark(json.loads(path.read_text()))
