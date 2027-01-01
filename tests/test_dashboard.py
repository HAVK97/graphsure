"""The dashboard: following a graph, the five areas, checking from the page, and answers given while it changes."""

import http.client
import json
import threading
import time
from urllib.parse import urlsplit

import pytest

from graphsure import Checker, cli, dashboard, watch
from graphsure.dashboard import FINE, NEEDS_YOU, NOT_YET, PARTLY, Server
from graphsure.memory import DIFFERENT, SAME, Memory

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge
from test_cli import MAPPING, HostedJudge, save

DOCUMENTS = {"asda.md": ASDA, "fuel.md": FUEL}


@pytest.fixture
def judge():
    return HostedJudge()


@pytest.fixture
def opened(tmp_path, monkeypatch, judge):
    """Opens the dashboard on a graph in plain files, without a page or a thread: each test says when it looks."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Judge", lambda: judge)
    (tmp_path / "graph.toml").write_text(MAPPING)
    (tmp_path / "docs").mkdir()
    (tmp_path / "export").mkdir()
    save(tmp_path, DOCUMENTS)
    made = []

    def open_(*args):
        monkeypatch.setattr(dashboard, "show", lambda d, **_: made.append(d))
        assert cli.main(["dashboard", *args]) == 0
        made[-1].look_again()
        made[-1]._took = 0  # the tests don't wait for it to rest
        return made[-1]
    yield open_
    for d in made:
        d.memory.close()


def area(d, key):
    return next(a for a in d.state()["areas"] if a["key"] == key)


def check(d):
    d.agree(d.state()["check"]["code"])
    d._check()
    d.look_again()


def test_a_new_graph_says_that_nothing_has_been_checked(opened, judge):
    d = opened()
    s = d.state()
    assert s["headline"] == "This graph hasn’t been checked yet" and s["status"] == "Live. 2 things not checked"
    assert [a["state"] for a in s["areas"]] == [NOT_YET, NOT_YET, FINE, FINE, NOT_YET]
    assert "api.typesafe.ai, a hosted service" in s["check"]["sends"] and "less than 1 cent" in s["check"]["sends"]
    assert not judge.asked


def test_a_check_from_the_page(opened, judge):
    d = opened()
    check(d)
    s = d.state()
    assert judge.asked and s["check"] is None and s["status"] == "Live. Up to date"
    assert s["headline"] == "We found 1 likely mix-up"
    mixed = area(d, "mixed")
    assert (mixed["count"], mixed["state"], mixed["items"][0]["name"]) == (1, NEEDS_YOU, "Merger")
    assert area(d, "facts")["state"] == NOT_YET and "None of the 1 fact has" in area(d, "facts")["why"]
    assert "nothing had been checked" in s["since"]
    assert [h["what"] for h in s["history"]] == ["Checked the graph", "Found 1 possible mix-up", "You said yes to sending passages to api.typesafe.ai"]


def test_a_yes_on_the_page_covers_one_check(opened, judge, tmp_path, capsys):
    d = opened()
    check(d)
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    assert cli.main(["check"]) == cli.AGREE
    asked = len(judge.asked)
    d.look_again()
    assert d.state()["check"]["code"] and len(judge.asked) == asked


def test_nothing_is_sent_if_the_graph_changed_after_the_plan_was_shown(opened, judge, tmp_path):
    d = opened()
    code = d.state()["check"]["code"]
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    d.agree(code)
    d._check()
    d.look_again()
    s = d.state()
    assert not judge.asked and "nothing was sent" in s["check"]["problem"] and s["check"]["code"] != code
    with pytest.raises(ValueError, match="new cost"):
        d.agree(code)
    check(d)
    assert judge.asked and d.state()["check"] is None


def test_without_a_key_it_says_how_to_set_one(opened, judge):
    judge.ready = False
    d = opened()
    assert "JUDGE_KEY" in d.state()["check"]["why_not"]
    with pytest.raises(ValueError, match="JUDGE_KEY"):
        d.agree(d.state()["check"]["code"])


def test_a_judge_that_fails_is_reported_and_can_be_tried_again(opened, judge, monkeypatch):
    d = opened()
    real = judge.same_thing

    def fail(a, b):
        raise cli.JudgeError("The judge did not answer.")
    monkeypatch.setattr(judge, "same_thing", fail)
    check(d)
    assert "did not answer" in d.state()["check"]["problem"] and not d.checking
    monkeypatch.setattr(judge, "same_thing", real)
    check(d)
    assert d.state()["check"] is None


def test_it_follows_the_graph_and_the_folder(opened, tmp_path):
    d = opened()
    check(d)
    before = d.state()["version"]
    d.look_again()
    assert d.state(before) == {"version": before}  # nothing changed, so nothing is read or sent again

    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    d.look_again()
    assert d.state()["files"] == "3 documents" and d.state(before) != {"version": before}
    check(d)

    (tmp_path / "docs" / "asda.md").write_text("Rewritten.")
    (tmp_path / "docs" / "fuel.md").unlink()
    (tmp_path / "docs" / "more.md").write_text("Nobody read this.")
    d.look_again()
    old = area(d, "old")
    assert (old["count"], old["state"]) == (2, NEEDS_YOU) and {x["name"] for x in old["items"]} == {"asda.md", "fuel.md"}
    assert [x["name"] for x in area(d, "files")["items"]] == ["more.md"]
    assert "asda.md was edited" in [h["what"] for h in d.state()["history"]]


def test_pdfs_leave_out_of_date_partly_checked(opened, tmp_path):
    d = opened()
    (tmp_path / "docs" / "asda.md").rename(tmp_path / "docs" / "asda.pdf")
    d.look_again()
    assert area(d, "old")["state"] == PARTLY and "1 of 2 documents couldn't be compared" in area(d, "old")["why"]


def test_without_a_folder_two_areas_are_not_checked(opened, tmp_path):
    (tmp_path / "graph.toml").write_text(MAPPING.split("[check]")[0])
    d = opened()
    assert [area(d, key)["state"] for key in ("files", "old")] == [NOT_YET, NOT_YET]
    assert "--documents FOLDER" in area(d, "files")["why"]


def test_the_last_results_stay_when_the_graph_is_away(opened, tmp_path):
    d = opened()
    d._thread.start()
    things = tmp_path / "export" / "things.csv"
    away = things.rename(tmp_path / "things.csv")
    wait(lambda: d.state()["problem"])
    assert d.state()["status"] == "Can't read the graph" and d.state()["things"] == 2
    away.rename(things)
    wait(lambda: not d.state()["problem"])
    d.stop()


def test_the_size_of_the_graph_is_noted_once_it_settles(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "SETTLED", 0)
    d = opened()
    d.look_again()
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    d.look_again()
    d.look_again()
    d.look_again()
    assert [(h["what"], h["why"]) for h in d.state()["history"]] == [
        ("The graph changed", "It holds 2 things from 3 documents. Before, 2 from 2."),
        ("Started following the graph", "It holds 2 things from 2 documents.")]


@pytest.fixture
def doubts(tmp_path):
    """A graph checked while it was built, with one doubt about a name in each of two documents."""
    checker = Checker(tmp_path / "trust.db", FakeJudge(apart=(0.6, 0.95)))
    checker.check([], DOCUMENTS, [cli_thing("Merger", *item) for item in DOCUMENTS.items()], ends=False)
    d = dashboard.Dashboard(checker)
    d.look_again()
    d._took = 0
    yield d
    checker.close()


def cli_thing(name, source, text):
    from graphsure import Thing

    return Thing(name, source, text)


def test_answers_count_at_once_and_can_be_undone(doubts):
    s = doubts.state()
    assert s["waiting"] == 1 and area(doubts, "mixed")["state"] == NEEDS_YOU and s["check"] is None
    doubts.answer(s["sitting"]["question"]["id"], SAME)
    doubts.look_again()
    s = doubts.state()
    assert s["waiting"] == 0 and s["sitting"]["question"] is None and area(doubts, "mixed")["state"] == FINE
    assert s["history"][0]["what"] == "You answered “Merger”" and "apply_answers" in s["applies"]
    doubts.undo(s["history"][0]["undo"])
    doubts.look_again()
    assert doubts.state()["waiting"] == 1 and doubts.state()["sitting"]["question"]


def test_an_answer_that_settles_another_question_brings_a_new_one(tmp_path):
    names = [f"Merger {word}" for word in ("one", "two", "three", "four")]
    checker = Checker(tmp_path / "trust.db", Unsure())
    texts = {file: text.replace("Merger", ", ".join(names)) for file, text in DOCUMENTS.items()}
    checker.check([], texts, [cli_thing(name, *item) for name in names for item in texts.items()], ends=False)
    d = dashboard.Dashboard(checker)
    d.look_again()
    d._took = 0
    d.sitting.most = 2
    d.sitting.waiting = d.sitting.waiting[:2]
    gone = d.sitting.waiting.pop()   # as if the first answer settled this one too
    d.sitting.questions.answer(gone, DIFFERENT)
    d.answer(d.sitting.waiting[0].id, DIFFERENT)
    s = d.state()["sitting"]
    assert (s["number"], s["total"]) == (2, 2)
    d.answer(s["question"]["id"], DIFFERENT)
    d.look_again()
    assert d.state()["sitting"]["question"] is None and d.state()["waiting"] == 1  # it doesn't start again by itself
    d.more()
    assert d.state()["sitting"]["question"]
    checker.close()


class Unsure(FakeJudge):
    def same_thing(self, a, b):
        return 0.6, 0.95, 100


def test_an_answer_given_during_a_read_is_not_lost(doubts, monkeypatch):
    real, id = dashboard.look, doubts.state()["sitting"]["question"]["id"]

    def slow(*args):
        health = real(*args)
        doubts.answer(id, DIFFERENT)
        monkeypatch.setattr(dashboard, "look", real)
        return health
    monkeypatch.setattr(dashboard, "look", slow)
    doubts._stale = True
    doubts.look_again()
    assert doubts.state()["sitting"]["question"] is None  # the old question doesn't come back
    doubts.look_again()
    assert doubts.state()["waiting"] == 0


def test_no_answers_while_a_build_is_writing(doubts, monkeypatch):
    build = Memory(doubts.memory.path)
    build.log("kept apart", node="x", source="x.md", identity="x", of=[])
    build.close()
    doubts.look_again()
    s = doubts.state()
    assert s["status"] == "Live. Being built now" and "being built" in s["locked"]
    with pytest.raises(ValueError, match="being built"):
        doubts.answer(s["sitting"]["question"]["id"], SAME)
    monkeypatch.setattr(dashboard, "SETTLED", 0)
    assert not doubts.state()["locked"]


def wait(until):
    end = time.monotonic() + 15
    while not until():
        assert time.monotonic() < end
        time.sleep(0.05)


def test_the_page_over_http(opened, monkeypatch):
    d = opened()
    server = Server(d)
    server.closed_for = 0.2
    threading.Thread(target=server.serve_forever, daemon=True).start()
    d.start()

    def call(method, what, body=None):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        link.request(method, urlsplit(server.address).path + what, json.dumps(body) if body else None)
        reply = link.getresponse()
        text = reply.read().decode()
        return reply.status, json.loads(text) if "json" in reply.getheader("Content-Type") else text

    status, page = call("GET", "")
    assert status == 200 and "NONCE" not in page and "http" not in page.replace("http-equiv", "")
    state = call("GET", "state")[1]
    wait(lambda: len(call("GET", "state?since=" + call("GET", "state")[1]["version"])[1]) == 1)  # nothing new: only its version
    assert call("POST", "check", {"code": "wrong"})[0] == 400
    assert call("POST", "check", {"code": state["check"]["code"]})[0] == 200
    wait(lambda: call("GET", "state")[1]["status"] == "Live. Up to date")
    call("POST", "closed")
    assert server.finished.wait(5)
    d.stop()
    server.shutdown()
    server.server_close()


def test_stopping_during_a_check_keeps_what_was_settled(opened, judge, monkeypatch):
    d, started, go = opened(), threading.Event(), threading.Event()
    real = judge.same_thing

    def slow(a, b):
        started.set()
        go.wait(5)
        return real(a, b)
    monkeypatch.setattr(judge, "same_thing", slow)
    d.agree(d.state()["check"]["code"])
    d.start()
    assert started.wait(10) and d.state()["status"] == "Checking now"
    with pytest.raises(ValueError, match="check is running"):
        d.answer("x", SAME)
    threading.Timer(0.3, go.set).start()
    d.stop()
    assert not d._thread.is_alive()
    assert any(r["what"] == "checked" for r in d.memory.changes())


def fixes_of(d, *action):
    if action:
        d.change_copy(*action)
        d._change_copy()
        d.look_again()
    return d.state()["fixes"]


def test_fixing_from_the_page(opened, judge, tmp_path):
    d = opened()
    assert d.state()["fixes"] is None   # nothing has been checked yet
    check(d)
    f, before, asked = fixes_of(d), {p.name: p.read_bytes() for p in (tmp_path / "export").iterdir()}, len(judge.asked)
    assert (f["new"], f["exists"], f["clear"][0]["title"]) == (1, False, "Split “Merger” into 2")
    assert "export-fixed" in f["where"] and not f["copies"]
    with pytest.raises(ValueError, match="changed since you saw it"):
        d.change_copy("make", "another list")
    f = fixes_of(d, "make", f["code"])
    assert (f["new"], f["exists"], f["said"]) == (0, True, "The corrected copy is ready, with 1 entry split and 0 things joined.")
    assert f["clear"][0]["approved"] and (tmp_path / "export-fixed").is_dir() and [c["now"] for c in f["copies"]] == [True]
    f = fixes_of(d, "leave", f["clear"][0]["id"])
    assert not f["clear"] and len(f["left"]) == 1 and [c["now"] for c in f["copies"]] == [True, False]
    f = fixes_of(d, "back", f["copies"][1]["id"])
    assert f["clear"][0]["approved"] and not f["left"] and "1 entry split" in f["said"]
    f = fixes_of(d, "remove")
    assert not f["exists"] and not (tmp_path / "export-fixed").exists() and "original is as it was" in f["said"]
    assert [h["what"] for h in d.state()["history"]][:6] == [
        "Deleted the corrected copy", "Made the corrected copy", "Went back to corrected copy 1", "Made the corrected copy",
        "Left “Merger” as it is", "Made the corrected copy"]
    assert {p.name: p.read_bytes() for p in (tmp_path / "export").iterdir()} == before and len(judge.asked) == asked


def test_a_list_that_changed_is_not_made(opened, judge, tmp_path):
    d = opened()
    check(d)
    d.change_copy("make", d.state()["fixes"]["code"])
    save(tmp_path, {"asda.md": ASDA})   # the graph is built again without the other deal
    d._change_copy()
    d.look_again()
    assert "nothing was made" in (d.state()["fixes"] or {"problem": d._fix_problem})["problem"]
    assert not (tmp_path / "export-fixed").exists()


# checks that start by themselves

@pytest.fixture
def settled(monkeypatch):
    monkeypatch.setattr(dashboard, "SETTLED", 0)


def turn(d):
    """What the thread does each second, with a page open."""
    d.state()
    d.look_again()
    d._check_by_itself()
    if d._agreed:
        d._check()
        d.look_again()


def test_it_asks_first_until_a_person_switches_it(opened, judge, tmp_path, settled):
    d = opened()
    assert d.state()["auto"] is None  # the first check always asks
    with pytest.raises(ValueError, match="once first"):
        d.set_automatic(True, "1")
    turn(d)
    assert not judge.asked
    check(d)
    auto = d.state()["auto"]
    assert not auto["on"] and "api.typesafe.ai" in auto["why"] and auto["limit"] >= 1
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    asked = len(judge.asked)
    turn(d)
    assert len(judge.asked) == asked and d.state()["check"]["code"]

    d.set_automatic(True, "1")
    turn(d)
    s = d.state()
    assert len(judge.asked) > asked and s["check"] is None and s["auto"]["on"]
    assert "You let checks start by themselves" in [h["what"] for h in s["history"]]
    assert [h["what"] for h in s["history"]].count("You said yes to sending passages to api.typesafe.ai") == 1


def test_automatic_ends_when_switched_off_and_covers_nothing_else(opened, judge, tmp_path, settled):
    d = opened()
    check(d)
    d.set_automatic(True, "1")
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    assert cli.main(["check"]) == cli.AGREE  # the command line still asks
    d.set_automatic(False)
    asked = len(judge.asked)
    turn(d)
    assert len(judge.asked) == asked and d.state()["check"]["code"] and not d.state()["auto"]["on"]
    d.set_automatic(True, "1")
    judge.model = "another"  # a yes is for one judge
    assert d.automatic is None


def test_automatic_waits_at_the_limit_and_one_yes_still_works(opened, judge, tmp_path, settled):
    d = opened()
    check(d)
    d.set_automatic(True, "1")
    d.memory.spend("check", judge.host, 10 ** 9)
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    asked = len(judge.asked)
    turn(d)
    assert len(judge.asked) == asked and "nothing is left of your limit" in d.state()["check"]["problem"]
    with pytest.raises(ValueError, match="already been spent"):
        d.set_automatic(True, "1")
    for wrong in ("", None, "nan", "inf", "-1"):
        with pytest.raises(ValueError):
            d.set_automatic(True, wrong)
    check(d)
    assert len(judge.asked) > asked


def test_automatic_waits_for_the_graph_to_settle_and_for_a_page(opened, judge, tmp_path, monkeypatch):
    d = opened()
    check(d)
    d.set_automatic(True, "1")
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    asked = len(judge.asked)
    turn(d)
    assert len(judge.asked) == asked and "stopped changing" in d.state()["check"]["sends"]
    monkeypatch.setattr(dashboard, "SETTLED", 0)
    d._seen = time.monotonic() - dashboard.CLOSED_FOR - 1  # the page has been closed
    d._check_by_itself()
    assert not d._agreed
    turn(d)
    assert len(judge.asked) > asked


def test_automatic_rests_after_a_failure(opened, judge, tmp_path, monkeypatch, settled):
    d = opened()
    check(d)
    d.set_automatic(True, "1")
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    calls = []

    def fail(a, b):
        calls.append(1)
        raise cli.JudgeError("The judge did not answer.")
    monkeypatch.setattr(judge, "same_thing", fail)
    turn(d)
    assert calls and "did not answer. It tries again in a minute" in d.state()["check"]["problem"]
    tried = len(calls)
    turn(d)
    assert len(calls) == tried


def test_it_leaves_the_checking_to_a_watch(opened, judge, tmp_path, settled):
    d = opened()
    check(d)
    d.set_automatic(True, "1")
    save(tmp_path, {**DOCUMENTS, "news.md": FUEL_NEWS})
    asked = len(judge.asked)
    with watch.only_one(d.memory.path):
        watch.say_state(d.memory, "running")
        turn(d)
        s = d.state()
        assert len(judge.asked) == asked and "graphsure watch" in s["auto"]["title"] and "code" not in s["check"]
        with pytest.raises(ValueError, match="graphsure watch"):
            d.agree(d.plan[1])
        other = Memory(d.memory.path)  # the watch is another program
        watch.say_state(other, "paused", "The limit is reached.")
        other.close()
        d._took = 0
        d.look_again()
        assert d.state()["paused"]["title"] == "Automatic updates are paused"
        check(d)  # one yes still works while it is paused
        assert len(judge.asked) > asked
    d.look_again()
    assert d.state()["auto"]["on"]


def test_things_without_source_text_are_not_called_fine(opened, tmp_path):
    d = opened()
    s = {**d.summary, "counts": {**d.summary["counts"], "new": 0, "no source": 2}}
    areas = dashboard.trust_areas(s, True, [])
    assert areas[0]["state"] == NOT_YET and "without source text" in dashboard._headline(s, areas)
    s["counts"] = {**s["counts"], "clear": 1, "no source": 1}
    assert dashboard.trust_areas(s, True, [])[0]["state"] == PARTLY


# what the pages open and end with

def test_health_opens_with_the_clearest_mistakes(opened):
    d = opened()
    s = d.state()
    assert s["found"] is None and "have" not in s["headline"] and "2 things" in s["lead"] and s["sorted"] == ""
    check(d)
    s = d.state()
    [found] = s["found"]["items"]
    assert s["found"]["kind"] == "mixed" and found["name"] == "Merger" and len(found["says"]) == 2 and not found["more"]
    assert all(side["quote"] and side["file"] in DOCUMENTS for side in found["says"])
    assert "1 probably mixed up" in s["sorted"]


def test_a_graph_without_mix_ups_says_so(opened, judge):
    judge.apart = (0.99, 0.99)
    d = opened()
    check(d)
    s = d.state()
    assert s["found"] is None and s["headline"] == "Nothing needs you right now" and s["lead"] == "No likely mix-ups were found."
    message = s["fixes"]["message"]
    assert "1. Add the graphsure check" in message and "corrected copy" not in message


def test_things_listed_twice_come_first_when_nothing_is_mixed_up(opened):
    d = opened()
    s = {**d.summary, "counts": {**d.summary["counts"], "new": 0, "clear": 2},
         "needs_you": [{"what": "two entries", "count": 2, "title": "", "why": "", "do": "", "items": [{"name": "CMA", "why": "Also as X."}]}]}
    d.summary = s
    assert d._found() == {"kind": "twice", "items": [{"name": "CMA", "why": "Also as X."}]}
    assert dashboard._headline(s, []) == "We found 2 things listed more than once" and "only half" in dashboard._lead(s, True, None)


def test_the_clearest_mix_up_has_the_name_in_both_quotes(opened):
    d = opened()

    def part(name, *quotes, named=True):
        return {"key": name, "name": name, "says": [{"file": "a.md", "quote": q, "named": named, "files": 1} for q in quotes]}
    parts = [part("Fire", "one", "two", named=False), part("aftershocks", "aftershocks here", "aftershocks there"),
             part("Merger", "Merger 1", "Merger 2", "Merger 3"), part("Deal", "Deal 1", "Deal 2")]
    assert [p["name"] for p in sorted(parts, key=d.health._plainness)] == ["Deal", "Merger", "aftershocks", "Fire"]


def test_the_message_for_an_agent_follows_what_was_done(opened, tmp_path):
    d = opened()
    assert d.state()["fixes"] is None
    check(d)
    before = d.state()["fixes"]["message"]
    assert "run `graphsure fix`, show me the list, and wait for my yes" in before and str(tmp_path / "graph.toml") in before
    assert "Never change or delete the original graph" in before
    d.change_copy("make", d.state()["fixes"]["code"])
    d._change_copy()
    d.look_again()
    s = d.state()
    after = s["fixes"]["message"]
    assert "is ready: " + s["fixes"]["where"] in after and str(tmp_path / "graph.fixed.toml") in after and (tmp_path / "graph.fixed.toml").is_file()
    assert "`graphsure fix`" not in after and "corrected copy puts right" in s["lead"]


@pytest.mark.parametrize("tool, name", [("lightrag", "LightRAG"), ("graphrag", "GraphRAG")])
def test_the_message_for_tools_that_build_the_copy_themselves(opened, tool, name):
    d = opened()
    check(d)
    d.fixes = {**d.fixes, "build": "It is built again.", "build_tool": tool, "yes": 0}
    assert "wait for my yes" in d._message() and f"page for {name}" in d._message()
    d.fixes["yes"] = 3
    assert "I have said yes to 3 fixes. Build the corrected copy with `fixed_copy`" in d._message()


def test_no_copy_is_promised_where_none_can_be_made(opened):
    d = opened()
    check(d)
    d.tool = "neptune"
    assert "corrected copy" not in d._message() and "Add the graphsure check" in d._message()
