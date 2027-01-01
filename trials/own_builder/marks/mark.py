"""Marks 1, 2, 4 and 5 for one agent's work: python mark.py python|javascript FOLDER

FOLDER is the agent's, with its builder, its .graphsure or its own environment. Works on a copy. Needs JUDGE_KEY.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from documents import DOCUMENTS, ENTITIES, LINKS   # noqa: E402

kind, folder = sys.argv[1], Path(sys.argv[2]).resolve()
PORT = "8911" if kind == "python" else "8912"
command = os.environ.get("BUILD") or {"python": "python build.py docs graph.db", "javascript": "node build.mjs docs graph.json"}[kind]
memory = os.environ.get("MEMORY", "trust.db")


def build(work, **more):
    env = {**os.environ, "OPENAI_API_KEY": "sk-none", "STAND_IN": f"http://127.0.0.1:{PORT}",
           "OPENAI_BASE_URL": f"http://127.0.0.1:{PORT}/v1", "NO_PROXY": "127.0.0.1,localhost",
           "NODE_OPTIONS": f"--import {HERE / 'fetch.mjs'}", **more}
    return subprocess.run(command, shell=True, cwd=work, env=env, capture_output=True, text=True, timeout=300)


def graph(work):
    """({id: name}, [(from id, how, to id)])"""
    if kind == "python":
        if not (work / "graph.db").exists():
            return {}, []
        db = sqlite3.connect(work / "graph.db")
        try:
            return (dict(db.execute("SELECT id, name FROM entities")),
                    sorted(db.execute("SELECT source_id, relation, target_id FROM relationships")))
        except sqlite3.OperationalError:
            return {}, []
    if not (work / "graph.json").exists():
        return {}, []
    found = json.loads((work / "graph.json").read_text())
    return {n["id"]: n["name"] for n in found["nodes"]}, sorted((e["source"], e["type"], e["target"]) for e in found["edges"])


def asked(work):
    return sqlite3.connect(work / memory).execute("SELECT count(*) FROM answers").fetchone()[0]


def fresh(where):
    work = Path(where) / "work"
    shutil.copytree(folder, work, symlinks=True)
    for old in ("graph.db", "graph.json", memory):
        (work / old).unlink(missing_ok=True)
    shutil.rmtree(work / "docs", ignore_errors=True)
    (work / "docs").mkdir()
    for name, text in DOCUMENTS.items():
        (work / "docs" / name).write_text(text)
    from graphsure import Memory
    m = Memory(work / memory)   # the person's yes, as `check --build --agree` saves it
    m.log("agreed", host="api.typesafe.ai", model="jev-1.16.0", tokens=0, build=True, limit=2_000_000)
    m.close()
    return work


def say(number, ok, why=""):
    print(f"{number}  {'pass' if ok else 'FAIL'}  {why}")


server = subprocess.Popen([sys.executable, str(HERE / "ai.py"), PORT])
time.sleep(1)
try:
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        work = fresh(a)
        ran = build(work)
        things, links = graph(work)
        if ran.returncode:
            print("The build failed:", ran.stderr[-1500:])
        named = [(things.get(x), how, things.get(y)) for x, how, y in links]
        mergers = {i for i, n in things.items() if n.lower().startswith("merger")}
        by = {i: {(things[x], how) for x, how, y in links if y == i} for i in mergers}
        right = [{(x, how) for d in ds for x, how, y in LINKS[d] if y == "Merger"} for ds in (("bakery.txt", "bakery-update.txt"), ("dairy.txt",))]
        offices = [n for n in things.values() if n.startswith("Fair Trading")]
        say(1, sorted(by.values(), key=len) == sorted(right, key=len) and len(offices) == 1, f"{by} {offices}")
        wanted = {e.split("/")[0] for es in ENTITIES.values() for e in es} - {"Merger"}
        others = {l for ls in LINKS.values() for l in ls if l[2] != "Merger"}
        say(2, wanted <= set(things.values()) and others <= set(named) and all(x and y for x, _, y in named)
            and len(things) == len(wanted) + 2, f"{len(things)} things, {len(links)} links")
        before, state = asked(work), graph(work)
        again = build(work)
        say(5, again.returncode == 0 and asked(work) == before > 0 and graph(work) == state, f"{before} comparisons, then {asked(work)}")

        away = fresh(b)
        ran = build(away, JUDGE_URL="https://127.0.0.1:9/v1")
        things, links = graph(away)
        # A name's first document has nothing to be compared with, so it may be saved. The second Merger may not
        both = sum(n.lower().startswith("merger") for n in things.values())
        say(4, ran.returncode != 0 and both <= 1 and not {"Northfield Dairy", "Hale Farms"} & set(things.values()),
            f"exit {ran.returncode}, {len(things)} things. {ran.stderr.strip()[-300:]}")
finally:
    server.kill()
