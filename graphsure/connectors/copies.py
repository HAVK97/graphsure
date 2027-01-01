"""Makes the corrected copy that `Fixes.make` plans. The original is only read.

    FalkorDB            a second graph beside it, called NAME_fixed
    Neo4j, Memgraph     an empty database that you name in a [copy] section of the mapping file, such as
                        url = "neo4j://localhost:7688". It uses the original's user and password unless you give others
    Postgres, MySQL,    three new tables in the same database: graphsure_things, graphsure_mentions and
    SQLite              graphsure_links. Your own tables have any shape, so they can't be copied like for like
    Files               a second folder beside it, called NAME-fixed, with the same files

LightRAG and GraphRAG write descriptions and search vectors from everything a thing was joined from, so moving rows
isn't enough. They build again without paying to read the documents again: see `fixed_copy` in lightrag.py and graphrag.py.

A copy carries a mark that says it is ours. Nothing without that mark is ever written over or deleted.
"""

import hashlib
import json
import re
import shutil
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ..fixes import FixError
from ..formats import NOT_CHECKED, Label
from .cypher import Cypher, FalkorDB, Neptune
from .files import LABELS, Files, _table
from .mapping import WHERE, connect
from .sql import Sql
from .stores import _ids

MARK = "GraphsureCopy"
ID_NAMES = ("id", "uuid", "key")                                # what tools call a property that must be its own
ABOUT = ("description", "summary", "about", "definition")       # and one where an AI described the thing
REBUILD = {
    "lightrag": "LightRAG writes its descriptions and search vectors from everything a thing was joined from, so this "
                "graph is fixed by building a second one, using what LightRAG's AI already read",
    "graphrag": "GraphRAG writes its descriptions and community reports from everything a thing was joined from, so this "
                "graph is fixed by building a second one, using what GraphRAG's AI already read"}


def rebuilds(store):
    """The tool that has to build again for this graph to be fixed, or None."""
    where = " ".join(str(v) for v in store.sections["things"].values())
    if "kv_store_entity_chunks" in where or "lightrag_entity_chunks" in where:
        return "lightrag"
    return "graphrag" if "entities.parquet" in where and "text_unit_ids" in where else None


def copier(store, copy=None):
    if tool := rebuilds(store):
        raise FixError(f"{REBUILD[tool]}. Say yes to the fixes with `graphsure fix`, then use `fixed_copy` from "
                       f"graphsure.connectors.{tool}.")
    if isinstance(store, FalkorDB):
        return FalkorCopy(store)
    if isinstance(store, Neptune):
        raise FixError("A corrected copy of an Amazon Neptune graph isn't possible yet, because it was never tried.")
    if isinstance(store, Cypher):
        return BoltCopy(store, copy)
    if isinstance(store, Sql):
        return SqlCopy(store)
    if isinstance(store, Files):
        return FilesCopy(store)
    raise FixError("This kind of store can't make a corrected copy.")


class Copier:
    where = ""       # for people to read
    mapping = None   # how to open the copy with `connect`

    def __init__(self, store):
        self.store = store
        self.old_vectors = 0

    def ready(self):
        """Raise a FixError if a copy can't be made here, before anything is done."""

    def finish(self, work, store):
        """Label the copy, and save how to open it beside the original's mapping file."""
        report = _Labels(work, self.id_of, store.read()[0])
        store.write_labels(report)
        self._save_mapping()

    def _save_mapping(self):
        file = getattr(self.store, "file", None)
        if file and self.mapping:
            path = Path(file).with_suffix(".fixed.toml")
            path.write_text(f"# The corrected copy of the graph in {Path(file).name}. Made by `graphsure fix`, which writes "
                            "this file again each time.\n" + _toml(self.mapping), encoding="utf-8")
            self.saved = str(path)

    def notes(self, work):
        return []

    def id_of(self, entry):
        raise NotImplementedError


