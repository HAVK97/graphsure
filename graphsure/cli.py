"""The commands. Each one runs to the end without stopping for an answer, so a coding agent can use them too.

    graphsure example      see it work on a tiny made-up graph. Needs no key and sends nothing
    graphsure connect      say where your graph is, and see that it is read correctly
    graphsure check        look for things that were mixed up. Shows what is sent and the cost first
    graphsure watch        keep a graph right by itself: notice changed files, update, check, within a limit you set
    graphsure questions    settle the ones it wasn't sure about
    graphsure dashboard    one live page: health, questions, fixes and history. It follows your graph as it changes
    graphsure report       one page: how healthy is the graph, and what needs you?
    graphsure fix          a corrected copy, with the clear mistakes put right. Shows them first
    graphsure labels       the trust labels, for an AI to read
    graphsure names        for your own builder: the name to save each thing under, just before it saves

They leave 0 when done, 1 when something is wrong, and 3 when a person must agree before anything is sent.
"""

import argparse
import hashlib
import json
import logging
import os
import shlex
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from .checker import MOST_THINGS, Checker
from .connectors import MappingError, connect
from .connectors import mapping as maps
from .connectors.building import NotAgreed, checker_for
from .cost import DAYS, PRICES, CappedJudge, OverLimit, agreed_to_build, build_plan, money, plan, spent_lately
from .fixes import Fixes, FixError
from .folder import Folder
from .formats import Thing
from .judge import Judge, JudgeError, caution, goes_to, no_key
from .memory import DIFFERENT, NOT_SURE, SAME, Memory
from .questions import MOST, Questions, fact_counts
from .report import LINKS, as_json, as_page, as_text, count, look, remember, versions_of
from .screen import ask
from .tryout import SavedJudge, copy_to
from .watch import (ASK, EVERY, READY, SAME as UNCHANGED, WAITS, Paused, Watcher, agreed_to_watch, only_one, said, say_state,
                    the_yes)

DONE, WRONG, AGREE = 0, 1, 3
SETTINGS = {"memory", "documents", "glossary", "most_things"}   # the [check] section of the mapping file


class Stop(Exception):
    """Something is wrong, and the message says what to do."""


class NoJudge:
    """For the commands that never ask a judge."""

    model, host, is_local, limits = "none", "", True, None

    def same_thing(self, a, b):
        raise JudgeError("This command doesn't ask the judge. Run `graphsure check`.")


class Graph:
    """The graph a mapping file describes, with the settings beside it. Without a mapping, only a memory file."""

    def __init__(self, args):
        self.file = Path(args.graph)
        self.store, self.tool, settings = None, "", {}
        if self.file.is_file() or not getattr(args, "memory", None):
            if not self.file.is_file():
                raise Stop(f"There is no {self.file} here. Run `graphsure connect` to make one. If your graph is "
                           "checked while it is built, as with LightRAG, use --memory with its memory file.")
            found = maps.read(self.file)
            settings = found.pop("check", {})
            wrong = sorted(set(settings) - SETTINGS) if isinstance(settings, dict) else ["check"]
            if wrong:
                raise Stop(f"{self.file}: [check] can only have {', '.join(sorted(SETTINGS))}, not {', '.join(wrong)}.")
            self.tool = found.get("tool", "")
            self.store = connect(found)
            self.store.file = self.file
        self.memory = Path(getattr(args, "memory", None) or settings.get("memory") or self.file.with_suffix(".trust.db"))
        documents = getattr(args, "documents", None) or settings.get("documents")
        self.folder = Folder(documents) if documents else None
        self.glossary = settings.get("glossary")
        self.most_things = settings.get("most_things", MOST_THINGS)
        if self.most_things == "all":
            self.most_things = None
        elif type(self.most_things) is not int or self.most_things < 1:
            raise Stop(f'{self.file}: most_things in [check] must be a number, 1 or more, or "all".')
        self.followed = []   # the documents whose own files the last check compared with

    @property
    def title(self):
        if self.store is None:
            return str(self.memory.resolve())
        here = Path(self.store.address).resolve() if self.tool in ("files", "sqlite") else self.store.address
        return f"{self.tool} graph at {here}"

    def checker(self, judge=None, memory=None, new=False):
        if memory is None:
            if not new and not self.memory.is_file():
                raise Stop("This graph hasn't been checked yet. Run `graphsure check`.")
            memory = Memory(self.memory)
        return Checker(memory, judge or NoJudge(), quiet=True, glossary=self.glossary,
                       most_things=self.most_things)

    def check(self, checker):
        facts, sources, things = self.store.read()
        passages = {}
        for t in things:
            passages.setdefault(t.source, t.text)
        files = self.folder.texts(sources, passages, checker.memory) if self.folder else {}
        self.followed = sorted(files)
        return self.store.check(checker, files)


# example

def do_example(args):
    """The whole check on a made-up graph, with the judge's saved answers. No key, and nothing is sent."""
    folder = Path(args.folder)
    if folder.exists():
        raise Stop(f"{folder} is already here, so nothing was changed. Delete it, or give another name: graphsure example OTHER-NAME")
    copy_to(folder)
    judge = SavedJudge()
    say(f"Five made-up news stories, and the graph an AI might build from them. They are in {folder}.\n"
        f"Nothing is sent and you need no key: the AI's answers were saved when we asked {judge.model} on {judge.asked}.\n")
    here = os.getcwd()
    os.chdir(folder)  # its graph.toml counts paths from the folder it is in
    try:
        graph = Graph(argparse.Namespace(graph="graph.toml"))
        checker = graph.checker(judge, new=True)
        graph.check(checker)
        checker.memory.log("checked", host=judge.host, model=judge.model, tokens=0, local=True, files=graph.followed, stopped=False)
        health = look(checker, graph.store, graph.folder).summary()
        remember(checker.memory, health)
        fixes = Fixes(graph.store, checker).plan()
        say("What it found, with the words that show why:\n")
        say(_fixes_shown(fixes, True))
        say("\nIt also noticed:")
        for need in health["needs_you"]:
            if need["what"] in ("questions", "unused files"):
                say(f"  - {need['title']}: " + ", ".join(x["name"] for x in need["items"]))
        say(f"\nNot covered:\n  - {LINKS}")
        checker.close()
    finally:
        os.chdir(here)
    say(f"\nLook around. None of these need a key:\n  cd {shlex.quote(str(folder))}\n"
        "  graphsure dashboard     one page with all of it\n"
        "  graphsure questions     settle the one it wasn't sure about\n"
        "  graphsure fix           make a corrected copy")
    return DONE, {"folder": str(folder), "sent": False, "report": health, "fixes": fixes}


# connect

