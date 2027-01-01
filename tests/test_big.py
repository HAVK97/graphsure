"""What keeps the check usable on thousands of documents: the same answers, fewer waits, a fair estimate."""

import sqlite3
import threading
import time

import pytest

from graphsure import UNCONFIRMED, Checker, Limits, Memory, Thing
from graphsure.cost import plan
from graphsure.memory import DIFFERENT, SAME
from graphsure.questions import Questions
from graphsure.report import as_page, as_text, look


class Separate:
    """Every document means its own, apart from those that share a letter after the name."""

    model, host, url, is_local, limits = "fake-1", "localhost", "http://localhost", True, Limits(0.70, 0.90)

    def __init__(self):
        self.asked, self.now, self.most, self._lock = 0, 0, 0, threading.Lock()

    def same_thing(self, a, b):
        with self._lock:
            self.asked, self.now = self.asked + 1, self.now + 1
            self.most = max(self.most, self.now)
        time.sleep(0.002)
        with self._lock:
            self.now -= 1
        same = a["passage"][-1] == b["passage"][-1]
        return (0.99, 0.99, 10) if same else (0.01, 0.01, 10)


def police(kinds):
    sources = {f"{n:03}.md": f"The police came on day {n}. Case {kind}" for n, kind in enumerate(kinds)}
    return sources, [Thing("Police", source, text) for source, text in sources.items()]


@pytest.fixture
def judge():
    return Separate()


def test_a_name_with_many_meanings_is_compared_in_order_but_not_one_at_a_time(judge):
    kinds = "abcdefghijklmnopqrst" + "tkc"
    sources, things = police(kinds)
    checker = Checker(judge=judge, quiet=True, most_things=None)
    report = checker.check([], sources, things)
    assert judge.most > 1
    identities = [report.names["Police", source] for source in sources]
    assert len(set(identities)) == 20
    assert [identities[20], identities[21], identities[22]] == [identities[19], identities[10], identities[2]]
    # Only the answers up to the match are kept, exactly as if each had been asked in turn.
    assert report.comparisons == judge.asked   # and those that turned out not to be needed are counted too
    assert len(checker.memory.answers("Police")) == sum(range(20)) + 20 + 11 + 3
    checker.close()


def test_a_limit_on_how_many_meanings_are_compared_says_what_it_left_out(judge):
    sources, things = police("abcdefgh")
    checker = Checker(judge=judge, quiet=True, most_things=3)
    report = checker.check([], sources, things)
    assert judge.asked == 0 + 1 + 2 + 3 * 5
    last = report.things[-1]
    assert last.label == UNCONFIRMED and "7 separate things" in last.why and "3 of them" in last.why
    page = look(checker)
    assert page.limited == {"Police": 4}
    for text in (as_text(page.summary()), as_page(page.summary())):
        assert "4 mentions were compared with only some of them" in text and "doesn't mean checked and" in text
    marked = [row for row in page.labels()["things"] if "not_compared_with_all" in row]
    assert [row["not_compared_with_all"] for row in marked] == [["004.md"], ["005.md"], ["006.md"], ["007.md"]]
    checker.close()


def test_the_limit_is_ten_and_lifting_it_finishes_what_was_left_out(judge):
    sources, things = police("abcdefghijklmn")
    memory = Memory()
    checker = Checker(memory, judge, quiet=True)
    report = checker.check([], sources, things)
    assert judge.asked == sum(range(10)) + 10 * 4 and look(checker).limited == {"Police": 3}
    before = judge.asked
    assert checker.check([], sources, things).comparisons == 0 and judge.asked == before
    everything = Checker(memory, judge, quiet=True, most_things=None)
    planned = plan(judge, memory, lambda c: c.check([], sources, things), 14, most_things=None)
    again = everything.check([], sources, things)
    assert planned.comparisons and look(everything).limited == {}
    assert again.names == report.names and {c.label for c in again.things} == {"backed"}
    assert everything.check([], sources, things).comparisons == 0
    with pytest.raises(ValueError):
        Checker(judge=judge, quiet=True, most_things=0)
    checker.close()


class Doubtful(Separate):
    """Not sure about the first document, and sure that the rest are all different."""

    def same_thing(self, a, b):
        super().same_thing(a, b)
        return (0.5, 0.5, 10) if {a["passage"][-1], b["passage"][-1]} == {"a", "e"} else (0.01, 0.01, 10)


@pytest.mark.parametrize("choice", [DIFFERENT, SAME])
def test_an_answer_about_one_does_not_vouch_for_those_never_compared(choice):
    sources, things = police("abcde")
    checker = Checker(judge=Doubtful(), quiet=True, most_things=3)
    checker.check([], sources, things)
    last = checker.memory.mentions("Police")[-1]
    assert last["why"].startswith("May be the same as") and "3 of them" in last["why"]
    questions = Questions(checker)
    questions.answer(questions.open()[0], choice)
    last = checker.memory.mentions("Police")[-1]
    if choice == SAME:
        assert last["label"] == "backed" and look(checker).limited == {}
    else:
        assert last["label"] == UNCONFIRMED and last["why"].startswith("Not compared with everything")
        assert look(checker).limited == {"Police": 1}
    checker.close()


def test_what_was_settled_is_on_disk_after_a_failure(tmp_path):
    path = tmp_path / "trust.db"
    memory = Memory(path)
    with pytest.raises(RuntimeError), memory.together():
        memory.log("settled")
        raise RuntimeError("the judge is out of reach")
    assert sqlite3.connect(path).execute("SELECT what FROM changes").fetchall() == [("settled",)]
    memory.close()


def test_half_a_change_is_never_kept():
    memory = Memory()
    with memory.together():
        memory.log("before")
        with pytest.raises(sqlite3.Error):
            memory.save_spelled("a.md", "1", [{"short": "CMA", "full": "x", "title": "", "passage": "", "short_definition": "",
                                               "full_definition": ""}] * 2)
    assert not memory.has_spelled("a.md", "1") and [c["what"] for c in memory.changes()] == ["before"]
    memory.close()


def test_the_estimate_expects_more_from_words_than_from_names(judge):
    words, things = police("a" * 40)
    names = {source: text.replace("The police", "The Police") for source, text in words.items()}
    planned = [plan(judge, None, lambda c: c.check([], sources, [Thing("Police", s, x) for s, x in sources.items()]), 40)
               for sources in (words, names)]
    assert judge.asked == 0
    assert planned[0].comparisons > 2 * planned[1].comparisons >= 2 * 39
    for _ in range(5):  # agreeing to a plan only counts if it comes out the same the next time
        assert planned[0] == plan(judge, None, lambda c: c.check([], words, things), 40)
