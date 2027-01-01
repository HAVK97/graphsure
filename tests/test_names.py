import pytest

from graphsure import BACKED, UNCONFIRMED, Checker, Glossary, Limits, Questions, Thing
from graphsure.questions import DIFFERENT, SAME
from graphsure.screen import Sitting
from graphsure.spelled import may_be_same, spelled_out, spells

FULL = "Competition and Markets Authority"
MUSIC = "Country Music Association"


class NamesJudge:
    """Documents about music are about another CMA. Different names score `alike` unless the subjects differ."""

    model, host, is_local, limits = "fake-1", "localhost", True, Limits(0.70, 0.90)

    def __init__(self, alike=(0.99, 0.99)):
        self.alike, self.asked = alike, []

    def same_thing(self, a, b):
        self.asked.append((a["name"], b["name"]))
        if ("music" in a["title"]) != ("music" in b["title"]):
            return 0.01, 0.02, 1
        return (*((0.99, 0.99) if a["name"] == b["name"] else self.alike), 1)


def run(files, alike=(0.99, 0.99), glossary=None, checker=None):
    """`files` is {name: (its text, the names the graph found in it)}"""
    checker = checker or Checker(judge=NamesJudge(alike), glossary=glossary)
    texts = {f: text for f, (text, _) in files.items()}
    report = checker.check([], texts, [Thing(n, f, text) for f, (text, names) in files.items() for n in names])
    return checker, report


def said(checker):
    return [row["who"] for row in checker.memory.asked()]


@pytest.mark.parametrize("text, found", [
    (f"The {FULL} (CMA) began.", ("CMA", FULL)),
    (f"The {FULL} (the “CMA”) began.", ("CMA", FULL)),
    (f"The CMA ({FULL}) began.", ("CMA", FULL)),
    ("The Department for\nTransport (DfT) said.", ("DfT", "Department for Transport")),
    ("Joint Inshore Fisheries and Conservation Authorities (IFCAs) met.",
     ("IFCAs", "Inshore Fisheries and Conservation Authorities")),
    ("Bought by Clayton, Dubilier & Rice (CD&R) in 2021.", ("CD&R", "Clayton, Dubilier & Rice")),
    ("A bid by Asda Stores Limited (Asda) in 2021.", ("Asda", "Asda Stores Limited")),
])
def test_reading_what_a_document_spells_out(text, found):
    assert [(short, full) for short, full, _ in spelled_out(text)] == [found]


@pytest.mark.parametrize("text", [
    "He lives in Cambridge (CA).", "The deal closed (May 2021).", "The minister (Mr Smith) left.",
    "Sales rose (UK only).", f"The {FULL} (CMA) met the {MUSIC} (CMA).",
])
def test_leaving_alone_what_is_not_spelled_out(text):
    assert spelled_out(text) == []


def test_which_names_look_alike():
    assert spells("Department for Transport", "DfT") and spells("Department for Transport", "DT")
    assert spells("UK Hydrographic Office", "UKHO") and spells("UK Shared Prosperity Fund", "UKSPF")
    assert not spells("Competition Appeal Tribunal", "CMA")
    assert may_be_same("IBM", "Intl Business Machines") == "acronym"
    assert may_be_same("Intl Business Machines", "International Business Machines") == "shortened word"
    assert may_be_same("Microsoft", "Microsoft Corporation") == "company ending"
    assert may_be_same("European Space Agency", "European Space Agency (ESA)") == "spelling"
    assert may_be_same("Phase 1", "Phase 2") == may_be_same("Aftershock", "Aftershocks") == ""