def do_connect(args):
    path = Path(args.graph)
    if args.tool and path.exists():
        raise Stop(f"{path} is already here, so nothing was changed. Edit it, or give the new one a name with --graph.")
    if not args.tool and not path.exists():
        raise Stop(f"There is no {path} yet. Say what your graph is in, for example:\n"
                   "  graphsure connect --tool neo4j --url neo4j://localhost:7687 --user neo4j\n"
                   "  graphsure connect --tool postgres --url 'postgresql://me:${PGPASSWORD}@localhost/mydb'\n"
                   "  graphsure connect --tool files --folder export\n"
                   f"Tools: {', '.join(maps.CONNECTION)}. LightRAG is different: it is checked while it builds. See docs/manual.md.")
    if args.tool:
        _write_mapping(args, path)
    graph = Graph(args)
    preview = graph.store.preview()
    counted = graph.store.count()
    say(preview)
    say(f"\nConnected to the {graph.title}. It has {count(counted['things'], 'thing', 'things')} and "
        f"{count(counted['links'], 'link', 'links')} from {count(counted['sources'], 'document', 'documents')}." + (f" {counted['skipped']:,} rows can't be checked, because they have no "
                                                "name, document or passage." if counted["skipped"] else ""))
    unmatched = graph.folder and graph.folder.unused(graph.store.read()[1]) is None
    if unmatched:
        say(f"None of the files in {graph.folder.path} have names that match the graph's documents, so files that added "
            "nothing can't be listed.")
    say("If the names and passages above look right, run `graphsure check`. Nothing has been sent anywhere.")
    return DONE, {"graph": str(path), "address": graph.store.address, **counted, "preview": preview}


def _write_mapping(args, path):
    if args.tool not in maps.CONNECTION:
        raise Stop(f"--tool must be one of {', '.join(maps.CONNECTION)}, not {args.tool!r}.")
    given = {"url": args.url, "user": args.user, "database": args.database, "graph": args.graph_name, "host": args.host,
             "port": args.port, "path": args.path, "folder": args.folder}
    given = {key: value for key, value in given.items() if value is not None}
    allowed = maps.CONNECTION[args.tool]
    for key in given:
        if key not in allowed:
            raise Stop(f"{args.tool} doesn't use --{'graph-name' if key == 'graph' else key}. It uses: "
                       + ", ".join("--graph-name" if k == "graph" else f"--{k}" for k in sorted(allowed - {'password'})) + ".")
    if "password" in allowed and args.user:
        given["password"] = "${" + (args.password_from or f"{args.tool.upper()}_PASSWORD") + "}"
    language = maps.LANGUAGE.get(args.tool, "cypher")
    start = {"tool": args.tool, **given}
    settings = {key: value for key in ("documents", "glossary", "memory") if (value := getattr(args, key, None))}
    fits, reason = None, ""
    for name in _layouts(language):
        store = connect({**start, "layout": name})
        try:
            store.read()
        except MappingError as error:
            reason = str(error)
            continue
        fits = name
        break
    if fits:
        path.write_text(_toml(start | {"layout": fits}) + _section("check", settings), encoding="utf-8")
        say(f"This looks like a graph made by {fits}. Its settings are saved in {path}.\n")
        return
    where = maps.WHERE[language]
    blank = {"files": {"file": "?", "id": "?", "name": "?", "source": "?", "text": "?"},
             "sql": {"from": "?", "id": "?", "name": "?", "source": "?", "text": "?"},
             "cypher": {"match": "(thing:?)-[:?]->(chunk:?)", "name": "thing.?", "source": "chunk.?", "text": "chunk.?"}}[language]
    described = connect({**start, "things": {key: "thing" for key in blank} | {where: "(thing)" if where == "match" else "x"}}
                        ).describe()
    path.write_text(
        _toml(start) + "\n# One row for each passage that mentions a thing. Replace every ? with what your graph has.\n"
        "# source is the document's name, and text is the passage.\n" + _section("things", blank).lstrip("\n")
        + _section("check", settings) + "\n" + "".join(f"# {line}\n" for line in described.splitlines()), encoding="utf-8")
    raise Stop(f"{described}\n\nI don't know this layout, so {path} has gaps to fill in. Replace each ? in [things] with "
               "names from the list above, then run `graphsure connect` again. Nothing has been sent anywhere.")


def _layouts(language):
    return sorted(p.stem for p in maps.LAYOUTS.glob("*.toml") if maps.WHERE[language] in maps.read(p)["things"])


def _toml(values):
    return "".join(f"{key} = {value if isinstance(value, int) else json.dumps(str(value), ensure_ascii=False)}\n"
                   for key, value in values.items())


def _section(name, values):
    return f"\n[{name}]\n{_toml(values)}" if values else ""


# check

def do_check(args):
    if args.build:
        return _agree_to_build(args)
    graph = Graph(args)
    if graph.store is None:
        raise Stop("A graph that is checked while it is built has nothing to check here. To see what a build would send "
                   "and agree to it, add --build. After a build, run `graphsure report`.")
    judge = Judge()
    say("Reading the graph. Nothing is sent while it does.")
    memory = Memory(graph.memory) if graph.memory.is_file() else None
    p = plan(judge, memory, graph.check, len(graph.store.read()[1]), most_things=graph.most_things)
    agreed = _agreed(memory, p)
    code = _code(graph, p)
    shown = _plan_shown(p)
    data = {"plan": {"host": p.host, "model": p.model, "comparisons": p.comparisons, "tokens": p.tokens,
                     "token_limit": p.most, "dollars": p.dollars(p.tokens), "dollar_limit": p.dollars(p.most),
                     "documents": list(p.sources)}, "sent": False}
    if p.comparisons and not p.is_local:
        say(shown)
        if args.plan:
            return DONE, data
        if not judge.ready:
            raise Stop(f"First, {no_key()}.")
        if not agreed and args.agree != code:
            if args.agree:
                say("\nThat code was for a different plan. The graph, the cost or the judge has changed since.")
            if not args.json and sys.stdin.isatty() and sys.stdout.isatty():
                if input("\nSend these passages? [y/N] ").strip().lower() not in ("y", "yes"):
                    say("Nothing was sent.")
                    return AGREE, data
            else:
                say("\nNothing has been sent. The person who owns these documents has to agree first: show them the "
                    f"plan above and ask. If they say yes, run:\n  {_again(args)} --agree {code}")
                return AGREE, {**data, "agree_code": code}
    elif args.plan:
        say("Nothing needs to be sent." if not p.comparisons else shown)
        return DONE, data
    if memory:
        memory.close()
    capped = CappedJudge(judge, p.most)
    checker = graph.checker(capped, new=True)
    report = _run_check(graph, checker, capped, p, "" if agreed else "agreed")
    health = look(checker, graph.store, graph.folder).summary()
    remember(checker.memory, health)
    say(f"\nMade {report.comparisons:,} comparisons, reading {capped.used:,} tokens for {money(p.dollars(capped.used))}.\n")
    say(as_text(health))
    if file := checker.domain.file:
        say(f"\nNames that mean one thing are in {file}. Take one out or add one there, and the next check uses it.")
    say("\nNext: " + ("`graphsure questions`, then " if _has(health, "questions") else "") + "`graphsure report`.")
    return DONE, {**data, "sent": bool(capped.used), "tokens": capped.used, "dollars": p.dollars(capped.used), "report": health}


