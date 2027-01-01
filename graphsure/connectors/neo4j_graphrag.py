"""Neo4j's own builder, neo4j-graphrag: the check runs on each document, before it is saved and joined.

    pipeline = SimpleKGPipeline(llm=llm, driver=driver, embedder=embedder)
    trust = protect(pipeline, "trust.db")              # the one added line
    await pipeline.run_async(file_path="asda.pdf")     # as usual
    await trust.join_names()                           # optional: "CMA" and its full name become one thing
    report = await trust.report()

This builder saves every mention as its own entry, and then a second step, the resolver, joins all entries that have
the same name and type. The check renames what must stay apart just before the save, and the resolver's own rule does
the rest. If the judge can't be reached, `run_async` fails and nothing of that document is saved. Run it again later.

The builder doesn't record where a link came from, and joining drops what it can't fit. So three small properties are
added, which is what makes a join undoable: `trust_source` on passages (the document), `trust_names` between a thing and
its passage (the name as it was read), and `trust_from` on links (the document, and the name at each end).

It works with SimpleKGPipeline, or a Pipeline of your own with a Neo4jWriter in it.
"""

import asyncio
import json
import sys
from collections import defaultdict

from ..formats import Thing, fingerprint, shorten
from .building import checker_for, learn, summary

RESERVED = ("__Entity__", "__KGBuilder__")
OVERLAP = 2000   # the longest overlap looked for between two passages


def protect(pipeline, memory="graphsure.db", judge=None, **options):
    """Put the check inside this pipeline. Use one memory file for each graph, and the same one for every pipeline
    that adds to it."""
    try:
        from neo4j_graphrag.components.kg_writer import KGWriter, Neo4jWriter
        from neo4j_graphrag.components.resolver import EntityResolver, SinglePropertyExactMatchResolver
    except ImportError as error:
        raise RuntimeError(f"This needs neo4j-graphrag 1.24 or a version laid out like it ({error}).") from error
    inner = getattr(pipeline, "runner", pipeline)
    inner = getattr(inner, "pipeline", inner)
    parts = [node.component for node in getattr(inner, "_nodes", {}).values()]
    writers = [p for p in parts if isinstance(p, KGWriter)]
    resolvers = [p for p in parts if isinstance(p, EntityResolver)]
    if len(writers) != 1 or not isinstance(writers[0], Neo4jWriter):
        raise ValueError("The check fits on a pipeline that saves with one Neo4jWriter. This one doesn't have that.")
    if any(type(r) is not SinglePropertyExactMatchResolver for r in resolvers):
        raise ValueError("This pipeline joins names that only look alike, which would join again what the check keeps apart. "
                         "Use SinglePropertyExactMatchResolver, and `await trust.join_names()` for one thing under two names.")
    if "run" in vars(writers[0]):
        raise ValueError("This pipeline is already checked.")
    return Trust(writers[0], resolvers, checker_for(memory, judge, options))


