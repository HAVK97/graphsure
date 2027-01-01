"""Does the check join one thing under two names, and keep apart one acronym that means two things?

    python3 run.py build DOCS OUT     LightRAG reads the documents
    python3 run.py names OUT          the names that could be one thing, for Claude to decide on
    python3 run.py written DOCS OUT   a second graph from the same documents, with every name as it is written
    python3 run.py check DOCS OUT     the product's check, on all documents as one graph. Prints no answers.
    python3 run.py compare OUT        data/verdicts.json against what the check did
    python3 run.py glossary DOCS OUT  a look afterwards: the `written` graph again, with two glossaries

Needs graphsure and lightrag. Settings: OPENAI_API_KEY, JUDGE_KEY. The documents come from data/sources.txt.
"""

import asyncio
import difflib
import itertools
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from graphsure import Checker, Thing
from graphsure.memory import AND
from graphsure.pairs import doubts_about_names
from graphsure.spelled import base, plain, singular

HERE = Path(__file__).resolve().parent


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def save(path, items):
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items))


def build(docs, out):
    from lightrag import LightRAG
    from lightrag.llm.openai import openai_complete_if_cache, openai_embed

    found = []

    async def complete(prompt, system_prompt=None, history_messages=None, **kwargs):
        return await openai_complete_if_cache("gpt-6-luna", prompt, system_prompt=system_prompt,
                                              history_messages=history_messages or [], reasoning_effort="low", **kwargs)

    async def record(key, text, nodes, edges):
        found.extend({"kind": "thing", "chunk": key, "text": text, "thing": name, "type": r["entity_type"],
                      "fact": r["description"], "file": r["file_path"]} for name, rs in nodes.items() for r in rs)
        return nodes, edges

    async def go():
        (out / "graph").mkdir(parents=True, exist_ok=True)
        rag = LightRAG(working_dir=str(out / "graph"), llm_model_func=complete, llm_model_name="gpt-6-luna",
                       embedding_func=openai_embed, kg_extraction_validator=record)
        await rag.initialize_storages()
        paths = sorted(docs.iterdir())
        await rag.ainsert([p.read_text() for p in paths], file_paths=[p.name for p in paths])
        await rag.finalize_storages()

    asyncio.run(go())
    save(out / "found.jsonl", sorted(found, key=lambda x: (x["file"], x["chunk"], x["thing"])))


def files_of(out):
    files = defaultdict(set)
    for x in rows(out / "found.jsonl"):
        if x["kind"] == "thing":
            files[x["thing"]].add(x["file"])
    return files


def is_acronym(name):
    return bool(re.fullmatch(r"[^\W\d_][\w&./-]{1,9}", name)) and sum(c.isupper() for c in name) >= 2


def could_be(a, b):
    """Wider than the product's own rule on purpose: letters in order, or spelling that is 80% alike."""
    for short, full in ((a, b), (b, a)):
        want, words = re.sub(r"[^a-z0-9]|(?<=[A-Z])s$", "", short if short.islower() else re.sub(r"s$", "", short).lower()), full.split()
        if is_acronym(short) and len(words) > 1 and want and plain(full)[:1] == want[0]:
            letters = iter(re.sub(r"[^a-z0-9]", "", full.lower()))
            starts = {w[0].lower() for w in re.findall(r"\w+", full)}
            if all(c in letters for c in want) and sum(c in starts for c in want) >= len(want) - 1:
                return "acronym"
    if plain(a) != plain(b) and singular(a) == singular(b):
        return ""
    if base(a) == base(b) or difflib.SequenceMatcher(None, plain(a), plain(b)).ratio() >= 0.8:
        return "alike"
    return ""