def _run_check(graph, checker, capped, p, yes, after="Running it again shows a new plan, and a person has to agree to that one too."):
    """Send what was agreed to. `yes` is how to write down that a person has just agreed, if they have.

    `after` says what happens next if it stops at its limit.
    """
    if yes and p.comparisons and not p.is_local:
        checker.memory.log(yes, host=p.host, model=p.model, tokens=p.most)
    stopped = False
    try:
        return graph.check(checker)
    except OverLimit as error:
        stopped = True
        raise Stop(f"{error} {after}".strip()) from None
    finally:
        if not p.is_local:
            checker.memory.spend("check", p.host, capped.used)
        checker.memory.log("checked", host=p.host, model=p.model, tokens=capped.used, local=p.is_local, files=graph.followed,
                           stopped=stopped)


def _agree_to_build(args):
    """Before the first build with the check inside: what it would send, and a person's yes, kept in the memory file."""
    if not args.memory:
        raise Stop("Say which memory file the build uses, the name given to protect(), such as --memory trust.db. "
                   "For `python -m graphsure.connectors.graphrag` it is graphsure.db.")
    judge, path = Judge(), Path(args.memory)
    data = {"plan": {"host": judge.host, "model": judge.model}, "sent": False, "agreed": True}
    if judge.is_local:
        say("The judge is on this computer, so nothing leaves it. Go ahead and build.")
        return DONE, data
    dollars, read, files = build_plan(judge, Folder(args.documents) if args.documents else None)
    cost = ("not known. Add --documents FOLDER for a rough idea" if not files else
            "not known, because these files aren't plain text. As a guide, 58 news stories and meeting notes took about 12 cents"
            if dollars is None else f"very roughly {money(dollars).removeprefix('about ')} for "
            + (f"{count(files, 'document', 'documents')}" if read == files else
               f"the {read:,} of your {files:,} documents that are plain text. The others add to it"))
    memory = Memory(path) if path.is_file() else None
    before = agreed_to_build(memory, judge.host) if memory else None
    if memory:
        memory.close()
    limit = _limit(args, judge, max(2 * (dollars or 0), 1.0)) if before is None or _limit_given(args) else before.get("limit")
    shown = ("\nBefore a build sends anything:\n"
             "  What   passages from every document you add, with the names of things in them\n"
             f"  To     {goes_to(judge.host)}, to be read by the AI model {judge.model}\n"
             + _caution(judge.host) +
             f"  Cost   {cost}\n"
             f"  Limit  {_limit_shown(judge, limit)}. Documents after that fail, and nothing is\n"
             "         joined unchecked. What your graph tool's own AI costs comes on top, and this can't limit it\n"
             f"  After  later builds that use {path} send new and edited documents without asking\n"
             "If these documents must not leave your computer, don't go on.")
    data["plan"] |= {"documents": files, "documents_read": read, "dollars": dollars}
    data["plan"]["token_limit"] = limit
    say(shown)
    if before is not None and before.get("limit") == limit:
        say("\nSomeone has already agreed to this. Go ahead and build.")
        return DONE, data
    code = hashlib.sha256(f"build|{path.resolve()}|{shown}".encode()).hexdigest()[:6]
    if args.plan:
        return DONE, {**data, "agreed": False}
    if not _says_yes(args, code, "Let builds send these passages?", _again(args)):
        return AGREE, {**data, "agreed": False, "agree_code": code}
    memory = Memory(path)
    memory.log("agreed", host=judge.host, model=judge.model, tokens=0, build=True, limit=limit)  # 0: it doesn't cover a finished graph
    memory.close()
    say(f"\nSaved in {path}. Nothing has been sent yet. Now build.")
    return DONE, data


def _says_yes(args, code, question, again):
    if args.agree == code:
        return True
    if args.agree:
        say("\nThat code was for a different plan. The documents, the limit or the judge have changed since.")
    if not args.json and sys.stdin.isatty() and sys.stdout.isatty():
        if input(f"\n{question} [y/N] ").strip().lower() in ("y", "yes"):
            return True
        say("Nothing will be sent.")
        return False
    say("\nNothing has been sent. The person who owns these documents has to agree first: show them the plan above "
        f"and ask. If they say yes, run:\n  {again} --agree {code}")
    return False


def _limit_given(args):
    return args.limit is not None or args.limit_tokens is not None


def _limit(args, judge, usual=1.0):
    """The most a judge may read in 30 days, in tokens."""
    if args.limit_tokens is not None:
        return args.limit_tokens
    price = PRICES.get(judge.host)
    if not price:
        if judge.is_local:
            return None
        raise Stop(f"The price of {judge.host} isn't known here, so give the limit in tokens, with --limit-tokens.")
    return round((usual if args.limit is None else args.limit) / price * 1e6)


def _limit_shown(judge, limit):
    if limit is None:
        return "none was agreed. Set one with --limit DOLLARS"
    price = PRICES.get(judge.host)
    return f"{limit:,} tokens" + (f" ({money(limit * price / 1e6)})" if price else "") + f" in any {DAYS} days"


def _caution(host):
    return f"  Note   {caution(host)}\n" if caution(host) else ""


def _plan_shown(p):
    if p.is_local:
        return f"The judge is on this computer, so nothing leaves it. About {p.comparisons:,} comparisons."
    limit = f"{p.most:,} tokens" + (f" ({money(p.dollars(p.most))})" if p.price else "")
    return (
        "\nBefore anything is sent:\n"
        f"  What   passages from {len(p.sources):,} of your {p.of:,} documents, with the names of things in them\n"
        f"  To     {goes_to(p.host)}, to be read by the AI model {p.model}\n"
        + _caution(p.host) +
        f"  Cost   {money(p.dollars(p.tokens))}, for about {p.comparisons:,} comparisons. It stops by itself at {limit}\n"
        "  After  later checks of this graph go to the same place without asking, up to that limit each time\n"
        "The graph itself isn't changed. If these documents must not leave your computer, don't go on.")