class Trust:
    def __init__(self, writer, resolvers, checker):
        from neo4j_graphrag.components.types import LexicalGraphConfig

        self.checker = checker
        self.config = LexicalGraphConfig()
        self._driver, self._database = writer.driver, writer.neo4j_database
        self._save = writer.run
        self._name = resolvers[0].resolve_property if resolvers else "name"
        self._saving, self._synced, self._warned = set(), False, False
        writer.run = self._run
        for resolver in resolvers:
            resolver.run = lambda resolver=resolver: self._resolve(resolver)

    # Everything below that touches the database does so without giving way to other work, as the builder itself does.
    # So documents read side by side can't get between two halves of a change.

    def _rows(self, query, **values):
        return [r.data() for r in self._driver.execute_query(query, values, database_=self._database).records]

    async def _run(self, graph, lexical_graph_config=None):
        """The builder's save step. `graph` is one document: its passages, its things and its links."""
        from neo4j_graphrag.components.types import LexicalGraphConfig, Neo4jGraph

        graph = Neo4jGraph.model_validate(graph)
        config = self.config = LexicalGraphConfig.model_validate(lexical_graph_config or {})
        found = _Document(graph, config, self._name)
        if found.called and not found.names:
            if not self._warned:
                self._warned = True
                print("graphsure: this pipeline doesn't save which passage a thing came from, so there is nothing to "
                      "compare. Its things were saved unchecked.", file=sys.stderr)
            return await self._save(graph, config)
        if not self._synced:
            self._sync()
            self._synced = True
        source, memory = found.source, self.checker.memory
        known = source in memory.sources()
        self._saving.add(source)
        try:
            self._learn(list(found.names))
            things = [Thing(name, source, text, kind) for name, (kind, text) in found.names.items()]
            await asyncio.to_thread(self.checker.check, [], {source: found.text}, things, names=False)
            # Read again, because an answer may have come in while the judge was busy.
            names = {name: memory.identity(name, source) or name for name in found.names}
            result = await self._save(found.renamed(names), config)
        except BaseException:
            if not known:
                self.checker.forget_source(source)
            raise
        finally:
            self._saving.discard(source)
        if result.status != "SUCCESS" and not known:
            self.checker.forget_source(source)
        return result

    async def _resolve(self, resolver):
        """The builder's own joining rule, same type and same name, but every document a link came from is kept."""
        from neo4j_graphrag.components.types import ResolutionStats

        match = f"MATCH (entity:__Entity__) {resolver.filter_query or ''} "
        total = self._rows(match + "RETURN count(entity) AS n")[0]["n"]
        joined = self._rows(
            match + f"WITH entity, entity.{resolver.resolve_property} AS prop WITH entity, prop WHERE prop IS NOT NULL "
            "UNWIND labels(entity) AS label WITH label, prop, entity WHERE NOT label IN $reserved "
            "WITH label, prop, collect(entity) AS same WHERE size(same) > 1 WITH same, size(same) - 1 AS fewer "
            "CALL apoc.refactor.mergeNodes(same, {mergeRels: true, properties: "
            "{trust_names: 'combine', trust_from: 'combine', `.*`: 'discard'}}) YIELD node "
            "RETURN sum(fewer) AS n", reserved=RESERVED)[0]["n"] if total else 0
        return ResolutionStats(number_of_nodes_to_resolve=total, number_of_created_nodes=total - joined)

    def _pattern(self):
        """How a thing reaches its passage, in this pipeline's own words."""
        return f"-[r:`{self.config.node_to_chunk_relationship_type}`]->(c:`{self.config.chunk_node_label}`)"

    def _learn(self, names):
        """What the graph already had under these names, from before the check was switched on or while it was off."""
        c = self.config
        rows = self._rows(
            f"MATCH (e:__Entity__){self._pattern()} WHERE e.`{self._name}` IN $names AND r.trust_names IS NULL "
            f"OPTIONAL MATCH (c)-[:`{c.chunk_to_document_relationship_type}`]->(d:`{c.document_node_label}`) "
            f"RETURN e.`{self._name}` AS name, [l IN labels(e) WHERE NOT l IN $reserved][0] AS kind, elementId(r) AS link, "
            f"elementId(c) AS chunk, c.`{c.chunk_text_property}` AS text, elementId(d) AS document, d.path AS path "
            f"ORDER BY d.createdAt, c.`{c.chunk_index_property}`", names=names, reserved=RESERVED)
        if not rows:
            return
        whole = {r["document"]: r["parts"] for r in self._rows(
            f"MATCH (c:`{c.chunk_node_label}`)-[:`{c.chunk_to_document_relationship_type}`]->(d) WHERE elementId(d) IN $ids "
            f"WITH d, c ORDER BY c.`{c.chunk_index_property}` RETURN elementId(d) AS document, "
            f"collect([elementId(c), c.`{c.chunk_text_property}`]) AS parts",
            ids=list({r["document"] for r in rows if r["document"]}))}
        seen, chunks = defaultdict(dict), {}
        for r in rows:
            parts = whole.get(r["document"]) or [[r["chunk"], r["text"]]]
            text = _whole([t for _, t in parts if t])
            if not text or not r["text"]:
                continue
            source = _source(text, r["path"])
            chunks.update((id, source) for id, _ in parts)
            seen[r["name"], r["kind"]].setdefault(source, (source, text, r["text"]))
        for (name, kind), found in seen.items():
            learn(self.checker.memory, name, name, kind or "thing",
                  [x for source, x in found.items() if not self.checker.memory.identity(name, source)])
        self._rows("UNWIND $rows AS row MATCH (c) WHERE elementId(c) = row[0] SET c.trust_source = row[1]",
                   rows=[list(x) for x in chunks.items()])
        self._rows("UNWIND $rows AS row MATCH ()-[r]->() WHERE elementId(r) = row[0] SET r.trust_names = [row[1]]",
                   rows=[[r["link"], _line(r["name"])] for r in rows])

    def _documents(self):
        """{source: file name} for every document in the graph that was checked."""
        return {r["source"]: r["source"].split("/", 1)[-1] for r in self._rows(
            f"MATCH (c:`{self.config.chunk_node_label}`) WHERE c.trust_source IS NOT NULL "
            "RETURN DISTINCT c.trust_source AS source")}

    def _sync(self):
        """Forget documents that were deleted from the graph."""
        documents, known = self._documents(), self.checker.memory.sources() - self._saving
        if known and not known & documents.keys() and self._rows("MATCH (e:__Entity__) RETURN 1 AS n LIMIT 1"):
            raise ValueError(f"No document in {self.checker.memory.path} is in this graph, so it belongs to another one. "
                             "Use a separate memory file for each.")
        self.checker.forget_source(*(known - documents.keys()))
        return documents

    async def report(self):
        """What the check found: things, kept_apart, other_names, unconfirmed, and unused_files (nothing was found in them)."""
        documents = self._sync()
        return summary(self.checker, {s: name for s, name in documents.items() if s not in self._saving})

    async def join_names(self):
        """Join one thing under two names, such as "CMA" and "Competition and Markets Authority", in the graph.

        Run it after adding documents. Returns {name kept: the other names}. A doubt becomes a question for `ask`,
        where any join can be undone.
        """
        self._sync()
        _, _, joined = await asyncio.to_thread(self.checker.join_names)
        self.apply_answers()
        return joined

    async def ask(self, **options):
        """Open the questions screen, then bring the graph in line with the answers.

        Returns {old name: new name} for what was joined. Undoing an answer here, now or another day, splits the
        thing again.
        """
        from ..screen import ask

        self._sync()
        self.apply_answers()
        links = {r["name"]: r["n"] for r in self._rows(
            f"MATCH (e:__Entity__) RETURN e.`{self._name}` AS name, sum(COUNT {{ (e)--(:__Entity__) }}) AS n")}
        counts = {(m["node"], m["identity"]): links.get(m["identity"], 0) for m in self.checker.memory.mentions()}
        renamed = await asyncio.to_thread(ask, self.checker, counts, **options)
        self.apply_answers()
        return renamed

    async def rejoin(self, name):
        """Undo: join a thing that was kept apart back to the one it was split from."""
        into = await asyncio.to_thread(self.checker.rejoin, name)
        self.apply_answers()
        return into

    def apply_answers(self):
        """Make the graph match every saved answer. Safe to run again if it was interrupted."""
        memory = self.checker.memory
        rows = [r for r in memory.asked() if r["joined"] and bool(r["applied"]) == bool(r["undone"])]
        if not rows:
            return
        names = {b["identity"] for r in rows for b in r["before"]} | {i for r in rows for i in (*r["sides"], r["into_identity"])}
        # Things that were joined in one go or one after another are put right together.
        names |= {m["identity"] for r in rows for b in r["before"] for m in memory.mentions(b["node"])}
        saved = {}
        for r in rows:
            for name, kinds in (r["graph"] or {}).items():
                saved.setdefault(name, kinds)
        with self._driver.session(database=self._database) as session:
            before = session.execute_write(lambda tx: self._arrange(tx, sorted(names), saved, lambda now: [
                memory.mark_asked(r["id"], graph=now) for r in rows if not r["undone"] and not r["graph"]]))
        for r in rows:
            memory.mark_asked(r["id"], applied=int(not r["undone"]), graph=None if r["undone"] else r["graph"] or before)

    def _arrange(self, tx, names, saved, keep):
        """Give each thing the passages and links that our memory says it has. All of it is done, or none.

        `saved` is {name: {type: its properties}}, for things that come back. Returns the same for how things are now.
        """
        memory, name_of, pattern = self.checker.memory, self._name, self._pattern()
        things = {r["id"]: r for r in tx.run(
            f"MATCH (e:__Entity__) WHERE e.`{name_of}` IN $names RETURN elementId(e) AS id, labels(e) AS labels, "
            "properties(e) AS properties", names=names).data()}
        now = {}
        for t in things.values():
            t["kinds"] = {x for x in t["labels"] if x not in RESERVED}
            now.setdefault(t["properties"][name_of], {})[_kind(t)] = _plain(t["properties"])
        keep(now)   # saved first, so a join that is interrupted can still be undone
        plain = {_line(m["name"]): m["name"] for m in memory.mentions()}

        def belongs(name, source):
            return memory.identity(plain.get(name, name), source)

        passages = defaultdict(list)
        for r in tx.run(f"MATCH (e){pattern} WHERE elementId(e) IN $ids RETURN elementId(e) AS thing, elementId(c) AS chunk, "
                        "elementId(r) AS id, c.trust_source AS source, r.trust_names AS names", ids=list(things)).data():
            passages[r["thing"]].append(r)
        links = {r["id"]: r for r in tx.run(
            f"MATCH (e)-[k]-() WHERE elementId(e) IN $ids AND type(k) <> $type RETURN DISTINCT elementId(k) AS id, "
            "elementId(startNode(k)) AS a, elementId(endNode(k)) AS b, k.trust_from AS came", ids=list(things),
            type=self.config.node_to_chunk_relationship_type).data()}

        def find(thing, name):
            """The entry of the same type that has this name. It is made if there is none."""
            if thing["properties"][name_of] == name:
                return thing["id"]
            for other in things.values():
                if other["properties"][name_of] == name and other["kinds"] & thing["kinds"]:
                    return other["id"]
            made = tx.run("MATCH (e) WHERE elementId(e) = $id CALL apoc.create.node(labels(e), coalesce($saved, properties(e))) "
                          f"YIELD node SET node.`{name_of}` = $name RETURN elementId(node) AS id", id=thing["id"],
                          saved=saved.get(name, {}).get(_kind(thing)), name=name).single()["id"]
            things[made] = {**thing, "id": made, "properties": {name_of: name}}
            return made

        emptied = {}   # an entry that lost every passage -> where most of them went
        for thing in list(things.values()):
            went = defaultdict(int)
            for p in passages[thing["id"]]:
                goes = defaultdict(list)
                for name in p["names"] or ():
                    to = belongs(name, p["source"])
                    goes[find(thing, to) if to else thing["id"]].append(name)
                for to in goes or {thing["id"]: []}:
                    went[to] += 1
                if not goes or set(goes) == {thing["id"]}:
                    continue
                for to, read in goes.items():
                    if to != thing["id"]:
                        tx.run(f"MATCH (e), (c) WHERE elementId(e) = $to AND elementId(c) = $chunk MERGE (e)-[r:"
                               f"`{self.config.node_to_chunk_relationship_type}`]->(c) SET r.trust_names = "
                               "coalesce(r.trust_names, []) + [x IN $read WHERE NOT x IN coalesce(r.trust_names, [])]",
                               to=to, chunk=p["chunk"], read=read).consume()
                if thing["id"] in goes:
                    tx.run("MATCH ()-[r]->() WHERE elementId(r) = $id SET r.trust_names = $read", id=p["id"],
                           read=goes[thing["id"]]).consume()
                else:
                    tx.run("MATCH ()-[r]->() WHERE elementId(r) = $id DELETE r", id=p["id"]).consume()
            if went and thing["id"] not in went:
                emptied[thing["id"]] = max(went, key=went.get)

        for link in links.values():
            ends = defaultdict(list)
            for line in link["came"] or [None]:
                a, b = link["a"], link["b"]
                if line:
                    source, *read = line.split("\n")
                    a, b = (find(things[id], to) if id in things and (to := belongs(name, source)) else id
                            for id, name in zip((a, b), read))
                ends[emptied.get(a, a), emptied.get(b, b)].append(line)
            here = link["a"], link["b"]
            if set(ends) == {here}:
                continue
            for (a, b), lines in ends.items():
                lines = [x for x in lines if x]
                if (a, b) == here:
                    tx.run("MATCH ()-[k]->() WHERE elementId(k) = $id SET k.trust_from = $lines", id=link["id"], lines=lines).consume()
                    continue
                same = tx.run("MATCH ()-[k]->() WHERE elementId(k) = $id MATCH (a)-[o]->(b) WHERE elementId(a) = $a AND "
                              "elementId(b) = $b AND type(o) = type(k) AND o.trust_from IS NOT NULL RETURN elementId(o) AS id LIMIT 1",
                              id=link["id"], a=a, b=b).single() if lines else None
                if same:
                    tx.run("MATCH ()-[o]->() WHERE elementId(o) = $id SET o.trust_from = o.trust_from + "
                           "[x IN $lines WHERE NOT x IN o.trust_from]", id=same["id"], lines=lines).consume()
                else:
                    tx.run("MATCH ()-[k]->() WHERE elementId(k) = $id MATCH (a), (b) WHERE elementId(a) = $a AND elementId(b) = $b "
                           "CALL apoc.create.relationship(a, type(k), properties(k), b) YIELD rel "
                           "SET rel.trust_from = CASE WHEN size($lines) > 0 THEN $lines END",
                           id=link["id"], a=a, b=b, lines=lines).consume()
            if here not in ends:
                tx.run("MATCH ()-[k]->() WHERE elementId(k) = $id DELETE k", id=link["id"]).consume()
        tx.run("MATCH (e) WHERE elementId(e) IN $ids DETACH DELETE e", ids=list(emptied)).consume()
        return now


