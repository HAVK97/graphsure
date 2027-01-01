"""The few merges worth asking a person about, and what happens when they answer.

An answer is saved at once, used in every later check, and can be undone. No question has to be answered:
until one is, the things stay apart and "unconfirmed".
"""

import itertools
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .formats import BACKED, NOT_ALL, UNCONFIRMED, shorten
from .memory import AND, CARRIED, DIFFERENT, NOT_SURE, SAME, YOU
from .pairs import MAYBE, doubts_about_names, main_name, mark
from .text import appears, evidence, sentences

MOST = 10


@dataclass(frozen=True)
class Side:
    """One of the things that may be the same, as its own document describes it."""

    identity: str
    name: str     # the name its document uses
    file: str
    quote: str
    more: str     # a longer piece of the same text
    starts: str   # how the document begins, which says what it is about
    files: int    # how many documents mention it
    named: bool   # does the quote use the name? If not, it is only the closest sentence


@dataclass(frozen=True)
class Question:
    node: str
    name: str
    sides: tuple
    affects: int       # facts that would move if these were joined, or files if facts weren't counted
    counts_facts: bool

    @property
    def two_names(self):
        """Is this about one thing under two names, and not about one name for two things?"""
        return AND in self.node

    @property
    def id(self):
        return "\n".join((self.node, *sorted(s.identity for s in self.sides)))


def said(asked, source, other):
    """What the person last said about these two documents' use of a name, or None."""
    for row in reversed(asked):
        found = [next((i for i, sources in row["sides"].items() if s in sources), None) for s in (source, other)]
        if row["undone"] or None in found or found[0] == found[1]:
            continue
        joined = sum(i in row["joined"] for i in found)
        if row["choice"] == NOT_SURE:
            return NOT_SURE
        if joined == 2:
            return SAME
        if joined == 1 or row["choice"] == DIFFERENT:
            return DIFFERENT
    return None