def _agreed(memory, p):
    """Did someone already agree to send this graph's passages to this place, for this much?

    A check that stopped at its limit has used up what was agreed, so carrying on needs a new yes.
    """
    agreed = False
    for row in memory.changes() if memory else ():
        if row["what"] == "agreed" and row["detail"]["host"] == p.host and row["detail"]["tokens"] >= p.most:
            agreed = True
        elif row["what"] == "checked" and row["detail"].get("stopped"):
            agreed = False
    return agreed


def _code(graph, p):
    """Names one plan, so agreeing to it can't be taken for agreeing to another."""
    seen = f"{graph.file.resolve()}|{p.host}|{p.model}|{p.most}|{p.sources}"
    return hashlib.sha256(seen.encode()).hexdigest()[:6]


def _again(args):
    given = {"graph": args.graph if args.graph != "graph.toml" else None, "memory": args.memory, "documents": args.documents}
    given |= {"limit": args.limit, "limit-tokens": args.limit_tokens}
    return "graphsure check" + " --build" * args.build + "".join(f" --{key} {shlex.quote(str(value))}" for key, value in given.items() if value)


def _has(health, what):
    return any(n["what"] == what for n in health["needs_you"])


# watch

READ_AGAIN = 300    # seconds between full reads of a graph that can't say by itself that it has changed


def do_watch(args):
    graph, judge = Graph(args), Judge()
    if not graph.folder:
        raise Stop("Say which folder to watch, with --documents FOLDER.")
    if not args.run and graph.store is None:
        raise Stop("Say how your graph is updated, with --run \"python build.py\". This runs that command when files change.")
    limit = _limit(args, judge)
    wanted = the_yes(graph.folder.path.resolve(), args.run, judge.host, limit)
    memory = Memory(graph.memory) if graph.memory.is_file() else None
    agreed = bool(memory) and agreed_to_watch(memory, wanted)
    if memory:
        memory.close()
    shown = _watch_shown(graph, args, judge, limit)
    data = {"plan": {"folder": wanted["folder"], "runs": args.run, "host": judge.host, "model": judge.model,
                     "token_limit": limit}, "agreed": agreed}
    say(shown)
    if args.plan:
        return DONE, data
    if not (agreed or judge.is_local):
        if not judge.ready:
            raise Stop(f"First, {no_key()}.")
        code = hashlib.sha256(f"watch|{graph.memory.resolve()}|{graph.title}|{json.dumps(wanted)}".encode()).hexdigest()[:6]
        if not _says_yes(args, code, "Let this run by itself?", _again_watch(args)):
            return AGREE, {**data, "agree_code": code}
        memory = Memory(graph.memory)
        # The build it runs is covered too, but only if the graph is checked while it is built.
        memory.log("agreed", host=judge.host, model=judge.model, tokens=0, build=graph.store is None, limit=limit, watch=wanted)
        memory.close()
    with only_one(graph.memory):
        auto = _Auto(graph, args, judge, limit)
        try:
            return auto.once(data) if args.once else auto.go_on(data)
        except KeyboardInterrupt:
            say("\nStopped. Nothing updates by itself until you start it again.")
            return DONE, data
        finally:
            auto.close()


def _watch_shown(graph, args, judge, limit):
    runs = f"your command, {args.run}" if args.run else "nothing. It only checks again once you have updated the graph"
    out = (f"\nThis keeps the graph in line with {graph.folder.path} by itself:\n"
           f"  When   files are added, edited or deleted, once they are left alone. It looks every {args.every} seconds\n"
           f"  Runs   {runs}\n")
    if graph.store is not None:
        out += "         Then it checks what is new in the graph. That check never changes the graph\n"
    if judge.is_local:
        return out + "  Sends  nothing. The judge is on this computer"
    return out + (f"  Sends  passages from new and edited documents to {goes_to(judge.host)}, to be\n"
                  f"         read by the AI model {judge.model}, without asking each time\n"
                  + _caution(judge.host) +
                  f"  Limit  {_limit_shown(judge, limit)}. Then it pauses and asks.\n"
                  "         What your graph tool's own AI costs comes on top, and this can't limit it\n"
                  "  Asks   if many files are gone at once, or it can't go on\n"
                  "If new files in this folder must not leave your computer, don't go on.")


def _again_watch(args):
    given = {"graph": args.graph if args.graph != "graph.toml" else None, "memory": args.memory, "documents": args.documents,
             "run": args.run, "limit": args.limit, "limit-tokens": args.limit_tokens,
             "every": args.every if args.every != EVERY else None, "deletes": args.deletes or None}
    return ("graphsure watch" + " --once" * args.once
            + "".join(f" --{key} {shlex.quote(str(value))}" for key, value in given.items() if value is not None))


