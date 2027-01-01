"""The Cypher plug: Neo4j, FalkorDB, Memgraph and Amazon Neptune.

They share one language, so they share one plug. Each class below only says how to connect and where that
tool's Cypher differs. In a mapping, `match` is a pattern, and the rest are expressions on its names:

    [things]
    match = "(thing:Company)-[:SEEN_IN]->(chunk:Chunk)"
    name = "thing.title"
    source = "chunk.file"
    text = "chunk.body"

The things must be called `thing` in the pattern, and the links `link`, because labels are written on those.
"""

import json
import re
from collections import defaultdict

from .mapping import MappingError
from .stores import Store


class Cypher(Store):
    language = "cypher"
    ID = "id"      # the function that gives an id that labels can be written to
    LISTS = True   # can a property hold a list?

    def _rows(self, query):
        raise NotImplementedError

    def _write(self, query, rows=None):
        raise NotImplementedError

    def _id(self, value):
        return value

    def _query(self, name, spec, wanted):
        if "query" in spec:
            return spec["query"]
        match = spec["match"]
        named = set(re.findall(r"[(\[]\s*(\w+)", match))
        main = {"things": "thing", "links": "link"}.get(name)
        if main and main not in named:
            raise MappingError(f"[{name}] match must call the {main} it finds `{main}`, as in "
                               + ("(thing:Company)." if main == "thing" else "(thing)-[link]->(other)."))
        filled = {"id": f"{self.ID}({main})"}
        if name == "things":
            filled["type"] = "[label IN labels(thing) WHERE NOT label STARTS WITH '__'][0]"
        if name == "links":
            filled["link"] = "type(link)"
        parts = []
        for column in wanted:
            value = spec.get(column) or filled.get(column, "null")
            if re.fullmatch(r"\w+\.\w+", value) and value.split(".")[0] not in named:
                raise MappingError(f"[{name}] {column} = {value!r} uses {value.split('.')[0]!r}, which isn't in the match. "
                                   f"The match has: {', '.join(sorted(named))}.")
            parts.append(f"{value} AS `{column}`")
        order = f"WITH * ORDER BY {spec['order']} " if "order" in spec else ""
        return f"MATCH {match} {order}RETURN {', '.join(parts)}"

    def _fetch(self, name, spec, wanted, limit=None):
        query = self._query(name, spec, wanted)
        if limit and "query" not in spec:
            query += f" LIMIT {int(limit)}"
        try:
            return self._rows(query)[:limit]
        except self._refusals() as error:
            if "Security" in str(getattr(error, "code", "")):
                raise  # a wrong password or missing rights, which the message already says
            raise MappingError(f"[{name}] the database couldn't run this: {error}\nQuery: {query}") from error

    def _all_things(self):
        """Things that the match leaves out, because nothing joins them to a passage, are in here too."""
        spec = self.sections["things"]
        alone = re.search(r"\(\s*thing\b[^()]*\)", spec.get("match", ""))
        if not alone or not re.fullmatch(r"thing\.\w+", spec["name"]):
            return []
        return self._rows(f"MATCH {alone[0]} RETURN {self.ID}(thing), {spec['name']}")

    def _refusals(self):
        """The errors that mean the query is wrong, not that the database is away."""
        raise NotImplementedError

    def describe(self):
        kinds = self._rows("MATCH (n) WITH n LIMIT 10000 UNWIND labels(n) AS label UNWIND keys(n) AS key "
                           "RETURN label, collect(DISTINCT key) ORDER BY label")
        joins = self._rows("MATCH (a)-[r]->(b) WITH a, r, b LIMIT 10000 "
                           "RETURN DISTINCT labels(a), type(r), labels(b), keys(r)")
        if not kinds:
            return "The graph is empty."
        lines = {f"  (:{':'.join(a)})-[:{kind}]->(:{':'.join(b)})" for a, kind, b, _ in joins}
        held = {}
        for _, kind, _, keys in joins:
            held.setdefault(kind, set()).update(keys)
        return "\n".join(["The graph has (from its first 10,000 parts):",
                          *(f"  {label}: {', '.join(sorted(keys))}" for label, keys in kinds), *sorted(lines),
                          *(f"  {kind}: {', '.join(sorted(keys))}" for kind, keys in sorted(held.items()) if keys)])

    def joints(self, nodes, items):
        """Every relationship of these things, mapped or not, with the documents it came from if the graph says."""
        from ..fixes import Joint

        things, links = self.sections["things"], self.sections.get("links", {})
        documents = {str(id): (name, text) for id, name, text in self._section("documents")}
        known, near, sources = {t.key for t in items}, defaultdict(set), defaultdict(set)
        if "match" in things and "source" in things:
            # Any part of the pattern but the thing itself, such as the passage, says which document it belongs to.
            pattern = re.split(r"\bWHERE\b", things["match"], flags=re.I)[0]
            parts = [x for x in dict.fromkeys(re.findall(r"[(\[]\s*(\w+)", pattern)) if x != "thing"]
            if parts:
                for *ids, source in self._rows(f"MATCH {things['match']} RETURN DISTINCT "
                                               f"{', '.join(f'{self.ID}({x})' for x in parts)}, {things['source']}"):
                    for id in ids:
                        near[str(id)].add(self._source_of(source, documents))
        if links:
            for id, _, _, _, source, _ in self._tables(every=True)[1]:
                if source not in (None, ""):
                    sources[str(id)].add(self._source_of(source, documents))
        out = {}
        for start in range(0, len(nodes), 500):
            some = json.dumps([self._id(n) for n in nodes[start:start + 500]])
            for id, kind, a, b, held in self._rows(f"MATCH (thing)-[r]-() WHERE {self.ID}(thing) IN {some} RETURN DISTINCT "
                                             f"{self.ID}(r), type(r), {self.ID}(startNode(r)), {self.ID}(endNode(r)), size(keys(r))"):
                id, a, b = str(id), str(a), str(b)
                came = sources.get(id) or near.get(id) or next(
                    (near[x] for x in (a, b) if x not in known and len(near.get(x, ())) == 1), ())
                out[id] = Joint(id, tuple((x,) if x in known else () for x in (a, b)), tuple(sorted(came)), kind, (a, b), not held)
        return list(out.values())

    def write_labels(self, report):
        """Add trust_label, trust_why, trust_parts and trust_same_as beside your own properties. `remove_labels` takes them off.

        Things with the same trust_same_as are one thing under two names.
        """
        self.remove_labels()
        same = {id: name for name, ids in report.same_things.items() for id in ids}
        things = [{"id": self._id(id), "label": label.label, "why": label.why,
                   "parts": self._list([", ".join(sources) for sources in parts.values()]) if len(parts) > 1 else None,
                   "same": same.get(id)}
                  for id, (label, parts) in report.things.items()]
        links = [{"id": self._id(id), "label": x.label, "why": x.why} for id, x in report.links.items()]
        for start in range(0, len(things), 1000):
            self._write(f"UNWIND $rows AS row MATCH (n) WHERE {self.ID}(n) = row.id "
                        "SET n.trust_label = row.label, n.trust_why = row.why, n.trust_parts = row.parts, "
                        "n.trust_same_as = row.same",
                        things[start:start + 1000])
        for start in range(0, len(links), 1000):
            self._write(f"UNWIND $rows AS row MATCH ()-[r]->() WHERE {self.ID}(r) = row.id "
                        "SET r.trust_label = row.label, r.trust_why = row.why", links[start:start + 1000])

    def _list(self, values):
        return values if self.LISTS else "; ".join(values)

    def remove_labels(self):
        self._write("MATCH (n) WHERE n.trust_label IS NOT NULL "
                    "SET n.trust_label = NULL, n.trust_why = NULL, n.trust_parts = NULL, n.trust_same_as = NULL")
        self._write("MATCH ()-[r]->() WHERE r.trust_label IS NOT NULL SET r.trust_label = NULL, r.trust_why = NULL")


