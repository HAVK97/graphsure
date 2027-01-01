"""The payoff trial again, on a graph that keeps little text. The rules are in README.md.

    python run.py read CORPUS WORK     Neo4j's builder reads the documents. WORK/raw.json (nothing joined) and WORK/before.json
    python run.py shared WORK          the entries that several documents share, for data/answers.json
    python run.py write WORK           the questions, tried on the documents and on their own part of the graph
    python run.py ideal WORK           the same graph with the names of data/answers.json. WORK/perfect.json
    python run.py check CORPUS WORK    the same build with the check in it. WORK/checked.json
    python run.py answer WORK          what each graph gives for each question, and the answers
    python run.py mark WORK            the marks, by an AI that isn't told which graph it was. data/marks.json
    python run.py result               the numbers, from data/ alone

The database is in TRIAL_URL and TRIAL_AUTH, and it is emptied first. Needs OPENAI_API_KEY, and JUDGE_KEY for `check`.
TRIAL_DATA is another folder in place of data/, for a trial run.
"""

import asyncio
import gzip
import hashlib
import json
import os
import random
import sys
import warnings
from collections import defaultdict
from pathlib import Path

warnings.filterwarnings("ignore")
import numpy  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "payoff"), str(HERE.parent / "neo4j_builder")]
import ask  # noqa: E402
import run as builder  # noqa: E402  (neo4j_builder/run.py, for its list of types)