class _Auto:
    """One graph being kept right."""

    def __init__(self, graph, args, judge, limit):
        self.graph, self.args, self.judge, self.limit = graph, args, judge, limit
        self.checker = graph.checker(new=True)
        self.memory = self.checker.memory
        self.watcher = Watcher(graph.folder.path, self.memory, self.versions)
        self.watcher.allow = args.deletes
        self._versions, self._read_at, self._mark, self._graph, self._checked = {}, None, None, None, None

    def close(self):
        if not self.args.once:
            say_state(self.memory, "stopped")
        self.checker.close()

    def versions(self):
        if self.graph.store is None:
            return {m["source"]: m["fingerprint"] for m in self.memory.mentions()}
        mark = self.graph.store.mark()
        due = self._read_at is None or time.monotonic() - self._read_at > READ_AGAIN
        if due and not (mark is not None and mark == self._mark and self.graph.store.follows == "all") or mark != self._mark:
            _, sources, things = self.graph.store.read()
            self._versions, self._read_at, self._mark = versions_of(sources), time.monotonic(), mark
            self._graph = hashlib.sha256(repr(sorted({(t.key, t.name, t.source, t.text) for t in things})).encode()).hexdigest()
        return self._versions

    def turn(self):
        """One look, and an update if it is time. Returns True if there is nothing left to do."""
        look_ = self.watcher.look()
        if look_.status == ASK:
            raise Paused(look_.why)
        if look_.status not in (READY, UNCHANGED):
            return False
        if look_.status == READY and self.args.run:
            self._room()
            say(f"{_clock()} {said(look_.changes)}. Running {self.args.run}")
            started = self.memory.changes()[-1]["id"] if self.memory.changes() else 0
            code = subprocess.run(self.args.run, shell=True, stdout=2 if _quiet else None).returncode
            self._read_at = self._mark = None
            told = [r["detail"] for r in self.memory.changes() if r["id"] > started and r["what"] == "left for later"]
            later = {name for row in told for name in row["files"]}
            if code:
                self.watcher.failed(f"code {code}")
                self._room()
                raise RuntimeError(f"{self.args.run} ended with code {code}. What it printed says why.")
            left = self.watcher.updated(look_, later)
            if left:
                say(f"{_clock()} The command ran, but the graph is as it was for: {', '.join(left[:5])}"
                    + (f" and {len(left) - 5:,} more" if len(left) > 5 else "") + ". Does it reload edited files and drop deleted ones?")
            if later:
                self._room()
                raise RuntimeError(f"{count(len(later), 'file', 'files')} left for later: {', '.join(sorted(later)[:5])}.")
        elif look_.status == READY:
            why = f"Files changed ({said(look_.changes)}), and the graph hasn't been updated yet."
            if say_state(self.memory, "waiting", why):
                say(f"{_clock()} {why}")
        self._check()
        return True

    def _room(self):
        """Is there anything left of the limit?"""
        if self.limit is not None and not self.judge.is_local and spent_lately(self.memory, self.judge.host) >= self.limit:
            raise Paused(f"The limit is reached: {_limit_shown(self.judge, self.limit)}. It carries on by itself as older spending "
                         "drops out of that. To go on sooner, start it again with a higher --limit.")

    def _check(self):
        if self.graph.store is None:
            return
        self.versions()
        if self._graph == self._checked:
            return
        self.graph.folder = Folder(self.graph.folder.path)
        p = plan(self.judge, self.memory, self.graph.check, len(self._versions), most_things=self.graph.most_things)
        if p.comparisons and not p.is_local:
            self._room()
            left = self.limit - spent_lately(self.memory, self.judge.host)
            if p.tokens > left:
                raise Paused(f"Checking what is new would cost {money(p.dollars(p.tokens))}, and {money(p.dollars(left))} is left of "
                             f"the limit: {_limit_shown(self.judge, self.limit)}. To go on, start it again with a higher --limit.")
            p = replace(p, most=min(p.most, left))
        capped = CappedJudge(self.judge, p.most)
        sender = self.graph.checker(capped, new=True)
        try:
            found = _run_check(self.graph, sender, capped, p, "")
        finally:
            sender.close()
        health = look(self.checker, self.graph.store, self.graph.folder).summary()
        remember(self.memory, health)
        say(f"{_clock()} Checked: {found.comparisons:,} comparisons, {money(p.dollars(capped.used))}. {health['headline']}")
        self._fix()
        self._checked = self._graph

    def _fix(self):
        """Bring a corrected copy up to date, with the fixes someone already said yes to. Never makes a first copy."""
        from .connectors.copies import rebuilds

        if rebuilds(self.graph.store):
            return
        try:
            fixes = Fixes(self.graph.store, self.checker)
            if fixes.copier.exists():
                done = fixes.make(approve=False)
                say(f"{_clock()} The corrected copy is up to date, with {_fixed(done)}."
                    + (f" {count(done['new'], 'new fix waits', 'new fixes wait')} for your yes: run `graphsure fix`." if done["new"] else ""))
        except FixError as error:   # the check itself is done, so this mustn't stop it
            say(f"{_clock()} The corrected copy wasn't brought up to date: {error}")

    def once(self, data):
        """For a scheduler. Waits for files that are still being written, for two minutes at most."""
        until = time.monotonic() + 120
        try:
            while not self.turn():
                if time.monotonic() > until:
                    raise RuntimeError("The files in the folder are still changing. Nothing was updated. Try again later.")
                time.sleep(2)
        except Paused as error:
            say_state(self.memory, "paused", str(error))
            say(f"{error}")
            return AGREE, {**data, "paused": str(error)}
        except (RuntimeError, Stop) as error:
            say_state(self.memory, "paused", str(error))
            raise Stop(str(error)) from None
        say_state(self.memory, "running")
        say("The graph is in line with the folder." if self.args.run else "Checked.")
        return DONE, data

    def go_on(self, data):
        failed, wait_until = 0, 0.0
        while True:
            if time.monotonic() >= wait_until:
                try:
                    if self.turn():
                        failed = 0
                        if self.args.run or self.watcher.look().status == UNCHANGED:
                            say_state(self.memory, "running")
                except Paused as error:
                    if say_state(self.memory, "paused", str(error)):
                        say(f"{_clock()} Paused. {error}")
                except Exception as error:  # it must outlive a database or a judge that is away for a while
                    pause = WAITS[min(failed, len(WAITS) - 1)]
                    failed, wait_until = failed + 1, time.monotonic() + pause
                    say_state(self.memory, "paused", str(error))
                    say(f"{_clock()} {error} Trying again in {pause // 60} min.")
            time.sleep(self.args.every)


def _clock():
    return time.strftime("%H:%M")


# questions

def do_questions(args):
    graph = Graph(args)
    checker = graph.checker()
    health = look(checker, graph.store, graph.folder)
    counts = fact_counts(health.report) if health.report.facts else None
    questions = Questions(checker, counts)
    waiting = questions.open(None)
    if args.answer:
        return _answers(args.answer, questions, waiting, graph)
    if args.list or args.json:
        shown = [_as_data(q) for q in waiting[:args.most]]
        for q in shown:
            say(f"\n{q['id']}  {q['question']}")
            for side in q["documents"]:
                say(f"  {side['file']}" + (f" and {side['files'] - 1} more" if side["files"] > 1 else "")
                    + f": \"{side['quote']}\"" + ("" if side["named"] else "  (this document doesn't write the name, so this is the closest it has)"))
        say((f"\nThe first {len(shown)} of {len(waiting)}. " if len(waiting) > len(shown) else "\n")
            + ("The person who knows these documents should answer, not an AI. Then run:\n"
               f"  graphsure questions --answer {shown[0]['id']}=same   (or different, or not-sure)" if shown
               else "There is nothing to ask. No merge is in doubt."))
        return DONE, {"waiting": len(waiting), "questions": shown}
    before = len(checker.memory.asked())
    ask(checker, counts, args.most, joined_already=graph.store is not None, open_browser=not args.no_browser, port=args.port)
    given = len(checker.memory.asked()) - before
    say(f"{given} answered. " + _what_next(graph) if given else "Nothing was answered. The questions can wait.")
    return DONE, {"answered": given}


def _as_data(q):
    name = " and ".join(repr(n) for n in dict.fromkeys(s.name for s in q.sides))
    return {"id": _short(q), "question": f"Are the two entries called {name} one thing?" if q.two_names and len({s.name for s in q.sides}) == 1
            else f"Are {name} two names for one thing?" if q.two_names
            else f"Does {name} mean the same thing in all of these?", "affects": q.affects,
            "documents": [{"file": s.file, "files": s.files, "quote": s.quote, "named": s.named, "about": s.starts} for s in q.sides]}


def _short(q):
    return hashlib.sha256(q.id.encode()).hexdigest()[:6]


