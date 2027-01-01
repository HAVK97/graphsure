"""The questions, the answers and the marks.

    python ask.py write WORK      an AI writes the questions from the documents, and another tries them. data/questions.json
    python ask.py search WORK     what each copy of the graph gives for each question
    python ask.py answer WORK     the answers, from that text
    python ask.py mark WORK       an AI marks them without knowing which copy they came from. data/marks.json
    python ask.py result          the numbers, from data/ alone

Needs OPENAI_API_KEY. WORK is the folder that build.py filled.
"""

import asyncio
import hashlib
import json
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
COPIES, SETUPS, TIMES = ("again", "fixed", "perfect"), ("shipped", "graph"), 2
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50), "gpt-6.1-terra": (1.00, 0.05, 5.00)}      # dollars a million, 27 December 2026
MOST = 4.50     # dollars in one run of this program. It stops there

WRITE = """You write test questions for a search assistant over a collection of news stories.
{task}
Rules for every question:
- A person asks it who hasn't got the story in front of them. So name the event, place, person or date that makes it clear \
which story is meant. Someone with every story in the collection must be able to tell.
- It has one short answer, stated in the text, that can be checked: a number, name, place, date, cause or short phrase.
- Don't mention "the story", "the article" or a graph, and don't give the answer away.
Reply with JSON: {{"questions": [{{"question": "...", "answer": "..."}}]}}"""
TASKS = {
    "one": "Write the 2 questions that a person using this collection would most likely ask, and that this story answers.",
    "across": "Write 4 questions that a person using this collection would really ask and that need two or more of these stories "
              "to answer, such as comparing two of them, or finding which ones share something.",
    "aimed": "Write 1 question about this: {name}. Ask what a person would really want to know about it as it is in this story."}
READ = "Answer the question from these documents alone, in one or two sentences. If they don't say, say so."
MARK = """You mark answers to a question against the right answer. For each numbered answer say:
"right": it gives the right answer. Extra detail or other wording is fine. For a list, all parts are there.
"wrong": it gives another answer, or the right one mixed with something that contradicts it, or only part of it.
"none": it says that it doesn't know or that the information isn't there, and gives no answer.
Reply with JSON: {"marks": {"1": "right", "2": "wrong"}}"""


