"""Does a graph stay right as its documents come, change and go?

    python3 run.py fetch WORK      every saved version of the stories in data/stories.txt. Slow: Wikinews asks for that
    python3 run.py plan WORK       which version of which story is in the folder in each round. Writes data/rounds.json
    python3 run.py grow WORK       six rounds. Each changes the folder, then lets `graphsure watch` do the rest
    python3 run.py names WORK      the names to judge, with what the graph says about each. Shows no answers.
    python3 run.py fresh WORK      the last round's things again, checked all at once with an empty memory
    python3 run.py compare WORK    data/verdicts.json against what the check did
    python3 run.py save WORK       copies the results to data/, without the stories' own text

`update WORK` is the command that `watch` runs: a normal LightRAG program. Needs graphsure[lightrag], pypdf and
reportlab. Settings: OPENAI_API_KEY, JUDGE_KEY.
"""

import asyncio
import difflib
import itertools
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from html import escape, unescape
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
SEED, ROUNDS, GONE, BACK = 20270101, 6, 6, 2
KINDS = (".md", ".pdf", ".docx")
LIMIT = "2"   # dollars
NOTHING = {"added": [], "edited": [], "removed": [], "failed": [], "held": []}


def stories():
    return dict(line.split("|", 1) for line in (DATA / "stories.txt").read_text().splitlines())


def rows(path):
    return json.loads(path.read_text())


# the documents

def fetch(work):
    (work / "rev").mkdir(parents=True, exist_ok=True)
    for name, title in stories().items():
        file = work / "rev" / f"{name}.json"
        if file.exists():
            continue
        query = {"action": "query", "prop": "revisions", "titles": title, "rvprop": "ids|timestamp|content", "rvslots": "main",
                 "rvlimit": 50, "rvdir": "newer", "redirects": 1, "format": "json", "formatversion": 2}
        url = "https://en.wikinews.org/w/api.php?" + urllib.parse.urlencode(query)
        while True:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "graphsure-trial"})
                page = json.load(urllib.request.urlopen(request, timeout=60))["query"]["pages"][0]
                break
            except urllib.error.HTTPError as refused:
                if refused.code != 429:
                    raise
                time.sleep(int(refused.headers.get("retry-after", 15)) + 1)
        file.write_text(json.dumps({"title": page["title"], "revs": [
            {"id": r["revid"], "at": r["timestamp"], "text": r["slots"]["main"].get("content", "")} for r in page["revisions"]]}))
        time.sleep(8)


def plain(title, wiki):
    """The story as a reader sees it, from the text its writers saved. Without the lists of sources and related news."""
    text = re.split(r"(?im)^==+\s*(?:sources?|related news|external links|references|see also)\s*:?\s*==+", wiki)[0]
    text = re.sub(r"(?s)<!--.*?-->|<ref[^>/]*/>|<ref.*?</ref>|<gallery.*?</gallery>|\{\|.*?\|\}", "", text)
    text = re.sub(r"\{\{(?:w|W)\|([^{}|]*\|)?([^{}|]*)(?:\|[^{}]*)?\}\}", r"\2", text)
    while (shorter := re.sub(r"\{\{[^{}]*\}\}", "", text)) != text:
        text = shorter
    text = re.sub(r"(?i)\[\[(?:image|file|category|[a-z]{2}):(?:[^\[\]]|\[\[[^\[\]]*\]\])*\]\]", "", text)
    text = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", text)
    text = re.sub(r"'{2,}|<[^>]+>|__\w+__", "", text)
    text = re.sub(r"(?m)^=+\s*(.*?)\s*=+\s*$", r"\n\1\n", text)
    parts = [re.sub(r"\s+", " ", p).strip(" *#:;") for p in re.split(r"\n\s*\n|\n(?=[*#])", unescape(text))]
    return f"{title}\n\n" + "\n\n".join(p for p in parts if p)


