"""Ten answers with rules against ten without.

    python run.py names GRAPH        every shared name, with what each document says: what has to be decided first
    python run.py check GRAPH DB     the check, with the judge. Nothing is shown. Then the same with half the documents
    python run.py mark DB...         the marks. DB is named after its graph, such as /tmp/news.db

`check` and `later` need the judge's key. The rules are in README.md. It needs graphsure as it was at commit 9a26cce,
because rules were left out afterwards.
"""

import gzip
import hashlib
import itertools
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import build

from graphsure import Checker, Memory, Questions, Thing
from graphsure.judge import Judge
from graphsure.memory import AND, DIFFERENT, NOT_SURE, SAME

CLICKS, LOOKS = 10, 5


def things(graph):
    """One mention for each name and document, from the first passage that has it."""
    found = {}
    for p in json.load(gzip.open(build.DATA / f"{graph}.json.gz", "rt")):
        for name, kind in p["things"].items():
            found.setdefault((p["source"], name), Thing(name, p["source"], p["text"], kind))
    return [found[key] for key in sorted(found)]


def early(source):
    return int(hashlib.sha256(f"half|{source}".encode()).hexdigest(), 16) % 2 == 0


def check(graph, path):
    texts, items = build.documents(graph), things(graph)
    for name, some in ((path, items), (f"{path}.half", [t for t in items if early(t.source)])):
        checker = Checker(name, Judge(), quiet=True)
        report = checker.check([], {t.source: texts[t.source] for t in some}, some)
        print(name, report.comparisons, "comparisons", report.tokens, "tokens")
        checker.close()


def names(graph):
    from graphsure.questions import _quote
    from graphsure.text import definition

    texts, held = build.documents(graph), defaultdict(list)
    for t in things(graph):
        held[t.name].append(t)
    for name, found in sorted(held.items()):
        if len(found) > 1:
            print(f"\n## {name} ({found[0].type})")
            for t in found:
                print(f"{t.source}: {_quote(name, definition(name, texts[t.source], t.text), t.text)[0]}")


class Truth:
    """`answers.json` gives, for each graph, {name: answer} where the answer isn't simply "the same everywhere".

    An answer is "unclear", "different" (in every document), "body" (minutes: one for each body), or a list of groups of
    documents that mean one thing. A document in no group is unclear. "names" lists pairs of names that aren't one thing.
    """

    def __init__(self, graph):
        found = json.loads((build.DATA / "answers.json").read_text())[graph]
        self.names, self.pairs = found["names"], found["pairs"]

    def __call__(self, name, one, two):
        said = self.names.get(name, "same")
        if isinstance(said, str):
            return {"same": True, "different": False, "unclear": None,
                    "body": one.rsplit("-", 1)[0] == two.rsplit("-", 1)[0]}[said]
        a, b = (next((i for i, group in enumerate(said) if d in group), None) for d in (one, two))
        return None if a is None or b is None else a == b

    def two_names(self, a, b):
        return self.pairs.get(" || ".join(sorted((a, b))), "same")


class Person:
    def __init__(self, checker, truth, looks=LOOKS):
        self.checker, self.memory, self.truth, self.looks = checker, checker.memory, truth, looks
        self.questions, self.seen, self.said = Questions(checker), set(), []

    def click(self, rules):
        offer = self.checker.domain.offer() if rules else None
        if offer:
            wrong = [n for n in offer["names"][:self.looks] if self.wrong(offer["rule"], n)]
            if len(wrong) > 1:
                self.checker.domain.decline(offer)
            else:
                self.checker.domain.agree(offer, wrong)
            self.said.append(f"rule {'refused' if len(wrong) > 1 else 'agreed'}: {offer['rule'].text}"
                             f" | settles {len(offer['names'])}: {', '.join(offer['names'][:8])} | unticked {wrong}")
            return
        question = next((q for q in self.questions.open(None) if q.id not in self.seen), None)
        if question:
            self.seen.add(question.id)
            choice, same = self.answer(question)
            self.questions.answer(question, choice, same)
            self.said.append(f"{question.node.replace(AND, ' || ')}: {choice}, {len(same) or len(question.sides)} of {len(question.sides)}")

    def answer(self, question):
        if question.two_names:
            said = self.truth.two_names(*(s.name for s in question.sides))
            return {"same": SAME, "different": DIFFERENT}.get(said, NOT_SURE), ()
        sources = defaultdict(list)
        for m in self.memory.mentions(question.node):
            sources[m["identity"]].append(m["source"])
        ids = [s.identity for s in question.sides]
        same = {frozenset(p): self.one(question.name, *(sources[i] for i in p)) for p in itertools.combinations(ids, 2)}
        best = []
        for first in ids:
            group = [first]
            for other in ids:
                if other != first and all(same[frozenset((other, g))] for g in group):
                    group.append(other)
            best = max(best, group, key=len)
        if len(best) > 1:
            return SAME, best
        return (DIFFERENT if not any(x is None for x in same.values()) else NOT_SURE), ()

    def one(self, name, some, others):
        found = {self.truth(name, a, b) for a in some for b in others}
        return False if False in found else True if True in found else None

    def wrong(self, rule, name):
        for node, identities, _ in self.questions.pending():
            mentions = self.memory.mentions(node)
            if AND in node:
                called = list(dict.fromkeys(m["name"] for m in mentions))
                if " = ".join(called) == name and rule.same and self.truth.two_names(*called[:2]) == "different":
                    return True
            elif mentions[0]["name"] == name:
                held = [m for m in mentions if m["identity"] in identities]
                if any(a["identity"] != b["identity"] and self.truth(name, a["source"], b["source"]) is (not rule.same)
                       for a, b in itertools.combinations(held, 2)):
                    return True
        return False