def _answers(given, questions, waiting, graph):
    words = {"same": SAME, "different": DIFFERENT, "not-sure": NOT_SURE}
    known, todo = {_short(q): q for q in waiting}, []
    for text in given:  # look at all of them first, so a slip in one doesn't leave half of them saved
        id, _, word = text.partition("=")
        if word not in words or id not in known:
            raise Stop(f"{text!r} isn't an answer to a waiting question. Write it as ID=same, ID=different or "
                       "ID=not-sure, with an ID from `graphsure questions --list`. Nothing was saved.")
        todo.append((known[id], words[word]))
    saved = sum(questions.answer(q, choice) is not None for q, choice in todo)
    say(f"{saved} saved. " + _what_next(graph))
    return DONE, {"answered": saved, "waiting": len(questions.open(None))}


def _what_next(graph):
    if graph.store is None:
        return ("To bring the graph in line with your answers, run `await trust.apply_answers()` in the program that builds it. If the "
                "builder is your own, `graphsure names --list` gives the name each thing should have now.")
    return "If you save labels in the graph, run `graphsure labels --save` to bring them up to date."


# fix

def do_fix(args):
    from .connectors.copies import REBUILD, rebuilds

    graph = Graph(args)
    if graph.store is None:
        raise Stop("A graph that is checked while it is built has nothing to fix here: mix-ups are stopped before they are saved.")
    fixes, tool = Fixes(graph.store, graph.checker()), rebuilds(graph.store)
    if args.remove:
        fixes.remove()
        say("The corrected copy is gone. Your original is as it was.")
        return DONE, {"removed": True}
    if args.copies:
        copies = fixes.copies()
        for c in copies:
            say(f"  {c['id']}  {c['at'][:16].replace('T', ' ')}  {_fixed(c)}" + ("  (in use)" if c["now"] else ""))
        say("To go back to one: graphsure fix --back NUMBER." if copies else "No corrected copy has been made yet.")
        return DONE, {"copies": copies}
    if args.back is not None:
        done = fixes.go_back(args.back or None)
        if done is None:
            say(f"Saved. {REBUILD[tool]}. Run `fixed_copy` again, into an empty place, to have that earlier copy.")
            return DONE, {"build_again": tool}
        say(f"The corrected copy is as it was: copy {done['id']}, with {_fixed(done)}. Your original is as it was too.")
        for note in done["notes"]:
            say(f"  - {note}")
        return DONE, done
    for id in args.leave or ():
        fixes.leave(id)
    for id in args.put_back or ():
        fixes.put_back(id)
    if args.leave or args.put_back:
        if not tool and fixes.copier.exists():
            done = fixes.make(approve=False)
            say(f"Saved, and the copy was made again. It now has {_fixed(done)}.")
            return DONE, done
        say("Saved. Run `graphsure fix` to see what is left to do.")
        return DONE, {"saved": True}
    plan = fixes.plan()
    data = {"plan": plan, "made": False}
    new = [x for x in plan["clear"] if not x["approved"]]
    say(_fixes_shown(plan, args.all))
    if args.plan:
        return DONE, data
    if not plan["clear"] and (tool or not fixes.copier.exists()):
        say("\nThere is nothing clear to fix, so no copy was made." + (
            " Run `graphsure questions` first." if plan["waiting"] else ""))
        return DONE, data
    if not tool:
        fixes.copier.ready()
    code = hashlib.sha256(json.dumps([str(graph.file.resolve()), [[x["id"], x["into"]] for x in plan["clear"]]]).encode()).hexdigest()[:6]
    if new and not args.update and args.agree != code:
        if args.agree:
            say("\nThat code was for a different list. The graph or the answers have changed since.")
        where = "" if tool else f" It goes to: {fixes.copier.where}."
        say(f"\nNothing has been changed. Your graph never is: the fixes go in a corrected copy.{where}")
        if not args.json and sys.stdin.isatty() and sys.stdout.isatty():
            if input(f"\nMake {count(len(plan['clear']), 'fix', 'fixes')}? [y/N] ").strip().lower() not in ("y", "yes"):
                say("Nothing was made.")
                return AGREE, data
        else:
            say("The person who owns the graph has to agree first: show them this list and ask. If they say yes, run:\n"
                f"  graphsure fix{_graph_given(args)} --agree {code}\nTo leave one out: graphsure fix{_graph_given(args)} --leave ID")
            return AGREE, {**data, "agree_code": code}
    if tool:
        if not args.update:
            fixes.agree()
        say(f"\n{REBUILD[tool]}. Your yes is saved. Now run `fixed_copy` from graphsure.connectors.{tool} in your own program: "
            f"see the {tool} page of the skill, or docs/manual.md.")
        return DONE, {**data, "agreed": True, "build_again": tool}
    done = fixes.make(approve=not args.update)
    say(f"\nThe corrected copy is ready: {done['copy']}. It has {_fixed(done)}. Your original is as it was.")
    for note in done["notes"]:
        say(f"  - {note}")
    mapping = getattr(fixes.last, "saved", None)
    if mapping:
        say(f"To look at it: graphsure connect --graph {mapping}")
    say("Not happy with it? Undo one fix: graphsure fix --leave ID. Go back to the copy before: graphsure fix --back. "
        "Delete the copy: graphsure fix --remove.")
    return DONE, {**data, "made": True, **done, "mapping_file": mapping}


def _graph_given(args):
    return "".join(f" --{key} {shlex.quote(value)}" for key, value in (("graph", args.graph), ("memory", args.memory))
                   if value and value != "graph.toml")


def _fixed(done):
    return f"{count(done['split'], 'entry split', 'entries split')} and {count(done['joined'], 'thing joined', 'things joined')}"


def _fixes_shown(plan, every):
    out = []

    def show(items, line):
        shown = items if every else items[:10]
        out.extend(line(x) for x in shown)
        if len(items) > len(shown):
            out.append(f"  and {len(items) - len(shown):,} more. Add --all to see them")

    def clear(x):
        links = f" {count(x['moves'], 'link moves', 'links move')}." if x["moves"] else ""
        if x["kind"] == "split":
            sides = "".join(f"\n          {name}, from {_files(s)}" + (f": \"{s['quote']}\"" if s["quote"] else "")
                            for name, s in zip(x["into"], x["says"]))
            return f"  {x['id']}  Split {x['name']!r} into {len(x['into'])}.{links}{sides}"
        return f"  {x['id']}  Join {' and '.join(map(repr, x['from']))}. {x['why']}{links}"

    done = sum(x["approved"] for x in plan["clear"])
    out.append(f"Clear: {count(len(plan['clear']), 'fix', 'fixes')}" + (f", and {done:,} already had your yes" if done else ""))
    show(plan["clear"], clear)
    for key, title in (("waiting", "Waiting for an answer. Run `graphsure questions`"),
                       ("cannot", "Can't be fixed. These stay as they are, and stay marked"), ("left", "Left alone, as you chose")):
        if plan[key]:
            out.append(f"\n{title}: {len(plan[key]):,}")
            show(plan[key], lambda x: f"  {x['id']}  {x['name']}" + (f": {x['why']}" if key == "cannot" else ""))
    return "\n".join(out)


