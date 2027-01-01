"""Turns what the check found in a finished graph into fixes, and makes a corrected copy.

    fixes = Fixes(store, checker)
    fixes.plan()       # what would be fixed, what waits for an answer, and what can't be fixed, with the reasons
    fixes.make()       # one yes to all the clear ones: a corrected copy. The original is only ever read

There are two fixes. A split gives different things that share one entry an entry each. A join makes one entry of one
thing that has several. Plain code does both: no AI touches the graph, and nothing is sent anywhere.

What the check wasn't sure about stays as it is, marked "unconfirmed", until someone answers the question. An entry
stays whole if the graph doesn't say which document each of its links came from, because a link could end up on the
wrong thing.

The copy is always made again from the original, so undoing one fix is `leave(id)` and then `make()`. What went where in
each copy is remembered too, so `go_back()` makes the one before again, and `go_back(3)` makes the third.
"""

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .formats import NOT_ALL, NOT_CHECKED, UNCONFIRMED, CheckedThing, Label, combine, shorten
from .memory import DIFFERENT, SAME
from .pairs import MAYBE, doubts_about_names
from .questions import _quote, said
from .text import appears

YES, LEFT = "yes", "left"
AND = "\x1f"


class FixError(ValueError):
    """The copy can't be made, or didn't come out right. The original hasn't been changed either way."""


@dataclass
class Joint:
    """Anything in the graph that is attached to a thing, such as a link. `ends` holds the entries it may be attached
    to at each end: usually one, more if the graph only gives a name that several share, and none for a passage."""

    id: str
    ends: tuple
    sources: tuple = ()   # the documents it came from, if the graph says
    what: str = "link"
    at: tuple = ()        # the database's own ids for what is at each end, in a database that has relationships
    bare: bool = False    # does it hold nothing but its kind? Then two of them between the same ends say no more than one


@dataclass(eq=False)
class Entry:
    """One thing in the corrected copy."""

    name: str
    node: str = None      # the original entry it carries on from, or None for a new one
    origin: str = ""      # the entry to copy its other details from
    holds: dict = field(default_factory=lambda: defaultdict(list))   # original entry -> the documents that came along
    split: bool = False   # was its original entry divided?
    label: Label = Label(NOT_CHECKED)
    parts: dict = field(default_factory=dict)
    about: str = ""       # the documents' own words for it, to replace a description that mixed several things


class Work:
    """Which mention goes to which entry of the copy, and where each joint goes."""

    def __init__(self):
        self.entries, self.main, self.where = [], {}, defaultdict(dict)   # node -> its entry, and node -> document -> entry
        self.joints, self.goes = {}, {}   # joint id -> joint, and -> [(entry or None, entry or None, sources)]

    def of(self, node, source):
        return self.where[node].get(source) or self.main[node]

    def all_of(self, node):
        return list(dict.fromkeys([self.main[node], *self.where[node].values()]))

    @staticmethod
    def folds(joint, one, two):
        """Would this link go from a thing to itself, because the entries at its ends were joined? Then it says nothing."""
        return one is not None and one is two and joint.ends[0] != joint.ends[1]

    @property
    def changed(self):
        return [e for e in self.entries if e.split or len(e.holds) > 1]