def names(out):
    files = files_of(out)
    groups = defaultdict(list)
    for a, b in itertools.combinations(sorted(files), 2):
        if why := could_be(a, b):
            groups[why].append((a, b))
    facts = defaultdict(dict)
    for x in rows(out / "found.jsonl"):
        facts[x["thing"]].setdefault(x["file"], x["fact"])
    print("## Every acronym, with what the graph says")
    for name in sorted(filter(is_acronym, files)):
        print(f"{name}: " + " | ".join(f"{f[:-3]}: {x[:90]}" for f, x in sorted(facts[name].items())))
        print("     could be: " + "; ".join(b if a == name else a for a, b in groups["acronym"] if name in (a, b)))
    print("## Alike")
    for a, b in groups["alike"]:
        print(f"{a} [{len(files[a])}] | {b} [{len(files[b])}]")


def meanings():
    """data/written.json: acronym -> {start of a file name: its full names there}"""
    return json.loads((HERE / "data" / "written.json").read_text())


def means(starts, file):
    return next((start for start in starts if file.startswith(start)), None)


def written(docs, out):
    """One thing for each acronym and full name in written.json, in each document that writes it."""
    out.mkdir(exist_ok=True)
    found = []
    for path in sorted(docs.iterdir()):
        text = path.read_text()
        for name in dict.fromkeys(n for short, starts in meanings().items()
                                  for n in (short, *itertools.chain(*starts.values()))):
            pattern = re.escape(name).replace(r"\ ", r"\s+")
            case = 0 if name in meanings() else re.I
            if at := re.search(rf"(?<!\w){pattern}{'s?' if not case else ''}(?!\w)", text, case):
                start = max(0, at.start() - 2500)
                found.append({"thing": name, "file": path.name, "type": "thing", "text": text[start:start + 5000],
                              "chunk": "", "kind": "thing", "fact": ""})
    save(out / "found.jsonl", found)
    verdicts = {"acronyms": {}, "names": {}}
    for short, starts in meanings().items():
        verdicts["acronyms"][short] = {x["file"]: f"{starts[means(starts, x['file'])][0]}" for x in found
                                       if x["thing"] == short and means(starts, x["file"]) is not None}
        for full in starts.values():
            verdicts["names"].update(dict.fromkeys(full, full[0]))
    (out / "verdicts.json").write_text(json.dumps(verdicts, indent=1))
    print(len(found), "mentions")


def glossary(docs, out):
    """A look afterwards: a full glossary, then one that gives each acronym with two meanings only its first."""
    full = {name: list(starts.values()) for name, starts in meanings().items()}
    for label, entries in (("every meaning", [(short, *names) for short, sets in full.items() for names in sets]),
                           ("first meaning only", [(short, *sets[0]) for short, sets in full.items()])):
        path, to = out / "glossary.txt", out / f"glossary-{label.split()[0]}"
        path.write_text("\n".join(f"{short} = {'; '.join(names)}" for short, *names in entries))
        to.mkdir(exist_ok=True)
        for name in ("found.jsonl", "verdicts.json"):
            (to / name).write_text((out / name).read_text())
        check(docs, to, path)
        print("==", label)
        compare(to)


def check(docs, out, terms=None):
    things = {}
    for x in rows(out / "found.jsonl"):
        things.setdefault((x["file"], x["thing"]), Thing(x["thing"], x["file"], x["text"], x["type"]))
    if (out / "check.db").exists():
        raise SystemExit("check.db is already there, and old decisions would be reused.")
    checker = Checker(str(out / "check.db"), glossary=terms)
    report = checker.check([], {p.name: p.read_text() for p in sorted(docs.iterdir())},
                           [things[key] for key in sorted(things)])
    save(out / "result.jsonl", ({"name": name, "file": file, "identity": identity}
                                for (name, file), identity in sorted(report.names.items())))
    asked = [sorted({m["name"] for i in pair for m in checker.memory.of_identity(i) if m["node"] in node.split(AND)})
             for pair, node in doubts_about_names(checker.memory).items()]
    joins = [{"kept": r["into_identity"], "names": r["node"].split(AND), "who": r["who"]} for r in checker.memory.asked()]
    (out / "did.json").write_text(json.dumps({"asked": asked, "joins": joins, "comparisons": report.comparisons,
                                              "tokens": report.tokens}, indent=1, ensure_ascii=False))
    print("Checked. Judge first, then run compare.")