class _Labels:
    """The labels of a copy, in the shape that `write_labels` takes."""

    def __init__(self, work, id_of, facts):
        self.things = {str(id_of(e)): (e.label, e.parts) for e in work.entries}
        self.links = {f.id: Label(NOT_CHECKED, "Links aren't checked yet, only merges.") for f in facts}
        self.same_things = {}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(old, name):
    """An id for a new entry, of the same kind as the one it was split from, and the same each time."""
    seen = hashlib.sha256(f"{old}|{name}".encode()).hexdigest()
    if isinstance(old, bool) or not isinstance(old, (int, str)):
        return None
    if isinstance(old, int):
        return int(seen[:12], 16)
    try:
        return str(uuid.uuid5(uuid.UUID(old), name))
    except ValueError:
        return f"{old}-{seen[:8]}"


def _relist(listed, keep, separator):
    """The same list of passage ids with only some of them left, written the way it was."""
    if isinstance(listed, str):
        if separator:
            return separator.join(keep)
        return json.dumps(keep, ensure_ascii=False) if listed.lstrip().startswith("[") else (keep[0] if keep else "")
    return [x for x in listed if str(x) in set(keep)] + [k for k in keep if k not in {str(x) for x in listed}]


def _toml(mapping):
    def line(key, value):
        return f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
    plain = {k: v for k, v in mapping.items() if not isinstance(v, dict)}
    return "".join(line(k, v) for k, v in plain.items()) + "".join(
        f"\n[{name}]\n" + "".join(line(k, v) for k, v in section.items())
        for name, section in mapping.items() if isinstance(section, dict))


# Cypher databases

