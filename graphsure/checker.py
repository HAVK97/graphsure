"""The one core check. Give it facts and their sources, five or 5,000. It knows nothing about any graph tool."""

import hashlib
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from .formats import (BACKED, NOT_ALL, NOT_CHECKED, SOURCE_CHANGED, UNCONFIRMED, CheckedFact, CheckedThing, Report, Thing,
                      fingerprint, not_all, shorten, squash)
from .domain import Domain
from .glossary import Glossary
from .judge import Judge, goes_to
from .memory import AND, DIFFERENT, SAME, Memory
from .names import Names
from .pairs import MAYBE, mark
from .questions import Questions, said
from .spelled import spelled_out
from .text import appears, definition, for_judge, title_of

OPINIONS = 2
ALONE = 3      # a name's first few things are compared one at a time, because most mentions match one of them
AT_ONCE = 8    # after that, this many at a time. A name such as "Police" can stand for hundreds
MOST_THINGS = 10   # and this many in all, the ones in most documents. A few such names can cost as much as the rest

DELETED = 2        # in place of 1, for a mention marked as changed because its whole document has gone


class Checker:
    def __init__(self, memory=":memory:", judge=None, workers=12, quiet=False, glossary=None,
                 most_things=MOST_THINGS):
        self.memory = memory if isinstance(memory, Memory) else Memory(memory)
        self.judge = judge or Judge()
        if most_things is not None and most_things < 1:
            raise ValueError("most_things must be 1 or more, or None to compare with all.")
        self.most_things = most_things
        self.glossary = Glossary(glossary) if glossary else None
        self.domain = Domain(self)
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="graphsure")
        self._extra = ThreadPoolExecutor(workers, thread_name_prefix="graphsure-more")
        self._locks = defaultdict(threading.Lock)
        self._locks_guard = threading.Lock()
        if not quiet and not self.judge.is_local:
            print(f"graphsure: passages from your documents will be sent to {goes_to(self.judge.host)}, to be checked. "
                  "Use a judge on your own computer if they must not leave it.", file=sys.stderr)

    def check(self, facts, sources, things=(), ends=True, complete=False, names=True):
        """Which mentions are the same thing, a trust label for each part, and which sources added nothing.

        facts    Fact items. The things at each end are checked too, so `things` can be left out.
        sources  {source name: its full text}
        things   Thing items, for types, or for things that no fact mentions.
        ends     False if `things` already holds everything at each end of a fact.
        complete True if this is all that the given sources say. What they said before and no longer do is
                 forgotten and listed in `gone`. Use it when saving an edited document again.
        names    False to leave one thing under two names as two. `join_names` can join them later.
        """
        with self.memory.together():
            return self._check(list(facts), sources, list(things), ends, complete, names)

    def _check(self, facts, sources, things, ends, complete, names):
        given = {(t.name, t.source) for t in things}
        for f in facts if ends else ():
            for name in (f.thing, f.other):
                if f.source and (name, f.source) not in given:
                    given.add((name, f.source))
                    things.append(Thing(name, f.source, f.text))
        texts = _Texts(sources, self.memory)
        nodes = defaultdict(dict)
        for t in things:
            seen = nodes[t.key].get(t.source)
            # Within one document a name means one thing. Prefer a passage that is still in the source.
            if seen is None or (texts.changed(seen) and not texts.changed(t)):
                nodes[t.key][t.source] = t
        report = Report()
        for checked, comparisons, tokens in self.pool.map(
                lambda item: self._settle(item[0], item[1].values(), texts), nodes.items()):
            report.things += checked
            report.comparisons += comparisons
            report.tokens += tokens
        self._read_spelled({t.source for t in things}, texts)
        # Checking facts is paused. When it returns, its label replaces "not checked" here.
        for f in facts:
            if not f.source:
                report.facts.append(CheckedFact(f, NOT_CHECKED, "The graph doesn't say which source it came from."))
            elif texts.changed(f):
                report.facts.append(CheckedFact(f, SOURCE_CHANGED, _changed(f.source)))
            else:
                report.facts.append(CheckedFact(f, NOT_CHECKED, "Links aren't checked yet, only merges."))
        used = {item.source for item in (*things, *facts)}
        report.unused_sources = [name for name in sources if name not in used]
        if complete:
            given = {(t.key, t.source) for t in things}
            report.gone = self.forget(m for m in self.memory.mentions()
                                      if m["source"] in sources and (m["node"], m["source"]) not in given)
        finished = any(t.node for t in things)   # a graph that is already built has its own ids
        if finished:
            self._tell_entries_apart()
        if names:
            asked, used, _ = self.join_names()
            report.comparisons, report.tokens = report.comparisons + asked, report.tokens + used
        if names or finished:
            now = {(m["node"], m["source"]): m for m in self.memory.mentions()}
            report.things = [self.recall(now[key]) if (key := (c.thing.key, c.thing.source)) in now
                             and c.label != SOURCE_CHANGED else c for c in report.things]
        return report

    def _tell_entries_apart(self):
        """A finished graph can hold two entries with one name, such as two people. They are two things until something
        says otherwise, so each gets an identity of its own, and `join_names` then compares them."""
        nodes = defaultdict(lambda: defaultdict(list))
        for m in self.memory.mentions():
            nodes[m["identity"]][m["node"]].append(m)
        shared = {identity: held for identity, held in nodes.items() if len(held) > 1}
        if not shared:
            return
        joined = defaultdict(set)
        for row in self.memory.asked():
            if row["joined"] and not row["undone"]:
                joined[row["into_identity"]] |= {*row["node"].split(AND), *(b.get("node", row["node"]) for b in row["before"])}
        taken = {*nodes, *(identity for row in self.memory.asked() if not row["undone"] for identity in row["sides"])}
        for identity, held in shared.items():
            largest = sorted(held, key=lambda node: (node not in joined[identity], -len(held[node]), node))
            for node in largest[1:]:
                if node in joined[identity]:
                    continue
                base = f"{held[node][0]['name'][:150]} [{shorten(min(m['source'] for m in held[node]))[:80]}]"
                name, number = base, 2
                while name in taken:
                    name, number = f"{base} ({number})", number + 1
                taken.add(name)
                for m in held[node]:
                    self.memory.save_mention({**m, "identity": name})

    def join_names(self):
        """Join one thing under two names, such as "CMA" and its full name. A doubt becomes a question.

        Returns (comparisons, tokens, {name kept: the other names}) for what it joined.
        """
        with self.memory.together():
            self.domain.sync()
            names = Names(self, [*(self.glossary.entries if self.glossary else ()), *self.domain.names])
            joined = set(names.join())
            self.domain.write()
        rows = [row for row in self.memory.asked() if row["id"] in joined]
        kept = {}
        for row in rows:
            identity = row["into_identity"]
            kept[identity] = sorted({m["name"] for m in self.memory.of_identity(identity)} - {identity})
        return names.comparisons, names.tokens, {name: others for name, others in kept.items() if others}

    def _read_spelled(self, sources, texts):
        """Save where each document says that two names are one thing."""
        for source in sorted(sources):
            document, now = texts.of(source)
            if not self.memory.has_spelled(source, now):
                self.memory.save_spelled(source, now, [
                    {"short": short, "full": full, "title": title_of(document), "passage": passage,
                     "short_definition": definition(short, document, passage),
                     "full_definition": definition(full, document, passage)}
                    for short, full, passage in spelled_out(document)])

    def forget_source(self, *sources):
        """A document was deleted: stop comparing with it, and wipe its passages from the memory file."""
        gone = self.forget(m for source in dict.fromkeys(sources) for m in self.memory.of_source(source))
        self.memory.forget(sources=sources)
        return gone

    def forget(self, mentions):
        """Forget these saved mentions. A thing left with nothing to be confused with is no longer in doubt."""
        mentions = list(mentions)
        if not mentions:
            return []
        with self.memory.together():
            return self._forget(mentions)

    def _forget(self, mentions):
        gone = [self.recall(m) for m in mentions]
        self.memory.forget(pairs=[(m["node"], m["source"]) for m in mentions])
        for m in mentions:
            self.memory.log("forgotten", node=m["node"], source=m["source"], identity=m["identity"])
        for node in {m["node"] for m in mentions}:
            with self._lock_for(node):
                left = self.memory.mentions(node)
                if len({m["identity"] for m in left}) > 1:
                    continue
                for m in left:
                    if m["label"] == UNCONFIRMED and not m["why"].startswith(MAYBE):
                        named = any(appears(m["name"], m[part]) for part in ("definition", "passage"))
                        self.memory.save_mention({
                            **m, "label": BACKED if named else NOT_CHECKED,
                            "why": "The source names it. What it might have been confused with has gone." if named
                            else "The source doesn't write the name this way."})
        mark(self.memory)
        return gone

    def source_changed(self, sources):
        """Compare files as they are now with what was checked. No judge, no cost.

        Marks the mentions whose passage has gone, clears the mark if it is back, and returns those marked. In place
        of a file's text you can give a test, passage -> is it still there?, or None if the file was deleted.
        """
        now = {name: (fingerprint(text), squash(text)) if isinstance(text, str) else (None, text)
               for name, text in sources.items()}
        marked = []
        for m in self.memory.mentions():
            if m["source"] not in now:
                continue
            print_now, text = now[m["source"]]
            if text is None:
                changed = DELETED
            elif callable(text):
                changed = int(not text(m["passage"]))
            else:
                changed = int(print_now != m["fingerprint"] and squash(m["passage"]) not in text)
            if changed != m["changed"]:
                self.memory.save_mention({**m, "changed": changed})
                self.memory.log("source changed" if changed else "source matches again",
                                node=m["node"], source=m["source"])
            if changed:
                marked.append(self.recall(m))
        return marked

    def recall(self, mention):
        """A saved mention as a CheckedThing."""
        thing = Thing(mention["name"], mention["source"], mention["passage"], mention["type"], node=mention["node"])
        label, why = mention["label"], mention["why"]
        if mention["changed"] and label != UNCONFIRMED:
            label, why = SOURCE_CHANGED, (f"{shorten(mention['source'])} has been deleted from your documents."
                                          if mention["changed"] == DELETED else _changed(mention["source"]))
        return CheckedThing(thing, mention["identity"], label, why, _shown(mention))

    def rejoin(self, identity):
        """You say a thing kept apart is the same as the one it was split from. Returns that one's identity."""
        mentions = self.memory.of_identity(identity)
        if not mentions:
            raise KeyError(f"Nothing called {identity!r} has been checked.")
        node = mentions[0]["node"]
        first = self.memory.mentions(node)[0]["identity"]
        if first == identity:
            raise ValueError(f"{identity!r} was not kept apart from anything.")
        Questions(self).join(node, [first, identity])
        return first

    def close(self):
        self.pool.shutdown()
        self._extra.shutdown()
        self.memory.close()

    def _lock_for(self, node):
        with self._locks_guard:
            return self._locks[node]

    @contextmanager
    def locks_for(self, nodes):
        locks = [self._lock_for(node) for node in sorted(set(nodes))]
        for lock in locks:
            lock.acquire()
        try:
            yield
        finally:
            for lock in reversed(locks):
                lock.release()

    def _settle(self, node, things, texts):
        checked, comparisons, tokens = [], 0, 0
        with self._lock_for(node):
            known = {m["source"]: m for m in self.memory.mentions(node)}
            for t in things:
                old = known.get(t.source)
                if old and old["name"] == t.name and (
                        texts.changed(t) or (self._still_holds(old, t, texts) and not self._can_finish(old))):
                    checked.append(self.recall({**old, "changed": int(texts.changed(t))}))
                    continue
                if texts.changed(t):
                    checked.append(CheckedThing(t, t.name, SOURCE_CHANGED, _changed(t.source), ""))
                    continue
                mention, asked, used = self._decide(node, t, [m for s, m in known.items() if s != t.source], texts,
                                                    old and old["identity"])
                self.memory.save_mention(mention)
                known[t.source] = mention
                comparisons, tokens = comparisons + asked, tokens + used
                checked.append(self.recall(mention))
        return checked, comparisons, tokens

    def _still_holds(self, old, t, texts):
        """Is everything the judge was shown last time still what the source says? Then don't ask again."""
        if old["fingerprint"] == texts.print_of(t):
            return True
        document = texts.text_of(t)
        if (old["title"] != title_of(document) or squash(old["passage"]) not in squash(document)
                or old["definition"] != (t.definition or definition(t.name, document, old["passage"]))):
            return False
        old.update(fingerprint=texts.print_of(t), changed=0)
        self.memory.save_mention(old)
        return True

    def _can_finish(self, old):
        """Was this compared with only some of the others, and is there no such limit now?"""
        return self.most_things is None and NOT_ALL in old["why"]

    def _decide(self, node, t, others, texts, before=None):
        """Compare a mention with each separate thing already using this name."""
        document = texts.text_of(t)
        mention = {"node": node, "source": t.source, "name": t.name, "type": t.type, "title": title_of(document),
                   "definition": t.definition or definition(t.name, document, t.text),
                   "passage": t.text, "fingerprint": texts.print_of(t), "changed": 0}
        named = any(appears(n, document) for n in (t.name, *t.other_names))
        groups = defaultdict(list)
        for m in others:
            groups[m["identity"]].append(m)
        told = self._told(node, t.source, groups)
        for identity, answer in told.items():
            if answer == SAME:
                return {**mention, "identity": identity, "label": BACKED, "why": "You said they are the same."}, 0, 0
        asked = tokens = 0
        unsure = []
        open_to = [members for identity, members in groups.items() if told.get(identity) != DIFFERENT]
        left_out = 0
        if self.most_things and len(open_to) > self.most_things:
            left_out = len(open_to) - self.most_things
            largest = sorted(range(len(open_to)), key=lambda i: -len(open_to[i]))[:self.most_things]
            open_to = [open_to[i] for i in sorted(largest)]
        for members, answers, count, used in self._ask_each(mention, open_to):
            asked, tokens = asked + count, tokens + used
            for m, simple, defined, answer in answers:
                self.memory.save_answer(node, mention, m, simple, defined, answer, self.judge.model)
            if answer == "same":
                identity = members[0]["identity"]
                return {**mention, "identity": identity, "label": BACKED if named else NOT_CHECKED,
                        "why": f"Means the same thing here as in {shorten(m['source'])}."
                               + ("" if named else " The source doesn't write the name this way.")}, asked, tokens
            if answer == "unsure":
                unsure.append(members[0])
        # An edited document's thing keeps its own name, unless that name now belongs to something else.
        # So does one with no other document to compare with, but not a name it shares with another name.
        keeps = before and before not in groups and (groups or all(
            m["node"] == node for m in self.memory.of_identity(before)))
        identity = before if keeps else self._new_identity(node, t, groups)
        if groups:
            self.memory.log("kept apart", node=node, source=t.source, identity=identity, of=list(groups),
                            sure=not unsure and not left_out)
        rest = not_all(t.name, len(groups), len(groups) - left_out) if left_out else ""
        if unsure:
            label, why = UNCONFIRMED, (f"May be the same as {unsure[0]['identity']!r} from "
                                       f"{shorten(unsure[0]['source'])}. Kept apart because the check wasn't sure."
                                       + (f" {rest}" if rest else ""))
        elif rest:
            label, why = UNCONFIRMED, f"{rest} It matched none of those."
        elif not named:
            label, why = NOT_CHECKED, "The source doesn't write the name this way."
        elif groups:
            label, why = BACKED, f"The source names it. A different thing from {next(iter(groups))!r}."
        else:
            label, why = BACKED, "The source names it."
        return {**mention, "identity": identity, "label": label, "why": why}, asked, tokens

    def _ask_each(self, mention, groups):
        """(members, answers, comparisons made, tokens) for each separate thing, in order. The caller stops at the
        first "same".

        Asking several at once changes no answer. At worst a few are asked that turn out not to be needed. All of them
        are waited for and counted, so a plan comes out the same each time, and a report says what was really sent.
        """
        for members in groups[:ALONE]:
            answers, tokens = self._ask(mention, members)
            yield members, answers, len(answers), tokens
        for start in range(ALONE, len(groups), AT_ONCE):
            batch = groups[start:start + AT_ONCE]
            found = list(self._extra.map(lambda members: self._ask(mention, members), batch))
            count, used = sum(len(answers) for answers, _ in found), sum(tokens for _, tokens in found)
            for members, (answers, _) in zip(batch, found):
                yield members, answers, count, used
                count = used = 0

    def _ask(self, mention, members):
        """A doubt gets a second opinion from another document, or common names such as "United Kingdom" break into
        pieces as documents are added. A clear "different" does not."""
        answers, tokens = [], 0
        for m in members[:OPINIONS]:
            simple, defined, used = self.judge.same_thing(for_judge(mention), for_judge(m))
            answer, tokens = self.judge.limits.answer(simple, defined), tokens + used
            answers.append((m, simple, defined, answer))
            if answer != "unsure":
                break
        return answers, tokens

    def _told(self, node, source, groups):
        """What a person has already said about this document's thing and each of the others. It stands."""
        asked = self.memory.asked(node)
        answers = {identity: [said(asked, source, m["source"]) for m in members] for identity, members in groups.items()}
        return {identity: next((x for x in (SAME, DIFFERENT) if x in found), None) for identity, found in answers.items()}

    def _new_identity(self, node, t, groups):
        """The plain name for the first thing to use it, then the name with the source it came from."""
        if not groups:
            return t.name
        base = f"{t.name[:150]} [{shorten(t.source)[:80]}]"
        # A name a person has joined away stays reserved, because undoing that brings it back.
        taken = {*groups, *(identity for row in self.memory.asked(node) if not row["undone"]
                             for identity in row["sides"])}
        identity, number = base, 2
        while identity in taken:
            identity, number = f"{base} ({number})", number + 1
        return identity


