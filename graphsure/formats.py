"""The one format for facts, the one format for things, and the trust labels."""

import hashlib
import html
import re
from collections import defaultdict
from dataclasses import dataclass, field

BACKED = "backed"                  # the source text names it, and no merge behind it is in doubt
UNCONFIRMED = "unconfirmed"        # the check wasn't sure, so use it with care
SOURCE_CHANGED = "source changed"  # the file has been edited since, and this passage is no longer in it
NOT_CHECKED = "not checked"        # nothing has looked at this yet


@dataclass(frozen=True)
class Thing:
    """One thing, as one source document mentions it.

    `node` is what the graph treats as a single thing. Left out, it is the name, because
    graph builders join things that share a name.
    """

    name: str
    source: str
    text: str
    type: str = "thing"
    other_names: tuple = ()
    definition: str = ""
    node: str = ""

    @property
    def key(self):
        return self.node or self.name


@dataclass(frozen=True)
class Fact:
    thing: str
    link: str
    other: str
    source: str = ""
    text: str = ""
    id: str = ""


@dataclass(frozen=True)
class Label:
    label: str
    why: str = ""


@dataclass(frozen=True)
class CheckedThing:
    """A mention and the name it should be saved under. Mentions with one `identity` are one thing."""

    thing: Thing
    identity: str
    label: str
    why: str
    definition: str


@dataclass(frozen=True)
class CheckedFact:
    fact: Fact
    label: str
    why: str


NO_SOURCE = ("It was added with no source text, for example by an AI agent or a data feed, so there is nothing to "
             "check it against.")


@dataclass
class Report:
    things: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    unused_sources: list = field(default_factory=list)
    gone: list = field(default_factory=list)  # mentions an edited source no longer makes
    comparisons: int = 0
    tokens: int = 0
    no_source: dict = field(default_factory=dict)  # node -> name, for what a finished graph holds with no source text

    @property
    def names(self):
        """(name, source) -> the name to save that thing under."""
        return {(c.thing.name, c.thing.source): c.identity for c in self.things}

    @property
    def other_names(self):
        """{name kept: the other names that thing has}"""
        found = defaultdict(set)
        for c in self.things:
            found[c.identity].add(c.thing.name)
        return {identity: sorted(names - {identity}) for identity, names in found.items() if len(names) > 1}

    def same_nodes(self):
        """{name kept: its nodes}, for each thing that a graph already built holds as two or more."""
        found = defaultdict(dict)
        for c in self.things:
            found[c.identity][c.thing.key] = None
        return {identity: list(nodes) for identity, nodes in found.items() if len(nodes) > 1}

    def identities(self):
        """One label for each separate thing."""
        groups = defaultdict(list)
        for c in self.things:
            groups[c.identity].append(c)
        return {identity: combine(checked) for identity, checked in groups.items()}

    def nodes(self):
        """node -> (label, {identity: its sources}), for a graph that is already built.

        A node whose sources mean more than one thing is a merge to doubt. One with no source text has no identities.
        """
        groups = defaultdict(list)
        for c in self.things:
            groups[c.thing.key].append(c)
        out = {}
        for node, checked in groups.items():
            parts = defaultdict(list)
            for c in checked:
                parts[c.identity].append(c.thing.source)
            if len(parts) > 1:
                listed = "; ".join(f"{i}: {', '.join(shorten(s) for s in sources[:3])}"
                                   + (f" and {len(sources) - 3} more" if len(sources) > 3 else "")
                                   for i, sources in enumerate(parts.values(), 1))
                some = " Some weren't compared with all the others, so there may be fewer." if any(
                    NOT_ALL in c.why for c in checked) else ""
                label = Label(UNCONFIRMED, f"Its sources may mean {len(parts)} different things.{some} {listed}")
            else:
                label = combine(checked)
            out[node] = label, dict(parts)
        out.update((node, (Label(NOT_CHECKED, NO_SOURCE), {})) for node in self.no_source if node not in out)
        return out


def combine(checked):
    """One label for several mentions: any doubt shows first, then any backing that still stands."""
    for wanted in (UNCONFIRMED, BACKED, SOURCE_CHANGED, NOT_CHECKED):
        for c in checked:
            if c.label == wanted:
                return Label(c.label, c.why)
    return Label(NOT_CHECKED)


NOT_ALL = "Not compared with everything:"


def not_all(name, things, compared):
    """Said of a mention whose name stands for so many things that it was only compared with some of them."""
    return f"{NOT_ALL} {name!r} stands for {things} separate things, and this was compared with {compared} of them."


def shorten(source):
    """A file's own name, without its folders."""
    return re.split(r"[/\\]", source.rstrip("/\\"))[-1] or source


def squash(text):
    """Text without spaces or control characters, so reading a file twice gives the same result."""
    return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", "", html.unescape(text))


def fingerprint(text):
    return hashlib.sha256(squash(text).encode("utf-8", "replace")).hexdigest()[:16]