class CypherCopy(Copier):
    def ready(self):
        things = self.store.sections["things"]
        if "match" not in things or not re.fullmatch(r"thing\.\w+", things["name"]):
            raise FixError("To make a copy, [things] needs a match and a name that is one property, such as name = \"thing.name\".")
        for name, main in (("things", "thing"), ("links", "link")):
            listed = self.store.sections.get(name, {}).get("texts")
            if listed and not re.fullmatch(rf"{main}\.\w+", listed):
                raise FixError(f"To make a copy, texts in [{name}] must be one property, such as texts = \"{main}.passages\".")

    def _marked(self, store):
        return bool(store._rows(f"MATCH (m) WHERE '{MARK}' IN labels(m) RETURN count(m)")[0][0])

    def _mark(self, store):
        store._write(f"UNWIND $rows AS row CREATE (m:{MARK}) SET m = row", [{"of": self.store.address, "made": _now()}])

    def _write(self, query, rows, size=500):
        out = []
        for start in range(0, len(rows), size):
            out += self.target._write(query, rows[start:start + size]) or []
        return out

    def id_of(self, entry):
        return self.new[id(entry)] if id(entry) in self.new else self.nodes(entry.node)

    def _fix(self, work, fixes):
        """Make the changes in a copy that is still like the original."""
        s, t = self.store, self.target
        I, props = s.ID, {}
        self.new = {}
        things = s.sections["things"]
        name = things["name"].split(".")[1]
        changed = work.changed
        involved = sorted({n for e in changed for n in (*e.holds, e.origin)})
        for start in range(0, len(involved), 500):
            some = json.dumps([s._id(n) for n in involved[start:start + 500]])
            for id_, labels, held in s._rows(f"MATCH (n) WHERE {I}(n) IN {some} RETURN {I}(n), labels(n), properties(n)"):
                props[str(id_)] = labels, dict(held)
        own = [*ID_NAMES, *self._unique()]
        lists = self._lists(involved, "things")
        ids = {}   # entry -> {property: its value}, for the ids that links repeat

        make, rename = defaultdict(list), []
        for e in changed:
            labels, held = props[e.origin]
            to = {name: e.name}
            mine = {k: held[k] for k in own if k in held and k != name}
            if e.node is None:
                mine = {k: new for k, v in mine.items() if (new := _new_id(v, e.name)) is not None}
                to |= mine
            ids[id(e)] = mine
            if e.split:
                to |= {k: e.about for k in ABOUT if isinstance(held.get(k), str)}
                self.old_vectors += any(isinstance(v, (list, tuple)) and len(v) > 50 and isinstance(v[0], float) for v in held.values())
            if lists:
                prop, separator, listed, source_of = lists
                keep = [i for n, sources in e.holds.items() for i in _ids(listed.get(n), separator, "things")
                        if source_of.get(i) in sources or source_of.get(i) is None]
                to[prop] = _relist(next((x for n in e.holds if (x := listed.get(n)) is not None), []), list(dict.fromkeys(keep)), separator)
            if e.node is None:
                make[tuple(labels)].append((e, {"o": self.nodes(e.origin), "set": to}))
            else:
                rename.append({"n": self.nodes(e.node), "set": to})
        for labels, found in make.items():
            marked = "".join(f":`{x}`" for x in labels)
            made = self._write(f"UNWIND $rows AS row MATCH (o) WHERE {I}(o) = row.o CREATE (n{marked}) "
                               f"SET n = {self.SAME.format('o')} SET n += row.set RETURN row.k, {I}(n)",
                               [{**row, "k": k} for k, (_, row) in enumerate(found)])
            for k, new in made:
                self.new[id(found[k][0])] = new
        self._write(f"UNWIND $rows AS row MATCH (n) WHERE {I}(n) = row.n SET n += row.set", rename)
        self._move(work, props, ids, own)
        gone = [{"n": self.nodes(n)} for n in work.main if work.main[n].node != n]
        self._write(f"UNWIND $rows AS row MATCH (n) WHERE {I}(n) = row.n DETACH DELETE n", gone)

    def _move(self, work, props, ids, own):
        """Put each relationship on the entries it was planned for."""
        s, I = self.store, self.store.ID
        order = sorted(work.joints.values(), key=lambda j: not self._stays(work, j))
        moving = [j for j in order if not self._stays(work, j)]
        held = {}
        for start in range(0, len(moving), 500):
            rows = json.dumps([[s._id(j.at[0]), s._id(j.id)] for j in moving[start:start + 500]])
            for id_, found in s._rows(f"UNWIND {rows} AS row MATCH (a)-[r]->() WHERE {I}(a) = row[0] AND {I}(r) = row[1] "
                                      f"RETURN {I}(r), properties(r)"):
                held[str(id_)] = dict(found)
        lists = self._lists([j.id for j in moving], "links")
        make, drop, there = defaultdict(list), [], set()
        for j in order:
            stays = self._stays(work, j)
            for number, (a, b, sources) in enumerate(work.goes[j.id]):
                ends = [self.id_of(e) if e else self.nodes(x) for e, x in zip((a, b), j.at)]
                same = (*ends, j.what)
                twice = j.bare and None in (a, b) and same in there
                there.add(same)
                if stays or twice or work.folds(j, a, b):
                    continue
                to, had = {}, held[j.id]
                for e, node in zip((a, b), j.ends):
                    if e and node and node[0] in props:
                        old = {str(props[node[0]][1].get(k)): v for k, v in ids[id(e)].items() if props[node[0]][1].get(k)}
                        to |= {k: old[v] for k, v in had.items() if isinstance(v, str) and v in old}
                if number:
                    to |= {k: new for k in own if k in had and (new := _new_id(had[k], str(number))) is not None}
                if lists and sources and lists[2].get(j.id) is not None:
                    prop, separator, listed, source_of = lists
                    keep = [i for i in _ids(listed[j.id], separator, "links") if source_of.get(i) in sources]
                    to[prop] = _relist(listed[j.id], keep, separator)
                make[j.what].append({"s": self.nodes(j.at[0]), "r": self.links(j.id), "a": ends[0], "b": ends[1], "set": to})
            if not stays:
                drop.append({"s": self.nodes(j.at[0]), "r": self.links(j.id)})
        for what, rows in make.items():
            self._write(f"UNWIND $rows AS row MATCH (o)-[r]->() WHERE {I}(o) = row.s AND {I}(r) = row.r "
                        f"MATCH (a) WHERE {I}(a) = row.a MATCH (b) WHERE {I}(b) = row.b "
                        f"CREATE (a)-[n:`{what}`]->(b) SET n = {self.SAME.format('r')} SET n += row.set", rows)
        self._write(f"UNWIND $rows AS row MATCH (o)-[r]->() WHERE {I}(o) = row.s AND {I}(r) = row.r DELETE r", drop)

    @staticmethod
    def _stays(work, joint):
        goes = work.goes[joint.id]
        return len(goes) == 1 and all(e is None or e.node == x for e, x in zip(goes[0], joint.at)) and not work.folds(
            joint, *goes[0][:2])

    def _lists(self, wanted, section):
        """(property, separator, {id: its list of passages}, {passage: its document}) if this section works that way."""
        s, spec = self.store, self.store.sections.get(section, {})
        if "texts" not in spec:
            return None
        documents = {str(id): (name, text) for id, name, text in s._section("documents")}
        source_of = {str(id): s._source_of(source, documents) for id, source, _ in s._section("texts")}
        some = set(wanted)
        return (spec["texts"].split(".")[1], spec.get("separator"),
                {str(row[0]): row[-1] for row in s._section(section) if str(row[0]) in some}, source_of)

    def _unique(self):
        return []

    def notes(self, work):
        return [f"{self.old_vectors} of the split things still have the search vector of the mixed-up entry. They can be found as "
                "before. Have your graph tool make new vectors to find them better."] if self.old_vectors else []


