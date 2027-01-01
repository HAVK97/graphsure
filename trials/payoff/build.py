"""The graphs. All but the first are made from what LightRAG's AI read the first time, so only the names differ.

    python build.py plain CORPUS WORK      LightRAG reads the documents, all defaults. Its graph is WORK/plain
    python build.py names WORK             every name that two or more documents share, with what each says. For data/answers.json
    python build.py fix WORK               the check, one yes to every clear fix, and the three copies:
                                           WORK/again (no fix), WORK/fixed (ours), WORK/perfect (data/answers.json)

Needs OPENAI_API_KEY, JUDGE_KEY and graphsure[lightrag]. CORPUS is made by ../big_graphs/corpus.py.
"""

import asyncio
import json
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy
from lightrag import LightRAG
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc

DATA = Path(__file__).resolve().parent / "data"
SAID, VECTORS = {}, {}      # the same request gets the same reply in all three copies, so only the fixes differ


async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
    key = (prompt, system_prompt, str(history_messages), str(kwargs.get("response_format")))
    if key not in SAID:
        SAID[key] = await openai_complete_if_cache("gpt-6-luna", prompt, system_prompt=system_prompt,
                                                   history_messages=history_messages or [], reasoning_effort="low", **kwargs)
    return SAID[key]


async def vectors(texts, **kwargs):
    new = [t for t in dict.fromkeys(texts) if t not in VECTORS]
    if new:
        VECTORS.update(zip(new, await openai_embed.func(new, **kwargs)))
    return numpy.array([VECTORS[t] for t in texts])


embed = EmbeddingFunc(embedding_dim=openai_embed.embedding_dim, max_token_size=openai_embed.max_token_size, func=vectors,
                      model_name=getattr(openai_embed, "model_name", None))


def lightrag(folder, **options):
    return LightRAG(working_dir=str(folder), llm_model_func=complete, llm_model_name="gpt-6-luna",
                    embedding_func=embed, llm_model_max_async=24, **{"max_parallel_insert": 16, **options})


def documents(corpus):
    """(family, file, text) for each story in data/documents.tsv."""
    texts = json.load(open(corpus))
    for line in (DATA / "documents.tsv").read_text().splitlines():
        family, place, name = line.split("\t")
        yield family, name + ".txt", texts[int(place)]["text"]


async def plain(corpus, work):
    work = Path(work)
    docs = list(documents(corpus))
    (work / "docs.json").write_text(json.dumps([dict(zip(("family", "file", "text"), d)) for d in docs]))
    rag = lightrag(work / "plain")
    await rag.initialize_storages()
    started = time.monotonic()
    await rag.ainsert([text for _, _, text in docs], file_paths=[name for _, name, _ in docs])
    await rag.finalize_storages()
    print(f"{time.monotonic() - started:.0f} seconds")


def store(work):
    from graphsure.connectors import connect

    return connect({"tool": "files", "layout": "lightrag", "folder": str(Path(work) / "plain")})


def names(work):
    _, _, things = store(work).read()
    found = defaultdict(dict)
    for t in things:
        found[t.name].setdefault(t.source.split("/")[-1], t.text)
    for name, files in sorted(found.items()):
        if len(files) > 1:
            print(f"{name} | " + " | ".join(sorted(files)))


async def fix(work):
    from graphsure import Checker
    from graphsure.connectors.lightrag import fixed_copy
    from graphsure.fixes import Fixes
    from graphsure.judge import Judge

    class Names:
        """The part of Fixes that fixed_copy uses, for a copy with names that didn't come from the check."""
        def __init__(self, names):
            self.names = names

        def new_names(self):
            return self.names

        def built(self, where):
            pass

    work, graph = Path(work), store(work)
    checker = Checker(work / "trust.db", Judge(), quiet=True)
    report = graph.check(checker)
    fixes = Fixes(graph, checker)
    fixes.agree()
    _, _, things = graph.read()
    answers = json.loads((DATA / "answers.json").read_text())
    right = {}
    for t in things:
        groups = answers["mixed"].get(t.name, {})
        group = groups.get(t.source.split("/")[-1][:-4])     # the first document of the group it belongs to
        if group and group != min(groups.values()):          # as in our copy, one of them keeps the plain name
            right[t.name, t.source] = f"{t.name} [{group}.txt]"
        elif t.name in answers["two_names"]:
            right[t.name, t.source] = answers["two_names"][t.name]
    (work / "names.json").write_text(json.dumps({
        "fixed": [[n, s.split("/")[-1], new] for (n, s), new in fixes.new_names().items() if new != n],
        "perfect": [[n, s.split("/")[-1], new] for (n, s), new in right.items()],
        "comparisons": report.comparisons, "tokens": report.tokens}, ensure_ascii=False, indent=1))
    plain = lightrag(work / "plain")
    await plain.initialize_storages()
    for folder, by in (("again", Names({})), ("fixed", fixes), ("perfect", Names(right))):
        shutil.rmtree(work / folder, ignore_errors=True)
        copy = lightrag(work / folder, workspace=folder, max_parallel_insert=1)     # one at a time, so the order is the same
        await copy.initialize_storages()
        print(folder, await fixed_copy(plain, copy, by))
        await copy.finalize_storages()


if __name__ == "__main__":
    step = globals()[sys.argv[1]](*sys.argv[2:])
    if step:
        asyncio.run(step)