class Questions:
    def __init__(self, checker, facts=None):
        """`facts` is {(node, identity): how many facts it has}, such as `fact_counts(report)`."""
        self.checker, self.memory = checker, checker.memory
        self._facts = facts or {}

    def open(self, most=MOST):
        """The questions still worth asking, those that affect the most facts first.

        One where a document never writes the name comes after the rest, because its quote says little.
        """
        found = [q for node in {m["node"] for m in self.memory.mentions() if m["label"] == UNCONFIRMED}
                 for q in self.about(node)]
        for node, pairs in self._name_doubts().items():
            mentions = self.memory.mentions(node)
            found += [self._question(node, mentions, pair) for pair in pairs]
        found.sort(key=lambda q: (not all(s.named for s in q.sides), -q.affects, -sum(s.files for s in q.sides), q.name, q.node))
        # One question at a time for each pair of names, because its answer often settles the others.
        kept, names = [], set()
        for q in found:
            if not q.two_names or not names & set(q.node.split(AND)):
                kept.append(q)
                names |= set(q.node.split(AND)) if q.two_names else set()
        return kept[:most]

    def about(self, node):
        """The open questions about one name. Two separate doubts about it make two questions."""
        mentions = self.memory.mentions(node)
        if AND in node:
            return [self._question(node, mentions, pair) for pair in self._name_doubts().get(node, ())]
        doubts = self._doubts(node, {m["source"]: m for m in mentions})
        groups = []
        for pair in doubts:
            touching = [g for g in groups if g & pair]
            groups = [g for g in groups if not g & pair] + [set(pair).union(*touching)]
        return [self._question(node, mentions, group) for group in groups]

    def _name_doubts(self):
        """{two names: the pairs of things in doubt}"""
        found = defaultdict(list)
        for pair, node in doubts_about_names(self.memory).items():
            found[node].append(pair)
        return found

    def _doubts(self, node, mentions):
        """Pairs of things the check couldn't settle and the person hasn't."""
        last = {}
        for a in self.memory.answers(node):
            m, other = mentions.get(a["source"]), mentions.get(a["other_source"])
            if a["judge"] != YOU and m and other and m["identity"] != other["identity"] and m["label"] == UNCONFIRMED:
                last[m["source"], other["identity"]] = a
        asked = self.memory.asked(node)
        return {frozenset((mentions[source]["identity"], identity)) for (source, identity), a in last.items()
                if a["answer"] == "unsure" and not said(asked, source, a["other_source"])}

    def _question(self, node, mentions, identities):
        members = defaultdict(list)
        for m in mentions:
            if m["identity"] in identities:
                members[m["identity"]].append(m)
        sizes = [sum(self._facts.get((n, i), 0) for n in {m["node"] for m in found}) if self._facts else len(found)
                 for i, found in members.items()]
        return Question(node, next(iter(members.values()))[0]["name"], tuple(_side(i, found) for i, found in members.items()),
                        sum(sizes) - max(sizes), bool(self._facts))

    def answer(self, question, choice, same=()):
        """Save an answer. `same` is the identities to join, or all of them if left out.

        Returns the saved answer's id, or None if the question is no longer needed, for example because
        one of its documents has been removed.
        """
        if choice not in (SAME, DIFFERENT, NOT_SURE):
            raise ValueError(f"The answer must be {SAME!r}, {DIFFERENT!r} or {NOT_SURE!r}, not {choice!r}.")
        row = self._save(question.node, choice, {s.identity for s in question.sides}, same)
        self.checker.domain.write()
        return row

    def join(self, node, identities):
        """Join things without having been asked."""
        return self._save(node, SAME, set(identities), ())

    def join_names(self, node, identities, into, who, why):
        """Join two names that a document, a glossary or the judge says are one thing. It can be undone too."""
        return self._save(node, SAME, set(identities), (), who, why, into)

    def _save(self, node, choice, asked_about, same, who=YOU, why="", into=None):
        joined = (set(same) or asked_about) if choice == SAME else set()
        if not joined <= asked_about or len(joined) == 1:
            raise ValueError("Joining takes two or more of the things in the question.")
        names = node.split(AND)
        with self.checker.locks_for(names):
            mentions = self.memory.mentions(node)
            sides = defaultdict(list)
            for m in mentions:
                if m["identity"] in asked_about:
                    sides[m["identity"]].append(m["source"])
            joined &= set(sides)
            if len(sides) < 2 or (choice == SAME and len(joined) < 2):
                return None
            shown = [m for m in mentions if m["identity"] in sides]
            # What is joined may have other names too, and they move with it.
            elsewhere = [m for i in sorted(joined) for m in self.memory.of_identity(i) if m["node"] not in names]
            if joined and not into:
                plain = mentions[0]["name"]
                into = (main_name(self.memory, joined) if elsewhere or len(names) > 1 else
                        plain if plain in joined else next(i for i in sides if i in joined))
            before = [{key: m[key] for key in ("node", "source", "identity", "label", "why")}
                      for m in (*shown, *elsewhere)]
            for a, b in itertools.combinations(sides, 2):
                # "Left out" pairs were not compared with each other, so nothing is recorded for them.
                answer = NOT_SURE if choice == NOT_SURE else SAME if {a, b} <= joined else \
                    DIFFERENT if choice == DIFFERENT or {a, b} & joined else None
                if answer:
                    first = {m["identity"]: m for m in reversed(shown)}
                    self.memory.save_answer(node, first[b], first[a], None, None, answer, who)
            row = self.memory.save_asked(node, choice, dict(sides), sorted(joined), into, before, who, why)
            if choice != NOT_SURE:
                for m in (*shown, *elsewhere):
                    if m["identity"] in joined and m["identity"] != into:
                        settled = {} if len(names) > 1 or m["node"] != node else {
                            "label": BACKED, "why": "You said they are the same."}
                        self.memory.save_mention({**m, "identity": into, **settled})
                if len(names) == 1:
                    self._settle(node)
            self.memory.log("asked", node=node, choice=choice, joined=sorted(joined), into=into, asked=row, who=who)
        if who == YOU:  # `Names.join` does this once, at the end
            mark(self.memory)
        return row

    def _settle(self, node):
        """Take the doubt off anything the person has now settled."""
        mentions = {m["source"]: m for m in self.memory.mentions(node)}
        doubtful = set().union(*self._doubts(node, mentions))
        asked = self.memory.asked(node)
        for m in mentions.values():
            if m["label"] == UNCONFIRMED and not m["why"].startswith(MAYBE) and m["identity"] not in doubtful:
                answers = {said(asked, m["source"], other) for other in mentions if other != m["source"]}
                if NOT_SURE not in answers and answers & {SAME, DIFFERENT}:
                    if NOT_ALL in m["why"] and SAME not in answers:   # told apart from some, and never compared with the rest
                        self.memory.save_mention({**m, "why": m["why"][m["why"].index(NOT_ALL):]})
                    else:
                        self.memory.save_mention({**m, "label": BACKED, "why": "You said what it is."})

    def undo(self, asked_id):
        """Put things back as they were before an answer. Later answers about the same names go too."""
        self.checker.domain.part(self._undo(asked_id)[0])
        self.checker.domain.write()

    def take_back(self, asked_id):
        """Undo a join that the person took out of the domain file, but keep any later answers they gave."""
        if self.memory.asked_row(asked_id)["undone"]:
            return 0
        undone = self._undo(asked_id)
        for row in undone[1:]:
            if row["who"] == YOU:
                self._again(row)
        return len(undone)

    def _again(self, row):
        """Give a person's answer again, now that what lay under it has been undone."""
        now = defaultdict(set)
        for b in row["before"]:
            now[b["identity"]].add(self.memory.identity(b.get("node", row["node"]), b["source"]))
        sides = {i: now[i] - {None} for i in row["sides"]}
        everything = set().union(*sides.values())
        same = set().union(*(sides[i] for i in row["joined"])) if row["joined"] else set()
        if len(everything) > 1 and (row["choice"] != SAME or len(same) > 1):
            self._save(row["node"], row["choice"], everything, same)

    def _undo(self, asked_id):
        """Returns the answers undone, the one asked for first."""
        row = next((r for r in self.memory.asked() if r["id"] == asked_id), None)
        if row is None:
            raise KeyError(f"There is no answer {asked_id!r}.")
        names, undoing = _names_in(row), []
        for later in self.memory.asked():
            if later["id"] >= asked_id and not later["undone"] and names & _names_in(later):
                names |= _names_in(later)
                undoing.append(later)
        with self.checker.locks_for(names):
            for later in reversed(undoing):
                now = {(m["node"], m["source"]): m for m in self.memory.mentions(AND.join(_names_in(later)))}
                was = {}
                for old in later["before"]:
                    key = old.setdefault("node", later["node"]), old["source"]
                    was.setdefault(old["node"], old["identity"])
                    if key in now:
                        self.memory.save_mention({**now.pop(key), **old})
                if AND in later["node"]:  # documents added since go back to the name they use
                    for m in now.values():
                        if m["identity"] == later["into_identity"] and m["node"] in was:
                            self.memory.save_mention({**m, "identity": was[m["node"]]})
                self.memory.mark_asked(later["id"], undone=1 if later["id"] == asked_id else CARRIED)
                self.memory.log("answer undone", node=later["node"], asked=later["id"])
        mark(self.memory)
        return undoing

    def answered(self):
        """Answers that still stand, newest first, with the joins made without asking."""
        return [row for row in reversed(self.memory.asked()) if not row["undone"]]