def versions(story):
    """Up to three saved versions that really differ: the first one that is a story, one from the middle, and the last."""
    kept = []
    for r in story["revs"]:
        text = plain(story["title"], r["text"])
        if len(text) >= 500 and all(likeness(other, text) < 0.97 for _, other in kept):
            kept.append((r["id"], text))
    return kept if len(kept) < 3 else [kept[0], kept[len(kept) // 2], kept[-1]]


def likeness(a, b):
    return difflib.SequenceMatcher(None, a.split(), b.split(), autojunk=False).ratio()


def plan(work):
    """Fixed by the seed, before anything is built."""
    pick, have = random.Random(SEED), {}
    for name in stories():
        found = versions(rows(work / "rev" / f"{name}.json"))
        if found:
            have[name] = [id for id, _ in found]
    names = sorted(have)
    pick.shuffle(names)
    joins = {name: 1 + i % (ROUNDS - 2) for i, name in enumerate(names)}          # new ones come in rounds 1 to 4
    gone = pick.sample(names, GONE)
    out = []
    for number in range(1, ROUNDS + 1):
        folder = {}
        for i, name in enumerate(sorted(names)):
            if joins[name] > number or name in gone and number == ROUNDS - 1 or name in gone[BACK:] and number == ROUNDS:
                continue
            folder[name + KINDS[i % 3]] = have[name][min(number - joins[name], len(have[name]) - 1)]
        out.append(dict(sorted(folder.items())))
    (DATA / "rounds.json").write_text(json.dumps(out, indent=1))
    before = {}
    for number, folder in enumerate(out, 1):
        print(f"round {number}: {len(folder)} files, {told(before, folder)}")
        before = folder


def told(before, now):
    changes = {"new": len(now.keys() - before.keys()), "deleted": len(before.keys() - now.keys()),
               "edited": sum(before[f] != now[f] for f in now.keys() & before.keys())}
    return changes


def write(path, text):
    if path.suffix == ".md":
        path.write_text(text)
    elif path.suffix == ".docx":
        with zipfile.ZipFile(path, "w") as file:
            file.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document><w:body>' + "".join(
                f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in text.split("\n\n")) + "</w:body></w:document>")
    else:
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate

        style = getSampleStyleSheet()["Normal"]
        style.spaceAfter = 8
        SimpleDocTemplate(str(path)).build([Paragraph(escape(p).encode("cp1252", "replace").decode("cp1252"), style)
                                            for p in text.split("\n\n")])


# the graph

def open_graph(work):
    from lightrag import LightRAG
    from lightrag.llm.openai import openai_complete_if_cache, openai_embed

    async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
        return await openai_complete_if_cache("gpt-6-luna", prompt, system_prompt=system_prompt,
                                              history_messages=history_messages or [], reasoning_effort="low", **kwargs)

    (work / "graph").mkdir(exist_ok=True)
    return LightRAG(working_dir=str(work / "graph"), llm_model_func=complete, llm_model_name="gpt-6-luna",
                    embedding_func=openai_embed)


def update(work):
    from graphsure.connectors.lightrag import protect

    async def go():
        rag = open_graph(work)
        trust = protect(rag, work / "trust.db")
        await rag.initialize_storages()
        done = await trust.update(work / "docs", remove_missing="deleted")
        (work / "done.json").write_text(json.dumps(done, default=str))
        await rag.finalize_storages()

    asyncio.run(go())


def state(work):
    """What the graph and the memory hold now, for marking later. Nothing is shown."""
    from graphsure.memory import Memory

    async def graph():
        rag = open_graph(work)
        await rag.initialize_storages()
        nodes = await rag.chunk_entity_relation_graph.get_all_nodes()
        edges = await rag.chunk_entity_relation_graph.get_all_edges()
        ids = sorted({c for part in (*nodes, *edges) for c in (part.get("source_id") or "").split("<SEP>") if c})
        chunks = {i: c["file_path"] for i, c in zip(ids, await rag.text_chunks.get_by_ids(ids)) if c}
        await rag.finalize_storages()
        return {"nodes": [{"name": n.get("entity_id") or n["id"], "chunks": (n.get("source_id") or "").split("<SEP>"),
                           "says": n.get("description", "")[:300]} for n in nodes],
                "edges": [{"ends": [e["source"], e["target"]], "chunks": (e.get("source_id") or "").split("<SEP>")} for e in edges],
                "chunks": chunks}

    memory = Memory(work / "trust.db")
    out = {"mentions": memory.mentions(), "spent": memory.spent(), "graph": asyncio.run(graph()), "done": rows(work / "done.json")}
    memory.close()
    return out


