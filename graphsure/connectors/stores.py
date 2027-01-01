"""What every plug shares: read a graph, check it, and label it if asked.

There is one plug for each language: `cypher.py`, `sql.py` and `files.py`. Each only has to answer one
question, "give me the rows of this section", and everything else is here.

    things      id, name, type, source, text       one row for each passage that mentions the thing
    links       id, thing, link, other, source, text       (source and text may be empty)
    texts       id, source, text       only if things or links list the ids of their passages
    documents   id, name, text         optional: a readable name and the full text for each source

Each is a dict, as in a mapping file (see mapping.py), or a query that returns those columns in that order.
A store that kept no source text can't be checked, because there is nothing to compare.
"""

import json
from collections import OrderedDict, defaultdict

from ..formats import Fact, Label, Thing, shorten
from ..questions import fact_counts
from ..screen import ask
from .mapping import COLUMNS, MappingError, columns, layout, section


class StoreReport:
    def __init__(self, report):
        self.things = report.nodes()   # id -> (Label, {identity: sources})
        self.links = {f.fact.id: Label(f.label, f.why) for f in report.facts}
        self.same_things = report.same_nodes()   # {name: ids}, for one thing the graph holds as two or more
        self.unused_sources = report.unused_sources
        self.comparisons, self.tokens = report.comparisons, report.tokens
        self.fact_counts = fact_counts(report)

    @property
    def doubtful_merges(self):
        return {id: found for id, found in self.things.items() if len(found[1]) > 1}


