"""What is known about two things with different names: settled, in doubt, or neither."""

from collections import defaultdict

from .formats import BACKED, UNCONFIRMED
from .memory import AND, CARRIED, DIFFERENT, YOU
from .spelled import looks_short, spells

MAYBE = "May be another name for "


def said_of_names(asked, some, others):
    """What was last said about two things with different names, or None. Undoing a join says "different"."""
    def key(row, b):
        return b.get("node", row["node"]), b["source"]

    some, others = ({(m["node"], m["source"]) for m in x} for x in (some, others))
    for row in reversed(asked):
        if AND not in row["node"] or (row["undone"] and (row["who"] == YOU or row["undone"] == CARRIED)):
            continue
        sides = defaultdict(set)
        for b in row["before"]:
            sides[b["identity"]].add(key(row, b))
        one, two = ({i for i, held in sides.items() if held & x} for x in (some, others))
        if one and two and one != two:
            return DIFFERENT if row["undone"] else row["choice"]
    return None


class Said:
    """Every saved answer, found by the names it was about, so each one isn't read again for every pair."""

    def __init__(self, asked):
        self._rows, self._about = [], defaultdict(set)
        for row in asked:
            self.add(row)

    def add(self, row):
        if AND in row["node"]:
            for b in row["before"]:
                self._about[b.get("node", row["node"])].add(len(self._rows))
            self._rows.append(row)

    def of(self, some, others):
        """`said_of_names` for these two things."""
        one, two = (set().union(*(self._about.get(node, ()) for node in {m["node"] for m in x})) for x in (some, others))
        return said_of_names([self._rows[i] for i in sorted(one & two)], some, others)


def doubts_about_names(memory, mentions=None):
    """Pairs of things that may be one thing under two names, not yet settled by anyone."""
    where = {(m["node"], m["source"]): m for m in (memory.mentions() if mentions is None else mentions)}
    held = defaultdict(list)
    for m in where.values():
        held[m["identity"]].append(m)
    said = Said(memory.asked())
    pairs = {}
    for a in memory.doubted_names():
        one, two = (where.get(x) for x in zip(a["node"].split(AND), (a["source"], a["other_source"])))
        if one and two and one["identity"] != two["identity"]:
            pair = frozenset((one["identity"], two["identity"]))
            if pair not in pairs and not said.of(held[one["identity"]], held[two["identity"]]):
                pairs[pair] = a["node"]
    return {tuple(sorted(pair)): node for pair, node in pairs.items()}


def main_name(memory, identities):
    """The name to keep: the full one, not an acronym or one that had a file name added."""
    def rank(identity):
        mentions = memory.of_identity(identity)
        names = {m["name"] for m in mentions}
        others = {m["name"] for i in identities if i != identity for m in memory.of_identity(i)}
        short = looks_short(identity) and any(spells(other, identity) for other in others)
        return identity not in names, short, identity.endswith(")"), -len(mentions), -len(identity), identity
    return min(identities, key=rank)


def mark(memory):
    """Label things that may be another thing under a second name, and take the label off once that is settled."""
    mentions = memory.mentions()
    maybe = {}
    for one, two in doubts_about_names(memory, mentions):
        maybe.setdefault(one, two)
        maybe.setdefault(two, one)
    for m in mentions:
        marked = m["label"] == UNCONFIRMED and m["why"].startswith(MAYBE)
        if m["identity"] in maybe and m["label"] == BACKED:
            memory.save_mention({**m, "label": UNCONFIRMED,
                                 "why": f"{MAYBE}{maybe[m['identity']]!r}. Kept apart because the check wasn't sure."})
        elif marked and m["identity"] not in maybe:
            memory.save_mention({**m, "label": BACKED, "why": "The source names it."})