def grow(work):
    docs, plans = work / "docs", rows(DATA / "rounds.json")
    if (work / "trust.db").exists():
        raise SystemExit("There is already a graph here, and its old decisions would be reused.")
    docs.mkdir(exist_ok=True)
    (work / "rounds").mkdir(exist_ok=True)
    texts = {name: dict(versions(rows(work / "rev" / f"{name}.json"))) for name in stories()}
    command = ["graphsure", "watch", "--once", "--memory", str(work / "trust.db"), "--documents", str(docs), "--limit", LIMIT,
               "--run", f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'run.py'))} update {shlex.quote(str(work))}"]
    code, before = "", {}
    for number, folder in enumerate(plans, 1):
        for file in before.keys() - folder.keys():
            (docs / file).unlink()
        for file, version in folder.items():
            if before.get(file) != version:
                write(docs / file, texts[Path(file).stem][version])
        if number == 1:  # the one yes. Every later round runs without anyone
            asked = subprocess.run(command, capture_output=True, text=True).stdout
            code = re.search(r"--agree (\w+)", asked)[1]
        (work / "done.json").write_text(json.dumps(NOTHING))  # stands if the update never runs
        ran = subprocess.run(command + (["--agree", code] if number == 1 else []), capture_output=True, text=True)
        (work / "rounds" / f"{number}.log").write_text(ran.stdout + ran.stderr)
        found = state(work)
        found["exit"], found["asked_for"] = ran.returncode, told(before, folder)
        found["texts"] = {p.name: p.read_text() for p in docs.iterdir() if p.suffix == ".md"}
        (work / "rounds" / f"{number}.json").write_text(json.dumps(found, ensure_ascii=False))
        shutil.copy(work / "trust.db", work / "rounds" / f"{number}.db")
        print(f"round {number}: asked for {found['asked_for']}, exit {ran.returncode}", flush=True)
        before = folder


# the marks

def file_of(source):
    return source.split("/", 1)[-1]


def family(file):
    return file.split("-")[0]


def shared(mentions):
    """(family, name) -> file -> mention, for names in two or more files of one family."""
    found = defaultdict(dict)
    for m in mentions:
        found[family(file_of(m["source"])), m["name"]][file_of(m["source"])] = m
    return {key: files for key, files in sorted(found.items()) if len(files) > 1}


def names(work):
    seen, files = defaultdict(dict), defaultdict(set)
    for number in range(1, ROUNDS + 1):
        for key, found in shared(rows(work / "rounds" / f"{number}.json")["mentions"]).items():
            files[key] |= found.keys()
            seen[key].update({file: m["definition"] for file, m in found.items()})
    for (kind, name), found in sorted(files.items()):
        print(f"\n## {kind} | {name}")
        for file in sorted(found):
            print(f"  {Path(file).stem}: {seen[kind, name][file][:230]}")


def fresh(work):
    """The same things as in the last round, in file-name order, by a check that never saw an earlier round."""
    from graphsure import Checker, Thing

    last = rows(work / "rounds" / f"{ROUNDS}.json")
    checker = Checker(quiet=True)
    from graphsure.folder import Folder
    texts = {file: text for file, text in Folder(work / "docs").read()[0].items()}
    things = [Thing(m["name"], file_of(m["source"]), m["passage"], m["type"])
              for m in sorted(last["mentions"], key=lambda m: (file_of(m["source"]), m["name"]))]
    report = checker.check([], texts, things)
    (work / "fresh.json").write_text(json.dumps([[name, file, to] for (name, file), to in report.names.items()]))
    print("Checked. Judge first, then run compare.")


def right(verdicts, kind, name, a, b):
    """True if they mean the same, False if not, None if a careful reader could go either way."""
    verdict = verdicts.get(kind, {}).get(name, "same")
    a, b = Path(a).stem, Path(b).stem
    return None if verdict == "unclear" else verdict == "same" or verdict.get(a, a) == verdict.get(b, b)