class FalkorCopy(CypherCopy):
    SAME = "properties({})"

    def __init__(self, store):
        super().__init__(store)
        self.name = f"{store._graph.name}_fixed"
        self.where = f"FalkorDB graph {self.name}"
        given = store.mapping if isinstance(store.mapping, dict) else None
        if given:
            self.mapping = {**{k: v for k, v in given.items() if k not in ("check", "copy")}, "graph": self.name}

    def _open(self):
        other = object.__new__(FalkorDB)
        other.__dict__.update(self.store.__dict__)
        other._graph = self.store._client.select_graph(self.name)
        other.address = self.where
        return other

    def exists(self):
        if self.name not in self.store._client.list_graphs():
            return False
        if not self._marked(self._open()):
            raise FixError(f"There is already a graph called {self.name}, and graphsure didn't make it. Rename or remove it first.")
        return True

    def nodes(self, id):
        return int(id)

    links = nodes

    def ready(self):
        super().ready()
        self.exists()

    def make(self, work, fixes):
        self.remove()
        self.store._graph.copy(self.name)
        self.target = self._open()
        self._mark(self.target)
        self._fix(work, fixes)
        return self.target

    def remove(self):
        if self.name in self.store._client.list_graphs() and self.exists():
            self._open()._graph.delete()


