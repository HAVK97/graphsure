"""The check inside Neo4j's own builder, on real documents. See README.md.

    python run.py read CORPUS      build without the check, and save what the AI answered in data/replies.json.gz
    python run.py shared CORPUS    list the entries that more than one document mentions, for deciding the right answers
    python run.py check CORPUS     build again from the same replies, with the check on, and save who ended up with whom
    python run.py mark             the marks, from data/ alone

The database is in TRIAL_URL and TRIAL_AUTH, and it is emptied first. `read` needs OPENAI_API_KEY, `check` JUDGE_KEY.
"""

import asyncio
import gzip
import hashlib
import json
import os
import random
import sys
import time
import warnings
from itertools import combinations
from pathlib import Path

warnings.filterwarnings("ignore")
DATA = Path(__file__).parent / "data"
SCHEMA = {
    "node_types": [
        {"label": "Event", "description": "Something that happened or is planned, under the name the text uses for it, such as "
                                          "'the election' or 'the crash'"},
        {"label": "Person", "description": "A person or a group of people, under the name the text uses, such as 'the driver'"},
        {"label": "Organisation", "description": "A company, team, party, public body or service"},
        {"label": "Place", "description": "A place, building or area"},
        {"label": "Thing", "description": "Any other object, law, plan or amount that matters to the story"}],
    "relationship_types": ["TOOK_PLACE_IN", "INVOLVED", "CAUSED", "SAID", "PART_OF", "RELATED_TO"],
}


def documents(corpus):
    texts = json.load(open(corpus))
    for line in (DATA / "documents.tsv").read_text().splitlines():
        family, place, _ = line.split("\t")
        yield f"{family}-{place}.txt", texts[int(place)]["text"]


def driver():
    import neo4j

    return neo4j.GraphDatabase.driver(os.environ["TRIAL_URL"], auth=tuple(os.environ["TRIAL_AUTH"].split("/")),
                                      notifications_min_severity="OFF")


def replay():
    """GPT-6 Luna, with every reply saved so that a second build reads exactly the same."""
    from neo4j_graphrag.llm import OpenAILLM

    path = DATA / "replies.json.gz"
    saved = json.load(gzip.open(path, "rt")) if path.exists() else {}

    class Saved(OpenAILLM):
        async def ainvoke(self, input, *args, **kwargs):
            from neo4j_graphrag.llm import LLMResponse

            key = hashlib.sha256(str(input).encode()).hexdigest()
            if key not in saved:
                saved[key] = (await super().ainvoke(input, *args, **kwargs)).content
            return LLMResponse(content=saved[key])

    return Saved("gpt-6-luna", model_params={"response_format": {"type": "json_object"}}), saved, path


async def build(db, llm, corpus, checked):
    from neo4j_graphrag.embeddings.base import Embedder
    from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline

    class NoSearch(Embedder):   # search vectors play no part in this trial
        def embed_query(self, text):
            return [0.0, 1.0]

    db.execute_query("MATCH (n) DETACH DELETE n")
    pipeline = SimpleKGPipeline(llm=llm, driver=db, embedder=NoSearch(), from_file=False, schema=SCHEMA, on_error="RAISE")
    trust = None
    if checked:
        from graphsure.connectors.neo4j_graphrag import protect

        trust = protect(pipeline, os.environ.get("TRIAL_MEMORY", "trial.db"))
    todo = list(documents(corpus))
    if checked:   # one after another, in the order of the list, so that anyone gets the same result
        for name, text in todo:
            await pipeline.run_async(text=text, file_path=name)
        return trust
    few = asyncio.Semaphore(8)

    async def one(name, text):
        async with few:
            for last in (False, False, True):
                try:
                    return await pipeline.run_async(text=text, file_path=name)
                except Exception:
                    if last:
                        raise
    await asyncio.gather(*(one(*d) for d in todo))