class Fixes:
    def __init__(self, store, checker, copy=None):
        """`copy` is an open store on an empty database, for Neo4j and Memgraph graphs opened without a mapping file."""
        self.store, self.checker, self.memory = store, checker, checker.memory
        self._copy = copy
        self._look()

    # What is known.

    def _look(self):
        self.facts, self.sources, items = self.store.read()
        self.items = items
        self.names, self.seen, self.kinds = {}, defaultdict(dict), {}
        for t in items:
            self.names.setdefault(t.key, t.name)
            self.kinds.setdefault(t.key, t.type)
            self.seen[t.key][t.source] = None
        self.mentions = {}
        for m in self.memory.mentions():
            if m["node"] in self.seen and m["source"] in self.seen[m["node"]]:
                self.mentions[m["node"], m["source"]] = m
        self._held = defaultdict(lambda: defaultdict(list))   # node -> identity -> its mentions
        nodes = defaultdict(dict)
        for (node, _), m in self.mentions.items():
            self._held[node][m["identity"]].append(m)
            nodes[m["identity"]][node] = None
        self.unchecked = sum(len(s) for s in self.seen.values()) - len(self.mentions)
        self._groups, self._doubted = {}, set()
        for node, identities in self._held.items():
            self._groups[node] = self._grouped(node, identities)
            self._doubted |= {(node, i) for g in self._groups[node] if len(g) > 1 for i in g}
        joined = self._joined()
        self._several = {i: list(held) for i, held in nodes.items() if len(held) > 1 and set(held) <= joined[i]}
        self._joints, self._asked_for = [], set()   # everything attached to the entries that may change

    def _joined(self):
        """{identity: the entries that something says are one thing}. Sharing a name isn't enough."""
        found = defaultdict(set)
        for row in self.memory.asked():
            if row["joined"] and not row["undone"]:
                found[row["into_identity"]] |= {b.get("node", row["node"]) for b in row["before"]}
        return found

    def _grouped(self, node, identities):
        """The things in one entry, with those that may be the same kept together. The entry's own thing comes first."""
        order = list(identities)
        if len(order) == 1:
            return [tuple(order)]
        home = order[0]
        where = {m["source"]: m for found in identities.values() for m in found}
        asked, near = self.memory.asked(node), defaultdict(set)
        last = {}
        for a in self.memory.answers(node):
            m, other = where.get(a["source"]), where.get(a["other_source"])
            if m and other and a["judge"] != "you" and m["identity"] != other["identity"]:
                last[a["source"], other["identity"]] = a
        for source, m in where.items():
            if m["label"] != UNCONFIRMED or m["why"].startswith(MAYBE):
                continue
            unsure = {identity for (s, identity), a in last.items() if s == source and a["answer"] == "unsure"
                      and said(asked, source, a["other_source"]) not in (SAME, DIFFERENT)}
            if NOT_ALL in m["why"] or not unsure:   # never compared with all of them, so it may be any
                unsure.add(home)
            for identity in unsure:
                near[m["identity"]].add(identity)
                near[identity].add(m["identity"])
        groups, done = [], set()
        for identity in order:
            if identity in done:
                continue
            group, todo = [], [identity]
            while todo:
                i = todo.pop()
                if i not in done:
                    done.add(i)
                    group.append(i)
                    todo += near[i]
            groups.append(tuple(sorted(group, key=order.index)))
        return groups

    # Where everything goes.

    def _work(self, approved=None):
        """Every entry of the copy. `approved` is the decisions to keep to, or None for all that are clear.

        Returns (the work, {entry that has to stay whole: why}).
        """
        decided, stuck = self.memory.fixes(), {}

        def may(kind, about, part):
            return decided.get((kind, about, "")) != LEFT and (approved is None or (kind, about, part) in approved)

        while True:
            work, groups = Work(), {}
            for node in self.seen:
                found = self._groups.get(node) or [()]
                stay, go = list(found[0]), []
                for group in found[1:]:
                    if node not in stuck and may("split", node, _part(group)):
                        go.append(group)
                    else:
                        stay += group
                groups[node] = [tuple(stay), *go]
            entries = {}
            for node, found in groups.items():
                for place, group in enumerate(found):
                    alone = len(group) == 1 and group[0] in self._several
                    whole = alone and all(n not in stuck and (group[0],) in groups[n] and may("join", group[0], n)
                                          for n in self._several[group[0]])
                    key = ("thing", group[0]) if whole else (node, place)
                    e = entries.get(key)
                    if e is None:
                        e = entries[key] = Entry(group[0] if whole or place else self.names[node], origin=node)
                    if not place:
                        work.main[node] = e
                    e.split |= len(found) > 1
                    for identity in group:
                        for m in self._held[node][identity]:
                            work.where[node][m["source"]] = e
            for node, sources in self.seen.items():
                for source in sources:
                    work.of(node, source).holds[node].append(source)
            work.entries = list(entries.values())
            homes = defaultdict(list)
            for node, e in work.main.items():
                homes[id(e)].append(node)
            for e in work.entries:
                if mine := homes[id(e)]:
                    e.node = e.origin = min(mine, key=lambda n: (self.names[n] != e.name, -len(self.seen[n]), n))
            fresh = self._place(work, stuck)
            if not fresh:
                return work, stuck
            stuck.update(fresh)

    # Earlier copies.

    def _kept(self, work):
        """What went where in this copy, so that it can be made again. Only what differs from the original."""
        homes = defaultdict(list)
        for node, e in work.main.items():
            homes[id(e)].append(node)
        return [{"name": e.name, "main": homes[id(e)], "holds": {n: list(s) for n, s in e.holds.items()}} for e in work.changed]

    def _again(self, kept):
        """The work of an earlier copy, on the original as it is now. Anything added since stays where the original has it."""
        stuck = {}
        while True:
            work, where, homes = Work(), defaultdict(dict), defaultdict(list)
            for row in kept:
                holds = {n: [s for s in sources if s in self.seen[n]] for n, sources in row["holds"].items()
                         if n in self.seen and n not in stuck}
                holds = {n: s for n, s in holds.items() if s}
                if holds:
                    e = Entry(row["name"], origin=next(iter(holds)))
                    for node, sources in holds.items():
                        where[node].update(dict.fromkeys(sources, e))
                        if node in row["main"]:
                            work.main[node] = e
            for node in self.seen:
                if node not in work.main:
                    work.main[node] = next(iter(where[node].values()), None) or Entry(self.names[node], origin=node)
                work.where[node] = where[node]
                homes[id(work.main[node])].append(node)
            for node, sources in self.seen.items():
                for source in sources:
                    work.of(node, source).holds[node].append(source)
            work.entries = list(dict.fromkeys(e for node in self.seen for e in work.all_of(node)))
            for e in work.entries:
                e.split = any(len(work.all_of(n)) > 1 for n in e.holds)
                if mine := homes[id(e)]:
                    e.node = e.origin = min(mine, key=lambda n: (self.names[n] != e.name, -len(self.seen[n]), n))
                if not e.split and len(e.holds) == 1:
                    e.name = self.names[next(iter(e.holds))]
            fresh = self._place(work, stuck)
            if not fresh:
                return work
            stuck.update(fresh)

    def _fingerprint(self):
        rows = sorted([[t.key, t.name, t.source, t.text] for t in self.items]
                      + [[f.id, f.thing, f.link, f.other] for f in self.facts], key=repr)
        return hashlib.sha256(repr(rows).encode()).hexdigest()

    def _remember(self, work, **counts):
        """Save what is in the copy just made. The same fixes kept up to date with new documents are still the same copy."""
        now, choices = self.memory.copy_now(), [[*key, choice] for key, choice in sorted(self.memory.fixes().items())]
        made = {"kept": self._kept(work), "choices": choices, "original": self._fingerprint(), **counts}
        copies = {c["id"]: c["copy"] for c in self.memory.copies()}
        last = copies.get(now["id"])
        if now["held"]:
            return
        if last and last["choices"] == choices:
            put = {(n, s): row["name"] for row in last["kept"] for n, found in row["holds"].items() for s in found}
            if all(work.of(n, s).name == name for (n, s), name in put.items() if s in self.seen.get(n, ())):
                return self.memory.save_copy(made, now["id"])
        self.memory.use_copy(self.memory.save_copy(made, before=now["id"]), now["id"])

    def copies(self):
        """Every corrected copy that was made, the newest first. `now` marks the one in use."""
        now = self.memory.copy_now()["id"]
        return [{"id": c["id"], "at": c["at"], "now": c["id"] == now, **{k: c["copy"][k] for k in ("split", "joined", "things")}}
                for c in reversed(self.memory.copies())]

    def go_back(self, id=None):
        """Make an earlier corrected copy again: the one before this, or the one with this id from `copies`.

        It stays like that until someone says yes to more fixes, however the graph or the answers change. Returns what
        `make` does. For LightRAG and GraphRAG it only sets which fixes the next `fixed_copy` makes, and returns None.
        """
        from .connectors.copies import rebuilds

        copies, now = {c["id"]: c for c in self.memory.copies()}, self.memory.copy_now()
        id = now["back"] if id is None else id
        if id is None:
            raise FixError("There is no earlier corrected copy to go back to." + (
                " To go back to no fixes at all, remove the copy: your original is as it was." if now["id"] else ""))
        if id not in copies:
            raise FixError(f"There is no corrected copy {id}. There are: {', '.join(map(str, copies)) or 'none'}.")
        if not rebuilds(self.store):
            self.copier.ready()
        was = self.memory.fixes()
        with self.memory.together():
            self.memory.save_fixes(None, was)
            for choice in (YES, LEFT):
                self.memory.save_fixes(choice, [tuple(key) for *key, c in copies[id]["copy"]["choices"] if c == choice])
            self.memory.use_copy(id, copies[id]["before"], held=True)
            self.memory.log("went back", to=id, before=now["id"])
        if rebuilds(self.store):
            return None
        done = self.make(approve=False)
        if copies[id]["copy"]["original"] != self._fingerprint():
            done["notes"].append("Your graph has changed since that copy was made. These are the same fixes on your graph as it "
                                 "is now.")
        return done

    def _held_copy(self):
        now = self.memory.copy_now()
        return next((c["copy"] for c in self.memory.copies() if c["id"] == now["id"]), None) if now["held"] else None

    def _let_go(self):
        """From here on the copy follows the decisions again, and not an earlier copy."""
        now = self.memory.copy_now()
        if now["held"]:
            self.memory.use_copy(now["id"], now["back"])

    def _place(self, work, stuck):
        """Decide where each joint of a changed entry goes. Returns {entry: why} for those where it can't be told."""
        touched = {node for e in work.changed for node in e.holds}
        if not touched:
            return {}
        if not touched <= self._asked_for:
            self._asked_for |= touched | {n for n, g in self._groups.items() if len(g) > 1} | {
                n for held in self._several.values() for n in held}
            self._joints = self.store.joints(sorted(self._asked_for), self.items)
        unclear = defaultdict(list)
        for joint in self._joints:
            if not any(touched & set(end) for end in joint.ends):
                continue
            goes, ends = self._where_to(work, joint)
            if goes is None:
                for node in {n for end in ends for n in end} & touched - set(stuck):
                    unclear[node].append(joint.what)
                continue
            work.joints[joint.id], work.goes[joint.id] = joint, goes
        return {node: f"The graph doesn't say which document {len(whats):,} of its links came from, such as "
                      f"{Counter(whats).most_common(1)[0][0]!r}. A link could end up on the wrong thing, so the entry stays "
                      "whole." for node, whats in unclear.items()}

    def _where_to(self, work, joint):
        """([(entry, entry, sources)], None), or (None, the ends that can't be told)."""
        def at(end, source):
            """The entries that this end may mean in one document, or anywhere if that isn't known."""
            if not end:
                return [None]
            here = [n for n in end if source in self.seen[n]] if source else []
            return list(dict.fromkeys(work.of(n, source) for n in here) if here else
                        dict.fromkeys(e for n in end for e in work.all_of(n)))

        one, two = joint.ends
        sources = list(joint.sources)
        shared = not sources and one and two and sorted(
            {s for n in one for s in self.seen[n]} & {s for n in two for s in self.seen[n]})
        # With no document recorded, a link still came from one that mentions both ends.
        found, left = defaultdict(list), []
        for source in sources or shared or [None]:
            a, b = at(one, source), at(two, source)
            if len(a) == len(b) == 1:
                found[a[0], b[0]].append(source)
            else:
                left.append((source, a, b))
        if len(found) == 1 and not (shared and left):
            [pair] = found
            found[pair] += [source for source, _, _ in left]
            left = []
        if left or (shared and len(found) > 1):
            every = [*left, *((None, [a], [b]) for a, b in found)]
            return None, [end for end, side in ((one, 1), (two, 2)) if len({id(e) for x in every for e in x[side]}) > 1]
        return [(a, b, tuple(found[a, b]) if sources else ()) for a, b in found], None

    # What to show.

    def plan(self):
        """{"clear": fixes that are ready, "waiting": those that need an answer first, "cannot": those the graph doesn't
        hold enough for, "left": those you chose to leave}. Asks no judge and changes nothing."""
        decided = self.memory.fixes()
        work, stuck = self._work()
        at = defaultdict(list)
        for joint in work.joints.values():
            for node in {n for end in joint.ends for n in end}:
                at[node].append(joint)
        said_by = {r["into_identity"]: r["why"] or "You said they are the same." for r in self.memory.asked()
                   if r["joined"] and not r["undone"]}
        out = {"clear": [], "waiting": [], "cannot": [], "left": []}
        for node, groups in self._groups.items():
            if len(groups) > 1:
                left = decided.get(("split", node, "")) == LEFT
                where = "left" if left else "cannot" if node in stuck else "clear"
                into = [work.of(node, self._held[node][g[0]][0]["source"]).name for g in groups]
                item = self._item("split", node, self.names[node], [[m for i in g for m in self._held[node][i]] for g in groups],
                                  [] if where != "clear" else into,
                                  stuck.get(node) or f"Its documents mean {len(groups)} different things by this name.")
                item["approved"] = where == "clear" and all(("split", node, _part(g)) in decided for g in groups[1:])
                item["moves"] = 0 if where != "clear" else self._moves(work, node, at[node])
                out[where].append(item)
            for group in groups:
                if len(group) > 1:
                    out["waiting"].append(self._item(
                        "split", node + AND + group[0], self.names[node], [self._held[node][i] for i in group], [],
                        "The check wasn't sure if these are the same thing. They stay together, marked as unconfirmed, until "
                        "you answer."))
        for identity, nodes in self._several.items():
            sides = [self._held[n][identity] for n in nodes]
            left = decided.get(("join", identity, "")) == LEFT
            blocked = [n for n in nodes if n in stuck]
            unsure = [n for n in nodes if (n, identity) in self._doubted]
            kept = [n for n in nodes if decided.get(("split", n, "")) == LEFT and len(self._groups[n]) > 1]
            where = "left" if left else "cannot" if blocked or kept else "waiting" if unsure else "clear"
            why = ("" if left or where == "clear" else
                   stuck[blocked[0]] if blocked else
                   f"{self.names[kept[0]]!r} also holds something else, and you chose to leave it whole." if kept else
                   f"{self.names[unsure[0]]!r} may hold something else too, so that question comes first.")
            item = self._item("join", identity, identity, sides, [identity] if where == "clear" else [],
                              why or said_by.get(identity, "They are one thing."))
            item["from"] = sorted((self.names[n] for n in nodes), key=lambda name: name != identity)  # the name it keeps, first
            item["approved"] = where == "clear" and all(("join", identity, n) in decided for n in nodes)
            item["moves"] = 0 if where != "clear" else sum(
                len(at[n]) for n in nodes if n != self._entry(work, identity, nodes).node)
            out[where].append(item)
        by_identity = defaultdict(list)
        for m in self.mentions.values():
            by_identity[m["identity"]].append(m)
        for one, two in doubts_about_names(self.memory, list(self.mentions.values())):
            sides = [by_identity[i] for i in (one, two)]
            out["waiting"].append(self._item("join", one + AND + two, " or ".join(dict.fromkeys(s[0]["name"] for s in sides)),
                                             sides, [], "These may be one thing. They stay apart until you answer."))
        for items in out.values():
            items.sort(key=lambda x: (-x.get("moves", 0), -sum(s["files"] for s in x["says"]), x["name"], x["id"]))
        return out

    def _entry(self, work, identity, nodes):
        return work.of(nodes[0], self._held[nodes[0]][identity][0]["source"])

    @staticmethod
    def _moves(work, node, joints):
        main = work.main[node]
        return sum(any(node in end and any(goes[side] not in (main, None) for goes in work.goes[j.id])
                       for side, end in enumerate(j.ends)) for j in joints)

    def _item(self, kind, about, name, sides, into, why):
        return {"id": _short(kind, about), "kind": kind, "about": about, "name": name,
                "says": [self._says(side) for side in sides], "into": into, "why": why, "approved": False, "moves": 0}

    @staticmethod
    def _says(mentions):
        quoted = [(shorten(m["source"]), *_quote(m["name"], m["definition"], m["passage"])) for m in mentions[:5]]
        file, quote, _, named = max(quoted, key=lambda q: q[3])
        return {"file": file, "quote": quote, "named": named, "files": len({m["source"] for m in mentions})}

    # What a person decides.

    def leave(self, id):
        """Leave this one as it is in the original. `make` again to undo it in the copy."""
        item = self._find(id, "clear", "cannot", "left")
        self.memory.save_fixes(LEFT, [(item["kind"], item["about"], "")])
        self._let_go()
        self.memory.log("fix left", id=id, kind=item["kind"], name=item["name"])

    def put_back(self, id):
        """Take back `leave`."""
        item = self._find(id, "left")
        self.memory.save_fixes(None, [(item["kind"], item["about"], "")])
        self._let_go()
        self.memory.log("fix put back", id=id, kind=item["kind"], name=item["name"])

    def _find(self, id, *places):
        plan = self.plan()
        found = next((x for place in places for x in plan[place] if x["id"] == id), None)
        if found is None:
            raise FixError(f"There is no fix called {id!r} here." + (
                " It waits for an answer, so it isn't made yet." if any(x["id"] == id for x in plan["waiting"]) else ""))
        return found

    def agree(self):
        """Say yes to every clear fix there is now. `make` does this too."""
        self.memory.save_fixes(YES, self._keys(self.plan()["clear"]))
        self._let_go()

    # The copy.

    @property
    def copier(self):
        from .connectors.copies import copier

        return copier(self.store, self._copy)

    def make(self, approve=True):
        """Make the corrected copy again from the original, and return what was done.

        approve  True says yes to every clear fix there is now, and it is remembered. False makes only the ones that
                 already have a yes, for keeping a copy up to date when nobody is there.
        """
        copier = self.copier
        copier.ready()
        if approve:
            self.agree()
        work = self.approved()
        if not work.changed and not copier.exists():
            raise FixError("There is nothing to fix yet, so no copy was made.")
        self._describe(work)
        try:
            store = copier.make(work, self)
            self._same_as_planned(work, store)
        except Exception:
            copier.remove()
            raise
        copier.finish(work, store)
        self.last = copier
        plan = self.plan()
        done = {"copy": copier.where, "mapping": copier.mapping, "split": sum(x["kind"] == "split" and x["approved"] for x in plan["clear"]),
                "joined": sum(x["kind"] == "join" and x["approved"] for x in plan["clear"]),
                "things": len(work.entries), "things_before": len(self.seen), "new": sum(not x["approved"] for x in plan["clear"]),
                "waiting": len(plan["waiting"]), "cannot": len(plan["cannot"]), "notes": copier.notes(work)}
        if held := self._held_copy():
            done.update(split=held["split"], joined=held["joined"])
        self._remember(work, **{k: done[k] for k in ("split", "joined", "things")})
        done["id"] = self.memory.copy_now()["id"]
        self.memory.log("fixed", **{k: done[k] for k in ("copy", "split", "joined", "things")})
        return done

    def approved(self):
        """The work for the fixes that have a yes, or for the earlier copy that someone went back to."""
        if held := self._held_copy():
            return self._again(held["kept"])
        return self._work({key for key, choice in self.memory.fixes().items() if choice == YES})[0]

    def remove(self):
        """Delete the corrected copy. Your yes to each fix is taken back too. `go_back` makes the copy again."""
        copier = self.copier
        if not copier.exists():
            raise FixError("There is no corrected copy to remove.")
        copier.remove()
        self.memory.save_fixes(None, [key for key, choice in self.memory.fixes().items() if choice == YES])
        self.memory.use_copy(None, self.memory.copy_now()["id"])
        self.memory.log("copy removed", copy=copier.where)

    def new_names(self):
        """{(entry, document): its name in the copy}, for a tool that has to build again to be fixed."""
        work = self.approved()
        return {(self.names[node], source): work.of(node, source).name for node, sources in self.seen.items() for source in sources}

    def built(self, copy):
        """Remember a copy that a tool built itself, following `new_names`."""
        work, plan = self.approved(), self.plan()["clear"]
        counts = {kind: sum(x["approved"] and x["kind"] == key for x in plan) for kind, key in (("split", "split"), ("joined", "join"))}
        self._remember(work, **counts, things=len(work.entries))
        self.memory.log("fixed", copy=copy, **counts, things=len(work.entries))

    def _keys(self, items):
        for x in items:
            if x["kind"] == "split":
                yield from (("split", x["about"], _part(g)) for g in self._groups[x["about"]][1:])
            else:
                yield from (("join", x["about"], node) for node in self._several[x["about"]])

    def _describe(self, work):
        """A label for each entry, and the documents' own words where the old description mixed several things."""
        for e in work.entries:
            found = [m for node, sources in e.holds.items() for s in sources if (m := self.mentions.get((node, s)))]
            checked = [CheckedThing(None, m["identity"], *(lambda c: (c.label, c.why, c.definition))(self.checker.recall(m)))
                       for m in found]
            parts = defaultdict(list)
            for m in found:
                parts[m["identity"]].append(m["source"])
            e.parts = dict(parts)
            e.label = (Label(UNCONFIRMED, f"Its sources may mean {len(parts)} different things.") if len(parts) > 1 else
                       combine(checked) if checked else Label(NOT_CHECKED, "It hasn't been checked yet."))
            was = [self.names[n] for n in e.holds]
            if e.split:
                e.label = Label(e.label.label, f"Split from {self.names[e.origin]!r}. {e.label.why}")
                e.about = " ".join(dict.fromkeys(m["definition"] for m in found if appears(m["name"], m["definition"])))[:2000]
            if len(e.holds) > 1:
                e.label = Label(e.label.label, f"Joined from {', '.join(map(repr, was))}. {e.label.why}")

    def _same_as_planned(self, work, store):
        """Read the copy back. Every passage and link must be on the thing it was planned for, and none may be lost."""
        facts, _, items = store.read()
        want = {(work.of(t.key, t.source).name, t.source, t.text) for t in self.items}
        have = {(t.name, t.source, t.text) for t in items}
        # Links are compared by their words and the names at their ends.
        links = Counter()
        for id, f in {f.id: f for f in self.facts}.items():
            for a, b, _ in work.goes.get(id) or [(None, None, ())]:
                if not (a and work.folds(work.joints[id], a, b)):
                    links[a.name if a else self.names.get(f.thing, f.thing), f.link,
                          b.name if b else self.names.get(f.other, f.other)] += 1
        names = {t.key: t.name for t in items}   # some graphs give the id at each end of a link, and some the name
        copied = Counter((names.get(f.thing, f.thing), f.link, names.get(f.other, f.other))
                         for f in {f.id: f for f in facts}.values())
        if want != have or links != copied:
            lost, extra = want - have, have - want
            raise FixError(f"The copy didn't come out as planned, so it was removed: {len(lost)} passages missing, {len(extra)} "
                           f"unexpected, {sum((links - copied).values())} links missing, {sum((copied - links).values())} "
                           "unexpected. Your graph hasn't been changed.")


def _part(group):
    return AND.join(sorted(group))


def _short(kind, about):
    return hashlib.sha256(f"{kind}|{about}".encode()).hexdigest()[:6]
