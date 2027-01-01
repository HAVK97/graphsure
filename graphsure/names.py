"""Finds one thing under two names, such as "CMA" and "Competition and Markets Authority", and joins them.

Three things can join two names, surest first:

1. A document that spells it out: "the Competition and Markets Authority (CMA)". Plain code reads this.
2. Your glossary, if you gave one. It is never needed.
3. The judge, for names that look like a short and a long form of each other. It must be surer than for one name.

Joining two different things is the worse mistake, so a join never brings together things that the check kept
apart, and a doubt becomes a question. Every join is saved and can be undone.
"""

import itertools
import threading
from collections import defaultdict

from .formats import shorten
from .memory import AND, DIFFERENT, NOT_SURE, SAME
from .pairs import Said, main_name, mark
from .questions import Questions
from .spelled import base, initials, letters, looks_short, may_be_same, outline, plain, singular, spells
from .text import for_judge

DOCUMENT, GLOSSARY, CHECK = "document", "glossary", "check"
OPINIONS = 2
SAME_NAME = 10   # entries with one name that are compared with each other


class Names:
    def __init__(self, checker, listed=()):
        self.checker, self.memory, self.listed = checker, checker.memory, listed
        self.questions = Questions(checker)
        self.comparisons = self.tokens = 0
        self._counting = threading.Lock()

    def join(self):
        """Join what can be joined. Returns the saved answers' ids."""
        self._load()
        for step in (self._spelled_out, self._listed, self._alike):
            step()
        mark(self.memory)
        return self._joined

    def _load(self):
        self._joined, self._names = [], {}
        self._by_plain, self._by_singular = defaultdict(list), defaultdict(list)
        for m in self.memory.mentions():
            if m["node"] not in self._names:
                self._names[m["node"]] = m["name"]
                self._by_plain[plain(m["name"])].append(m["node"])
                self._by_singular[singular(m["name"])].append(m["node"])
        self._explained = self.memory.spelled()
        self._full_names = defaultdict(set)   # (source, short name) -> the full names that source gives it
        for x in self._explained:
            self._full_names[x["source"], singular(x["short"])].add(singular(x["full"]))
        self._scores = {}
        for a in self.memory.scores(self.checker.judge.model):
            self._scores[a["node"], a["source"], a["other_source"], a["fingerprint"], a["other_fingerprint"]] = (
                a["simple"], a["definition"])
        self._said = Said(self.memory.asked())

    def _nodes(self, name):
        return self._by_plain.get(plain(name)) or self._by_singular.get(singular(name)) or []

    def _things(self, node):
        """{identity: its mentions under this name}"""
        found = defaultdict(list)
        for m in self.memory.mentions(node):
            found[m["identity"]].append(m)
        return found

    # 1. A document says so.

    def _spelled_out(self):
        waiting = []
        for x in self._explained:
            for a, b in itertools.product(self._nodes(x["short"]), self._nodes(x["full"])):
                if a != b:
                    waiting.append((x, a, b))
        # Documents where the graph has both names cost nothing, so they go first.
        used = {node: {m["source"] for m in self.memory.mentions(node)} for _, a, b in waiting for node in (a, b)}
        waiting.sort(key=lambda w: (w[0]["source"] not in used[w[1]]) + (w[0]["source"] not in used[w[2]]))
        for x, a, b in waiting:
            here, there = self._things(a), self._things(b)
            if len({*here, *there}) == 1:
                continue
            one, sure = self._which(x, "short", here)
            two, sure_too = self._which(x, "full", there) if one else (None, False)
            if one and two and one != two:
                pair = here[one][0], there[two][0]
                why = f"{shorten(x['source'])} says {x['full']!r} is {x['short']!r}."
                self._join(pair, DOCUMENT, why) if sure and sure_too else self._doubt(pair)

    def _which(self, x, part, things):
        """(the thing this document means by the name, is that certain?)"""
        for identity, members in things.items():
            if any(m["source"] == x["source"] for m in members):
                return identity, True
        # The graph has no such thing from this document, so compare as if it did: same name, two documents.
        unsure = None
        for identity, members in things.items():
            for m in members[:OPINIONS]:
                mine = {"node": m["node"], "source": x["source"], "name": m["name"], "type": m["type"],
                        "title": x["title"], "definition": x[f"{part}_definition"], "passage": x["passage"],
                        "fingerprint": x["fingerprint"]}
                answer = self.checker.judge.limits.answer(*self._ask(m["node"], mine, m))
                if answer == "same":
                    return identity, True
                if answer == "different":
                    break
            else:
                unsure = unsure or identity
        return unsure, False

    # 2. The glossary says so.

    def _listed(self):
        meanings = defaultdict(int)
        for names in self.listed:
            for name in {plain(n) for n in names}:
                meanings[name] += 1
        for names in self.listed:
            nodes = list(dict.fromkeys(n for name in names for n in self._nodes(name)))
            clear = all(meanings[plain(n)] < 2 for n in names)
            for a, b in itertools.combinations(nodes, 2):
                here, there = self._things(a), self._things(b)
                only = clear and len(here) == len(there) == 1
                for one, two in itertools.product(here, there):
                    if one == two or self._explained_otherwise(here[one], names) or self._explained_otherwise(
                            there[two], names):
                        continue
                    answer = self._compare(here[one], there[two])
                    pair = here[one][0], there[two][0]
                    if answer == "same" or (only and answer == "unsure"):
                        self._join(pair, GLOSSARY, "Your glossary or domain file lists them as one thing.")
                    elif answer == "unsure" or only:
                        # The documents don't seem to use the name as the glossary does.
                        self._doubt(pair)

    def _explained_otherwise(self, mentions, names):
        """Does a document behind these mentions spell the name out as something else?"""
        name, known = singular(mentions[0]["name"]), {singular(n) for n in names}
        return any(self._full_names.get((m["source"], name), known) - known for m in mentions)

    # 3. The names look alike, and the judge is sure.

    def _alike(self):
        waiting = []
        for a, b in self._look_alike():
            here, there = self._things(a), self._things(b)
            waiting += [(some, others) for some, others in itertools.product(here.values(), there.values())
                        if self._worth_comparing(some, others)]
        # Ask the judge all at once, which is quicker, and then join one at a time.
        list(self.checker.pool.map(lambda pair: self._compare(*pair), waiting))
        for some, others in waiting:
            if not self._worth_comparing(some, others):
                continue
            answer = self._compare(some, others)
            if answer == "same":
                self._join((some[0], others[0]), CHECK, "Similar names and similar passages.")
            elif answer == "unsure":
                self._doubt((some[0], others[0]))

    def _worth_comparing(self, some, others):
        pair, names = (some[0], others[0]), (some[0]["name"], others[0]["name"])
        return (len({i for m in pair for i in self._identity_now(m)}) == 2
                and not any(self._explained_otherwise(x, names) for x in (some, others))
                and not any(self._has_full_name(m, names) for m in pair)
                and self._told(pair) not in (DIFFERENT, NOT_SURE))

    def _look_alike(self):
        """Pairs of names that could be one thing by their spelling."""
        short, buckets = defaultdict(list), defaultdict(list)
        for node, name in self._names.items():
            if looks_short(name):
                short[letters(name)].append(node)
            buckets["base", base(name)].append(node)
            if len(words := outline(name)) > 1:
                buckets["words", *words].append(node)
        pairs = [(a, b) for b, name in self._names.items() for key in initials(name) for a in short.get(key, ())]
        pairs += [pair for nodes in buckets.values() for pair in itertools.combinations(nodes, 2)]
        # Two entries of a finished graph can have exactly the same name. Only the largest few are compared, because
        # some graphs keep hundreds of them.
        entries = defaultdict(list)
        for node, name in self._names.items():
            entries[name].append(node)
        for nodes in entries.values():
            if len(nodes) > 1:
                largest = sorted(nodes, key=lambda n: (-len(self.memory.mentions(n)), n))[:SAME_NAME]
                pairs += itertools.combinations(largest, 2)
        return list(dict.fromkeys(
            tuple(sorted(pair)) for pair in pairs if pair[0] != pair[1]
            and (self._names[pair[0]] == self._names[pair[1]] or may_be_same(*(self._names[n] for n in pair)))))

    def _identity_now(self, mention):
        found = self.memory.identity(mention["node"], mention["source"])
        return {found} - {None}

    def _has_full_name(self, mention, names):
        """An acronym that already has its full name isn't given a second one on looks alone."""
        [identity] = self._identity_now(mention)
        name = mention["name"]
        others = {m["name"] for m in self.memory.of_identity(identity)} - set(names)
        return looks_short(name) and any(spells(other, name) for other in others)

    # What they share.

    def _compare(self, some, others):
        """Two things with different names. Every opinion must agree before they count as the same."""
        pairs = sorted(itertools.product(some[:5], others[:5]), key=lambda p: p[0]["source"] == p[1]["source"])
        picked, seen = [], set()
        for a, b in pairs:
            if not {a["source"] + "a", b["source"] + "b"} & seen:
                picked.append((a, b))
                seen |= {a["source"] + "a", b["source"] + "b"}
        answers = set()
        for a, b in picked[:OPINIONS]:
            node = _key(a["node"], b["node"])
            answers.add(self.checker.judge.limits.answer_names(*self._ask(node, a, b)))
            if answers == {"different"}:
                break
        return answers.pop() if len(answers) == 1 else "unsure"

    def _ask(self, node, a, b):
        """The judge's two scores, from memory if it has seen these two before."""
        a, b = _in_order(node, a, b)
        key = node, a["source"], b["source"], a["fingerprint"], b["fingerprint"]
        if key not in self._scores:
            simple, defined, used = self.checker.judge.same_thing(for_judge(a), for_judge(b))
            with self._counting:
                self.comparisons, self.tokens = self.comparisons + 1, self.tokens + used
            limits = self.checker.judge.limits
            # A doubt about two names is saved apart from the score, by `_doubt`.
            self.memory.save_answer(node, a, b, simple, defined,
                                    "scored" if AND in node else limits.answer(simple, defined), self.checker.judge.model)
            self._scores[key] = simple, defined
        return self._scores[key]

    def _told(self, pair):
        """What a person has said about these two, or that they undid a join."""
        things = [self.memory.of_identity(i) for m in pair for i in self._identity_now(m)]
        return self._said.of(*things) if len(things) == 2 else None

    def _join(self, pair, who, why):
        now = [i for m in pair for i in self._identity_now(m)]
        if len(set(now)) < 2:
            return
        told = self._told(pair)
        if told in (DIFFERENT, NOT_SURE):
            return
        one, two = (self.memory.of_identity(i) for i in now)
        if told != SAME:
            shared = {m["node"] for m in one} & {m["node"] for m in two}
            if shared:  # the check kept these two apart under a name they share, and asks about that if unsure
                return
            for a, b in self._other_full_names(one, two):
                answer = self._compare(a, b)
                if answer != "same":
                    return self._doubt(pair) if answer == "unsure" else None
        into = main_name(self.memory, now)
        row = self.questions.join_names(_key(*(m["node"] for m in pair)), now, into, who, why)
        if row is not None:
            self._joined.append(row)
            self._said.add(self.memory.asked_row(row))

    def _other_full_names(self, one, two):
        """Joining "Asda" to two companies would join the companies, so those are compared with each other first."""
        def by_name(mentions):
            found = defaultdict(list)
            for m in mentions:
                found[singular(m["name"])].append(m)
            return found
        for (a, some), (b, others) in itertools.product(by_name(one).items(), by_name(two).items()):
            if a != b and not any(may_be_same(x, y) == "acronym" or _starts_with(x, y)
                                  for x, y in ((some[0]["name"], others[0]["name"]), (others[0]["name"], some[0]["name"]))):
                yield some, others

    def _doubt(self, pair):
        a, b = pair
        node = _key(a["node"], b["node"])
        a, b = _in_order(node, a, b)
        if not self.memory.has_doubt(node, a["source"], b["source"]):
            self.memory.save_answer(node, a, b, None, None, "unsure", CHECK)


def _key(a, b):
    return AND.join(sorted((a, b)))


def _in_order(node, a, b):
    return (b, a) if AND in node and node.split(AND)[0] != a["node"] else (a, b)


def _starts_with(short, full):
    return plain(full).startswith(plain(short) + " ")

