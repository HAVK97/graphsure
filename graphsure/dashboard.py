"""The dashboard: one page on this computer that follows a graph as it changes.

    graphsure dashboard

It shows how healthy the graph is in five areas, asks the questions only a person can settle, makes a corrected copy with
the clear mistakes put right, and lists what changed.
The graph itself is only ever read, and following it sends nothing. New text goes to the judge only when a person presses the
button that says what is sent, to whom and what it costs, or has switched on automatic checks, within the limit they set there.
"""

import hashlib
import json
import sys
import threading
import time
import webbrowser
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .cost import DAYS, PRICES, money, spent_lately
from .fixes import Fixes, FixError
from .folder import Folder
from .formats import shorten
from .judge import caution, goes_to
from .memory import AND, NOT_SURE, YOU
from .questions import MOST
from .report import LINES, count, figures, figures_before, look, remember, sure
from .screen import LocalHandler, LocalServer, Sitting
from .watch import WAITS, looked_after, only_one, watching

PACE = 1.0          # seconds between looks at whether anything has changed
READ_AGAIN = 60     # seconds between full reads of a graph that can't say when it was edited
SAFETY = 600        # and of one that can, in case it missed something
RESTS = 20          # rest this many times as long as a timed read took, so a big graph isn't always being read
SETTLED = 10        # seconds without a change before a build counts as finished
CLOSED_FOR = 90     # seconds a closed page may take to come back. Browsers let hidden pages ask only once a minute
SHOWN = 200         # rows of history
CLEAREST = 3        # mistakes that the Health tab opens with
BUILDS = {"lightrag": "LightRAG", "graphrag": "GraphRAG"}
TOOLS = {"neo4j": "Neo4j", "memgraph": "Memgraph", "neptune": "Amazon Neptune", "falkordb": "FalkorDB", "postgres": "Postgres",
         "mysql": "MySQL", "sqlite": "SQLite", "files": "Plain files"}
APPLIES = "To bring the graph in line with your answers, run `await trust.apply_answers()` in your LightRAG program."
NEEDS_YOU, PARTLY, NOT_YET, FINE = "Needs you", "Partly checked", "Not checked yet", "Nothing found"