def _files(side):
    return side["file"] + (f" and {side['files'] - 1} more" if side["files"] > 1 else "")


# dashboard

def do_dashboard(args):
    from .dashboard import Dashboard, show

    graph = Graph(args)
    checker = graph.checker(new=graph.store is not None)
    try:
        judge, why_not = Judge(), ""
    except JudgeError as error:  # the page is still worth opening without one
        judge, why_not = None, str(error)
    if judge and not judge.ready:
        why_not = f"To check them, {no_key()}. Then start the dashboard again."

    def make_plan():
        # The same documents may have come or gone since the folder was last listed.
        graph.folder = Folder(graph.folder.path) if graph.folder else None
        p = plan(judge, checker.memory, graph.check, len(graph.store.read()[1]), most_things=graph.most_things)
        return p, _code(graph, p)

    def run_check(p, watch, by_itself):
        capped = CappedJudge(judge, p.most)
        watch(capped)
        sender = graph.checker(capped, new=True)
        try:
            # Pressing the button is a yes to this one plan. Later checks from the command line still ask.
            # A check that starts by itself is covered by the yes to automatic checks, and its limit.
            _run_check(graph, sender, capped, p, *(["", ""] if by_itself else ["agreed once"]))
        finally:
            sender.close()

    dashboard = Dashboard(checker, graph.store, graph.folder, graph.tool, make_plan if judge else None, run_check, why_not, judge)
    show(dashboard, open_browser=not args.no_browser, port=args.port)
    return DONE, {"closed": True}


# report and labels

def do_report(args):
    graph = Graph(args)
    health = look(graph.checker(), graph.store, graph.folder).summary()
    out = Path(args.out)
    out.write_text(as_page(health, graph.title), encoding="utf-8")
    say(as_text(health))
    say(f"\nThe full page is in {out}. It quotes your documents, so keep it as safe as you keep them.")
    return DONE, {"page": str(out), **health}


def do_labels(args):
    graph = Graph(args)
    if (args.save or args.remove) and graph.store is None:
        raise Stop("Labels can only be saved in a graph that has a mapping file.")
    if args.remove:
        graph.store.remove_labels()
        say("The labels are out of the graph.")
        return DONE, {"removed": True}
    health = look(graph.checker(), graph.store, graph.folder)
    if args.find:
        found = {"asked": args.find, "found": health.find(args.find), "not_covered": LINKS}
        if not args.json:
            say(as_json(found["found"]) if found["found"] else f"Nothing in the graph is called {args.find!r}.")
        return DONE, found
    if args.save:
        from .connectors.stores import StoreReport

        graph.store.write_labels(StoreReport(health.report))
        say(f"Saved a label on {len(health.things):,} things in the graph. Take them off with `graphsure labels --remove`.")
        return DONE, {"saved": len(health.things)}
    out = Path(args.out)
    out.write_text(as_json(health.labels()), encoding="utf-8")
    say(f"The labels of {len(health.things):,} things are in {out}, with what each label means. Your graph wasn't changed.")
    return DONE, {"file": str(out), "things": len(health.things)}


# names

def do_names(args):
    """The check for a builder in any language, just before it saves. It reads what the builder found in one or more
    documents, and answers with the name to save each thing under."""
    if not args.memory:
        raise Stop("Say where this builder keeps its memory, such as --memory trust.db. Use one file for each graph.")
    if args.list or args.forget:
        if not Path(args.memory).is_file():
            raise Stop(f"There is no {args.memory} yet. It is made when a person agrees to `graphsure check --build`.")
        checker = Checker(args.memory, NoJudge(), quiet=True)
        gone = checker.forget_source(*args.forget or ())
        data = {"names": [_as_name(checker.recall(m)) for m in checker.memory.mentions()] if args.list else [],
                "gone": [_as_name(c) for c in gone]}
    else:
        documents, things = _found(sys.stdin.read() if args.file == "-" else Path(args.file).read_text("utf-8"))
        try:
            checker = checker_for(args.memory, Judge(), {"quiet": True})
        except NotAgreed as error:
            print(error, file=sys.stderr)
            return AGREE, {"error": str(error)}
        report = checker.check([], documents, things, complete=True, names=False)
        data = {"names": [_as_name(c) for c in report.things], "gone": [_as_name(c) for c in report.gone]}
    checker.close()
    if not args.json:
        print(as_json(data))
    return DONE, data


def _as_name(checked):
    return {"name": checked.thing.name, "document": checked.thing.source, "save_as": checked.identity,
            "label": checked.label, "why": checked.why}


def _found(text):
    try:
        given = json.loads(text)
        documents = given["documents"]
        things = [Thing(t["name"], t["document"], t.get("text") or documents[t["document"]], t.get("type") or "thing")
                  for t in given["things"]]
    except json.JSONDecodeError as error:
        raise Stop(f"What the builder gave isn't valid JSON: {error}.") from None
    except (KeyError, TypeError, AttributeError) as error:
        raise Stop('Give it {"documents": {"a.md": "its full text"}, "things": [{"name": "Anna Clarke", "document": "a.md", '
                   f'"type": "event", "text": "the passage it was read from"}}]}}. This is missing or wrong: {error}.') from None
    wrong = sorted({t.source for t in things} - documents.keys())
    if wrong:
        raise Stop(f"These documents have things but no text: {', '.join(wrong)}.")
    return documents, things


# the rest

_quiet = False


def say(text):
    print(text, file=sys.stderr if _quiet else sys.stdout, flush=True)  # `watch` may write to a log file