def test_a_document_that_spells_it_out_joins_the_two_names():
    checker, report = run({"a.md": (f"Fuel.\n\nThe {FULL} (CMA) acted.", ["CMA", FULL]), "b.md": ("Shops. CMA.", ["CMA"])})
    assert set(report.names.values()) == {FULL} and report.other_names == {FULL: ["CMA"]}
    assert said(checker) == ["document"] and checker.judge.asked == [("CMA", "CMA")]
    # A later document that only uses the acronym goes straight to the full name.
    _, report = run({"c.md": ("Banks. CMA.", ["CMA"])}, checker=checker)
    assert report.names["CMA", "c.md"] == FULL


def test_one_acronym_with_two_meanings_stays_two_things():
    checker, report = run({
        "a.md": (f"Fuel.\n\nThe {FULL} (CMA) acted.", ["CMA", FULL]),
        "m.md": (f"A music prize.\n\nThe {MUSIC} (CMA) met.", ["CMA", MUSIC])})
    assert report.names["CMA", "a.md"] == FULL and report.names["CMA", "m.md"] == MUSIC
    assert Questions(checker).open() == []


def test_the_graph_need_not_have_both_names_from_the_document_that_spells_them_out():
    checker, report = run({"a.md": (f"Fuel. The {FULL} (CMA) acted.", []), "b.md": ("Shops. CMA.", ["CMA"]),
                           "c.md": (f"Banks. {FULL}.", [FULL]), "d.md": (f"Fuel. The {FULL} (CMA) acted.", ["Fuel"])})
    assert report.names["CMA", "b.md"] == FULL and said(checker) == ["document"]


def test_names_nobody_spells_out_need_a_sure_judge():
    files = {"a.md": ("Fuel. CMA.", ["CMA"]), "b.md": (f"Shops. {FULL}.", [FULL])}
    checker, report = run(files)
    assert set(report.names.values()) == {FULL} and said(checker) == ["check"]
    checker, report = run(files, alike=(0.75, 0.94))  # enough for one name in two documents, not for two names
    assert report.names["CMA", "a.md"] == "CMA" and {c.label for c in report.things} == {UNCONFIRMED}
    [q] = Questions(checker).open()
    assert q.two_names and {s.name for s in q.sides} == {"CMA", FULL}
    checker, report = run(files, alike=(0.2, 0.9))
    assert Questions(checker).open() == [] and {c.label for c in report.things} == {BACKED}


def test_answers_about_two_names_are_kept_and_can_be_undone():
    files = {"a.md": ("Fuel. CMA.", ["CMA"]), "b.md": (f"Shops. {FULL}.", [FULL])}
    checker, _ = run(files, alike=(0.75, 0.94))
    questions, before = Questions(checker), checker.memory.mentions()
    row = questions.answer(questions.open()[0], SAME)
    assert {m["identity"] for m in checker.memory.mentions()} == {FULL} and questions.open() == []
    assert {m["label"] for m in checker.memory.mentions()} == {BACKED}
    run({"c.md": ("Banks. CMA.", ["CMA"])}, checker=checker)
    questions.undo(row)
    after = checker.memory.mentions()
    assert after[:2] == before and after[2]["identity"] == "CMA" and len(questions.open()) == 1
    questions.answer(questions.open()[0], DIFFERENT)
    _, report = run(files, checker=checker)
    assert len(set(report.names.values())) == 2 and questions.open() == []


def test_undoing_a_join_made_without_asking_sticks():
    files = {"a.md": (f"Fuel. The {FULL} (CMA) acted.", ["CMA", FULL])}
    checker, _ = run(files)
    [row] = Questions(checker).answered()
    Questions(checker).undo(row["id"])
    _, report = run(files, checker=checker)
    assert report.names["CMA", "a.md"] == "CMA" and Questions(checker).open() == []


