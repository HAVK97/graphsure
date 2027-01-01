import http.client
import json
import threading
import time
from urllib.parse import urlsplit

import pytest

from graphsure import BACKED, UNCONFIRMED, Checker, Fact, Questions, Thing, ask, fact_counts, screen
from graphsure.connectors import stores
from graphsure.connectors.stores import Store
from graphsure.questions import DIFFERENT, NOT_SURE, SAME
from graphsure.screen import Server, Sitting

from conftest import FakeJudge


class Unsure(FakeJudge):
    """Is never sure about "Forum", and is sure of everything else."""

    def same_thing(self, a, b):
        self.asked.append((a["name"], a["title"], b["title"]))
        return (0.5, 0.95, 1) if a["name"] == "Forum" else (0.99, 0.99, 1)


TOWNS = {f"{town}.md": f"{town} notes.\n\nThe Forum met in {town} town hall to talk about parking and local buses. "
                       "The CMA came too." for town in ("Leeds", "York", "Hull", "Bath")}


def things(sources):
    return [Thing(name, s, TOWNS[s]) for name in ("Forum", "CMA") for s in sources]


def start(*towns, path=":memory:"):
    sources = {f"{t}.md": TOWNS[f"{t}.md"] for t in towns}
    checker = Checker(path, Unsure())
    checker.check([], sources, things(sources))
    return checker, Questions(checker), sources


def names(checker):
    return {m["source"][:-3]: m["identity"] for m in checker.memory.mentions("Forum")}


def label(checker, town):
    return next(m["label"] for m in checker.memory.mentions("Forum") if m["source"] == f"{town}.md")


def test_the_question_shows_the_documents_own_words():
    _, questions, _ = start("Leeds", "York")
    [q] = questions.open()
    assert (q.name, [s.file for s in q.sides], q.affects) == ("Forum", ["Leeds.md", "York.md"], 1)
    assert q.sides[0].quote.startswith("The Forum met in Leeds town hall") and q.sides[0].named


def test_joining_takes_effect_and_is_remembered(tmp_path):
    checker, questions, sources = start("Leeds", "York", path=tmp_path / "t.db")
    questions.answer(questions.open()[0], SAME)
    assert names(checker) == {"Leeds": "Forum", "York": "Forum"} and label(checker, "York") == BACKED
    checker.close()
    checker = Checker(tmp_path / "t.db", Unsure())
    assert Questions(checker).open() == []
    # An edited file is looked at again, but the person isn't overruled.
    edited = {**sources, "York.md": "Changed. " + TOWNS["York.md"].replace("buses", "trams")}
    report = checker.check([], edited, [Thing("Forum", "York.md", edited["York.md"])])
    assert report.names["Forum", "York.md"] == "Forum" and report.comparisons == 0


def test_different_is_remembered_too():
    checker, questions, sources = start("Leeds", "York")
    questions.answer(questions.open()[0], DIFFERENT)
    assert names(checker)["York"] == "Forum [York.md]" and label(checker, "York") == BACKED
    edited = {**sources, "York.md": "Changed. " + TOWNS["York.md"].replace("buses", "trams")}
    report = checker.check([], edited, [Thing("Forum", "York.md", edited["York.md"])])
    assert report.names["Forum", "York.md"] == "Forum [York.md]" and report.comparisons == 0
    assert questions.open() == []


def test_not_sure_changes_nothing_and_does_not_nag():
    checker, questions, sources = start("Leeds", "York")
    questions.answer(questions.open()[0], NOT_SURE)
    assert names(checker)["York"] == "Forum [York.md]" and label(checker, "York") == UNCONFIRMED
    assert questions.open() == []
    checker.check([], {**sources, "Hull.md": TOWNS["Hull.md"]}, things(["Hull.md"]))
    assert len(questions.open()) == 1  # something new to go on


def test_joining_some_leaves_the_rest_as_a_smaller_question():
    checker, questions, _ = start("Leeds", "York", "Hull", "Bath")
    [q] = questions.open()
    questions.answer(q, SAME, ["Forum", "Forum [York.md]"])
    assert names(checker) == {"Leeds": "Forum", "York": "Forum", "Hull": "Forum [Hull.md]", "Bath": "Forum [Bath.md]"}
    [rest] = questions.open()
    assert [s.file for s in rest.sides] == ["Hull.md", "Bath.md"]
    questions.answer(rest, SAME)
    assert names(checker)["Bath"] == "Forum [Hull.md]" and questions.open() == []


def test_undo_puts_everything_back():
    checker, questions, _ = start("Leeds", "York", "Hull", "Bath")
    before = checker.memory.mentions()
    first = questions.answer(questions.open()[0], SAME, ["Forum", "Forum [York.md]"])
    questions.answer(questions.open()[0], DIFFERENT)
    questions.undo(first)
    assert checker.memory.mentions() == before and len(questions.open()[0].sides) == 4 and questions.answered() == []


def test_a_name_that_was_joined_away_is_not_reused():
    checker, questions, sources = start("Leeds", "York")
    asked = questions.answer(questions.open()[0], SAME)
    sources["old/York.md"] = TOWNS["York.md"]
    checker.check([], sources, [Thing("Forum", "old/York.md", TOWNS["York.md"])])
    questions.undo(asked)
    assert len(set(m["identity"] for m in checker.memory.mentions("Forum"))) == 3