def show(dashboard, open_browser=True, port=0):
    """Open the page, and return when it is closed or Ctrl+C is pressed."""
    server = Server(dashboard, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    dashboard.start()
    print(f"graphsure: the dashboard is at {server.address}\nIt closes by itself after the page does, or press Ctrl+C.",
          file=sys.stderr)
    try:
        if open_browser:
            webbrowser.open(server.address)
        server.finished.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        dashboard.stop()


class Changed(Exception):
    """The plan a person agreed to is no longer the plan."""


class Dashboard:
    """Follows one graph. A single thread does all the reading, planning and checking, so they never overlap.

    make_plan   () -> (Plan, its code), worked out without sending anything. None if there is no judge
    run_check   (plan, watch, by_itself) checks the graph. It calls watch(judge) first, and `judge.used` is how far it has got
    why_not     what a person must do before anything can be checked, if anything
    judge       who would be asked. Automatic checks can only be offered with one
    """

    def __init__(self, checker, store=None, folder=None, tool="", make_plan=None, run_check=None, why_not="",
                 judge=None):
        self.checker, self.memory, self.store, self.tool = checker, checker.memory, store, tool
        self.folder, self.judge = folder, judge
        self.make_plan, self.run_check, self.why_not = make_plan, run_check, why_not
        self.health = self.summary = self.plan = self.sitting = None
        self.problem = self.plan_problem = self.check_problem = ""
        self.before = figures_before(self.memory)
        self._lock = threading.RLock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._version = 0
        self._answers = 0          # how many times a person has answered or undone, to notice one given during a read
        self._stale = True         # an answer has been given since the last read
        self._agreed = None        # the code of the plan a person has just said yes to
        self._running = None       # (plan, judge) during a check
        self._by_itself = False    # nobody pressed the button for this check
        self._failed, self._wait_until = 0, 0.0    # automatic checks that went wrong in a row, and when to try again
        self._tried = None         # what the last automatic check had to do, to notice one that gets nowhere
        self._over = ""            # why automatic checks are waiting for a person
        self._watched = None       # the state of a `graphsure watch` that is looking after this graph now
        self._started = time.monotonic()
        self._seen = None          # when a page last asked for the state
        self.fixes = None          # what the Fixes tab shows
        self._fix_problem = self._fix_said = ""
        self._wanted = None        # (what, the id or code sent with it), a change to the corrected copy to make next
        self._planning = False
        self._marks, self._read_at, self._took = {}, None, 0.0
        self._moved = None         # when anything was last seen to change
        self._built = None         # when another program last saved something in the memory file
        self._logged = None        # the size of the graph when it was last written in the history
        self._thread = threading.Thread(target=self._follow, daemon=True)

    # following the graph

    def start(self):
        self._thread.start()

    def stop(self):
        """Stop following. A check that is under way stops at its next comparison, and keeps what it has settled."""
        self._stop.set()
        self._wake.set()
        if self._running and self._running[1]:
            self._running[1].most = 0
        if self._thread.is_alive():
            self._thread.join(timeout=70)  # the judge may be in the middle of an answer
        if self.summary:
            remember(self.memory, self.summary)

    @property
    def checking(self):
        return bool(self._agreed or self._running)

    @property
    def building(self):
        """Is another program filling this graph right now? Only a graph checked while it is built has one."""
        return self.store is None and self._built is not None and time.monotonic() - self._built < SETTLED

    def _follow(self):
        was_building = False
        while not self._stop.is_set():
            try:
                if self._agreed:
                    self._check()
                if self._wanted:
                    self._change_copy()
                self.look_again()
                self._check_by_itself()
            except Exception as error:  # the page must outlive a database that is away for a while
                self._say(problem=_plain(error))
            if was_building != self.building:
                was_building = self.building
                self._touch()
            self._wake.wait(PACE)
            self._wake.clear()

    def look_again(self):
        """Read the graph again if it may have changed, and work out what a check would send."""
        started = time.monotonic()
        state = (watching(self.memory) or {}).get("state") if looked_after(self.memory.path) else None
        self._say(_watched=state if state != "stopped" else None)
        marks = self._look_for_marks()
        moved = {key for key in marks if marks[key] != self._marks.get(key)}
        timed = self._read_at is not None and started - self._read_at > self.every
        if self._read_at is not None and moved:
            self._moved = started
            if "memory" in moved:
                self._built = started
        if self._read_at is not None and not (moved or timed or self._stale) and not self.problem:
            return self._write_history()
        # Rest as long as the last read took, unless a person is waiting to see their answer count.
        if self._read_at is not None and not self._stale and started - self._read_at < self._took:
            return None
        self._stale, answers = False, self._answers
        if self.folder:
            self.folder = Folder(self.folder.path)
        health = look(self.checker, self.store, self.folder)
        summary = health.summary()
        first = self._read_at is None
        with self._lock:
            self._took, self._read_at = time.monotonic() - started, time.monotonic()
            if self._answers != answers:  # someone answered meanwhile, so this is already out of date
                self._stale = True
                self._wake.set()
                return None
            self._marks, self.health, self.summary, self.problem = marks, health, summary, ""
            if self.sitting is None:
                self.sitting = Sitting(health.asking, joined_already=self.store is not None, waiting=health.questions)
            else:
                self._bring_questions(health)
            self._touch()
        if self.store is not None and (first or moved or timed):
            if moved:
                self.plan = None
            self._make_plan()
        if self.store is not None:
            started = time.monotonic()
            self._plan_fixes()
            self._took += time.monotonic() - started
        return None

    @property
    def follows(self):
        """How the graph is followed: "all" its changes, only the "counts", "timed" reads, or its "memory" file."""
        if self.store is None:
            return "memory"
        return self.store.follows if self._marks.get("graph") else "timed"

    @property
    def every(self):
        """Seconds between full reads made without any sign of a change."""
        return max(SAFETY if self.follows in ("all", "memory") else READ_AGAIN, RESTS * self._took)

    def _look_for_marks(self):
        marks = {"memory": self.memory.version()}
        if self.store is not None:
            marks["graph"] = self.store.mark()
        if self.folder:
            found = []
            for path in Folder(self.folder.path).files:
                try:
                    at = path.stat()
                except FileNotFoundError:
                    continue  # deleted since it was listed
                found.append((str(path), at.st_mtime_ns, at.st_size))
            marks["folder"] = found
        return marks

    def _bring_questions(self, health):
        """The new questions, keeping the one on screen where it is while it still needs an answer."""
        s = self.sitting
        with s._lock:
            s.questions = health.asking
            if s.given and not s.waiting:
                return  # they have finished, and can ask for more
            fresh = {q.id: q for q in health.questions}
            now = [fresh.pop(q.id) for q in s.waiting[:1] if q.id in fresh]
            s.waiting = (now + list(fresh.values()))[:max(s.most - len(s.given), 0)]

    def _write_history(self):
        """Once the graph has stopped changing, note how much it grew or shrank."""
        if self.summary is None or self._moved is not None and time.monotonic() - self._moved < SETTLED:
            return
        now = {"things": self.summary["things"], "documents": self.summary["documents"]}
        if self._logged is None:
            self._logged = next((r["detail"]["now"] for r in reversed(self.memory.changes()) if r["what"] == "graph changed"), None)
            if self._logged is None:
                self._logged = {}
        if now != self._logged:
            self.memory.log("graph changed", before=self._logged, now=now)
            self._logged = now
            self._touch()

    # checking what is new

    def _make_plan(self):
        if not self.make_plan:
            return
        self._planning = True
        self._touch()
        try:
            self.plan, self.plan_problem = self.make_plan(), ""
        except Exception as error:
            self.plan, self.plan_problem = None, _plain(error)
        finally:
            self._planning = False
            self._touch()

    def agree(self, code):
        """A person has pressed the button under the plan with this code."""
        with self._lock:
            if self.checking:
                return
            if self.why_not:
                raise ValueError(self.why_not)
            if self._watched not in (None, "paused"):
                raise ValueError("graphsure watch is looking after this graph, and checks it by itself.")
            if not self.plan or self.plan[1] != code:
                raise ValueError("The graph has changed since this was worked out. Look at the new cost first.")
            self._agreed, self._by_itself, self.check_problem = code, False, ""
            self._touch()
        self._wake.set()

    @property
    def automatic(self):
        """What a person agreed to about checks that start by themselves, or None if each one waits for a yes.

        The yes is for one service and one model, so another judge needs a new one.
        """
        last = next((row["detail"] for row in reversed(self.memory.changes()) if row["what"] == "automatic checks"), None)
        if last and last["on"] and self.judge and (last["host"], last["model"]) == (self.judge.host, self.judge.model):
            return last
        return None

    def set_automatic(self, on, limit=None):
        """Switch automatic checks on, up to `limit` in any 30 days, or off. It is in dollars, or tokens if the price isn't known."""
        with self._lock:
            if not on:
                self.memory.log("automatic checks", on=False)
                if self._by_itself and self._running and self._running[1]:
                    self._running[1].most = 0   # stop the one that is under way too
            else:
                if self.store is None or not self.judge or self.why_not:
                    raise ValueError(self.why_not or "Automatic checks can't be switched on for this graph.")
                if not self.summary or _never(self.summary):
                    raise ValueError("Check the graph once first.")
                tokens = None
                if not self.judge.is_local:
                    try:
                        tokens = round(float(limit) / (self._price or 1e6) * 1e6)
                    except (TypeError, ValueError, OverflowError):
                        raise ValueError("Say how much automatic checks may spend.") from None
                    if tokens <= spent_lately(self.memory, self.judge.host):
                        raise ValueError(f"That much has already been spent on this graph in the last {DAYS} days. Set a higher limit.")
                self.memory.log("automatic checks", on=True, host=self.judge.host, model=self.judge.model, limit=tokens)
            self._failed, self._wait_until, self._over, self._tried = 0, 0.0, "", None
            self._touch()
        self._wake.set()

    @property
    def _price(self):
        return PRICES.get(self.judge.host)

    def _amount(self, tokens):
        return money(tokens * self._price / 1e6) if self._price else f"{tokens:,} tokens"

    def _left(self, automatic):
        return None if automatic["limit"] is None else max(automatic["limit"] - spent_lately(self.memory, self.judge.host), 0)

    def _check_by_itself(self):
        """Start the check that is waiting, if a person has switched that on and it fits within their limit."""
        now = time.monotonic()
        if (self.store is None or not self.plan or self.checking or self._wanted or self.problem or self.why_not or self._watched
                or _never(self.summary) or now < self._wait_until or now - (self._moved or self._started) < SETTLED
                or self._seen is None or now - self._seen > CLOSED_FOR):
            return
        plan, code = self.plan
        if not (plan.comparisons or self.summary["counts"]["new"]):
            self._tried = None
            return
        with self._lock:
            automatic = self.automatic
            if not automatic or self.checking:
                return
            left = self._left(automatic)
            if plan.comparisons and left is not None and plan.tokens > left:
                return self._say(_over=f"Checking this would cost {self._amount(plan.tokens)}, and {self._amount(left)} is left of your limit "
                                       f"for {DAYS} days. Raise the limit below, or say yes to this one check.")
            self._over = ""
            todo = plan.comparisons, plan.sources, self.summary["counts"]["new"]
            if todo == self._tried:
                self._later()   # the last one left the same work behind, so don't go round and round
                self._tried = None
                return
            self._tried, self._agreed, self._by_itself, self.check_problem = todo, code, True, ""
            self._touch()
        self._wake.set()

    def _later(self):
        self._wait_until = time.monotonic() + WAITS[min(self._failed, len(WAITS) - 1)]
        self._failed += 1

    def _check(self):
        code, by_itself = self._agreed, self._by_itself
        before = {"at": _now(), "figures": figures(self.summary)}
        self._running = (None, None)  # getting ready
        self._touch()
        try:
            plan, now = self.make_plan()  # the graph may have changed since the page last showed it
            self.plan = plan, now
            if now != code:
                self._tried = None
                raise Changed("" if by_itself else "The graph changed just before the check, so nothing was sent. This is the new cost.")
            if by_itself:
                automatic = self.automatic
                if not automatic:   # switched off a moment ago
                    raise Changed("")
                left = self._left(automatic)
                plan = replace(plan, most=plan.most if left is None else min(plan.most, left))
            # Two programs checking one graph would pay twice. One that is paused checks nothing.
            with nullcontext() if self._watched == "paused" else only_one(self.memory.path):
                self.run_check(plan, lambda judge: self._watch(plan, judge), by_itself)
            self.before = before
            self.plan = None
            self._failed = 0
        except Changed as error:
            self._say(check_problem=str(error))
        except Exception as error:
            if by_itself and self.automatic:
                self._later()
                self._tried = None
                self._say(check_problem=f"{_plain(error)} It tries again in {_duration(self._wait_until - time.monotonic())}.".replace("in minute", "in a minute"))
            else:
                self._say(check_problem="" if by_itself else _plain(error))
        finally:
            self._agreed = self._running = None
            self._by_itself = False
            self._marks = {}   # so that everything is read again
            self._touch()

    def _watch(self, plan, judge):
        self._running = (plan, judge)
        if self._stop.is_set() or self._by_itself and not self.automatic:
            judge.most = 0

    # fixing

    def _plan_fixes(self):
        """What a corrected copy would put right, for the Fixes tab. Changes nothing."""
        from .connectors.copies import REBUILD, rebuilds

        if _never(self.summary):
            shown = None
        else:
            try:
                fixes = Fixes(self.store, self.checker)
                plan, tool = fixes.plan(), rebuilds(self.store)
                out = {"where": "", "exists": False, "why_not": "", "build": "", "build_tool": tool}
                if tool:
                    out["build"] = (f"{REBUILD[tool]}. Say yes here, then run fixed_copy from graphsure.connectors.{tool} in your "
                                    "own program.")
                else:
                    try:
                        copier = fixes.copier
                        out["where"], out["exists"] = copier.where, bool(copier.exists())
                        copier.ready()
                    except FixError as error:
                        out["why_not"] = str(error)
                ready = [x for x in plan["clear"] if not x["approved"]]
                shown = {**out, "code": _code(plan), "new": len(ready), "copies": fixes.copies()[:10],
                         "splits": sum(x["kind"] == "split" for x in plan["clear"]), "yes": sum(x["approved"] for x in plan["clear"]),
                         "counts": {key: len(items) for key, items in plan.items()},
                         **{key: [_fix_shown(x) for x in sorted(plan[key], key=lambda x: x["approved"])[:SHOWN]] for key in ("clear", "cannot", "left")}}
            except Exception as error:   # the other tabs still work
                shown = {"problem": _plain(error)}
        if shown != self.fixes:
            self.fixes = shown
            self._touch()

    def _found(self):
        """What the Health tab opens with: the clearest mistakes, with the words that show them."""
        needs = {n["what"]: n["items"] for n in self.summary["needs_you"]}
        if needs.get("mixed up"):
            return {"kind": "mixed", "items": [
                {"name": x["name"], "says": sorted(x["says"], key=lambda side: not side["named"])[:2], "more": max(len(x["says"]) - 2, 0)}
                for x in needs["mixed up"][:CLEAREST]]}
        if needs.get("two entries"):
            return {"kind": "twice", "items": needs["two entries"][:CLEAREST]}
        return None

    def change_copy(self, what, sent=None):
        """A person has pressed a button on the Fixes tab. The thread that does the reading makes the change."""
        with self._lock:
            if self.checking:
                raise ValueError("A check is running. You can make fixes when it has finished.")
            if self._wanted:
                return
            if not self.fixes or "code" not in self.fixes:
                raise ValueError("The fixes are still being worked out.")
            if what == "make" and sent != self.fixes["code"]:
                raise ValueError("The list has changed since you saw it. Look at the new one first.")
            self._wanted, self._fix_problem, self._fix_said = (what, sent), "", ""
            self._touch()
        self._wake.set()

    def _change_copy(self):
        from .connectors.copies import rebuilds

        what, sent = self._wanted
        try:
            fixes = Fixes(self.store, self.checker)
            tool, done = rebuilds(self.store), None
            if what == "make":
                if _code(fixes.plan()) != sent:  # the graph may have changed since the page last showed it
                    raise Changed("The graph or an answer changed just before, so nothing was made. This is the new list.")
                done = fixes.agree() if tool else fixes.make()
            elif what == "back":
                done = fixes.go_back(sent)
            elif what == "remove":
                fixes.remove()
            else:
                (fixes.leave if what == "leave" else fixes.put_back)(sent)
                if not tool and fixes.copier.exists():
                    done = fixes.make(approve=False)
            self._fix_said = (
                "Saved. Now build the copy again in your own program." if tool else
                "The corrected copy is gone. Your original is as it was." if what == "remove" else
                " ".join([f"The corrected copy is ready, with {_fixed(done)}.", *done["notes"]]) if done else "Saved.")
        except Exception as error:
            self._fix_problem = _plain(error)
        finally:
            self._wanted, self._stale = None, True
            self._touch()

    def _fixes_shown(self):
        if not self.fixes:
            return None
        return {**self.fixes, "working": bool(self._wanted), "said": self._fix_said, "message": self._message(),
                "problem": self._fix_problem or self.fixes.get("problem", "")}

    def _message(self):
        """What to paste into a coding agent, so that the fixes reach the person's app and new mix-ups are stopped."""
        f = self.fixes
        if "code" not in f:
            return ""
        file = getattr(self.store, "file", None)
        opened = f" `{Path(file).resolve()}` says how to open my graph." if file else ""
        fixed = f" `{Path(file).with_suffix('.fixed.toml').resolve()}` says how to open it." if file else ""
        show = "run `graphsure fix`, show me the list, and wait for my yes"
        steps = []
        if f["build"] and f["yes"]:
            steps.append(f"I have said yes to {count(f['yes'], 'fix', 'fixes')}. Build the corrected copy with `fixed_copy`, as the skill's page for "
                         f"{BUILDS[f['build_tool']]} says. Tell me first roughly how much AI it will use.")
        elif f["build"] and f["counts"]["clear"]:
            steps.append(f"There are fixes for my graph. To make the corrected copy, {show}. Then build it with `fixed_copy`, as the skill's page for "
                         f"{BUILDS[f['build_tool']]} says.")
        elif f["exists"]:
            steps.append(f"The corrected copy of my graph is ready: {f['where']}.{fixed}")
        elif f["counts"]["clear"] and self.tool != "neptune":
            steps.append(f"There are fixes for my graph. To make the corrected copy, {show}. If the copy needs an empty database first, help me "
                         "set one up.")
        if steps:
            steps += ["Find where my app reads the graph, and change it to read the corrected copy. Make it one setting, so I can switch back.",
                      "New documents still go into the original graph, so show me how the copy will be kept up to date."]
        steps.append("Add the graphsure check to the code that builds my graph, so new mix-ups are stopped before they are saved. If the skill has "
                     "no way to do that for my builder, tell me, and run the check after each build instead.")
        return (f"Use the graphsure skill.{opened}\n\n" + "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1)) +
                "\n\nShow me the changes to my code before you make them. Never change or delete the original graph. Ask me before anything from my "
                "documents is sent for checking.")

    # answers

    def answer(self, id, choice, same=()):
        self._may_answer()
        with self._lock:
            self.sitting.answer(id, choice, same)
            self._fill_up()
            self._answered()

    def _fill_up(self):
        """An answer can settle another question too. Ask a different one in its place."""
        s = self.sitting
        room = s.most - len(s.given) - len(s.waiting)
        nodes = {q.node for q in s.waiting} | {r["node"] for r in s.questions.answered() if r["id"] in s.given}
        for q in self.health.questions:
            if room <= 0:
                break
            if q.node not in nodes:
                still = {x.id: x for x in s.questions.about(q.node)}  # it may be the one that was settled
                if q.id in still:
                    s.waiting.append(still[q.id])
                    nodes.add(q.node)
                    room -= 1

    def undo(self, id):
        self._may_answer()
        with self._lock:
            self.sitting.undo(id)
            self._answered()

    def more(self):
        """Start on the next few questions."""
        with self._lock:
            self.sitting.given = []
            self.sitting.waiting = self.health.questions[:self.sitting.most]
            self._touch()

    def _may_answer(self):
        if self.sitting is None:
            raise ValueError("The graph is still being read.")
        if self.locked:
            raise ValueError(self.locked)

    @property
    def locked(self):
        """Why questions can't be answered now, if they can't. A check would overwrite the answer."""
        return ("A check is running. You can answer when it has finished." if self.checking else
                "The graph is being built. You can answer when it has finished." if self.building else "")

    def _answered(self):
        self._answers += 1
        self._stale = True
        self._touch()
        self._wake.set()

    # what the page shows

    def _touch(self):
        with self._lock:
            self._version += 1

    def _say(self, **said):
        if any(getattr(self, key) != value for key, value in said.items()):
            for key, value in said.items():
                setattr(self, key, value)
            self._touch()

    def state(self, since=None):
        with self._lock:
            self._seen = time.monotonic()
            progress = self._progress()
            version = f"{self._version}-{progress}"
            if since == version:
                return {"version": version}
            out = {"version": version, "name": f"{TOOLS.get(self.tool, self.tool)} graph" if self.store is not None else "Graph checked while it is built",
                   "address": self.store.address if self.store is not None else str(self.memory.path), "ready": self.summary is not None,
                   "problem": self.problem, "locked": self.locked, "how": self._how()}
            if self.summary is None:
                return {**out, "status": "Can't read the graph" if self.problem else "Reading the graph"}
            s = self.summary
            areas = trust_areas(s, self.store is not None, [q.two_names for q in self.health.questions])
            return {**out, "status": self._status(), "files": count(s["files"], "document", "documents"), "things": s["things"],
                    "headline": _headline(s, areas), "lead": _lead(s, self.store is not None, self.fixes), "found": self._found(),
                    "sorted": "" if _never(s) else ", ".join(f"{s['counts'][key]:,} {name.lower()}" for key, name, _ in LINES if s["counts"][key]) + ".",
                    "areas": areas, "fixes": self._fixes_shown(), "waiting": len(self.health.questions), "check": self._check_shown(progress),
                    "auto": self._auto_shown(), "paused": next(({k: n[k] for k in ("title", "why", "do")} for n in s["needs_you"] if n["what"] == "paused"), None),
                    "since": self._since(), "sure": sure(s),
                    "sitting": self.sitting.state(), "most": MOST, "applies": "" if self.store is not None else APPLIES,
                    "history": history(self.memory, self.store is not None)}

    def _progress(self):
        if not self._running or not self._running[1]:
            return 0
        plan, judge = self._running
        return min(round(100 * judge.used / max(plan.tokens, 1)), 97)

    def _status(self):
        new = self.summary["counts"]["new"]
        if self.problem:
            return "Can't read the graph"
        if self.checking:
            return "Checking now"
        if self.building:
            return "Live. Being built now"
        start = f"Read at {_clock(self._read_at)}. " if self.follows == "timed" else "Live. "
        return start + (f"{count(new, 'thing', 'things')} not checked" if new else "Up to date")

    def _how(self):
        every = _duration(self.every)
        tool = TOOLS.get(self.tool, "This graph tool")
        return {
            "memory": "This page follows the check's own memory file, so what a build adds shows within seconds. A change made to "
                      "the graph outside a build doesn't show.",
            "all": "This page follows your graph by itself. A change shows within seconds on a small graph, and later on a big one.",
            "counts": f"What is added or deleted shows within seconds. {tool} doesn't say when something is only edited, so for "
                      f"that the page reads the whole graph again every {every}.",
            "timed": f"This page can't see when the graph changes, so it reads the whole graph again every {every}.",
        }[self.follows] + " It only ever reads your graph. " + (
            "Builds send new text for checking by themselves, once someone has agreed to that." if self.store is None else
            "New text is sent for checking by graphsure watch, within its limit." if self._watched not in (None, "paused") else
            "New text is sent for checking by itself, within the limit you set." if self.automatic and not self._watched else
            "New text is sent for checking only when you press the button.")

    def _check_shown(self, progress):
        """The offer to check what is new: what is sent, to whom, and what it costs."""
        new = self.summary["counts"]["new"]
        if self.checking:
            return {"running": True, "progress": progress, "new": new,
                    "sends": "" if self._running and self._running[1] else "Making sure that nothing has changed since you looked."}
        plan, code = self.plan or (None, None)
        problem = self.check_problem or self.plan_problem or self._over
        if self.store is None or not (new or plan and plan.comparisons or problem):
            return None
        if self._watched not in (None, "paused"):
            return {"running": False, "new": new, "sends": "graphsure watch is looking after this graph, and checks them by itself."}
        if not problem and not self.why_not and not _never(self.summary) and not self._watched and self.automatic:
            return {"running": False, "new": new, "sends": "The check starts by itself, once the graph has stopped changing for a few seconds."}
        out = {"running": False, "new": new, "problem": problem, "planning": self._planning, "why_not": self.why_not}
        if not plan:
            return out
        if not plan.comparisons:
            return {**out, "code": code, "sends": "Nothing needs to be sent, so this is free.", "why_not": ""}
        if plan.is_local:
            return {**out, "code": code, "sends": f"The judge is on this computer, so nothing leaves it. About {count(plan.comparisons, 'comparison', 'comparisons')}."}
        limit = f"{plan.most:,} tokens" + (f", {money(plan.dollars(plan.most))}" if plan.price else "")
        return {**out, "code": code, "sends":
                f"Checking sends passages from {len(plan.sources):,} of your {count(plan.of, 'document', 'documents')} to {goes_to(plan.host)}, "
                f"to be read by the AI model {plan.model}. It costs {money(plan.dollars(plan.tokens))}, and stops by itself at {limit}. "
                + (f"{caution(plan.host)} " if caution(plan.host) else "") +
                "If these documents must not leave your computer, don't press the button."}

    def _auto_shown(self):
        """The choice between a yes to each check and checks that start by themselves. Offered after the first check."""
        if self._watched:
            return {"title": "graphsure watch is looking after this graph", "why": {
                "waiting": "Files in your folder have changed, and it is waiting for you to update the graph.",
                "paused": "It is paused. What it needs is at the top of this page."}.get(
                    self._watched, "It checks new text by itself, within the limit you agreed to when you started it. Stop it there.")}
        if self.store is None or not self.judge or self.why_not or _never(self.summary):
            return None
        host, automatic = self.judge.host, self.automatic
        if self.judge.is_local:
            return {"on": bool(automatic), "title": "Checks start by themselves" if automatic else "You are asked before each check",
                    "why": "This works while this page is open. The judge is on this computer, so nothing leaves it."}
        spent = spent_lately(self.memory, host)
        used = f"{self._amount(spent)} was spent on this graph in the last {DAYS} days"
        unit = self._price / 1e6 if self._price else 1
        out = {"on": bool(automatic), "unit": "$" if self._price else "tokens"}
        if automatic:
            return {**out, "limit": round(automatic["limit"] * unit, 2), "title": "Checks start by themselves",
                    "why": f"While this page is open, new text goes to {host} without asking. {used[0].upper() + used[1:]}, and it stops at "
                           f"{self._amount(automatic['limit'])}. Your graph and your fixes still change only when you say so."}
        usual = 1.0 if self._price else 1_000_000
        return {**out, "limit": round(spent * unit + usual, 2), "title": "You are asked before each check",
                "why": f"You can let checks start by themselves while this page is open. Passages from new and edited documents then go to "
                       f"{goes_to(host)}, to be read by the AI model {self.judge.model}, without asking each time. It stops at the limit you set. "
                       f"{used[0].upper() + used[1:]}, and that counts towards it. If new documents must not leave your computer, leave this off."}

    def _since(self):
        if not self.before:
            return "This is the first time these results have been saved. Next time, this shows what got better or worse."
        if _never({"things": self.before["figures"]["things"], "counts": self.before["figures"]}):
            return f"Before {_day(self.before['at'])}, nothing had been checked. After the next check, this shows what got better or worse."
        names = {"things": "Things", **{key: name for key, name, _ in LINES}, "questions": "Questions", "two entries": "In the graph more than once"}
        was, now = self.before["figures"], figures(self.summary)
        moved = [f"{name}: {was.get(key, 0):,}, now {now[key]:,}." for key, name in names.items() if was.get(key, 0) != now[key]]
        return f"Compared with {_day(self.before['at'])}. " + (" ".join(moved) or "Nothing has changed.")


def _never(s):
    """Has nothing been checked yet? Things without a source text never can be."""
    return s["counts"].get("new", 0) + s["counts"].get("no source", 0) >= s["things"]


def trust_areas(s, built, two_names):
    """The five areas, each with its count, state and examples. `two_names` says that of each open question."""
    needs = {n["what"]: n for n in s["needs_you"]}
    never = _never(s)
    some = s["counts"]["new"] or s["counts"].get("no source") or s["not_compared_with_all"]
    mixed, twice = needs.get("mixed up", {"count": 0, "items": []}), needs.get("two entries", {"count": 0, "items": []})
    ask_twice = sum(two_names)
    ask_mixed = len(two_names) - ask_twice

    def area(key, count, title, why, state, items=(), more=""):
        return {"key": key, "count": count, "title": title, "why": why, "state": state, "items": list(items)[:SHOWN],
                "more": more or (f"And {count - len(items):,} more." if isinstance(count, int) and count > len(items) else "")}

    def number(found):
        return found["count"] if found["count"] or not never else "–"

    def state(found, asking):
        return NEEDS_YOU if found or asking else NOT_YET if never else PARTLY if some else FINE

    def asked(number, found):
        return (f" {count(number, 'question', 'questions')} could settle more." if found else
                f" {count(number, 'question is', 'questions are')} waiting for you.") if number else ""

    merged = ("These entries seem to hold two or more things. An AI will mix up what is said about each." if mixed["count"] else
              "Nobody has looked yet." if never else
              "No entry looks like two things joined into one." if built else
              f"Mix-ups are stopped while the graph is built. {count(s['kept_apart'], 'thing was', 'things were')} kept apart so far.")
    split = ("An AI may find only half of what is known about each." if twice["count"] else
             "Nobody has looked yet." if never else "Nothing was found under two names." if built else
             "Names for one thing are joined while the graph is built.")
    if s["not_compared_with_all"]:
        merged += " A few names stand for so many things that not every pair was compared."
    unused, changed, gone = (needs.get(what, {"count": 0, "items": []}) for what in ("unused files", "edited files", "missing files"))
    no_folder = "To see this, say where your documents are: graphsure dashboard --documents FOLDER."
    unmatched = "None of the file names in your folder match the names in the graph, so they can't be compared."
    if unused["count"]:
        files = (unused["count"], "Your AI can’t know anything that is only in them.", NEEDS_YOU, unused["items"],
                 "Check that each one opens and holds text, then load it again.")
    elif s["files_unmatched"] or not s["files_listed"]:
        files = ("–", unmatched if s["files_unmatched"] else no_folder, NOT_YET)
    elif s["files_unclear"]:
        files = (0, f"{count(s['files_unclear'], 'file', 'files')} can't be told apart by name, so they weren't compared.", PARTLY)
    else:
        files = (0, "Every document added something.", FINE)
    not_seen = s["documents"] - s["documents_compared"]
    partly = f" {not_seen:,} of {count(s['documents'], 'document', 'documents')} couldn't be compared with a file." if not_seen else ""
    if not s["files_followed"]:
        old = ("–" if not changed["count"] else changed["count"], unmatched if s["files_unmatched"] else no_folder,
               NEEDS_YOU if changed["count"] else NOT_YET, changed["items"])
    elif changed["count"] or gone["count"]:
        found = [count(changed["count"], "document has", "documents have") + " been edited since"] * bool(changed["count"])
        found += [count(gone["count"], "document isn't", "documents aren't") + " in your folder any more, or had another name"] * bool(gone["count"])
        old = (changed["count"] + gone["count"], "; ".join(found) + ". An AI will still use what they said." + partly, NEEDS_YOU,
               changed["items"] + [{**x, "why": x.get("why") or "Not in your folder."} for x in gone["items"]],
               "Load edited ones again in your graph tool, and take out any that are gone for good.")
    else:
        old = (0, "No document has been edited or deleted." + partly, PARTLY if not_seen else FINE)
    links = f"None of the {count(s['links'], 'fact has', 'facts have')} been checked" if s["links"] else "No fact has been checked"
    return [
        area("mixed", number(mixed), "Different things merged into one", merged + asked(ask_mixed, mixed["count"]), state(mixed["count"], ask_mixed), mixed["items"]),
        area("twice", number(twice), "One thing split under several names", split + asked(ask_twice, twice["count"]), state(twice["count"], ask_twice), twice["items"]),
        area("files", files[0], "Documents that added nothing", *files[1:]),
        area("old", old[0], "Out of date", *old[1:]),
        area("facts", "–", "Facts the source doesn’t support", links + ", such as who bought whom. Don’t take them as right.", NOT_YET),
    ]


def _headline(s, areas):
    if not s["things"]:
        return "There is nothing in the graph yet"
    if not s["counts"]["new"] and _never(s):
        return "Nothing here can be checked, as it came without source text"
    if _never(s):
        return "This graph hasn’t been checked yet"
    needs = {n["what"]: n["count"] for n in s["needs_you"]}
    if "mixed up" in needs:
        return f"We found {count(needs['mixed up'], 'likely mix-up', 'likely mix-ups')}"
    if "two entries" in needs:
        return f"We found {count(needs['two entries'], 'thing', 'things')} listed more than once"
    need = sum(a["state"] == NEEDS_YOU for a in areas)
    if need:
        return f"{need} of 5 trust areas {'needs' if need == 1 else 'need'} you"
    if any(n["what"] == "paused" for n in s["needs_you"]):
        return "Automatic updates are paused"
    new = s["counts"]["new"]
    return f"{count(new, 'new thing hasn’t', 'new things haven’t')} been checked" if new else "Nothing needs you right now"


def _lead(s, built, fixes):
    """The line under the headline: what it means for the person, and how far the fixes have got."""
    if not s["things"]:
        return "This page fills in by itself when something is added."
    if _never(s):
        return (f"It holds {count(s['things'], 'thing', 'things')}, such as people, companies and events. A check finds different things that "
                "were joined into one, and shows you the words behind each one." if s["counts"]["new"] else
                "Things added without a document, such as by an AI agent or a data feed, have nothing to compare them with.")
    needs = {n["what"]: n["count"] for n in s["needs_you"]}
    mixed, twice = needs.get("mixed up", 0), needs.get("two entries", 0)
    if not mixed and not twice:
        kept = f" {count(s['kept_apart'], 'thing was', 'things were')} kept apart while the graph was built." if not built and s["kept_apart"] else ""
        unsure = " A few names need an answer from you first." if needs.get("questions") else ""
        return ("No likely mix-ups were found in what has been checked so far." if s["counts"]["new"] else "No likely mix-ups were found.") + kept + unsure
    means = ("Each of these entries seems to hold different things under one name, so an AI would mix up what is said about them."
             if mixed > 1 else "This entry seems to hold different things under one name, so an AI would mix up what is said about them."
             if mixed else "What is known about each is split between its entries, so an AI may find only half of it.")
    if fixes and fixes.get("exists"):
        means += " The corrected copy puts right the ones you said yes to. Your original graph still has them."
    return means


def history(memory, built=True):
    """What happened to the graph and why, newest first. Changes made together are one row."""
    rows, together = [], OrderedDict()

    def add(at, what, why="", undo=None):
        rows.append({"at": at, "what": what, "why": why, "undo": undo})

    asked = {row["id"]: row for row in memory.asked()}
    for row in memory.changes():
        what, d, at = row["what"], row["detail"], row["at"]
        if what == "asked" and d.get("asked") in asked:
            a = asked[d["asked"]]
            name = _name(memory, a)
            add(at, f"You answered “{name}”" if a["who"] == YOU else f"Joined two names: {name}",
                ("Undone." if a["undone"] else outcome(a)) if a["who"] == YOU else (a["why"] + " Undone." * bool(a["undone"])).strip(),
                None if a["undone"] else a["id"])
        elif what == "answer undone":
            name = _name(memory, asked[d["asked"]]) if d.get("asked") in asked else d["node"].replace(AND, " = ")
            add(at, f"Took back the answer about “{name}”", "Things are as they were before it.")
        elif what == "checked":
            spent = 0 if d.get("local") else d["tokens"] * PRICES[d["host"]] / 1e6 if d["host"] in PRICES else None
            add(at, "Started to check the graph, and stopped" if d.get("stopped") else "Checked the graph",
                f"{d['model']} read {d['tokens']:,} tokens, for {money(spent)}." if d["tokens"] else "Nothing had to be sent.")
        elif what == "automatic checks":
            price, limit = PRICES.get(d.get("host")), d.get("limit")
            add(at, "You let checks start by themselves" if d["on"] else "You went back to being asked before each check",
                "" if limit is None else f"Up to {money(limit * price / 1e6) if price else f'{limit:,} tokens'} in any {DAYS} days, to {d['host']}.")
        elif what == "watching":
            add(at, {"running": "graphsure watch is keeping the graph right", "paused": "Automatic updates paused", "stopped": "Automatic updates stopped",
                     "waiting": "Automatic updates are waiting"}.get(d["state"], "Automatic updates"), d.get("why", ""))
        elif what == "updated":
            add(at, "Updated the graph from your folder", ", ".join(f"{d[k]:,} {word}" for k, word in (
                ("added", "new"), ("edited", "edited"), ("deleted", "deleted"), ("renamed", "renamed")) if d.get(k)))
        elif what == "update failed":
            add(at, "An automatic update stopped part way", d["why"])
        elif what in ("agreed", "agreed once") and d.get("watch"):
            add(at, "You let graphsure watch run by itself", f"It looks after {d['watch']['folder']}, and sends passages to {d['host']}, within a limit.")
        elif what in ("agreed", "agreed once"):
            add(at, f"You said yes to sending passages to {d['host']}",
                "For every build that uses this memory file." if d.get("build") else
                f"Up to {d['tokens']:,} tokens" + (" for one check." if what == "agreed once" else " for each check."))
        elif what == "graph changed":
            was, now = d["before"], d["now"]
            size = f"{count(now['things'], 'thing', 'things')} from {count(now['documents'], 'document', 'documents')}"
            add(at, "The graph changed" if was else "Started following the graph",
                f"It holds {size}" + (f". Before, {was['things']:,} from {was['documents']:,}." if was else "."))
        elif what == "fixed":
            add(at, "Made the corrected copy", f"It has {_fixed(d)}. {d['copy']}.")
        elif what in ("fix left", "fix put back"):
            add(at, f"Left “{d['name']}” as it is" if what == "fix left" else f"Put the fix for “{d['name']}” back", "")
        elif what == "went back":
            add(at, f"Went back to corrected copy {d['to']}", "")
        elif what == "copy removed":
            add(at, "Deleted the corrected copy", "The original is as it was.")
        elif what in ("source changed", "source matches again", "forgotten", "kept apart"):
            key = what, at[:16], d["source"] if what != "kept apart" else ""
            if key not in together:
                add(at, "")
                together[key] = [rows[-1], 0]
            together[key][1] += 1
    for (what, _, source), (row, number) in together.items():
        file = shorten(source)
        row["what"], row["why"] = {
            "source changed": (f"{file} was edited", f"{count(number, 'thing', 'things')} came from sentences that are no longer there."),
            "source matches again": (f"{file} matches the graph again", ""),
            "forgotten": (f"{file} lost {count(number, 'thing', 'things')}", "They left the graph, so they are no longer compared with anything."),
            "kept apart": (f"Found {count(number, 'possible mix-up', 'possible mix-ups')}" if built else f"Kept {count(number, 'thing', 'things')} apart",
                           "A name seems to stand for different things in different documents."),
        }[what]
    return rows[::-1][:SHOWN]


def _code(plan):
    """Names one list of fixes, so that a yes is only for the list the person saw."""
    return hashlib.sha256(json.dumps([[x["id"], x["into"]] for x in plan["clear"]]).encode()).hexdigest()[:12]


def _fix_shown(x):
    title = (f"Split “{x['name']}” into {len(x['says'])}" if x["kind"] == "split" else
             "Join " + " and ".join(f"“{name}”" for name in x["from"]))
    return {"id": x["id"], "title": title, "why": x["why"], "says": x["says"], "moves": x["moves"], "approved": x["approved"]}


def _fixed(d):
    return f"{count(d['split'], 'entry split', 'entries split')} and {count(d['joined'], 'thing joined', 'things joined')}"


def outcome(row):
    """What an answer did, in a few words."""
    if row["choice"] == NOT_SURE:
        return "Not sure, left as it was."
    if row["joined"]:
        return "The same thing." if len(row["joined"]) == len(row["sides"]) else f"{len(row['joined'])} of {len(row['sides'])} are the same."
    return "Different things."


def _name(memory, row):
    if AND in row["node"]:
        return " = ".join(sorted(row["sides"], key=len))
    mentions = memory.mentions(row["node"])
    return mentions[0]["name"] if mentions else next(iter(row["sides"]))


def _plain(error):
    if isinstance(error, ModuleNotFoundError):
        return f"This needs one more package: pip install '{error.name}'."
    return " ".join(str(error).split())[:400] or type(error).__name__


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _day(at):
    then = datetime.fromisoformat(at).astimezone()
    return f"{then.day} {then:%B %Y}, {then:%H:%M}"


def _clock(at):
    """A moment on the monotonic clock as the time of day."""
    return time.strftime("%H:%M", time.localtime(time.time() - (time.monotonic() - at)))


def _duration(seconds):
    minutes = max(round(seconds / 60), 1)
    return "minute" if minutes == 1 else f"{minutes} minutes"


class Server(LocalServer):
    closed_for = CLOSED_FOR

    def __init__(self, dashboard, port=0):
        super().__init__(Handler, port)
        self.dashboard = dashboard

    def _gone(self):
        # A check that was agreed to goes on without the page.
        self.closed() if self.dashboard.checking else super()._gone()


class Handler(LocalHandler):
    PAGE, ACTIONS = "dashboard.html", ("answer", "undo", "more", "check", "fix", "automatic")

    def state(self, since=None):
        return self.server.dashboard.state(since)

    def act(self, what, sent):
        d = self.server.dashboard
        if what == "answer":
            d.answer(sent["id"], sent["choice"], sent.get("same") or ())
        elif what == "undo":
            d.undo(sent["id"])
        elif what == "check":
            d.agree(sent["code"])
        elif what == "automatic":
            d.set_automatic(sent["on"] is True, sent.get("limit"))
        elif what == "fix":
            if sent["do"] not in ("make", "leave", "put back", "back", "remove"):
                raise ValueError("There is no such change.")
            d.change_copy(sent["do"], sent.get("with"))
        else:
            d.more()