def test_a_short_name_does_not_join_two_companies():
    class Careful(NamesJudge):
        def same_thing(self, a, b):
            self.asked.append((a["name"], b["name"]))
            return (0.99, 0.99, 1) if a["name"] == b["name"] else (0.05, 0.05, 1)

    files = {"a.md": ("Fuel. Asda Stores Limited (Asda) sold.", ["Asda", "Asda Stores Limited"]),
             "b.md": ("Shops. Asda Group Limited (Asda) bought.", ["Asda", "Asda Group Limited"])}
    _, report = run(files, checker=Checker(judge=Careful()))
    names = report.names
    assert names["Asda Stores Limited", "a.md"] == names["Asda", "a.md"] != names["Asda Group Limited", "b.md"]


def test_an_edited_document_can_change_what_an_acronym_means():
    checker, _ = run({"a.md": (f"Fuel. The {FULL} (CMA) acted.", ["CMA", FULL]), "b.md": (f"Shops. {FULL}.", [FULL])})
    _, report = run({"a.md": (f"A music prize. The {MUSIC} (CMA) met.", ["CMA", MUSIC])}, checker=checker)
    assert report.names["CMA", "a.md"] == MUSIC


def test_a_glossary_settles_a_doubt_but_not_against_the_documents(tmp_path):
    files = {"a.md": ("Fuel. CMA.", ["CMA"]), "b.md": (f"Shops. {FULL}.", [FULL])}
    path = tmp_path / "terms.txt"
    path.write_text(f"# Terms\nCMA: {FULL}, the UK's regulator\nSLC = substantial lessening of competition\n")
    checker, report = run(files, alike=(0.75, 0.94), glossary=path)
    assert set(report.names.values()) == {FULL} and said(checker) == ["glossary"]
    music = {"a.md": ("A music prize. CMA.", ["CMA"]), "b.md": files["b.md"]}
    checker, report = run(music, glossary=path)
    assert len(set(report.names.values())) == 2 and len(Questions(checker).open()) == 1
    music["a.md"] = (f"A music prize. The {MUSIC} (CMA) met.", ["CMA"])
    checker, report = run(music, glossary=path)
    assert len(set(report.names.values())) == 2 and Questions(checker).open() == []


def test_reading_glossaries(tmp_path):
    assert Glossary({FULL: "CMA"}).entries == [(FULL, "CMA")]
    path = tmp_path / "terms.csv"
    path.write_text(f'Term,Meaning\nCMA,"{FULL}. The UK\'s regulator."\nIBM,International Business Machines;Big Blue\n')
    assert Glossary(path).entries == [("CMA", FULL), ("IBM", "International Business Machines", "Big Blue")]
    path = tmp_path / "terms.md"
    path.write_text(f"| Term | Meaning |\n|---|---|\n| CMA | {FULL} |\n- **DfT** – Department for Transport\n")
    assert ("CMA", FULL) in Glossary(path).entries and ("DfT", "Department for Transport") in Glossary(path).entries


def test_answering_one_question_refreshes_the_others():
    files = {"a.md": ("Fuel. CMA.", ["CMA"]), "b.md": (f"Shops. {FULL}.", [FULL])}
    checker, _ = run(files, alike=(0.75, 0.94))
    sitting = Sitting(Questions(checker))
    state = sitting.state()
    assert state["question"]["twoNames"] and state["total"] == 1
    sitting.answer(state["question"]["id"], SAME)
    state = sitting.state()
    assert state["question"] is None and state["answered"][0]["name"] == f"CMA = {FULL}"


def test_an_old_memory_file_still_opens(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "t.db")
    db.execute("CREATE TABLE asked (id INTEGER PRIMARY KEY, node TEXT, choice TEXT, sides TEXT, joined TEXT, "
               "into_identity TEXT, before TEXT, applied INTEGER DEFAULT 0, undone INTEGER DEFAULT 0, "
               "graph TEXT DEFAULT 'null', at TEXT)")
    db.execute("INSERT INTO asked (node, choice, sides, joined, before) VALUES ('X', 'same', '{}', '[]', '[]')")
    db.commit()
    db.close()
    assert Checker(tmp_path / "t.db", NamesJudge()).memory.asked()[0]["who"] == "you"
