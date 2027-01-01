import pytest

from graphsure import Checker, Questions, Thing
from graphsure.folder import Folder
from graphsure.memory import SAME
from test_names import FULL, MUSIC, NamesJudge, said

FILES = {
    "a.txt": (f"Watchdog.\n\nThe {FULL} (CMA) is the UK's competition regulator.", [FULL]),
    "b.txt": ("Fuel.\n\nThe CMA looked at fuel prices.", ["CMA"]),
    "c.txt": ("Bread.\n\nThe Bread Board met the CMA.", ["Bread Board"]),
    "d.txt": ("Loaves.\n\nThe Loaf Council met in May.", ["Loaf Council"]),
}


class Graph:
    """A graph that is checked again and again, by a new program each time."""

    def __init__(self, folder):
        self.db, self.file = folder / "my.trust.db", folder / "my.domain.md"
        self.alike = (0.99, 0.99)

    def open(self):
        return Checker(self.db, judge=NamesJudge(self.alike), quiet=True)

    def check(self, files=FILES):
        checker = self.open()
        checker.check([], {f: text for f, (text, _) in files.items()},
                      [Thing(n, f, text) for f, (text, names) in files.items() for n in names])
        found = {}
        for m in checker.memory.mentions():
            found.setdefault(m["identity"], set()).add(m["name"])
        checker.close()
        return {frozenset(names) for names in found.values() if len(names) > 1}

    @property
    def lines(self):
        return [x for x in self.file.read_text().split("one thing\n")[-1].splitlines() if x.strip()]

    def edit(self, old, new):
        text = self.file.read_text()
        assert old in text
        self.file.write_text(text.replace(old, new))


@pytest.fixture
def graph(tmp_path):
    return Graph(tmp_path)


NODE = Thing("CMA", "b.txt", "").key
CMA, BREAD = frozenset({FULL, "CMA"}), frozenset({"Bread Board", "Loaf Council"})
LINE = f"- {FULL} = CMA"
MEANING = f'  "The {FULL} (CMA) is the UK\'s competition regulator." (a.txt)'


def test_lists_names_with_a_meaning_from_a_document(graph):
    assert graph.check() == {CMA}
    assert graph.lines == [LINE, MEANING]
    before = graph.file.read_text()
    graph.check()
    assert graph.file.read_text() == before


def test_no_file_until_there_is_something_to_say(graph):
    graph.check({"d.txt": FILES["d.txt"]})
    assert not graph.file.exists()


@pytest.mark.parametrize("text", [f"Prices fell, the {FULL} (CMA) said.", f"It met the {FULL} (CMA), the bakers and the press."])
def test_a_meaning_is_left_out_if_no_document_gives_one(graph, text):
    graph.check({"a.txt": (f"Fuel.\n\n{text}", [FULL, "CMA"])})
    assert graph.lines == [LINE]


@pytest.mark.parametrize("new", ["", f"- {FULL}"])
def test_taking_a_name_out_undoes_the_join_for_good(graph, new):
    graph.check()
    graph.edit(LINE, new)
    assert graph.check() == set()
    assert graph.check() == set()
    assert "= CMA" not in graph.file.read_text()


def test_writing_it_back_joins_them_again(graph):
    graph.check()
    graph.edit(LINE, f"- {FULL}")
    graph.check()
    graph.edit(f"- {FULL}", LINE)
    assert graph.check() == {CMA}


def test_a_line_the_person_writes_is_used_and_kept(graph):
    graph.check()
    mine = "- Loaf Council = Bread Board\n  Our bakers' club"
    graph.edit(LINE, mine + "\n" + LINE)
    assert graph.check() == {CMA, BREAD}
    assert graph.check() == {CMA, BREAD}
    assert graph.lines == [*mine.split("\n"), LINE, MEANING]
    graph.edit(mine + "\n", "")
    assert graph.check() == {CMA}