def _names_in(row):
    return {*row["node"].split(AND), *(b["node"] for b in row["before"] if "node" in b)}


def _side(identity, members):
    # The document that says most plainly what it means speaks for the others.
    quoted = [(m, *_quote(m["name"], m["definition"], m["passage"])) for m in members[:5]]
    m, quote, more, named = max(quoted, key=lambda q: q[3])
    return Side(identity, m["name"], shorten(m["source"]), quote, more, _cut(_tidy(m["title"]), 0, 160), len(members), named)


def _quote(name, definition, passage):
    """The most telling sentence that uses the name, a longer piece around it, and whether it does use the name."""
    headings_apart = re.sub(r"^(#+ .*)$", r"\1\n", passage, flags=re.M)
    parts = [_tidy(p) for p in sentences(headings_apart) + sentences(definition)]
    using = [p for p in parts if appears(name, p)]
    named = bool(using)
    using = using or [_tidy(evidence(name, passage, best=1, around=0))]
    # The sentence that introduces the name, as in "(the Merger)", or the first full one. Not a heading, a list
    # of people or a results table.
    introduces = re.compile(rf"\((?:the\s+)?\W?{re.escape(name)}\W?\)", re.I)
    best = min(using, key=lambda p: (_is_list(p), len(p) < 50, len(p) > 320, not introduces.search(p)))
    text = _tidy(passage)
    at = max(text.find(best[:60]), 0)
    return _cut(best, _find(name, best), 220), _cut(text, at + _find(name, text[at:]), 900), named


def _is_list(text):
    words = text.split()
    return sum(w[:1].islower() for w in words) < len(words) / 2


def _tidy(text):
    """Plain words from a document's own markup."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(^|\s)(#{1,6}|[*•·○▪-]|o)(?=\s)", " ", text)
    return re.sub(r"\s+", " ", re.sub(r"\*\*|__|`", "", text)).strip()


def _find(name, text):
    found = re.search(re.escape(name).replace(r"\ ", r"\s+"), text, re.I)
    return found.start() if found else 0


def _cut(text, place, most):
    """About `most` characters around a place, ending on whole words."""
    if len(text) <= most:
        return text
    start = max(0, min(place - most // 3, len(text) - most))
    end = min(len(text), start + most)
    if start:
        start = text.find(" ", start) + 1 or start
    if end < len(text):
        end = max(text.rfind(" ", start, end), start + 1)
    return ("… " if start else "") + text[start:end] + (" …" if end < len(text) else "")


def fact_counts(report):
    """{(node, identity): how many facts it has}, from a core Report."""
    where = {}
    for c in report.things:
        for name in (c.thing.key, c.thing.name):
            where[name, c.thing.source] = c.thing.key, c.identity
    return Counter(where[end, f.fact.source] for f in report.facts for end in {f.fact.thing, f.fact.other}
                   if (end, f.fact.source) in where)