if builder.__file__ == __file__:      # "run" is this file's own name too
    import importlib.util
    spec = importlib.util.spec_from_file_location("neo4j_trial", HERE.parent / "neo4j_builder" / "run.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)

DATA = Path(os.environ.get("TRIAL_DATA", HERE / "data"))
GRAPHS, SETUPS, TIMES = ("before", "checked", "perfect", "titles"), ("graph", "step", "passages"), 2
ENTRIES, HOPS, PASSAGES, LINKS = 15, 2, 5, 300
ANSWER = """Answer the Question using the following Context. Only respond with information mentioned in the Context. Do not \
inject any speculative information not mentioned. If the Context doesn't hold the answer, say so."""
WRITE = """You write test questions for a search assistant over a collection of news stories.
{task}
Rules for every question:
- Write it the way someone in a hurry types it: short and plain, with only as much detail as is needed to tell which story is \
meant, such as a place or a name. Leave out dates and full titles unless nothing else tells it apart.
- It has one short answer, stated in the text, that can be checked: a number, name, place, date, cause or short phrase.
- Don't mention "the story", "the article" or a graph, and don't give the answer away.
Reply with JSON: {{"questions": [{{"question": "...", "answer": "..."}}]}}"""
TASKS = {
    "one": "Write the 4 questions that a person using this collection would most likely ask, and that this story answers.",
    "across": "Write 6 questions that a person using this collection would really ask and that need two or more of these stories "
              "to answer, such as comparing two of them, or finding which ones share something.",
    "aimed": "Write 2 questions about this: {name}. Ask what a person would really want to know about it as it is in this story."}


def documents(corpus):
    """(family, neutral file name, title, text). The neutral name keeps a story's title out of the names of split entries."""
    texts = json.load(open(corpus))
    for n, line in enumerate((DATA / "documents.tsv").read_text().splitlines()):
        family, place, title = line.split("\t")
        yield family, f"doc-{n:03}.txt", title, texts[int(place)]["text"]


def export(db):
    things = db.execute_query("MATCH (e:__Entity__) OPTIONAL MATCH (e)-[:FROM_CHUNK]->(:Chunk)-[:FROM_DOCUMENT]->(d) RETURN "
                              "elementId(e) AS id, [l IN labels(e) WHERE NOT l STARTS WITH '__'][0] AS type, properties(e) AS p, "
                              "collect(DISTINCT d.path) AS documents ORDER BY id").records
    links = db.execute_query("MATCH (a:__Entity__)-[r]->(b:__Entity__) RETURN DISTINCT elementId(a) AS a, type(r) AS type, "
                             "elementId(b) AS b").records
    chunks = db.execute_query("MATCH (c:Chunk)-[:FROM_DOCUMENT]->(d) OPTIONAL MATCH (e:__Entity__)-[:FROM_CHUNK]->(c) RETURN "
                              "c.text AS text, d.path AS document, collect(DISTINCT elementId(e)) AS things ORDER BY document, text").records
    keep = lambda p: {k: v for k, v in p.items() if isinstance(v, (str, int, float, bool)) and not k.startswith(("trust", "__"))}
    return {"things": {r["id"]: {"type": r["type"], "p": keep(r["p"]), "documents": sorted(r["documents"])} for r in things},
            "links": sorted([r["a"], r["type"], r["b"]] for r in links), "chunks": [dict(r) for r in chunks]}


def replies(work):
    builder.DATA = work
    return builder.replay()


def read(corpus, work):
    from neo4j_graphrag.embeddings.base import Embedder
    from neo4j_graphrag.experimental.components.resolver import SinglePropertyExactMatchResolver
    from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline

    class NoSearch(Embedder):
        def embed_query(self, text):
            return [0.0, 1.0]

    llm, saved, path = replies(work)
    failed = []
    with builder.driver() as db:
        db.execute_query("MATCH (n) DETACH DELETE n")
        few = asyncio.Semaphore(10)

        async def one(name, text):
            async with few:
                pipeline = SimpleKGPipeline(llm=llm, driver=db, embedder=NoSearch(), from_file=False, schema=builder.SCHEMA,
                                            on_error="RAISE", perform_entity_resolution=False)
                try:
                    await pipeline.run_async(text=text, file_path=name)
                except Exception as error:
                    failed.append((name, repr(error)[:150]))

        async def all_():
            await asyncio.gather(*(one(name, text) for _, name, _, text in documents(corpus)))
        asyncio.run(all_())
        json.dump(saved, gzip.open(path, "wt"))
        ask.save(work / "raw.json", export(db))
        asyncio.run(SinglePropertyExactMatchResolver(db).run())
        before = export(db)
        ask.save(work / "before.json", before)
    ask.save(work / "docs.json", [dict(zip(("family", "file", "title", "text"), d)) for d in documents(corpus)
                                  if d[1] not in {f for f, _ in failed}])
    print(len(before["things"]), "entries,", sum(len(t["documents"]) > 1 for t in before["things"].values()), "shared,",
          len(before["links"]), "links. Not read:", failed)


def shared(work):
    graph, titles = ask.load(work / "raw.json"), {d["file"]: d["title"] for d in ask.load(work / "docs.json")}
    near, found = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for a, kind, b in graph["links"]:
        near[a].append(f"{kind} {graph['things'][b]['p'].get('name')}")
        near[b].append(f"{graph['things'][a]['p'].get('name')} {kind}")
    for i, t in graph["things"].items():
        for d in t["documents"]:
            found[f"{t['type']}/{t['p'].get('name')}"][d] += near[i][:3]
    for name, files in sorted(found.items()):
        if len(files) > 1:
            print(f"## {name}")
            for d, says in sorted(files.items()):
                print(f"   {d[4:7]} {titles[d][:45]} | {'; '.join(says[:3])[:110]}")


def fact(graph, link):
    a, kind, b = link
    return f"({graph['things'][a]['p'].get('name')})-[{kind}]->({graph['things'][b]['p'].get('name')})"


def about(graph, ids):
    out = []
    for i in ids:
        t = graph["things"][i]
        more = ", ".join(f"{k}: {v}" for k, v in t["p"].items() if k not in ("name", "id"))
        out.append(f"{t['p'].get('name')} ({t['type']}{'; ' + more if more else ''})")
    return out


def context(graph, ids, links, passages=()):
    text = "Things:\n" + "\n".join(about(graph, ids)) + "\n\nLinks:\n" + "\n".join(dict.fromkeys(fact(graph, x) for x in links))
    return ("Passages:\n" + "\n---\n".join(passages) + "\n\n" if passages else "") + text


def walk(near, ids, hops):
    """The links of these entries, then the links of what those lead to, nearest first."""
    out, seen, edge = {}, set(ids), list(ids)
    for _ in range(hops):
        beyond = []
        for i in edge:
            for link in near[i]:
                out[tuple(link)] = None
                for end in (link[0], link[2]):
                    if end not in seen:
                        seen.add(end)
                        beyond.append(end)
        edge = beyond
    return list(out)[:LINKS]


def own_part(raw, files):
    ids = [i for i, t in raw["things"].items() if set(t["documents"]) & set(files)]
    return context(raw, ids, [x for x in raw["links"] if x[0] in set(ids)])


async def reply(ai, given, question):
    return await ai("gpt-6-luna", ANSWER, f"# Context:\n{given}\n\n# Question:\n{question}\n\n# Answer:")


async def mark_one(ai, question, answers):
    """The marker sometimes leaves an answer out of its reply. Then it's asked again."""
    for left in (3, 2, 1, 0):
        try:
            return await ask.mark_one(ai, question, answers)
        except (KeyError, AssertionError, ValueError):
            if not left:
                raise


async def write(work):
    ai, docs, raw = ask.AI(), ask.load(work / "docs.json"), ask.load(work / "raw.json")
    text, of, family = {d["file"]: d["text"] for d in docs}, {d["file"]: d["family"] for d in docs}, defaultdict(list)
    for d in docs:
        family[d["family"]].append(d["file"])
    jobs = [("normal", "one", None, [d["file"]]) for d in docs]
    jobs += [("normal", "across", None, files) for kind, files in family.items() if kind != "ordinary"]
    jobs += [("aimed", "aimed", name, [f]) for name, groups in ask.load(DATA / "answers.json")["mixed"].items() for f in groups]
    path = work / "written.json"        # what is done so far, in case a run breaks
    done = ask.load(path) if path.exists() else {}
    told = lambda files: "\n\n---\n\n".join(text[f] for f in files)

    async def one(kind, task, name, files):
        job = "|".join((task, name or "", *files))
        if job in done:
            return done[job]
        asked = await ai("gpt-6.1-terra", WRITE.format(task=TASKS[task].format(name=(name or "").split("/", 1)[-1])), told(files), as_json=True)
        out = []
        for q in asked["questions"]:
            q = {"kind": kind, "task": task, "entry": name, "family": of[files[0]], "files": files,
                 "question": q["question"], "answer": str(q["answer"])}
            beside = files if q["family"] == "ordinary" else family[q["family"]]
            first = await ai("gpt-6-luna", ask.READ, f"{told(beside)}\n\n---\n\nQuestion: {q['question']}")
            alone = [await reply(ai, own_part(raw, files), q["question"]) for _ in range(2)]
            marks = await mark_one(ai, q, [first, *map(ask.blind, alone)])
            q["tried"] = "bad question" if marks[0] != "right" else "kept" if marks[1:] == ["right"] * 2 else "not in the graph"
            out.append(q)
        done[job] = out
        return out

    try:
        found = [q for group in await asyncio.gather(*(one(*j) for j in jobs)) for q in group]
    finally:
        ask.save(path, done)
        print(len(done), "of", len(jobs), f"sets written, ${ai.cost:.2f}")
    counts = defaultdict(int)
    for q in found:
        counts[f"{q['task']}: {q['tried']}"] += 1
    kept = [{k: v for k, v in q.items() if k != "tried"} for q in found if q["tried"] == "kept"]
    ask.save(DATA / "questions.json", [{"id": i, **q} for i, q in enumerate(kept)])
    ask.save(DATA / "dropped.json", counts)
    print(dict(counts), f"${ai.cost:.2f}")


def perfect(raw, answers):
    """The entries joined by type and name, as the builder does it, but with the names of data/answers.json."""
    home, out = {}, {"things": {}, "links": [], "chunks": []}
    for i, t in raw["things"].items():
        name, file = t["p"].get("name"), t["documents"][0]
        key = f"{t['type']}/{name}"
        groups = answers["mixed"].get(key, {})
        if groups.get(file, "") not in ("", min(groups.values(), default="")):
            name = f"{name} [{groups[file]}]"
        else:
            name = answers["two_names"].get(key, name)
        kept = out["things"].setdefault(f"{t['type']}/{name}", {"type": t["type"], "p": {**t["p"], "name": name}, "documents": []})
        kept["documents"] = sorted({*kept["documents"], file})
        home[i] = f"{t['type']}/{name}"
    out["links"] = sorted(map(list, {(home[a], kind, home[b]) for a, kind, b in raw["links"]}))
    out["chunks"] = [{**c, "things": sorted({home[i] for i in c["things"]})} for c in raw["chunks"]]
    return out


def ideal(work):
    ask.save(work / "perfect.json", perfect(ask.load(work / "raw.json"), ask.load(DATA / "answers.json")))


def check(corpus, work):
    from neo4j_graphrag.embeddings.base import Embedder
    from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline

    from graphsure.connectors.neo4j_graphrag import protect

    class NoSearch(Embedder):
        def embed_query(self, text):
            return [0.0, 1.0]

    llm, saved, _ = replies(work)
    had, there = len(saved), {d["file"] for d in ask.load(work / "docs.json")}

    async def go(db):
        pipeline = SimpleKGPipeline(llm=llm, driver=db, embedder=NoSearch(), from_file=False, schema=builder.SCHEMA, on_error="RAISE")
        trust = protect(pipeline, str(work / "trust.db"))
        for _, name, _, text in documents(corpus):
            if name in there:
                await pipeline.run_async(text=text, file_path=name)
        print("joined", await trust.join_names())
        return trust

    with builder.driver() as db:
        db.execute_query("MATCH (n) DETACH DELETE n")
        trust = asyncio.run(go(db))
        ask.save(work / "checked.json", export(db))
        print("new replies", len(saved) - had, "comparisons", len(trust.checker.memory.answers()), "tokens", trust.checker.memory.spent())


async def vectors(ai, texts, saved):
    new = [t for t in dict.fromkeys(texts) if t not in saved]
    parts = [new[i:i + 500] for i in range(0, len(new), 500)]
    for part, got in zip(parts, await asyncio.gather(*(ai.client.embeddings.create(model="text-embedding-3-small", input=p) for p in parts))):
        saved.update((t, d.embedding) for t, d in zip(part, got.data))
    return numpy.array([saved[t] for t in texts], dtype="float32")


def with_titles(graph, work):
    """The checked graph again, with each story's title in the names of split entries, as a user's own file names would be."""
    title = {d["file"]: d["title"] + ".txt" for d in ask.load(work / "docs.json")}
    out = json.loads(json.dumps(graph))
    for t in out["things"].values():
        for file in title:
            if f"[{file}]" in str(t["p"].get("name")):
                t["p"]["name"] = t["p"]["name"].replace(f"[{file}]", f"[{title[file]}]")
    return out


async def search(ai, work, questions):
    """{question: {graph: {setup: text}}}. The nearest entries and their links, or the nearest passages and theirs."""
    saved, found = {}, defaultdict(dict)
    asked = await vectors(ai, [q["question"] for q in questions], saved)
    for name in GRAPHS:
        if not (work / f"{'checked' if name == 'titles' else name}.json").exists():
            continue
        graph = with_titles(ask.load(work / "checked.json"), work) if name == "titles" else ask.load(work / f"{name}.json")
        ids = sorted(graph["things"], key=lambda i: (str(graph["things"][i]["p"].get("name")), graph["things"][i]["type"], graph["things"][i]["documents"]))
        things = await vectors(ai, [str(graph["things"][i]["p"].get("name")) or "?" for i in ids], saved)
        chunks = await vectors(ai, [c["text"] for c in graph["chunks"]], saved)
        near = defaultdict(list)
        for link in sorted(graph["links"], key=lambda x: fact(graph, x)):
            near[link[0]].append(link)
            near[link[2]].append(link)
        for q, v in zip(questions, asked):
            picked = [ids[n] for n in numpy.argsort(-(things @ v), kind="stable")[:ENTRIES]]
            read = [graph["chunks"][n] for n in numpy.argsort(-(chunks @ v), kind="stable")[:PASSAGES]]
            beside = [i for i in ids if any(i in c["things"] for c in read)]
            found[q["id"]][name] = {
                "graph": context(graph, picked, walk(near, picked, HOPS)),
                "step": context(graph, picked[:10], walk(near, picked[:10], 1)),
                "passages": context(graph, beside, walk(near, beside, 1), [c["text"] for c in read]),
                "entries": [f"{graph['things'][i]['type']}/{graph['things'][i]['p'].get('name')}" for i in picked],
                "links_of": sorted({f"{graph['things'][e]['type']}/{graph['things'][e]['p'].get('name')}" for i in picked for x in near[i] for e in (x[0], x[2])})}
    return found


async def answer(work):
    ai, questions = ask.AI(), ask.load(DATA / "questions.json")
    found = await search(ai, work, questions)
    ask.save(work / "contexts.json", found)
    path = work / "replies.json"
    done = ask.load(path) if path.exists() else {}
    key = lambda q, given: hashlib.sha256(f"{q['question']}\n{given}".encode()).hexdigest()
    wanted = {key(q, found[q["id"]][g][s]): (q, found[q["id"]][g][s]) for q in questions for g in GRAPHS if g in found[q["id"]] for s in SETUPS}

    async def one(k, q, given):
        done[k] = [await reply(ai, given, q["question"]) for _ in range(TIMES)]
    try:
        await asyncio.gather(*(one(k, q, given) for k, (q, given) in wanted.items() if k not in done))
    finally:
        ask.save(path, done)
        print(len(done), "of", len(wanted), f"answered, ${ai.cost:.2f}, characters",
              {s: round(numpy.mean([len(f["before"][s]) for f in found.values()])) for s in SETUPS})


async def mark(work):
    ai, questions = ask.AI(), ask.load(DATA / "questions.json")
    found, done, mixed = ask.load(work / "contexts.json"), ask.load(work / "replies.json"), ask.load(DATA / "answers.json")["mixed"]
    rows, seen = {}, []

    async def one(q):
        where = {(g, s): hashlib.sha256(f"{q['question']}\n{found[str(q['id'])][g][s]}".encode()).hexdigest()
                 for g in found[str(q["id"])] for s in SETUPS}
        texts = [(k, n, ask.blind(a)) for k in dict.fromkeys(where.values()) for n, a in enumerate(done[k])]
        random.Random(q["id"]).shuffle(texts)
        said = await mark_one(ai, q, [t for _, _, t in texts])
        got = {(k, n): m for (k, n, _), m in zip(texts, said)}
        shown = {*found[str(q["id"])]["before"]["entries"]} & mixed.keys()
        rows[q["id"]] = {"id": q["id"], "marks": {s: {g: [got[where[g, s], n] for n in range(TIMES)] for g in found[str(q["id"])]} for s in SETUPS},
                         "mixed_shown": sorted(shown), "mixed_own": sorted(n for n in shown if set(q["files"]) & mixed[n].keys())}
        seen.extend({"id": q["id"], "question": q["question"], "right": q["answer"], "answer": t, "mark": m} for (_, _, t), m in zip(texts, said))

    await asyncio.gather(*(one(q) for q in questions))
    ask.save(DATA / "marks.json", [rows[q["id"]] for q in questions])
    random.Random(1).shuffle(seen)
    ask.save(work / "marked.json", seen)
    print(len(seen), f"answers marked, ${ai.cost:.2f}")


def result():
    questions, rows = {q["id"]: q for q in ask.load(DATA / "questions.json")}, ask.load(DATA / "marks.json")
    graphs = list(rows[0]["marks"]["graph"])
    story = lambda q: q["files"][0] if len(q["files"]) == 1 else q["family"]
    kind = lambda r: questions[r["id"]]
    groups = {"normal": ([r for r in rows if kind(r)["kind"] == "normal"], story),
              "  ordinary stories": ([r for r in rows if kind(r)["kind"] == "normal" and kind(r)["family"] == "ordinary"], story),
              "  similar stories": ([r for r in rows if kind(r)["kind"] == "normal" and kind(r)["family"] != "ordinary"], story),
              "  across stories": ([r for r in rows if kind(r)["task"] == "across"], lambda q: q["id"]),
              "  shown a mixed entry with its own story": ([r for r in rows if kind(r)["kind"] == "normal" and r["mixed_own"]], story),
              "aimed": ([r for r in rows if kind(r)["kind"] == "aimed"], lambda q: q["entry"])}
    share = lambda r, s, g, what="right": 100 * numpy.mean([m == what for m in r["marks"][s][g]])
    print("percent,", " / ".join(graphs))
    for title, (some, cluster) in groups.items():
        for s in SETUPS if some else ():
            told = [f"{what} " + " / ".join(f"{numpy.mean([share(r, s, g, what) for r in some]):.1f}" for g in graphs) for what in ("right", "wrong")]
            for g in graphs[1:]:
                sums = defaultdict(lambda: [0, 0])
                for r in some:
                    sums[cluster(kind(r))][0] += share(r, s, g) - share(r, s, "before")
                    sums[cluster(kind(r))][1] += 1
                sums = numpy.array(list(sums.values()))
                drawn = sums[numpy.random.default_rng(1).integers(0, len(sums), (10000, len(sums)))].sum(axis=1)
                low, high = numpy.percentile(drawn[:, 0] / drawn[:, 1], [2.5, 97.5])
                told.append(f"{g} {sums[:, 0].sum() / sums[:, 1].sum():+.1f} ({low:+.1f} to {high:+.1f})")
            print(f"{title} | {s} | {len(some)} | " + " | ".join(told))
    print("normal questions shown a mixed entry:", sum(bool(r["mixed_shown"]) for r in groups["normal"][0]),
          "of", len(groups["normal"][0]), "| with its own story:", sum(bool(r["mixed_own"]) for r in groups["normal"][0]))
    print("questions written:", ask.load(DATA / "dropped.json"))


if __name__ == "__main__":
    step = globals()[sys.argv[1]](*(Path(a).resolve() for a in sys.argv[2:]))
    if step:
        asyncio.run(step)