def test_a_question_whose_document_has_gone_is_dropped():
    checker, questions, _ = start("Leeds", "York")
    [q] = questions.open()
    checker.forget_source("York.md")
    assert questions.answer(q, SAME) is None and questions.open() == []


def test_a_renamed_source_keeps_its_answers():
    checker, questions, _ = start("Leeds", "York")
    asked = questions.answer(questions.open()[0], NOT_SURE)
    checker.memory.move_source("York.md", "v2/York.md")
    assert questions.open() == []
    questions.undo(asked)
    assert len(questions.open()) == 1


def test_the_biggest_effect_comes_first_and_ten_at_most():
    sources = {s: "\n".join(f"The Forum {n} met in town and talked about parking and buses." for n in range(14))
               for s in ("a.md", "b.md")}

    class Never(FakeJudge):
        def same_thing(self, a, b):
            return 0.5, 0.95, 1

    facts = [Fact(f"Forum {n}", f"held {i}", "Town", s, sources[s]) for n in range(14) for i in range(n + 1)
             for s in sources]
    checker = Checker(judge=Never())
    questions = Questions(checker, fact_counts(checker.check(facts, sources)))
    assert [(q.name, q.affects) for q in questions.open()][1:4] == [("Forum 13", 14), ("Forum 12", 13), ("Forum 11", 12)]
    assert len(questions.open()) == 10 and len(questions.open(None)) == 15


@pytest.fixture
def served():
    checker, questions, _ = start("Leeds", "York", "Hull", "Bath")
    server = Server(Sitting(questions))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, what, body=None, host=None, start=None):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        link.request(method, (start or urlsplit(server.address).path) + what, json.dumps(body) if body else None,
                     {"Host": host} if host else {})
        reply = link.getresponse()
        text = reply.read().decode()
        return reply.status, json.loads(text) if "json" in reply.getheader("Content-Type") else text

    yield checker, server, call
    server.shutdown()
    server.server_close()


def test_a_whole_sitting(served):
    checker, server, call = served
    assert "NONCE" not in call("GET", "")[1]
    q = call("GET", "state")[1]["question"]
    state = call("POST", "answer", {"id": q["id"], "choice": "same", "same": ["Forum", "Forum [York.md]"]})[1]
    assert (state["number"], state["total"], len(state["question"]["sides"])) == (2, 2, 2)
    call("POST", "answer", {"id": q["id"], "choice": "same"})  # a second press does nothing
    assert len(checker.memory.asked()) == 1
    state = call("POST", "undo", {"id": state["answered"][0]["id"]})[1]
    assert state["number"] == 1 and state["question"]["id"] == q["id"]
    assert call("POST", "answer", {"id": q["id"], "choice": "same", "same": ["Forum"]})[0] == 400
    assert not server.finished.is_set()
    call("POST", "finish", {})
    assert server.finished.wait(2)


def test_only_our_own_page_gets_in(served):
    _, _, call = served
    assert call("GET", "state", start="/guess/")[0] == 404
    assert call("GET", "state", host="evil.example")[0] == 404
    assert call("GET", "other")[0] == 404


def test_closing_the_page_ends_it_but_reloading_does_not(served, monkeypatch):
    _, server, call = served
    monkeypatch.setattr(screen, "CLOSED_FOR", 0.3)
    call("POST", "closed")
    call("GET", "")
    time.sleep(0.5)
    assert not server.finished.is_set()
    call("POST", "closed")
    assert server.finished.wait(2)


def test_ask_returns_the_new_names(monkeypatch):
    checker, questions, _ = start("Leeds", "York")

    def person(address):
        parts = urlsplit(address)
        link = http.client.HTTPConnection(parts.netloc)
        link.request("GET", parts.path + "state")
        q = json.load(link.getresponse())["question"]
        for what, body in (("answer", {"id": q["id"], "choice": "same"}), ("finish", {})):
            link = http.client.HTTPConnection(parts.netloc)
            link.request("POST", parts.path + what, json.dumps(body))
            link.getresponse().read()

    monkeypatch.setattr(screen.webbrowser, "open", person)
    assert ask(checker) == {"Forum [York.md]": "Forum"}
    fresh = Checker(judge=Unsure())
    assert ask(fresh) == {}  # nothing to ask, so no page opens


def test_a_finished_graph_changes_labels_not_names(monkeypatch):
    class Shelf(Store):
        def _rows(self, query):
            return [("n1", "Forum", "group", s, TOWNS[s]) for s in ("Leeds.md", "York.md")]

    def person(choice):
        def answer(checker, facts, joined_already):
            assert joined_already
            questions = Questions(checker, facts)
            questions.answer(questions.open()[0], choice)
        return answer

    for choice, doubtful, label in ((SAME, 0, BACKED), (DIFFERENT, 1, UNCONFIRMED)):
        monkeypatch.setattr(stores, "ask", person(choice))
        report = Shelf("things").ask(Checker(judge=Unsure()))
        assert len(report.doubtful_merges) == doubtful and report.things["n1"][0].label == label