class Store:
    language = None
    mapping = None  # the mapping it was opened with, so that a corrected copy can have one like it
    address = ""    # where it is, for people to read. Never holds a password
    LAYOUT = None   # the layout to use when none is given

    def __init__(self, things=None, links=None, texts=None, documents=None):
        given = {"things": things, "links": links, "texts": texts, "documents": documents}
        if not things:
            if not self.LAYOUT:
                raise MappingError("Say where the things are: fill in [things].")
            given = {**layout(self.LAYOUT), **{name: spec for name, spec in given.items() if spec}}
        self.sections = {name: section(name, spec, self.language) for name, spec in given.items() if spec}
        if "texts" not in self.sections:
            for name, spec in self.sections.items():
                if "texts" in spec:
                    raise MappingError(f"[{name}] lists the ids of its passages, so a [texts] section is needed too, "
                                       "with id, source and text.")
        self.skipped = 0  # rows of the last read that had no name, source or text
        self.no_source = {}  # id -> name, for the things of the last read with no passage at all

    def _fetch(self, name, spec, wanted, limit=None):
        """Rows of one section, with the `wanted` columns in order. Must not be able to change the graph."""
        return self._rows(spec["query"])[:limit]

    def _rows(self, query):
        """Run a query that only reads. A connector of your own that takes whole queries needs no more than this."""
        raise NotImplementedError

    follows = "timed"   # what `mark` can see: "all" changes, only the "counts", or nothing, so read it again when it's "timed"

    def mark(self):
        """Something cheap that is different once the graph has changed, so it needn't be read again to find out."""
        return None

    def _all_things(self):
        """(id, name) of every thing, if [things] finds only the ones that have a passage."""
        return []

    def describe(self):
        """What the graph holds: its kinds of thing and their properties, or its tables and columns."""
        return ""

    def _section(self, name, limit=None):
        spec = self.sections.get(name)
        if not spec:
            return []
        wanted = columns(name, spec)
        one = {}  # equal texts are held once, as every thing in a passage comes with that passage
        rows = [tuple(one.setdefault(value, value) if type(value) is str else value for value in row)
                for row in self._fetch(name, spec, wanted, limit)]
        if rows and "query" in spec and "texts" in self.sections and name in ("things", "links"):
            listing = columns(name, {"texts": ""})  # a query may list passage ids instead of source and text
            wanted = listing if len(rows[0]) == len(listing) else wanted
        if rows and len(rows[0]) != len(wanted):
            raise MappingError(f"[{name}] the query must return {len(wanted)} columns, in this order: "
                               f"{', '.join(wanted)}. It returns {len(rows[0])}.")
        if not rows and name == "things":
            raise MappingError(f"[things] found nothing with {self._said(spec)}.\n{self.describe()}")
        for i, column in enumerate(wanted):
            must = column in ("id", "name", "thing", "other") or name == "things" and column in ("source", "text", "texts")
            if rows and must and name != "documents" and all(row[i] in (None, "") for row in rows):
                raise MappingError(f"[{name}] {column} is empty in every row"
                                   + (f": {spec[column]}" if column in spec else "") + f".\n{self.describe()}")
        return rows

    @staticmethod
    def _said(spec):
        return next(spec[key] for key in ("query", "match", "from", "file") if key in spec)

    def _passages(self, name, rows, texts, separator, every=False):
        """Turn rows that list passage ids into one row for each passage. Links keep only their first, unless `every`."""
        for *row, listed in rows:
            ids = _ids(listed, separator, name)
            found = [texts[i] for i in ids if i in texts]
            if name == "links" and not every:
                yield (*row, *(found[0] if found else (None, None)))
            else:
                for source, text in found or [(None, None)]:
                    yield (*row, source, text)

    def _tables(self, limit=None, every=False):
        """The things, links and documents, with every passage looked up. `every` gives a row for each passage of a link."""
        things, links = self._section("things", limit), self._section("links", limit)
        if "texts" in self.sections:
            texts = {str(id): (source, text) for id, source, text in self._section("texts")}
            for name, rows in (("things", things), ("links", links)):
                spec = self.sections.get(name, {})
                if rows and len(rows[0]) < len(COLUMNS[name]):
                    found = list(self._passages(name, rows, texts, spec.get("separator"), every))
                    if name == "things" and not any(row[-1] for row in found):
                        raise MappingError(f"[things] texts lists ids such as {str(rows[0][-1])[:80]!r}, and none of them "
                                           f"is an id in [texts], such as {next(iter(texts), 'nothing')!r}.")
                    things, links = (found, links) if name == "things" else (things, found)
        documents = {str(id): (name, text) for id, name, text in self._section("documents")}
        return things, links, documents

    @staticmethod
    def _source_of(source, documents):
        """The id, with the document's name after it if there is one: people see the name, and ids stay unique."""
        name = documents.get(str(source), (None,))[0]
        return f"{source}/{shorten(str(name))}" if name and str(name) != str(source) else str(source or "")

    def read(self):
        """The graph in our own format. Only ever reads."""
        rows, link_rows, documents = self._tables()

        def source_of(source):
            return self._source_of(source, documents)

        things, passages = [], defaultdict(OrderedDict)
        self.skipped, bare = 0, {}
        for id, name, kind, source, text in rows:
            if not (name and source and text):
                self.skipped += 1
                if name and id is not None:
                    bare[str(id)] = str(name)
                continue
            source = source_of(source)
            passages[source][text] = None
            things.append(Thing(str(name), source, text, str(kind or "thing"), node=str(id)))
        have = {t.key for t in things}
        bare.update((str(id), str(name)) for id, name in self._all_things() if name)
        self.no_source = {id: name for id, name in bare.items() if id not in have}
        if not things:
            raise MappingError("None of the things have a name, a source and source text, so there is nothing to check.")
        facts = [Fact(str(thing), str(link), str(other), source_of(source), text or "", str(id))
                 for id, thing, link, other, source, text in link_rows]
        sources = {source_of(id): text for id, (_, text) in documents.items() if text}
        for source, texts in passages.items():
            sources.setdefault(source, "\n\n".join(texts))
        for f in facts:
            if f.source:
                sources.setdefault(f.source, f.text)
        return facts, sources, things

    def joints(self, nodes, items):
        """Everything attached to these things, with all the documents it came from: what a fix has to move.

        `items` is the things from `read`. A link that only names its ends may belong to any thing with that name.
        """
        from ..fixes import Joint

        wanted, named, known = set(nodes), defaultdict(dict), set()
        for t in items:
            named[t.name][t.key] = None
            known.add(t.key)
        _, rows, documents = self._tables(every=True)
        links = {}
        for id, thing, link, other, source, _ in rows:
            ends = tuple(((str(x),) if str(x) in known else tuple(named.get(str(x), ()))) for x in (thing, other))
            if wanted.intersection(*ends[:1]) or wanted.intersection(*ends[1:]):
                _, _, sources = links.setdefault(str(id), (ends, str(link), {}))
                if source not in (None, ""):
                    sources[self._source_of(source, documents)] = None
        return [Joint(id, ends, tuple(sources), link) for id, (ends, link, sources) in links.items()]

    def count(self):
        """How much a check would read, without a judge: things, links, sources, and rows that can't be checked."""
        facts, sources, things = self.read()
        return {"things": len({t.key for t in things}), "links": len({f.id for f in facts}), "sources": len(sources),
                "characters": sum(map(len, sources.values())), "skipped": self.skipped}

    def preview(self, rows=3):
        """A few things and links as the mapping reads them, to look at before the first check. Free: no judge."""
        things, links, documents = self._tables(limit=200)
        out = []
        for name, found in (("things", things), ("links", links)):
            wanted = ("id", "name", "type", "source", "text") if name == "things" else (
                "id", "thing", "link", "other", "source", "text")
            if name not in self.sections:
                out.append("links: not mapped. That is fine: only merges are checked for now.")
                continue
            out.append(f"{name}: read the first {len(found)} rows" if found else f"{name}: none found")
            for row in found[:rows]:
                shown = dict(zip(wanted, row))
                named = documents.get(str(shown["source"]), (None,))[0]
                shown["source"] = named or shown["source"]
                out += ["  - " + "\n    ".join(f"{key}: {_brief(value)}" for key, value in shown.items())]
            for i, column in enumerate(wanted):
                empty = sum(row[i] in (None, "") for row in found)
                if empty:
                    out.append(f"  {column} is empty in {empty} of {len(found)}"
                               + (", and those can't be checked" if name == "things" and column != "type" else ""))
        return "\n".join(out)

    def check(self, checker, files=None):
        """Read the graph and check it. `files` is {source: full text} if you have the documents to hand.

        Run it again whenever the graph has changed. Only what is new or edited goes to the judge, and what has
        left the graph is forgotten first, so nothing is compared with a deleted document.
        """
        facts, sources, things = self.read()
        here = {(t.key, t.source) for t in things}
        known = checker.memory.mentions()
        gone = [m for m in known if (m["node"], m["source"]) not in here]
        # A tool that builds everything again may give each thing a new id. The names and documents still tell whose graph it is.
        if known and len(gone) == len(known) and not {(m["name"], m["source"]) for m in known} & {(t.name, t.source) for t in things}:
            raise ValueError(f"Nothing in {checker.memory.path} matches this graph, so it belongs to another one, or "
                             "to a check made before saving. Use a separate memory file for each.")
        checker.forget(gone)
        report = checker.check(facts, {**sources, **(files or {})}, things, ends=False)
        report.no_source = self.no_source
        return StoreReport(report)

    def ask(self, checker, files=None, **options):
        """Open the questions screen for this graph, then check it again. Returns the new report.

        The graph has already joined these things, so an answer changes their label. "The same" clears the doubt,
        and "different" makes it a fix. Two things under two names stay two in the graph, and the new report lists
        them in `same_things`. `graphsure.fixes` makes a corrected copy with all of this put right.
        """
        report = self.check(checker, files)
        ask(checker, report.fact_counts, joined_already=True, **options)
        return self.check(checker, files)

    def write_labels(self, report):
        raise NotImplementedError

    def remove_labels(self):
        raise NotImplementedError


def _ids(listed, separator, name):
    """The ids in a list, a JSON list, or text with a separator."""
    if listed is None:
        return []
    if hasattr(listed, "tolist"):
        listed = listed.tolist()
    if isinstance(listed, (list, tuple)):
        return [str(i) for i in listed]
    listed = str(listed)
    if separator:
        return [i.strip() for i in listed.split(separator) if i.strip()]
    if listed.lstrip().startswith("["):
        try:
            return [str(i) for i in json.loads(listed)]
        except json.JSONDecodeError:
            raise MappingError(f"[{name}] texts has a list that isn't JSON: {listed[:80]!r}. Add separator = \"...\" to "
                               "say what goes between the ids.") from None
    return [listed] if listed else []


def _brief(value):
    text = " ".join(str("" if value is None else value).split())
    return text if len(text) <= 100 else text[:97] + "..."