class _Document:
    """One document as the builder read it, just before it is saved."""

    def __init__(self, graph, config, name_of):
        self.graph, self.config, self._name = graph, config, name_of
        chunks = [n for n in graph.nodes if n.label == config.chunk_node_label]
        chunks.sort(key=lambda n: n.properties.get(config.chunk_index_property) or 0)
        self.passages = {n.id: str(n.properties.get(config.chunk_text_property) or "") for n in chunks}
        self.passages = {id: text for id, text in self.passages.items() if text.strip()}
        self.text = _whole(list(self.passages.values()))
        path = next((n.properties.get("path") for n in graph.nodes if n.label == config.document_node_label), None)
        self.source = _source(self.text, path)
        self.called = {n.id: n.properties[name_of] for n in graph.nodes if n.label not in config.lexical_graph_node_labels
                       and isinstance(n.properties.get(name_of), str) and n.properties[name_of].strip()}
        kinds = {n.id: n.label for n in graph.nodes}
        mentions = [r for r in graph.relationships if r.type == config.node_to_chunk_relationship_type
                    and r.start_node_id in self.called and r.end_node_id in self.passages]
        order = {id: number for number, id in enumerate(self.passages)}
        self.names = {}   # {name: (type, the first passage that has it)}
        for r in sorted(mentions, key=lambda r: order[r.end_node_id]):
            self.names.setdefault(self.called[r.start_node_id], (kinds[r.start_node_id], self.passages[r.end_node_id]))

    def renamed(self, names):
        """The same, with each thing under the name it should be saved under, and where everything came from."""
        nodes, links, read = [], [], {id: _line(name) for id, name in self.called.items()}
        for n in self.graph.nodes:
            extra = {"trust_source": self.source} if n.id in self.passages else {}
            if n.id in self.called:
                extra = {self._name: names.get(self.called[n.id], self.called[n.id])}
            nodes.append(n.model_copy(update={"properties": {**n.properties, **extra}}) if extra else n)
        lexical = self.config.lexical_graph_relationship_types
        for r in self.graph.relationships:
            extra = {}
            if r.type == self.config.node_to_chunk_relationship_type and r.start_node_id in read:
                extra = {"trust_names": [read[r.start_node_id]]}
            elif r.type not in lexical and r.start_node_id in read and r.end_node_id in read:
                extra = {"trust_from": ["\n".join((self.source, read[r.start_node_id], read[r.end_node_id]))]}
            links.append(r.model_copy(update={"properties": {**r.properties, **extra}}) if extra else r)
        return self.graph.model_copy(update={"nodes": nodes, "relationships": links})


def _whole(texts):
    """The document again, from passages that may overlap."""
    out = ""
    for text in texts:
        most = min(len(out), len(text), OVERLAP)
        shared = next((n for n in range(most, 19, -1) if out.endswith(text[:n])), 0)
        out = out + text[shared:] if shared else f"{out}\n{text}" if out else text
    return out


def _source(text, path):
    """A document's id is its text, because the builder's own ids aren't saved and many texts are called document.txt."""
    return f"{fingerprint(text)}/{_line(shorten(str(path or 'unknown')))}"


def _line(name):
    return " ".join(name.split("\n"))


def _kind(thing):
    return ":".join(sorted(thing["kinds"]))


def _plain(properties):
    """What can be kept in the memory file. Dates, places and search vectors are left out."""
    out = {}
    for key, value in properties.items():
        try:
            json.dumps(value)
        except TypeError:
            continue
        if not (isinstance(value, list) and len(value) > 50):
            out[key] = value
    return out
