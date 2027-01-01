import threading

import pytest

from graphsure import (BACKED, NOT_CHECKED, SOURCE_CHANGED, UNCONFIRMED, Checker, Fact, Judge, JudgeError, Limits,
                         Memory, Thing)

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge

SOURCES = {"asda.md": ASDA, "fuel.md": FUEL, "news.md": FUEL_NEWS}


def mergers(sources=SOURCES):
    return [Thing(name, source, text, "event") for name in ("Merger", "CMA") for source, text in sources.items()]


def test_facts_alone_are_enough(checker):
    facts = [Fact("CMA", "blocked", "Merger", "asda.md", ASDA), Fact("CMA", "cleared", "Merger", "news.md", FUEL_NEWS)]
    report = checker.check(facts, SOURCES)
    assert report.names == {("CMA", "asda.md"): "CMA", ("CMA", "news.md"): "CMA",
                            ("Merger", "asda.md"): "Merger", ("Merger", "news.md"): "Merger [news.md]"}
    assert {f.label for f in report.facts} == {NOT_CHECKED}
    assert report.unused_sources == ["fuel.md"]


def test_three_documents_make_two_mergers(checker):
    report = checker.check([], SOURCES, mergers())
    assert report.names["Merger", "fuel.md"] == report.names["Merger", "news.md"] == "Merger [fuel.md]"
    assert report.names["CMA", "news.md"] == "CMA"
    assert {x.label for x in report.identities().values()} == {BACKED}
    label, parts = report.nodes()["Merger"]
    assert label.label == UNCONFIRMED and len(parts) == 2
    assert checker.memory.changes()[0]["what"] == "kept apart"
    assert "Sainsbury's (the Merger)" in next(c.definition for c in report.things if c.thing.source == "asda.md"
                                              and c.thing.name == "Merger")


@pytest.mark.parametrize("scores, label", [((0.69, 0.99), UNCONFIRMED), ((0.99, 0.89), UNCONFIRMED),
                                           ((0.99, 0.09), BACKED), ((0.09, 0.99), BACKED)])
def test_either_check_keeps_things_apart(scores, label):
    checker = Checker(judge=FakeJudge(scores))
    report = checker.check([], SOURCES, mergers())
    assert report.names["Merger", "fuel.md"] == "Merger [fuel.md]"
    assert report.identities()["Merger [fuel.md]"].label == label


def test_a_doubt_gets_a_second_opinion_but_a_clear_no_does_not():
    class Moody(FakeJudge):
        def __init__(self, first):
            super().__init__()
            self.first = first

        def same_thing(self, a, b):
            self.asked.append(b["passage"])
            return (*self.first, 1) if a["name"] == "UK" and "Paper 0" in b["passage"] and "Paper 2" in a["passage"] \
                else (0.99, 0.99, 1)

    sources = {f"{i}.md": f"Paper {i} is about the UK." for i in range(3)}
    things = [Thing("UK", s, text) for s, text in sources.items()]
    assert set(Checker(judge=Moody((0.5, 0.95))).check([], sources, things).names.values()) == {"UK"}
    assert set(Checker(judge=Moody((0.5, 0.05))).check([], sources, things).names.values()) == {"UK", "UK [2.md]"}


def test_scores_on_the_limits_join():
    report = Checker(judge=FakeJudge((0.70, 0.90))).check([], SOURCES, mergers())
    assert report.names["Merger", "fuel.md"] == "Merger"


def test_a_second_run_asks_nothing_even_after_a_restart(tmp_path, judge):
    first = Checker(tmp_path / "trust.db", judge)
    names = first.check([], SOURCES, mergers()).names
    first.close()
    asked = len(judge.asked)
    again = Checker(tmp_path / "trust.db", judge).check([], SOURCES, mergers())
    assert again.names == names and again.comparisons == 0 and len(judge.asked) == asked


