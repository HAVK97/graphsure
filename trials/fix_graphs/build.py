"""Builds the trial graph with neo4j-graphrag, and loads it again in its two forms.

    python build.py read CORPUS     read the documents with the AI, and save what it found in data/graph.json.gz
    python build.py load READING built      the graph as neo4j-graphrag leaves it: links don't say which document they
                                            came from. READING is graph, or light for what LightRAG read (see light.py)
    python build.py load READING sourced    the same, with the document kept on each link

The database is in TRIAL_URL, and it is emptied first. `read` needs OPENAI_API_KEY.
"""

import asyncio
import gzip
import json
import os
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
import neo4j  # noqa: E402

DATA = Path(__file__).parent / "data"
AUTH = tuple(os.environ.get("TRIAL_AUTH", "neo4j/testtest").split("/"))


def driver():
    return neo4j.GraphDatabase.driver(os.environ["TRIAL_URL"], auth=AUTH, notifications_min_severity="OFF")


def documents(corpus):
    texts = json.load(open(corpus))
    for line in (DATA / "documents.tsv").read_text().splitlines():
        family, place, title = line.split("\t")
        yield f"{family}-{place}", texts[int(place)]["text"]


async def read(corpus):
    from neo4j_graphrag.embeddings.base import Embedder
    from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline
    from neo4j_graphrag.llm import OpenAILLM

    class NoSearch(Embedder):   # search vectors play no part in this trial
        def embed_query(self, text):
            return [0.0, 1.0]

        async def async_embed_query(self, text):
            return [0.0, 1.0]

    with driver() as db:
        db.execute_query("MATCH (n) DETACH DELETE n")
        llm = OpenAILLM("gpt-6-luna", model_params={"response_format": {"type": "json_object"}})
        few, failed = asyncio.Semaphore(12), []

        async def one(name, text):
            async with few:
                for last in (False, True):
                    pipe = SimpleKGPipeline(llm=llm, driver=db, embedder=NoSearch(), from_file=False,
                                            perform_entity_resolution=False, on_error="RAISE")
                    try:
                        return await pipe.run_async(text=text, file_path=name + ".txt")
                    except Exception as error:
                        db.execute_query("MATCH (d:Document {path: $p}) OPTIONAL MATCH (d)<-[:FROM_DOCUMENT]-(c) OPTIONAL MATCH "
                                         "(c)<-[:FROM_CHUNK]-(e) DETACH DELETE d, c, e", p=name + ".txt")
                        if last:
                            failed.append((name, repr(error)[:200]))

        await asyncio.gather(*(one(*d) for d in documents(corpus)))
        nodes = db.execute_query("MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS p").records
        links = db.execute_query("MATCH (a)-[r]->(b) RETURN elementId(a) AS a, type(r) AS type, properties(r) AS p, "
                                 "elementId(b) AS b").records
    graph = {"nodes": [dict(n) for n in nodes], "links": [dict(r) for r in links]}
    for n in graph["nodes"]:
        n["p"] = {k: v for k, v in n["p"].items() if k != "embedding" and isinstance(v, (str, int, float, bool, list))}
    with gzip.open(DATA / "graph.json.gz", "wt") as file:
        json.dump(graph, file)
    print(len(graph["nodes"]), "nodes,", len(graph["links"]), "links, failed:", failed)


def load(reading, form):
    from neo4j_graphrag.experimental.components.resolver import SinglePropertyExactMatchResolver

    graph = json.load(gzip.open(DATA / f"{reading}.json.gz", "rt"))
    chunk_of = {r["a"]: r["b"] for r in graph["links"] if r["type"] == "FROM_CHUNK"}
    document_of = {r["a"]: r["b"] for r in graph["links"] if r["type"] == "FROM_DOCUMENT"}
    path = {n["id"]: n["p"].get("path") for n in graph["nodes"]}
    with driver() as db:
        db.execute_query("MATCH (n) DETACH DELETE n")
        db.execute_query("CREATE INDEX trial IF NOT EXISTS FOR (n:Trial) ON (n._id)")
        db.execute_query("UNWIND $rows AS row CALL apoc.create.node(row.labels + ['Trial'], row.p) YIELD node "
                         "SET node._id = row.id", rows=graph["nodes"])
        rows = []
        for r in graph["links"]:
            p = dict(r["p"])
            if form == "sourced" and r["a"] in chunk_of and r["b"] in chunk_of:
                p["document"] = path[document_of[chunk_of[r["a"]]]]
            rows.append({**r, "p": p})
        db.execute_query("UNWIND $rows AS row MATCH (a:Trial {_id: row.a}), (b:Trial {_id: row.b}) "
                         "CALL apoc.create.relationship(a, row.type, row.p, b) YIELD rel RETURN count(rel)", rows=rows)
        db.execute_query("DROP INDEX trial")
        db.execute_query("MATCH (n:Trial) REMOVE n:Trial, n._id")
        if form == "built":
            asyncio.run(SinglePropertyExactMatchResolver(db).run())
        else:   # the same joining, but it doesn't drop a link that two documents both gave
            db.execute_query("MATCH (e:__Entity__) WHERE e.name IS NOT NULL UNWIND labels(e) AS l WITH l, e.name AS name, e "
                             "WHERE NOT l IN ['__Entity__', '__KGBuilder__'] WITH l, name, collect(e) AS same "
                             "CALL apoc.refactor.mergeNodes(same, {properties: 'discard', mergeRels: false}) YIELD node "
                             "RETURN count(node)")
        for what in ("MATCH (n:__Entity__) RETURN count(n) AS n", "MATCH (:__Entity__)-[r]->(:__Entity__) RETURN count(r) AS n"):
            print(db.execute_query(what).records[0]["n"], "entries" if "(n:" in what else "links")


if __name__ == "__main__":
    asyncio.run(read(sys.argv[2])) if sys.argv[1] == "read" else load(*sys.argv[2:4])