def mark(verdicts, mentions, identity):
    caught = wrong = apart = good = 0
    misses, split, which = [], [], set()
    for (kind, name), files in shared(mentions).items():
        for a, b in itertools.combinations(sorted(files), 2):
            truth = right(verdicts, kind, name, a, b)
            different = identity(name, a, files[a]) != identity(name, b, files[b])
            if truth is False:
                wrong, caught = wrong + 1, caught + different
                which.add((kind, name))
                if not different:
                    misses.append((kind, name, a, b))
            elif truth:
                good, apart = good + 1, apart + different
                if different:
                    split.append((kind, name, a, b))
    return {"caught": caught, "wrong": wrong, "names": len(which), "apart": apart, "good": good, "misses": misses, "split": split}


def share(n, of):
    return f"{n} of {of} ({n / of:.1%})" if of else "none"


def line(m):
    return f"caught {share(m['caught'], m['wrong'])}, wrongly apart {share(m['apart'], m['good'])}, {m['names']} names with a wrong merge"


def leftovers(found, folder):
    """Parts of the graph or the memory that come from something no longer in the folder."""
    chunks, out = found["graph"]["chunks"], []
    for part in found["graph"]["nodes"] + found["graph"]["edges"]:
        what = part.get("name") or " - ".join(part["ends"])
        for c in part["chunks"]:
            if c not in chunks:
                out.append(f"{what}: a passage that is gone")
            elif file_of(chunks[c]) not in folder:
                out.append(f"{what}: {chunks[c]}")
    for m in found["mentions"]:
        file = file_of(m["source"])
        if file not in folder:
            out.append(f"memory, {m['name']}: {file}")
        elif file in found["texts"] and re.sub(r"\s", "", m["passage"]) not in re.sub(r"\s", "", found["texts"][file]):
            out.append(f"memory, {m['name']}: an old passage of {file}")
    return out


def compare(work):
    verdicts, plans = rows(DATA / "verdicts.json"), rows(DATA / "rounds.json")
    for number, folder in enumerate(plans, 1):
        found = rows(work / "rounds" / f"{number}.json")
        done, asked = found["done"], found["asked_for"]
        noticed = {"new": len(done["added"]), "deleted": len(done["removed"]), "edited": len(done["edited"])}
        old = leftovers(found, folder)
        loaded = {file_of(f) for f in found["graph"]["chunks"].values()}
        print(f"\nround {number}: {line(mark(verdicts, found['mentions'], lambda n, f, m: m['identity']))}")
        print(f"  asked {asked}, did {noticed}, failed {done['failed']}, held {done['held']}, exit {found['exit']}")
        print(f"  left over: {len(old)} {old[:5]}; files not in the graph: {sorted(folder.keys() - loaded)}")
        print(f"  spent so far: {found['spent']:,} tokens, ${found['spent'] * 0.042 / 1e6:.3f}")
    grown = mark(verdicts, found["mentions"], lambda n, f, m: m["identity"])
    if (work / "fresh.json").exists():
        at_once = {(name, file): to for name, file, to in rows(work / "fresh.json")}
        print(f"\nthe last round again, all at once: "
              f"{line(mark(verdicts, found['mentions'], lambda n, f, m: at_once[n, f]))}")
    for key in ("misses", "split"):
        print(f"\n{key}:")
        for kind, name, a, b in grown[key]:
            print(f"  {kind} | {name}: {a}, {b}")


def save(work):
    """The results without the stories' text."""
    for number in range(1, ROUNDS + 1):
        found = rows(work / "rounds" / f"{number}.json")
        (DATA / f"round-{number}.json").write_text(json.dumps({
            "asked_for": found["asked_for"], "done": found["done"], "exit": found["exit"], "spent": found["spent"],
            "mentions": [[m["name"], file_of(m["source"]), m["identity"], m["label"]] for m in found["mentions"]]}, ensure_ascii=False))
    shutil.copy(work / "fresh.json", DATA / "fresh.json")


if __name__ == "__main__":
    globals()[sys.argv[1]](Path(sys.argv[2]).resolve())
