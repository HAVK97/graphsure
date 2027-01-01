"""The documents of this trial, and what LightRAG finds in them.

    python build.py choose CORPUS     pick the documents, and save them in data/documents.json.gz (news from CORPUS, the
                                      file big_graphs/corpus.py makes, and minutes from GOV.UK)
    python build.py read GRAPH FOLDER    GRAPH is news or minutes. LightRAG reads them, and what it found is saved in
                                      data/GRAPH.json.gz. FOLDER is LightRAG's own, and can be thrown away afterwards

`read` needs OPENAI_API_KEY and lightrag-hku.
"""

import asyncio
import gzip
import hashlib
import html
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
NEWS = 200
POLITICS = re.compile(r"\b(parliament|election|minister|MPs?|senator|labour party|liberal party|national party|government)\b", re.I)
EACH = 12
MINUTES = {
    "veterans-london": "vapc-london-meeting-minutes",
    "veterans-yorkshire": "vapc-yorkshire-and-humber-meeting-minutes",
    "planning": "board-meeting-minutes-the-planning-inspectorate",
    "mobility": "social-mobility-commission-board-meeting-notes",
    "disability": "dptac-main-committee-meeting-minutes",
    "fuel": "committee-on-fuel-poverty-meeting-minutes",
    "ofsted": "ofsted-audit-committee-minutes",
    "migration": "migration-advisory-committee-meeting-minutes-2024",
}


def choose(corpus):
    """News: 200 political stories by a fixed draw, from those no judge or trial has seen. Minutes: the newest 12 of each."""
    stories = json.load(open(corpus))
    used = {int(line.split("\t")[1]) for line in (HERE.parent / "fix_graphs/data/documents.tsv").read_text().splitlines()}
    seen = (DATA / "used-before.txt").read_text().lower().replace("_", " ")
    fits = [i for i, x in enumerate(stories) if i >= 1000 and i not in used and x["source"][5:].lower() not in seen
            and len(POLITICS.findall(x["text"])) >= 4]
    fits.sort(key=lambda i: hashlib.sha256(f"learned-rules|{i}".encode()).hexdigest())
    news = {f"news-{i}": stories[i]["text"] for i in sorted(fits[:NEWS])}
    pages = []
    for body, slug in MINUTES.items():
        found = _get(f"/government/publications/{slug}")["details"]["attachments"]
        found = [a for a in found if a.get("attachment_type") == "html"][:EACH]
        pages += [(f"{body}-{n:02d}", a) for n, a in enumerate(found, 1)]
    with ThreadPoolExecutor(4) as pool:
        texts = pool.map(lambda page: f"{page[1]['title'].strip()}\n\n{_plain(_get(page[1]['url'])['details']['body'])}", pages)
        minutes = {name: text for (name, _), text in zip(pages, texts)}
    with gzip.open(DATA / "documents.json.gz", "wt") as file:
        json.dump({"news": news, "minutes": minutes}, file, ensure_ascii=False)
    (DATA / "sources.txt").write_text("".join(f"{i} {stories[int(i[5:])]['source'][5:]}\n" for i in news)
                                      + "".join(f"{name} https://www.gov.uk{a['url']}\n" for name, a in pages))
    print(len(news), "stories,", len(minutes), "minutes,", *(sum(map(len, x.values())) for x in (news, minutes)), "characters")


def _get(path):
    request = urllib.request.Request("https://www.gov.uk/api/content" + path, headers={"User-Agent": "research-script"})
    return json.load(urllib.request.urlopen(request, timeout=30))


def _plain(body):
    body = re.sub(r"</(p|h\d|li|tr|div|ul|ol|table)>|<br\s*/?>", "\n\n", body)
    body = re.sub(r"</t[dh]>", " ", body)
    return re.sub(r"\n\s*\n+", "\n\n", html.unescape(re.sub(r"<[^>]+>", "", body))).strip()


def documents(graph):
    return json.load(gzip.open(DATA / "documents.json.gz", "rt"))[graph]


async def read(graph, folder):
    from lightrag import LightRAG
    from lightrag.llm.openai import openai_complete_if_cache, openai_embed

    async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
        return await openai_complete_if_cache("gpt-6-luna", prompt, system_prompt=system_prompt,
                                              history_messages=history_messages or [], reasoning_effort="low", **kwargs)

    found = []

    async def record(key, text, nodes, edges):
        source = next((r["file_path"] for group in (nodes, edges) for rs in group.values() for r in rs), None)
        found.append((source, key, text, {n: rs[0]["entity_type"] for n, rs in nodes.items()}))
        return nodes, edges

    Path(folder).mkdir(parents=True)
    rag = LightRAG(working_dir=folder, llm_model_func=complete, llm_model_name="gpt-6-luna", embedding_func=openai_embed,
                   llm_model_max_async=32, max_parallel_insert=32, kg_extraction_validator=record)
    await rag.initialize_storages()
    texts = documents(graph)
    await rag.ainsert(list(texts.values()), file_paths=[name + ".txt" for name in texts])
    await rag.finalize_storages()
    save(graph, found)


def save(graph, found):
    passages = [{"source": s.removesuffix(".txt"), "text": text, "things": things}
                for s, _, text, things in sorted(x for x in found if x[0])]
    with gzip.open(DATA / f"{graph}.json.gz", "wt") as file:
        json.dump(passages, file, ensure_ascii=False)
    print(graph, len(passages), "passages,", len({p["source"] for p in passages}), "documents,",
          len({(p["source"], n) for p in passages for n in p["things"]}), "things")


if __name__ == "__main__":
    choose(sys.argv[2]) if sys.argv[1] == "choose" else asyncio.run(read(*sys.argv[2:4]))