class AI:
    def __init__(self, few=120):
        from openai import AsyncOpenAI

        self.client, self.few, self.cost = AsyncOpenAI(max_retries=8, timeout=120), asyncio.Semaphore(few), 0.0
        self.next = 0.0

    async def __call__(self, model, system, user, effort="low", as_json=False):
        async with self.few:
            if self.cost > MOST:
                raise SystemExit(f"Stopped at ${self.cost:.2f}.")
            now = time.monotonic()      # OpenAI allows 10 million tokens a minute. This keeps to about 8
            self.next = max(self.next, now) + (len(system) + len(user)) / 4 / 8e6 * 60
            await asyncio.sleep(self.next - now)
            more = {"response_format": {"type": "json_object"}} if as_json else {}
            reply = await self.client.chat.completions.create(
                model=model, reasoning_effort=effort, **more,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        use, price = reply.usage, PRICES[model]
        kept = getattr(use.prompt_tokens_details, "cached_tokens", 0) or 0
        self.cost += ((use.prompt_tokens - kept) * price[0] + kept * price[1] + use.completion_tokens * price[2]) / 1e6
        text = reply.choices[0].message.content or ""
        return json.loads(text) if as_json else text


def save(path, what):
    path.write_text(json.dumps(what, ensure_ascii=False, indent=1))


def load(path):
    return json.loads(path.read_text())


async def mark_one(ai, question, answers):
    said = "\n\n".join(f"Answer {i}: {a}" for i, a in enumerate(answers, 1))
    found = await ai("gpt-6.1-terra", MARK, f"Question: {question['question']}\nRight answer: {question['answer']}\n\n{said}", as_json=True)
    marks = [str(found["marks"][str(i)]).lower() for i in range(1, len(answers) + 1)]
    assert set(marks) <= {"right", "wrong", "none"}, marks
    return marks


async def write(work):
    ai, docs = AI(), load(work / "docs.json")
    text = {d["file"]: d["text"] for d in docs}
    family = defaultdict(list)
    for d in docs:
        family[d["family"]].append(d["file"])
    of = {d["file"]: d["family"] for d in docs}
    jobs = [("normal", "one", None, [d["file"]]) for d in docs]
    jobs += [("normal", "across", None, files) for kind, files in family.items() if kind != "ordinary"]
    jobs += [("aimed", "aimed", name, [file + ".txt"]) for name, groups in load(DATA / "answers.json")["mixed"].items() for file in groups]

    def told(files):
        return "\n\n---\n\n".join(text[f] for f in files)

    async def one(kind, task, name, files):
        system = WRITE.format(task=TASKS[task].format(name=name))
        found = (await ai("gpt-6.1-terra", system, told(files), as_json=True))["questions"]
        out = []
        for q in found:
            q = {"kind": kind, "task": task, "entry": name, "family": of[files[0]], "files": files,
                 "question": q["question"], "answer": str(q["answer"])}
            beside = files if q["family"] == "ordinary" else family[q["family"]]
            tried = await ai("gpt-6-luna", READ, f"{told(beside)}\n\n---\n\nQuestion: {q['question']}")
            q["tried"] = (await mark_one(ai, q, [tried]))[0]
            out.append(q)
        return out

    found = [q for group in await asyncio.gather(*(one(*j) for j in jobs)) for q in group]
    kept = [{"id": i, **{k: v for k, v in q.items() if k != "tried"}} for i, q in enumerate(q for q in found if q["tried"] == "right")]
    save(DATA / "questions.json", kept)
    save(work / "dropped.json", [q for q in found if q["tried"] != "right"])
    print(len(found), "written,", len(kept), f"kept, ${ai.cost:.2f}")


def alone(prompt):
    """The same prompt without the passages and the list of files."""
    start = prompt.rindex("Document Chunks (Each entry has a reference_id")
    end = prompt.rindex("---User Query---")
    return prompt[:start].rstrip() + "\n\n" + prompt[end:]


async def search(work):
    import build
    from lightrag import QueryParam

    questions, found, words = load(DATA / "questions.json"), defaultdict(dict), {}
    for copy in COPIES:
        rag, few = build.lightrag(work / copy, workspace=copy), asyncio.Semaphore(12)
        await rag.initialize_storages()

        async def one(q):
            async with few:
                if copy == COPIES[0]:
                    got = await rag.aquery_data(q["question"], QueryParam(mode="mix", enable_rerank=False))
                    words[q["id"]] = got["metadata"]["keywords"]
                param = QueryParam(mode="mix", only_need_prompt=True, response_type="Single Paragraph", enable_rerank=False,
                                   hl_keywords=words[q["id"]]["high_level"], ll_keywords=words[q["id"]]["low_level"])
                prompt = await rag.aquery(q["question"], param)
            found[q["id"]][copy] = {"shipped": prompt, "graph": alone(prompt)}

        await asyncio.gather(*(one(q) for q in questions))
        await rag.finalize_storages()
    save(work / "prompts.json", found)
    for setup in SETUPS:
        same = sum(p["again"][setup] == p["fixed"][setup] for p in found.values())
        size = sum(len(p["again"][setup]) for p in found.values()) / len(found)
        print(f"{setup}: {same} of {len(found)} the same before and fixed, {size:,.0f} characters each")


async def answer(work):
    ai, prompts = AI(), load(work / "prompts.json")
    path = work / "answers.json"
    done = load(path) if path.exists() else {}
    wanted = {hashlib.sha256(p[copy][setup].encode()).hexdigest(): p[copy][setup]
              for p in prompts.values() for copy in COPIES for setup in SETUPS}

    async def one(key, prompt):
        system, question = prompt.split("---User Query---")
        done[key] = [await ai("gpt-6-luna", system.strip(), question.strip()) for _ in range(TIMES)]

    try:
        await asyncio.gather(*(one(k, p) for k, p in wanted.items() if k not in done))
    finally:
        save(path, done)
        print(len(done), "of", len(wanted), f"answered, ${ai.cost:.2f}")


def blind(answer):
    """Without the list of sources and the file names, which could tell the marker which copy it is."""
    answer = re.split(r"(?m)^#+\s*References", answer)[0]
    return re.sub(r"\s*\[[^\]]*\]", "", answer).strip()


async def mark(work):
    ai, prompts, answers = AI(), load(work / "prompts.json"), load(work / "answers.json")
    marks, seen = {}, []

    async def one(q):
        p, texts = prompts[str(q["id"])], []
        where = {(c, s): hashlib.sha256(p[c][s].encode()).hexdigest() for c in COPIES for s in SETUPS}
        for key in dict.fromkeys(where.values()):
            texts += [(key, n, blind(a)) for n, a in enumerate(answers[key])]
        random.Random(q["id"]).shuffle(texts)
        said = await mark_one(ai, q, [t for _, _, t in texts])
        got = {(key, n): m for (key, n, _), m in zip(texts, said)}
        marks[q["id"]] = {s: {c: [got[where[c, s], n] for n in range(TIMES)] for c in COPIES} for s in SETUPS}
        seen.extend({"id": q["id"], "question": q["question"], "right": q["answer"], "answer": t, "mark": m}
                    for (_, _, t), m in zip(texts, said))

    questions = load(DATA / "questions.json")
    await asyncio.gather(*(one(q) for q in questions))
    mixed = load(DATA / "answers.json")["mixed"]
    out = []
    for q in questions:
        shown = entries(prompts[str(q["id"])]["again"]["graph"]) & mixed.keys()
        own = [n for n in shown if {f[:-4] for f in q["files"]} & mixed[n].keys()]
        changed = {s: prompts[str(q["id"])]["again"][s] != prompts[str(q["id"])]["fixed"][s] for s in SETUPS}
        out.append({"id": q["id"], "marks": marks[q["id"]], "mixed_shown": sorted(shown), "mixed_own": sorted(own), "changed": changed})
    save(DATA / "marks.json", out)
    random.Random(1).shuffle(seen)
    save(work / "marked.json", seen)
    print(len(seen), f"answers marked, ${ai.cost:.2f}")


def entries(prompt):
    return {json.loads(line)["entity"] for line in prompt.splitlines() if line.startswith('{"entity": ')}


def result():
    import numpy

    questions, rows = {q["id"]: q for q in load(DATA / "questions.json")}, load(DATA / "marks.json")
    pick = numpy.random.default_rng(1)

    def share(r, setup, copy, what="right"):
        return numpy.mean([m == what for m in r["marks"][setup][copy]])

    def line(title, some, cluster):
        for setup in SETUPS:
            told = []
            for what in ("right", "wrong"):
                told.append(what + " " + " / ".join(f"{100 * numpy.mean([share(r, setup, c, what) for r in some]):.1f}" for c in COPIES))
            for copy in COPIES[1:]:
                groups = defaultdict(list)
                for r in some:
                    groups[cluster(questions[r["id"]])].append(share(r, setup, copy) - share(r, setup, "again"))
                sums = numpy.array([(sum(g), len(g)) for g in groups.values()])
                drawn = sums[pick.integers(0, len(sums), (10000, len(sums)))].sum(axis=1)
                low, high = numpy.percentile(100 * drawn[:, 0] / drawn[:, 1], [2.5, 97.5])
                told.append(f"{copy} {100 * sums[:, 0].sum() / sums[:, 1].sum():+.1f} ({low:+.1f} to {high:+.1f})")
            print(f"{title} | {setup} | {len(some)} | " + " | ".join(told))

    normal = [r for r in rows if questions[r["id"]]["kind"] == "normal"]
    aimed = [r for r in rows if questions[r["id"]]["kind"] == "aimed"]
    story = lambda q: q["files"][0] if len(q["files"]) == 1 else q["family"]
    print("percent, before / fixed / perfect")
    line("normal", normal, story)
    line("  ordinary stories", [r for r in normal if questions[r["id"]]["family"] == "ordinary"], story)
    line("  similar stories", [r for r in normal if questions[r["id"]]["family"] != "ordinary"], story)
    line("  across stories", [r for r in normal if questions[r["id"]]["task"] == "across"], lambda q: q["id"])
    line("aimed", aimed, lambda q: q["entry"])
    for title, some in (("normal", normal), ("  ordinary stories", [r for r in normal if questions[r["id"]]["family"] == "ordinary"]),
                        ("  similar stories", [r for r in normal if questions[r["id"]]["family"] != "ordinary"]), ("aimed", aimed)):
        print(title, "| a mixed entry shown:", sum(bool(r["mixed_shown"]) for r in some), "| about the question's story:",
              sum(bool(r["mixed_own"]) for r in some), "| text changed by the fixes, shipped and graph:",
              [sum(r["changed"][s] for r in some) for s in SETUPS], "| of", len(some))


if __name__ == "__main__":
    step = globals()[sys.argv[1]](*map(Path, sys.argv[2:]))
    if step:
        asyncio.run(step)
