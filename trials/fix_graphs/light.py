"""The second reading: LightRAG's, which also finds unnamed things such as "Helicopter" and "Crash Site".

    python light.py read CORPUS FOLDER     LightRAG reads the documents, with nothing protected. FOLDER becomes its graph
    python light.py copy FOLDER MEMORY     the corrected copy, made by `fixed_copy`, in FOLDER-fixed.
                                           Then `python run.py mark`

`read` saves what each passage gave in data/light.json.gz, in the shape of data/graph.json.gz, so build.py can load it into
Neo4j too. Needs OPENAI_API_KEY, and the lightrag-hku package.
"""

import asyncio
import gzip
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import build
import run
from lightrag import LightRAG
from lightrag.llm.openai import openai_complete_if_cache, openai_embed


async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
    return await openai_complete_if_cache("gpt-6-luna", prompt, system_prompt=system_prompt,
                                          history_messages=history_messages or [], reasoning_effort="low", **kwargs)


def lightrag(folder, **options):
    return LightRAG(working_dir=str(folder), llm_model_func=complete, llm_model_name="gpt-6-luna",
                    embedding_func=openai_embed, llm_model_max_async=16, max_parallel_insert=16, **options)


async def fix(folder, memory):
    from graphsure import Checker
    from graphsure.connectors import connect
    from graphsure.connectors.lightrag import fixed_copy
    from graphsure.fixes import Fixes
    from graphsure.judge import Judge

    def pictures():
        return {p.name: p.read_bytes() for p in Path(folder).iterdir() if p.is_file() and p.suffix != ".lock"}

    store, before = connect({"tool": "files", "layout": "lightrag", "folder": folder}), pictures()
    checker = Checker(memory, Judge(), quiet=True)
    report = store.check(checker)
    fixes = Fixes(store, checker)
    fixes.agree()
    rag, copy = lightrag(folder), lightrag(folder + "-fixed", workspace="fixed")
    for one in (rag, copy):
        await one.initialize_storages()
    started = time.monotonic()
    print(await fixed_copy(rag, copy, fixes), f"{time.monotonic() - started:.0f} seconds")
    await copy.finalize_storages()
    _, _, items = store.read()
    _, _, made = connect({"tool": "files", "layout": "lightrag", "folder": folder + "-fixed/fixed"}).read()
    want = {(name, source) for (_, source), name in fixes.new_names().items()}
    have = {(t.name, t.source) for t in made}
    print("not as planned:", want - have, have - want)
    _, result = run.result_of(fixes, items)
    result["entries"] = [{**e, "to": {s.split("/")[-1]: n for s, n in e["to"].items()}} for e in result["entries"]]
    result["joined"] = [[{**e, "documents": [s.split("/")[-1] for s in e["documents"]]} for e in pair] for pair in result["joined"]]
    result.update(unchanged=pictures() == before and want == have,
                  cost={"comparisons": report.comparisons, "tokens": report.tokens})
    (build.DATA / "result-light-lightrag.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))


async def read(corpus, folder):
    found = []

    async def record(key, text, nodes, edges):
        found.append((key, text, {n: rs[0]["entity_type"] for n, rs in nodes.items()},
                      [(a, b, rs[0]["keywords"]) for (a, b), rs in edges.items()],
                      next((r["file_path"] for rs in nodes.values() for r in rs), None)))
        return nodes, edges

    Path(folder).mkdir(parents=True)
    rag = lightrag(folder, kg_extraction_validator=record)
    await rag.initialize_storages()
    docs = list(build.documents(corpus))
    await rag.ainsert([text for _, text in docs], file_paths=[name + ".txt" for name, _ in docs])
    await rag.finalize_storages()
    save(found)


def save(found):
    kinds = defaultdict(Counter)
    for _, _, things, _, _ in found:
        for name, kind in things.items():
            kinds[name][kind] += 1
    nodes, links, documents = [], [], set()
    for key, text, things, pairs, path in sorted(found, key=lambda x: (x[4] or "", x[0])):
        if path is None:
            continue
        if path not in documents:
            documents.add(path)
            nodes.append({"id": path, "labels": ["Document", "__KGBuilder__"], "p": {"path": path}})
        nodes.append({"id": key, "labels": ["Chunk", "__KGBuilder__"], "p": {"text": text, "index": 0}})
        links.append({"a": key, "type": "FROM_DOCUMENT", "p": {}, "b": path})
        for name in things:
            kind = kinds[name].most_common(1)[0][0].strip().title().replace(" ", "") or "Other"
            nodes.append({"id": f"{key}|{name}", "labels": [kind, "__Entity__", "__KGBuilder__"], "p": {"name": name}})
            links.append({"a": f"{key}|{name}", "type": "FROM_CHUNK", "p": {}, "b": key})
        for a, b, words in pairs:
            if a in things and b in things:
                links.append({"a": f"{key}|{a}", "type": "RELATED_TO", "p": {"keywords": words}, "b": f"{key}|{b}"})
    with gzip.open(build.DATA / "light.json.gz", "wt") as file:
        json.dump({"nodes": nodes, "links": links}, file)
    print(len(nodes), "nodes,", len(links), "links,", len(documents), "documents")


if __name__ == "__main__":
    asyncio.run({"read": read, "copy": fix}[sys.argv[1]](*sys.argv[2:4]))