def parser():
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--graph", default="graph.toml", metavar="FILE", help="the mapping file (default: graph.toml)")
    shared.add_argument("--json", action="store_true", help="print the result as JSON, and everything else to stderr")
    shared.add_argument("--memory", metavar="FILE", help="the check's memory file (default: graph.trust.db)")
    shared.add_argument("--documents", metavar="FOLDER", help="where the original documents are, to find files that added nothing")
    top = argparse.ArgumentParser(prog="graphsure", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True, metavar="command")

    def command(name, run, about):
        made = commands.add_parser(name, parents=[shared], help=about, description=about)
        made.set_defaults(do=run)
        return made

    def limits(made, when=""):
        made.add_argument("--limit", type=_above_nothing, metavar="DOLLARS", help=f"{when}the most the judge may cost in any {DAYS} days "
                          "(default: 1 dollar, or twice the estimate of a build if that is more)")
        made.add_argument("--limit-tokens", type=int, metavar="N", help="the same in tokens, for a judge whose price isn't known here")

    c = command("example", do_example, "See it work on a tiny made-up graph, with saved answers. Needs no key and sends nothing.")
    c.add_argument("folder", nargs="?", default="graphsure-example", metavar="FOLDER", help="where to put it (default: graphsure-example)")
    c = command("connect", do_connect, "Say where your graph is, and see that it is read correctly. Sends nothing.")
    c.add_argument("--tool", help=", ".join(maps.CONNECTION))
    for name, about in (("url", "its address, with ${NAME} in place of a password"), ("user", "the user name"),
                        ("database", "which database, if there are several"), ("graph-name", "which graph (FalkorDB)"),
                        ("host", "where it runs (FalkorDB)"), ("path", "the database file (SQLite)"),
                        ("folder", "the folder of exported files"), ("glossary", "a list of acronyms, if you have one")):
        c.add_argument(f"--{name}", help=about)
    c.add_argument("--port", type=int, help="its port (FalkorDB)")
    c.add_argument("--password-from", metavar="NAME", help="the environment variable that holds the password")
    c = command("check", do_check, "Look for things that were mixed up. Shows what is sent, to whom and the cost, and asks first.")
    c.add_argument("--plan", action="store_true", help="only show what would be sent and what it would cost")
    c.add_argument("--build", action="store_true", help="for a check inside a build (LightRAG, GraphRAG, Graphiti, neo4j-graphrag): "
                   "show what builds send, and agree to it once. Needs --memory")
    c.add_argument("--agree", metavar="CODE", help="the code of a plan that a person has said yes to")
    limits(c, "with --build: ")
    c = command("watch", do_watch, "Keep a graph right by itself: when files change, run your update command, then check what is "
                "new. Shows what it will do and the limit, and asks once.")
    c.add_argument("--run", metavar="COMMAND", help="how your graph is updated, such as \"python build.py\"")
    c.add_argument("--every", type=int, default=EVERY, metavar="SECONDS", help=f"how often to look (default: {EVERY})")
    c.add_argument("--once", action="store_true", help="look, update if needed, and end. For cron or another scheduler")
    c.add_argument("--deletes", type=int, default=0, metavar="N", help="say that this many deleted files are meant to be gone")
    c.add_argument("--plan", action="store_true", help="only show what it would do")
    c.add_argument("--agree", metavar="CODE", help="the code of a plan that a person has said yes to")
    limits(c)
    c = command("questions", do_questions, "Settle the merges the check wasn't sure about. Sends nothing.")
    c.add_argument("--list", action="store_true", help="print the questions and don't open the page")
    c.add_argument("--answer", action="append", metavar="ID=ANSWER", help="same, different or not-sure. Can be repeated")
    c.add_argument("--most", type=int, default=MOST, help=f"how many to ask (default: {MOST})")
    c.add_argument("--no-browser", action="store_true", help="print the page's address and don't open it")
    c.add_argument("--port", type=int, default=0, help="the port for the page (default: any that is free)")
    c = command("fix", do_fix, "Make a corrected copy of a finished graph. Shows the fixes and asks first. The original is never changed. "
                "Sends nothing.")
    c.add_argument("--plan", action="store_true", help="only show what would be fixed")
    c.add_argument("--all", action="store_true", help="show every fix, not only the first ten")
    c.add_argument("--agree", metavar="CODE", help="the code of a list that a person has said yes to")
    c.add_argument("--leave", action="append", metavar="ID", help="leave this one as it is, or undo it in the copy. Can be repeated")
    c.add_argument("--put-back", action="append", metavar="ID", help="take back --leave. Can be repeated")
    c.add_argument("--update", action="store_true", help="make the copy again after documents changed, with only the fixes that "
                   "already have a yes")
    c.add_argument("--back", type=int, nargs="?", const=0, metavar="NUMBER", help="go back to the corrected copy before this one, "
                   "or to the one with this number")
    c.add_argument("--copies", action="store_true", help="list every corrected copy that was made")
    c.add_argument("--remove", action="store_true", help="delete the corrected copy")
    c = command("dashboard", do_dashboard, "One live page: health, questions, fixes and history. It follows your graph as it changes. "
                "Sends nothing unless a person presses the button that says so.")
    c.add_argument("--no-browser", action="store_true", help="print the page's address and don't open it")
    c.add_argument("--port", type=int, default=0, help="the port for the page (default: any that is free)")
    c = command("report", do_report, "One page: how healthy is the graph, and what needs you? Sends nothing.")
    c.add_argument("--out", default="graphsure-report.html", metavar="FILE")
    c = command("labels", do_labels, "The trust labels, for an AI to read. Sends nothing.")
    c.add_argument("--find", metavar="NAME", help="print the label of one thing")
    c.add_argument("--save", action="store_true", help="write the labels into your graph, beside your own data")
    c.add_argument("--remove", action="store_true", help="take the labels out of your graph")
    c.add_argument("--out", default="graphsure-labels.json", metavar="FILE")
    c = command("names", do_names, "For your own builder, in any language: give it what was found in a document just before saving, "
                "and it answers with the name to save each thing under. Needs --memory, and a yes from `check --build` first.")
    c.add_argument("file", nargs="?", default="-", metavar="FILE", help="what the builder found, as JSON (default: from stdin)")
    c.add_argument("--list", action="store_true", help="the name everything should have now, such as after questions. Sends nothing")
    c.add_argument("--forget", action="append", metavar="DOCUMENT", help="this document was deleted. Sends nothing. Can be repeated")
    return top


def _above_nothing(text):
    value = float(text)
    if not 0 < value < float("inf"):
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def main(argv=None):
    global _quiet
    args = parser().parse_args(argv)
    _quiet = args.json
    logging.getLogger("neo4j").setLevel(logging.ERROR)  # it warns about each layout that `connect` tries
    try:
        code, data = args.do(args)
    except ModuleNotFoundError as error:
        code, data = WRONG, {"error": f"This needs one more package: pip install '{error.name}'."}
    except (Stop, Paused, FixError, MappingError, JudgeError, ValueError, OSError) as error:
        code, data = WRONG, {"error": str(error)}
    except Exception as error:  # a database's own errors: away, wrong password, no rights
        if type(error).__module__.split(".")[0] not in ("neo4j", "psycopg", "pymysql", "sqlite3", "falkordb", "redis"):
            raise
        code, data = WRONG, {"error": f"The database answered: {error}"}
    if code == WRONG:
        print(data["error"], file=sys.stderr)
    if args.json:
        print(as_json(data))
    return code


if __name__ == "__main__":
    sys.exit(main())
