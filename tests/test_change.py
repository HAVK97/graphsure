"""Documents come, change and go. The core on its own."""

import pytest

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge
from graphsure import BACKED, UNCONFIRMED, Checker, Fact, Thing

SOURCES = {"asda.md": ASDA, "fuel.md": FUEL, "news.md": FUEL_NEWS}


def mentions(source, text, names=("Merger", "CMA")):
    return [Thing(name, source, text) for name in names]


def add(checker, source, text, names=("Merger", "CMA")):
    return checker.check([], {source: text}, mentions(source, text, names), complete=True)


def test_a_later_document_is_compared_with_earlier_ones_after_a_restart(tmp_path, judge):
    for source in ("asda.md", "fuel.md"):
        checker = Checker(tmp_path / "trust.db", judge)
        add(checker, source, SOURCES[source])
        checker.close()
    asked = len(judge.asked)
    checker = Checker(tmp_path / "trust.db", judge)
    names = add(checker, "news.md", FUEL_NEWS).names
    assert names["Merger", "news.md"] == "Merger [fuel.md]" and names["CMA", "news.md"] == "CMA"
    assert len(judge.asked) - asked == 3  # two for Merger, one for CMA


def test_forgetting_a_document(tmp_path, judge):
    checker = Checker(tmp_path / "trust.db", judge)
    secret = ASDA + " Codename Bluebird."
    add(checker, "asda.md", secret)
    add(checker, "fuel.md", FUEL)
    assert {c.thing.source for c in checker.forget_source("asda.md")} == {"asda.md"}
    asked = len(judge.asked)
    assert add(checker, "news.md", FUEL_NEWS).names["Merger", "news.md"] == "Merger [fuel.md]"
    assert not any("Sainsbury" in "".join(seen) for seen in judge.asked[asked:])
    assert len(checker.memory.answers()) >= 2
    checker.close()
    assert b"Bluebird" not in (tmp_path / "trust.db").read_bytes()


def test_a_doubt_clears_when_the_other_side_goes():
    checker = Checker(judge=FakeJudge((0.5, 0.5)))
    add(checker, "asda.md", ASDA)
    assert add(checker, "fuel.md", FUEL).identities()["Merger [fuel.md]"].label == UNCONFIRMED
    checker.forget_source("asda.md")
    saved = checker.memory.mentions("Merger")
    assert [(m["identity"], m["label"]) for m in saved] == [("Merger [fuel.md]", BACKED)]


def test_an_edited_document_drops_what_it_no_longer_says(checker, judge):
    for source, text in SOURCES.items():
        add(checker, source, text)
    asked = len(judge.asked)
    edited = "Asda and Sainsbury's.\n\nThe CMA led the review."
    report = add(checker, "asda.md", edited, names=["CMA"])
    assert [(c.identity, c.thing.source) for c in report.gone] == [("Merger", "asda.md")]
    assert {seen[0] for seen in judge.asked[asked:]} == {"CMA"}


def test_facts_that_change_with_the_document(checker):
    checker.check([Fact("CMA", "blocked", "Merger", "asda.md", ASDA)], {"asda.md": ASDA}, complete=True)
    new = ASDA.replace("The CMA led", "Tesco watched")
    report = checker.check([Fact("Tesco", "watched", "Merger", "asda.md", new)], {"asda.md": new}, complete=True)
    assert [c.identity for c in report.gone] == ["CMA"]
    assert {m["name"] for m in checker.memory.mentions()} == {"Merger", "Tesco"}


def test_a_renamed_source_keeps_its_answers(checker, judge):
    add(checker, "asda.md", ASDA)
    add(checker, "fuel.md", FUEL)
    checker.memory.move_source("fuel.md", "fuel-v2.md")
    asked = len(judge.asked)
    assert add(checker, "fuel-v2.md", FUEL).names["Merger", "fuel-v2.md"] == "Merger [fuel.md]"
    assert len(judge.asked) == asked
    assert "fuel.md" not in {a["source"] for a in checker.memory.answers()}


@pytest.mark.parametrize("complete", [True, False])
def test_other_documents_are_left_alone(checker, complete):
    add(checker, "asda.md", ASDA)
    checker.check([], {"fuel.md": FUEL}, mentions("fuel.md", FUEL), complete=complete)
    assert checker.memory.sources() == {"asda.md", "fuel.md"}


def test_an_edited_document_keeps_its_names(checker):
    for source, text in SOURCES.items():
        add(checker, source, text)
    before = {(m["name"], m["source"]): m["identity"] for m in checker.memory.mentions()}
    for source, text in SOURCES.items():
        add(checker, source, "Corrected. " + text)
    assert {(m["name"], m["source"]): m["identity"] for m in checker.memory.mentions()} == before