def test_editing_a_source(checker, judge):
    checker.check([], SOURCES, mergers())
    asked = len(judge.asked)
    edited = {**SOURCES, "news.md": "The deal is off."}
    assert {c.thing.source for c in checker.source_changed(edited)} == {"news.md"}
    old = checker.check([Fact("CMA", "cleared", "Merger", "news.md", FUEL_NEWS)], edited, mergers())
    assert {c.label for c in old.things if c.thing.source == "news.md"} == {SOURCE_CHANGED}
    assert old.facts[0].label == SOURCE_CHANGED
    assert old.identities()["Merger [fuel.md]"].label == BACKED  # another document still backs it
    assert checker.source_changed(SOURCES) == [] and len(judge.asked) == asked


def test_adding_to_a_source_asks_nothing_new(checker, judge):
    long = {**SOURCES, "asda.md": ASDA + "\n\nShops are open all week." * 40}
    checker.check([], long, mergers())
    asked = len(judge.asked)
    longer = {**long, "asda.md": long["asda.md"] + "\n\nAn unrelated line about shops."}
    report = checker.check([], longer, mergers())
    assert SOURCE_CHANGED not in {c.label for c in report.things} and len(judge.asked) == asked


def test_a_name_the_source_never_writes_is_not_backed(checker):
    report = checker.check([], SOURCES, [Thing("Supermarket Tie-Up", "asda.md", ASDA)])
    assert report.things[0].label == NOT_CHECKED and report.things[0].definition == ""


def test_rejoin_is_saved_and_sticks(checker):
    checker.check([], SOURCES, mergers())
    assert checker.rejoin("Merger [fuel.md]") == "Merger"
    assert set(checker.check([], SOURCES, mergers()).names.values()) == {"Merger", "CMA"}
    assert checker.memory.answers()[-1]["judge"] == "you"
    with pytest.raises(KeyError):
        checker.rejoin("Merger [fuel.md]")
    with pytest.raises(ValueError):
        checker.rejoin("Merger")


def test_parallel_calls_agree(judge):
    checker = Checker(judge=judge, workers=4)
    results = []

    def one(source):
        results.append(checker.check([], SOURCES, [Thing(n, source, SOURCES[source]) for n in ("Merger", "CMA")]))

    threads = [threading.Thread(target=one, args=(s,)) for s in list(SOURCES) * 5]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    names = {}
    for r in results:
        for key, identity in r.names.items():
            assert names.setdefault(key, identity) == identity
    assert names["Merger", "fuel.md"] == names["Merger", "news.md"] != names["Merger", "asda.md"]


def test_five_thousand_things(judge):
    sources = {f"{i}.md": f"Paper {i}. Thing {i % 2500} is here." for i in range(5000)}
    report = Checker(judge=judge).check([], sources, [Thing(f"Thing {i % 2500}", f"{i}.md", sources[f"{i}.md"])
                                                      for i in range(5000)])
    assert len(report.things) == 5000 and report.comparisons == 2500


def test_a_missing_source_text_is_an_error(checker):
    with pytest.raises(KeyError, match="gone.md"):
        checker.check([], {}, [Thing("X", "gone.md", "X")])


def test_a_failing_judge_saves_no_decision():
    class Broken(FakeJudge):
        def same_thing(self, a, b):
            raise JudgeError("down")

    memory = Memory()
    with pytest.raises(JudgeError):
        Checker(memory, Broken()).check([], SOURCES, mergers())
    assert len(memory.mentions("Merger")) == 1


def test_an_untested_judge_needs_its_own_limits():
    with pytest.raises(JudgeError, match="test it first"):
        Judge(model="another-model")
    assert Judge(model="another-model", limits=Limits(0.8, 0.8)).limits.simple == 0.8


def test_says_where_text_goes(capsys):
    Checker(judge=Judge(key="x"))
    assert "will be sent to api.typesafe.ai" in capsys.readouterr().err