class BoltCopy(CypherCopy):
    """Neo4j's free edition and Memgraph hold one database each, so the copy goes to one that you name."""

    SAME = "row.all"
    KEY, LABEL = "graphsure_was", "GraphsureCopying"

    def __init__(self, store, copy):
        super().__init__(store)
        given = store.mapping if isinstance(store.mapping, dict) else {}
        self.target = copy
        if given.get("copy"):
            kept = {k: v for k, v in given.items() if k not in ("check", "copy")}
            self.mapping = {**kept, **given["copy"]}
            if copy is None:
                self.target = connect(self.mapping)
        self.where = self.target.address if self.target else ""

    def ready(self):
        super().ready()
        if self.target is None:
            raise FixError(
                "Say where the corrected copy should go. Start an empty database, then add its address to the mapping file:\n\n"
                "[copy]\nurl = \"neo4j://localhost:7688\"\n\nIt uses the same user and password unless you add those too. On a "
                "server with several databases, database = \"fixed\" is enough.")
        self.exists()

    def exists(self):
        if self.target is None:
            return False
        if self._marked(self.target):
            if self._marked(self.store):
                raise FixError("This graph is itself a corrected copy, so it can't be fixed again. Use the original's mapping file.")
            return True
        if self.target._rows("MATCH (n) RETURN count(n)")[0][0]:
            raise FixError(f"The database at {self.where} isn't empty, and graphsure didn't fill it. Nothing was changed. "
                           "[copy] must name an empty database.")
        return False

    def nodes(self, id):
        return self._nodes[id]

    def links(self, id):
        return self._links[id]

    def make(self, work, fixes):
        self.remove()
        s, t, I = self.store, self.target, self.store.ID
        self._mark(t)
        neo4j = I == "elementId"
        t._change(f"CREATE INDEX graphsure_copying IF NOT EXISTS FOR (n:{self.LABEL}) ON (n.{self.KEY})" if neo4j else
                  f"CREATE INDEX ON :{self.LABEL}({self.KEY})")
        found = defaultdict(list)
        for id, labels, held in s._rows(f"MATCH (n) RETURN {I}(n), labels(n), properties(n)"):
            found[tuple(labels)].append({"k": str(id), "p": {**held, self.KEY: str(id)}})
        self._nodes = {}
        for labels, rows in found.items():
            marked = "".join(f":`{x}`" for x in (*labels, self.LABEL))
            for k, new in self._write(f"UNWIND $rows AS row CREATE (n{marked}) SET n = row.p RETURN row.k, {I}(n)", rows, 1000):
                self._nodes[k] = new
        if neo4j:
            t._change("CALL db.awaitIndexes(300)")
        found, self._links = defaultdict(list), {}
        for id, what, a, b, held in s._rows(f"MATCH (a)-[r]->(b) RETURN {I}(r), type(r), {I}(a), {I}(b), properties(r)"):
            found[what].append({"k": str(id), "a": str(a), "b": str(b), "p": dict(held)})
        for what, rows in found.items():
            for k, new in self._write(
                    f"UNWIND $rows AS row MATCH (a:{self.LABEL} {{{self.KEY}: row.a}}) MATCH (b:{self.LABEL} {{{self.KEY}: row.b}}) "
                    f"CREATE (a)-[r:`{what}`]->(b) SET r = row.p RETURN row.k, {I}(r)", rows, 1000):
                self._links[k] = new
        t._write(f"MATCH (n:{self.LABEL}) REMOVE n:{self.LABEL} REMOVE n.{self.KEY}")
        t._change("DROP INDEX graphsure_copying IF EXISTS" if neo4j else f"DROP INDEX ON :{self.LABEL}({self.KEY})")
        self._fix(work, fixes)
        if neo4j:
            self._indexes()
        return t

    def _write(self, query, rows, size=500):
        if self.SAME in query:   # everything is sent, because a rule that ids are unique is checked as soon as one is made
            query = query.replace(f"SET n = {self.SAME} SET n += row.set", "SET n = row.set")
            rows = [{**row, "set": {**self._all(row), **row["set"]}} for row in rows]
        return super()._write(query, rows, size)

    def _all(self, row):
        t, I = self.target, self.store.ID
        if "o" in row:
            return dict(t._rows(f"MATCH (n) WHERE {I}(n) = {json.dumps(row['o'])} RETURN properties(n)")[0][0])
        return dict(t._rows(f"MATCH (a)-[r]->() WHERE {I}(a) = {json.dumps(row['s'])} AND {I}(r) = {json.dumps(row['r'])} "
                            "RETURN properties(r)")[0][0])

    def _unique(self):
        if self.store.ID != "elementId":
            return []
        return sorted({p for props, kind in self.store._rows("SHOW CONSTRAINTS YIELD properties, type RETURN properties, type")
                       if "UNIQUE" in kind or "KEY" in kind for p in props})

    def _indexes(self):
        """The same constraints and indexes as the original, or its tools won't find things by search."""
        made = []
        for what in ("CONSTRAINTS", "INDEXES"):
            more = ", owningConstraint" if what == "INDEXES" else ""
            for name, statement, *owner in self.store._rows(f"SHOW {what} YIELD name, createStatement{more} "
                                                            f"RETURN name, createStatement{more}"):
                if any(owner) or not statement or " LOOKUP " in statement:
                    continue
                self.target._change(statement)
                made.append(name)
        return made

    def remove(self):
        if not self.exists():
            return
        t = self.target
        if t.ID == "elementId":
            for what in ("CONSTRAINT", "INDEX"):
                for (name, *kind) in t._rows(f"SHOW {what} YIELD name, type RETURN name, type"):
                    if kind != ["LOOKUP"]:
                        t._change(f"DROP {what} `{name}` IF EXISTS")
        # The mark goes last, so a removal that is interrupted can be finished.
        while t._write(f"MATCH (n) WHERE NOT n:{MARK} WITH n LIMIT 5000 DETACH DELETE n RETURN count(n)")[0][0]:
            pass
        t._write(f"MATCH (n:{MARK}) DELETE n")

    def notes(self, work):
        return super().notes(work) + ([] if self.store.ID == "elementId" else [
            "Indexes aren't copied from Memgraph. Make them again in the copy if your program needs them."])