ENTRIES = ("MATCH (e:__Entity__)-[:FROM_CHUNK]->(:Chunk)-[:FROM_DOCUMENT]->(d) WITH e, collect(DISTINCT d.path) AS documents "
           "RETURN [l IN labels(e) WHERE NOT l STARTS WITH '__'][0] AS type, e.name AS name, documents")


def entries(db):
    return sorted(([r["type"], r["name"], sorted(r["documents"])] for r in db.execute_query(ENTRIES).records), key=str)


def pairs(shared):
    """Pairs of documents that share an entry in the plain build: up to 10 an entry, picked in a fixed order."""
    for kind, name, found in shared:
        every = list(combinations(found, 2))
        random.Random(f"{kind}/{name}").shuffle(every)
        for a, b in every[:10]:
            yield kind, name, a, b


def mark():
    shared = json.load(open(DATA / "shared.json"))
    answers = json.load(open(DATA / "answers.json"))
    result = json.load(open(DATA / "result.json"))
    home = {(kind, name, d): i for i, (kind, name, found) in enumerate(result["entries"]) for d in found}
    plain = {tuple(x[:3]): x[3] for x in result["called"]}   # (type, plain name, document) -> the name it was saved under
    bad = caught = good = split = unclear = 0
    missed, broken = [], []
    for kind, name, a, b in pairs(shared):
        group = answers[f"{kind}/{name}"]
        if group == "unclear" or group != "same" and "?" in (group[a], group[b]):
            unclear += 1
            continue
        same = group == "same" or group[a] == group[b]
        together = home[kind, plain[kind, name, a], a] == home[kind, plain[kind, name, b], b]
        if same:
            good, split = good + 1, split + (not together)
            broken += [] if together else [f"{kind}/{name}: {a}, {b}"]
        else:
            bad, caught = bad + 1, caught + (not together)
            missed += [f"{kind}/{name}: {a}, {b}"] if together else []
    print(f"bad merges stopped {caught} of {bad} ({caught / bad:.1%})\ngood merges split {split} of {good} ({split / good:.1%})")
    print(f"entries with a bad merge: {sum(isinstance(a, dict) for a in answers.values())}")
    print(f"unclear, left out {unclear}\n\nmissed:", *missed, "\nsplit:", *broken, sep="\n  ")
    print(json.dumps({k: v for k, v in result.items() if k not in ("entries", "called")}, indent=1))


def main():
    what = sys.argv[1]
    if what == "mark":
        return mark()
    llm, saved, path = replay()
    with driver() as db:
        if what in ("read", "shared"):
            asyncio.run(build(db, llm, sys.argv[2], False))
            json.dump(saved, gzip.open(path, "wt"))
            shared = [e for e in entries(db) if len(e[2]) > 1]
            json.dump(shared, open(DATA / "shared.json", "w"), indent=1)
            print(len(entries(db)), "entries,", len(shared), "shared,", len(list(pairs(shared))), "pairs")
            return
        start, before = time.time(), len(saved)
        trust = asyncio.run(build(db, llm, sys.argv[2], True))
        memory = trust.checker.memory
        kinds = {}
        for kind, name, found in json.load(open(DATA / "shared.json")):
            for d in found:
                source = next(m["source"] for m in memory.mentions(name) if m["source"].endswith("/" + d))
                kinds[kind, name, d] = memory.identity(name, source)
        result = {"entries": entries(db), "called": [[*k, v] for k, v in kinds.items()], "seconds": round(time.time() - start),
                  "comparisons": len(memory.answers()), "new replies": len(saved) - before,
                  "links without a document": db.execute_query("MATCH (:__Entity__)-[r]->(:__Entity__) WHERE r.trust_from IS NULL "
                                                               "RETURN count(r) AS n").records[0]["n"]}
        json.dump(result, open(DATA / "result.json", "w"), indent=0)
    mark()


if __name__ == "__main__":
    main()