class _Texts:
    """The sources given to one check, and whether each passage is still in its source."""

    def __init__(self, sources, memory):
        self._sources, self._memory = sources, memory
        self._ready, self._answers, self._lock = {}, {}, threading.RLock()

    def of(self, source):
        """(text, fingerprint)"""
        if source not in self._sources:
            raise KeyError(f"No text was given for the source {source!r}.")
        with self._lock:
            if source not in self._ready:
                text = self._sources[source]
                self._ready[source] = text, fingerprint(text)
            return self._ready[source]

    def text_of(self, item):
        return self.of(item.source)[0]

    def print_of(self, item):
        return self.of(item.source)[1]

    def changed(self, item):
        """True if the passage was checked against an earlier version of the source and is gone from this one."""
        asked = item.source, item.text  # every thing in a passage asks this about the same one
        with self._lock:
            if asked not in self._answers:
                passage = squash(item.text)
                key = item.source, hashlib.sha256(passage.encode("utf-8", "replace")).hexdigest()[:16]
                text, now = self.of(item.source)
                before = self._memory.passage(*key)
                self._answers[asked] = before not in (None, now) and passage not in squash(text)
                if not self._answers[asked] and before != now:
                    self._memory.save_passage(*key, now)
            return self._answers[asked]


def _shown(mention):
    """The definition to show people: blank unless the source's own sentences use the name."""
    return mention["definition"] if appears(mention["name"], mention["definition"]) else ""


def _changed(source):
    return f"{shorten(source)} has been edited, and this passage wasn't found in it."