# SQL databases

class SqlCopy(Copier):
    TABLES = {
        "graphsure_things": "id varchar(200) NOT NULL PRIMARY KEY, name text NOT NULL, type text, was text, label text, why text",
        "graphsure_mentions": "thing varchar(200) NOT NULL, source text NOT NULL, passage {long} NOT NULL",
        "graphsure_links": "id varchar(200) NOT NULL PRIMARY KEY, thing varchar(200), thing_name text, link text, "
                             "other varchar(200), other_name text, source text, passage {long}, was varchar(200)"}
    SECTIONS = {
        "things": {"from": "graphsure_things t JOIN graphsure_mentions m ON m.thing = t.id", "id": "t.id", "name": "t.name",
                   "type": "t.type", "source": "m.source", "text": "m.passage"},
        "links": {"from": "graphsure_links l", "id": "l.id", "thing": "coalesce(l.thing, l.thing_name)", "link": "l.link",
                  "other": "coalesce(l.other, l.other_name)", "source": "l.source", "text": "l.passage"}}

    def __init__(self, store):
        super().__init__(store)
        self.where = f"tables {', '.join(self.TABLES)} in {store.address or 'the same database'}"
        if isinstance(store.mapping, dict):
            kept = {k: v for k, v in store.mapping.items() if k not in ("check", "copy", "layout", "things", "links", "texts", "documents")}
            self.mapping = {**kept, **self.SECTIONS}

    def exists(self):
        try:
            self.store._rows("SELECT count(*) FROM graphsure_things")
            return True
        except Exception as error:
            if isinstance(error, self.store._refusals() or Exception):
                return False
            raise

    def id_of(self, entry):
        id = str(entry.node) if entry.node is not None else _new_id(str(entry.origin), entry.name)
        return id if len(id) <= 200 else hashlib.sha256(id.encode()).hexdigest()

    def make(self, work, fixes):
        ids = {id(e): self.id_of(e) for e in work.entries}
        if len(set(ids.values())) < len(ids):
            raise FixError("Two things in the graph have ids that are the same in their first letters, so no copy was made.")
        names = fixes.names
        things = [(ids[id(e)], e.name, fixes.kinds[e.origin], ", ".join(names[n] for n in e.holds) if e in work.changed else None,
                   e.label.label, e.label.why) for e in work.entries]
        mentions = [(ids[id(work.of(t.key, t.source))], t.source, t.text) for t in fixes.items]
        links, facts = [], {f.id: f for f in fixes.facts}
        for joint in self.store.joints(sorted(fixes.seen), fixes.items):
            work.joints.setdefault(joint.id, joint)
        for link, f in facts.items():
            joint = work.joints.get(link)
            whole = [work.main[end[0]] if len(end) == 1 else None for end in joint.ends] if joint else [None, None]
            for number, (a, b, sources) in enumerate(work.goes.get(link) or [(*whole, ())]):
                if joint and work.folds(joint, a, b):
                    continue
                came = f.source if f.source in sources or not sources else sources[0]
                text = f.text if came == f.source else ""
                links.append((f"{link}-{number + 1}" if number else link, ids[id(a)] if a else None, a.name if a else f.thing, f.link,
                              ids[id(b)] if b else None, b.name if b else f.other, came or None, text or None, link))
        long = "longtext" if type(self.store).__name__ == "MySQL" else "text"
        with self.store._open(write=True) as db:
            cursor = db.cursor()
            for table, columns in self.TABLES.items():
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
                cursor.execute(f"CREATE TABLE {table} ({columns.format(long=long)})")
            for table, rows in zip(self.TABLES, (things, mentions, links)):
                if rows:
                    cursor.executemany(f"INSERT INTO {table} VALUES ({', '.join([self.store.MARK] * len(rows[0]))})", rows)
        other = object.__new__(type(self.store))
        other.__dict__.update(self.store.__dict__)
        from .mapping import section
        other.sections = {name: section(name, spec, "sql") for name, spec in self.SECTIONS.items()}
        return other

    def finish(self, work, store):
        self._save_mapping()   # the label is a column of the new table

    def remove(self):
        with self.store._open(write=True) as db:
            for table in self.TABLES:
                db.cursor().execute(f"DROP TABLE IF EXISTS {table}")