def count(memory, truth, only=None):
    """{"apart": good merges kept apart, "good", "merged": bad merges left, "bad", "joined wrongly": two names}"""
    n, held = Counter(), defaultdict(list)
    for m in memory.mentions():
        held[m["node"]].append(m)
    for found in held.values():
        for a, b in itertools.combinations(found, 2):
            same = truth(a["name"], a["source"], b["source"])
            if same is None or only and not only(a["source"], b["source"]):
                continue
            n["good" if same else "bad"] += 1
            if same != (a["identity"] == b["identity"]):
                n["apart" if same else "merged"] += 1
    by_identity = defaultdict(set)
    for m in memory.mentions():
        by_identity[m["identity"]].add(m["name"])
    n["joined wrongly"] = sum(truth.two_names(*p) == "different" for names in by_identity.values()
                              for p in itertools.combinations(names, 2))
    return n


def sitting(path, truth, rules, looks=LOOKS, judge=None):
    memory = Memory(path).copy()
    checker = Checker(memory, judge or Judge(key="not used"), quiet=True)
    person = Person(checker, truth, looks)
    before, course = count(memory, truth), []
    for _ in range(CLICKS):
        person.click(rules)
        course.append(count(memory, truth)["apart"])
    return checker, before, count(memory, truth), course, person


def share(n, of):
    return f"{n} of {of} ({100 * n / of:.1f}%)" if of else "none"


def mark(paths):
    total = defaultdict(Counter)
    for path in paths:
        graph = Path(path).stem
        truth = Truth(graph)
        print(f"\n# {graph}")
        for title, rules, looks in (("without rules", False, 0), ("with rules", True, LOOKS), ("with rules, never looking", True, 0)):
            checker, before, after, course, person = sitting(path, truth, rules, looks)
            if title == "without rules":
                print(f"before: bad merges caught {share(before['bad'] - before['merged'], before['bad'])}; good merges kept "
                      f"apart {share(before['apart'], before['good'])}; questions {len(Questions(checker).open(None))} left after ten")
                total["before"] += before
            print(f"{title}: kept apart {before['apart']} -> {after['apart']}, wrong merges {after['merged']}, wrong joins of "
                  f"names {after['joined wrongly']}; after each click {course}")
            print("   " + "\n   ".join(person.said))
            total[title] += after
            checker.close()
    print("\n# together")
    start = total["before"]["apart"]
    for title, n in total.items():
        print(f"{title}: kept apart {n['apart']}, fixed {start - n['apart']}, wrong merges {n['merged'] + n['joined wrongly']}")


def later(paths):
    """Needs the judge, because what the new documents are compared with depends on the answers."""
    for path in paths:
        graph = Path(path).stem
        truth, texts = Truth(graph), build.documents(graph)
        fresh = [t for t in things(graph) if not early(t.source)]
        for title, rules in (("without rules", False), ("with rules", True)):
            checker, *_ = sitting(f"{path}.half", truth, rules, judge=Judge())
            checker.check([], {t.source: texts[t.source] for t in fresh}, fresh)
            n = count(checker.memory, truth, lambda a, b: not (early(a) and early(b)))
            print(f"{graph}, {title}: pairs with a new document: good merges kept apart {share(n['apart'], n['good'])}, "
                  f"bad merges left {share(n['merged'], n['bad'])}, wrong joins {n['joined wrongly']}")
            checker.close()


if __name__ == "__main__":
    what, *given = sys.argv[1:]
    {"names": names, "check": check}[what](*given) if what in ("names", "check") else {"mark": mark, "later": later}[what](given)