def compare(out):
    """verdicts: {"acronyms": {name: meaning, or {file: meaning}}, "names": {name: meaning}}. A name that isn't
    listed means only itself. "unclear" is left out."""
    own = out / "verdicts.json"
    verdicts = json.loads((own if own.exists() else HERE / "data" / "verdicts.json").read_text())
    listed = {**verdicts["names"], **verdicts["acronyms"]}

    def meaning(name, file):
        found = listed.get(name, name)
        return found.get(file, "unclear") if isinstance(found, dict) else found

    held = defaultdict(lambda: defaultdict(set))   # identity -> name -> meanings
    where = defaultdict(lambda: defaultdict(set))  # meaning -> name -> identities
    result = rows(out / "result.jsonl")
    for x in result:
        m = meaning(x["name"], x["file"])
        held[x["identity"]][x["name"]].add(m)
        where[m][x["name"]].add(x["identity"])
    joined, wrong, unclear = 0, [], []
    for identity, inside in held.items():
        for a, b in itertools.combinations(sorted(inside), 2):
            if "unclear" in inside[a] | inside[b]:
                unclear.append((a, b))
                continue
            joined += 1
            if not inside[a] & inside[b]:
                wrong.append((identity, a, b))
    print(f"Wrong joins: {len(wrong)} of {joined} ({len(wrong) / max(joined, 1):.1%})", wrong, "| unclear, left out:", unclear)

    did = json.loads((out / "did.json").read_text())
    asked = {frozenset(x) for x in did["asked"]}
    by_itself, with_asking, every, missed = 0, 0, 0, []
    for m, found in where.items():
        for a, b in itertools.combinations(sorted(found), 2):
            if m != "unclear" and (a in verdicts["acronyms"]) != (b in verdicts["acronyms"]):
                every += 1
                done = bool(found[a] & found[b])
                by_itself += done
                with_asking += done or frozenset((a, b)) in asked
                if not done:
                    missed.append((a, b, "asked" if frozenset((a, b)) in asked else "missed"))
    print(f"Acronyms and full names: joined {by_itself} of {every} ({by_itself / every:.0%}), "
          f"joined or asked {with_asking} ({with_asking / every:.0%})", *missed, sep="\n  ")

    now = {(x["name"], x["file"]): x["identity"] for x in result}
    apart = total = split = same = 0
    slips = []
    for name in verdicts["acronyms"]:
        files = sorted(f for n, f in now if n == name)
        for a, b in itertools.combinations(files, 2):
            pair = meaning(name, a), meaning(name, b)
            if "unclear" in pair:
                continue
            differ = now[name, a] != now[name, b]
            if pair[0] != pair[1]:
                total, apart = total + 1, apart + differ
                if not differ:
                    slips.append((name, a, b))
            else:
                same, split = same + 1, split + differ
    print(f"One acronym, two meanings: kept apart {apart} of {total} ({apart / max(total, 1):.0%})", slips)
    print(f"One acronym, one meaning: split {split} of {same}")
    alike = [(a, b, bool(found[a] & found[b]), frozenset((a, b)) in asked) for m, found in where.items() if m != "unclear"
             for a, b in itertools.combinations(sorted(found), 2) if a not in verdicts["acronyms"] and b not in verdicts["acronyms"]]
    print(f"Other names that are one thing: joined {sum(x[2] for x in alike)} of {len(alike)}, asked {sum(x[3] for x in alike)}")
    print(f"Joins by: " + ", ".join(f"{w} {sum(j['who'] == w for j in did['joins'])}" for w in ("document", "glossary", "check")),
          "| comparisons", did["comparisons"], "tokens", did["tokens"])


if __name__ == "__main__":
    globals()[sys.argv[1]](*map(Path, sys.argv[2:]))