# Files

class FilesCopy(Copier):
    MARKER = "graphsure_copy.json"

    def __init__(self, store):
        super().__init__(store)
        self.folder = store.folder.resolve().with_name(store.folder.resolve().name + "-fixed")
        self.where = f"folder {self.folder}"
        if isinstance(store.mapping, dict):
            kept = {k: v for k, v in store.mapping.items() if k not in ("check", "copy")}
            self.mapping = {**kept, "folder": str(kept["folder"]).rstrip("/\\") + "-fixed"}

    def exists(self):
        if not self.folder.exists():
            return False
        if not (self.folder / self.MARKER).is_file():
            raise FixError(f"There is already a folder at {self.folder}, and graphsure didn't make it. Rename or remove it first.")
        return True

    def ready(self):
        self.exists()
        if (self.store.folder / self.MARKER).is_file():
            raise FixError("This graph is itself a corrected copy, so it can't be fixed again. Use the original's mapping file.")

    def remove(self):
        if self.exists():
            shutil.rmtree(self.folder)

    def id_of(self, entry):
        return self.ids[id(entry)]

    def make(self, work, fixes):
        self.remove()
        s = self.store
        shutil.copytree(s.folder, self.folder, ignore=lambda _, names: [n for n in names if n == LABELS])
        (self.folder / self.MARKER).write_text(json.dumps({"of": s.address, "made": _now()}))
        spec = s.sections["things"]
        rows = _table(s.folder / spec["file"])
        documents = {str(id): (name, text) for id, name, text in s._section("documents")}
        self.source_of = {str(id): s._source_of(source, documents) for id, source, _ in s._section("texts")}
        real = {str(r.get(spec["id"])): r.get(spec["id"]) for r in rows}   # ids as the file writes them, such as 7 and not "7"
        by_name = spec["id"] == spec["name"]
        self.ids = {id(e): e.name if by_name else real[e.node] if e.node is not None else _new_id(real[e.origin], e.name)
                    for e in work.entries}
        if len({str(x) for x in self.ids.values()}) < len(self.ids):
            raise FixError("Two entries of the copy would have the same id, so no copy was made.")
        changed = {id(e) for e in work.changed}
        out, whole = [], {}   # whole: one row for each entry, where a row lists its passages
        for row in rows:
            node = str(row.get(spec["id"]))
            if node not in work.main:
                out.append(row)
                continue
            if "texts" in spec:
                listed = _ids(row.get(spec["texts"]), spec.get("separator"), "things")
                go = {}
                for i in listed:
                    e = work.of(node, self.source_of.get(i))
                    go.setdefault(id(e), (e, []))[1].append(i)
                go = list(go.values()) or [(work.main[node], [])]
            else:
                go = [(work.of(node, s._source_of(row.get(spec["source"]), documents)), None)]
            for e, passages in go:
                if id(e) not in changed:
                    out.append(row)
                    continue
                new = {**row, spec["id"]: self.ids[id(e)], spec["name"]: e.name}
                if e.split:
                    new |= {k: e.about for k in ABOUT if isinstance(row.get(k), str) and k not in spec.values()}
                if passages is not None:
                    if id(e) in whole:
                        kept, had = whole[id(e)]
                        had += [i for i in passages if i not in had]
                        kept[spec["texts"]] = _relist(row[spec["texts"]], had, spec.get("separator"))
                        continue
                    new[spec["texts"]] = _relist(row[spec["texts"]], passages, spec.get("separator"))
                    whole[id(e)] = new, list(passages)
                out.append(new)
        _save(s.folder / spec["file"], self.folder / spec["file"], out)
        if "links" in s.sections:
            self._links(work, documents)
        other = Files(self.folder, **s.sections)
        return other

    def _links(self, work, documents):
        s, spec = self.store, self.store.sections["links"]
        rows, out, done = _table(s.folder / spec["file"]), [], defaultdict(set)
        for row in rows:
            link = str(row.get(spec["id"]))
            goes = work.goes.get(link)
            if not goes:
                out.append(row)
                continue
            joint = work.joints[link]
            listed = _ids(row.get(spec["texts"]), spec.get("separator"), "links") if "texts" in spec else None
            mine = s._source_of(row.get(spec["source"]), documents) if "source" in spec else None
            for number, (a, b, sources) in enumerate(goes):
                if work.folds(joint, a, b) or (listed is None and mine and sources and mine not in sources):
                    continue
                new = dict(row)
                for column, e, end in (("thing", a, joint.ends[0]), ("other", b, joint.ends[1])):
                    if e:
                        new[spec[column]] = self.ids[id(e)] if str(row[spec[column]]) in end else e.name
                if number:
                    new[spec["id"]] = _new_id(row[spec["id"]], str(number))
                if listed is not None and sources:
                    new[spec["texts"]] = _relist(row[spec["texts"]], [i for i in listed if self.source_of.get(i) in sources],
                                                 spec.get("separator"))
                out.append(new)
        _save(s.folder / spec["file"], self.folder / spec["file"], out)

    def notes(self, work):
        known = {spec["file"] for spec in self.store.sections.values()} | {self.MARKER, LABELS}
        others = sorted(p.name for p in self.store.folder.iterdir() if p.is_file() and p.name not in known)
        return [f"Copied as they were, so they may still name the old entries: {', '.join(others[:5])}"
                + (f" and {len(others) - 5} more" if len(others) > 5 else "") + "."] if others else []


def _save(was, path, rows):
    """Write rows in the same kind of file, laid out as the original is."""
    import csv

    kind = path.suffix.lower()
    if kind == ".parquet":
        import pyarrow
        import pyarrow.parquet

        pyarrow.parquet.write_table(pyarrow.Table.from_pylist(rows, schema=pyarrow.parquet.read_schema(was)), path)
    elif kind in (".csv", ".tsv"):
        cut = "\t" if kind == ".tsv" else ","
        with open(was, newline="", encoding="utf-8-sig") as file:
            columns = next(csv.reader(file, delimiter=cut))
        with open(path, "w", newline="", encoding="utf-8") as file:
            out = csv.DictWriter(file, columns, delimiter=cut, extrasaction="ignore")
            out.writeheader()
            out.writerows(rows)
    elif kind == ".jsonl":
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    else:
        if isinstance(json.loads(was.read_text("utf-8-sig")), dict):
            rows = {row["key"]: {k: v for k, v in row.items() if k != "key"} for row in rows}
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