def test_the_order_of_names_and_the_meaning_are_the_persons_to_change(graph):
    graph.check()
    graph.edit(LINE, f"- CMA = {FULL}")
    graph.edit(MEANING, "  The regulator")
    assert graph.check() == {CMA}
    assert graph.lines == [f"- CMA = {FULL}", "  The regulator"]


def test_a_changed_meaning_stays(graph):
    graph.check()
    graph.edit(MEANING, "  The regulator")
    assert graph.check() == {CMA}
    assert graph.lines == [LINE, "  The regulator"]


def test_a_lost_file_undoes_nothing_and_comes_back(graph):
    graph.check()
    graph.edit(LINE, "- Loaf Council = Bread Board\n" + LINE)
    graph.check()
    before = sorted(graph.lines)
    graph.file.unlink()
    assert graph.check() == {CMA, BREAD}
    assert sorted(graph.lines) == before


def test_other_text_in_the_file_is_left_alone(graph):
    graph.check()
    graph.file.write_text("My notes\n\n" + graph.file.read_text() + "\n## To do\n\n- ask Sam\n")
    graph.check()
    text = graph.file.read_text()
    assert text.startswith("My notes\n\n# What") and text.endswith("\n## To do\n\n- ask Sam\n") and graph.check() == {CMA}
    assert graph.file.read_text() == text


def test_undo_on_the_screen_reaches_the_file(graph):
    graph.check()
    graph.edit(LINE, "- Loaf Council = Bread Board\n" + LINE)
    graph.check()
    checker = graph.open()
    questions = Questions(checker)
    for row in questions.answered():
        questions.undo(row["id"])
    checker.close()
    assert "=" not in graph.file.read_text()
    assert graph.check() == set()


def test_an_answer_about_two_names_reaches_the_file(graph):
    graph.alike = 0.5, 0.5
    files = {"a.txt": (f"The {FULL} ruled.", [FULL]), "b.txt": ("The CMA ruled.", ["CMA"])}
    assert graph.check(files) == set() and not graph.file.exists()
    checker = graph.open()
    questions = Questions(checker)
    questions.answer(questions.open()[0], SAME)
    checker.close()
    assert graph.lines == [LINE]
    graph.edit(LINE, "")
    assert graph.check(files) == set()


def test_taking_a_name_out_keeps_a_persons_later_answer(graph):
    files = {**FILES, "e.txt": ("Fuel music.\n\nThe CMA gave prizes.", ["CMA"])}
    graph.check(files)
    checker = graph.open()
    Questions(checker).join(NODE, [m["identity"] for m in checker.memory.mentions(NODE)])
    checker.close()
    graph.edit(LINE, "")
    assert graph.check(files) == set()
    checker = graph.open()
    assert len({m["identity"] for m in checker.memory.mentions(NODE)}) == 1
    checker.close()


def test_the_file_is_not_taken_for_a_document(tmp_path):
    (tmp_path / "a.md").write_text("Text")
    (tmp_path / "my.domain.md").write_text("Names")
    assert [p.name for p in Folder(tmp_path).files] == ["a.md"]


def test_the_dry_run_before_a_check_writes_nothing(graph):
    graph.check()
    before = graph.file.read_text()
    checker = graph.open()
    dry = Checker(checker.memory.copy(), judge=NamesJudge(), quiet=True)
    dry.check([], {"f.txt": "The Loaf Council (LC) met."}, [Thing(n, "f.txt", "The Loaf Council (LC) met.") for n in ("LC", "Loaf Council")])
    assert "LC" in dry.domain._text() and graph.file.read_text() == before
    dry.close()
    checker.close()


def test_a_document_overrules_a_line_as_it_does_a_glossary(graph):
    graph.check()
    graph.edit(LINE, f"- CMA = {MUSIC}\n" + LINE)     # a document says otherwise, so the document wins
    files = {**FILES, "e.txt": (f"Songs music.\n\nThe {MUSIC} gave prizes.", [MUSIC])}
    assert graph.check(files) == {CMA}