class Neo4j(Cypher):
    """Works as it is with graphs made by Neo4j's own neo4j-graphrag package. For others, say where things are."""

    ID = "elementId"
    LAYOUT = "neo4j-graphrag"
    follows = "counts"

    def __init__(self, url, auth=None, database=None, **sections):
        super().__init__(**sections)
        from neo4j import GraphDatabase

        self.address = url
        self._driver = GraphDatabase.driver(url, auth=auth)
        self._database = database

    def _rows(self, query):
        with self._driver.session(database=self._database, default_access_mode="READ") as session:
            return session.execute_read(lambda tx: [tuple(row.values()) for row in tx.run(query)])

    def _write(self, query, rows=None):
        with self._driver.session(database=self._database) as session:
            return session.execute_write(lambda tx: [tuple(row.values()) for row in tx.run(query, rows=rows or [])])

    def _change(self, query):
        """A change to indexes, which can't share a transaction with other changes."""
        with self._driver.session(database=self._database) as session:
            session.run(query).consume()

    def mark(self):
        """Neo4j keeps these two counts ready. Nothing in its free edition says that a property was edited."""
        return [self._rows(query) for query in ("MATCH (n) RETURN count(n)", "MATCH ()-[r]->() RETURN count(r)")]

    def _refusals(self):
        from neo4j.exceptions import ClientError

        return ClientError

    def close(self):
        self._driver.close()


class Memgraph(Neo4j):
    """Uses Neo4j's driver, but its ids are plain numbers."""

    ID = "id"
    LAYOUT = None
    follows, mark = "timed", Cypher.mark

    def _id(self, value):
        return int(value)


class Neptune(Neo4j):
    """Amazon Neptune, through its Bolt address. Written from its documentation and never run on it."""

    ID = "id"
    LISTS = False
    LAYOUT = None
    follows, mark = "timed", Cypher.mark


class FalkorDB(Cypher):
    """Works as it is with graphs made by FalkorDB's own graphrag-sdk. For others, say where things are."""

    LAYOUT = "falkordb-graphrag-sdk"
    follows = "all"

    def __init__(self, graph, host="localhost", port=6379, things=None, links=None, texts=None, documents=None,
                 **connection):
        super().__init__(things, links, texts, documents)
        from falkordb import FalkorDB as Client

        self.address = f"{host}:{port}/{graph}"
        self._client = Client(host=host, port=port, **connection)
        self._graph = self._client.select_graph(graph)

    def mark(self):
        """The server counts its changes since it last saved to disk. It counts every graph on it, not only this one."""
        info = self._client.connection.info()
        return [info.get(key) for key in ("run_id", "rdb_last_save_time", "rdb_changes_since_last_save")]

    def _rows(self, query):
        return self._graph.ro_query(query).result_set  # the database itself refuses any change

    def _write(self, query, rows=None):
        return self._graph.query(query, {"rows": rows or []}).result_set

    def _id(self, value):
        return int(value)

    def _refusals(self):
        from redis.exceptions import ResponseError

        return ResponseError
