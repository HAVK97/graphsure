"""Files come, change and go, and the graph is kept in line with them by itself."""

import csv
import json
import os
import re
import shlex
import sys
import time
import zipfile

import pytest

from graphsure import NOT_CHECKED, SOURCE_CHANGED, Checker, Thing, cli
from graphsure.connectors.building import checker_for
from graphsure.cost import OverLimit, spent_lately
from graphsure.folder import Folder
from graphsure.formats import fingerprint
from graphsure.memory import Memory
from graphsure.report import look
from graphsure.watch import ASK, READY, SAME, SETTLING, Paused, Watcher, only_one

from conftest import ASDA, FUEL, FUEL_NEWS
from test_cli import judge, run  # noqa: F401  (the same made-up graph in plain files)


def pdf(path, text, title="one"):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas").Canvas(str(path))
    canvas.setTitle(title)
    for i, line in enumerate(re.findall(r".{1,80}(?:\s|$)", text)):
        canvas.drawString(50, 780 - 15 * i, line)
    canvas.save()


def docx(path, text):
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("word/document.xml", "<w:document><w:body>" + "".join(
            f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in text.split("\n\n")) + "</w:body></w:document>")


def write(path, text):
    path.parent.mkdir(exist_ok=True)
    {".pdf": pdf, ".docx": docx}.get(path.suffix, lambda p, t: p.write_text(t))(path, text)


def built(checker, texts):
    """A graph made from these: {file name: the text its builder took from it}."""
    for name, text in texts.items():
        checker.check([], {name: text}, [Thing("Merger", name, text), Thing("CMA", name, text)], complete=True)


def versions(checker):
    return {m["source"]: m["fingerprint"] for m in checker.memory.mentions()}


@pytest.fixture
def docs(tmp_path):
    folder = tmp_path / "docs"
    for name, text in {"asda.md": ASDA, "fuel.pdf": FUEL, "news.docx": FUEL_NEWS}.items():
        write(folder / name, text)
    return folder


def test_every_kind_of_change_is_seen(docs, checker):
    # The builder took the text out of the PDF in its own way, with other line breaks and spaces.
    built(checker, {"asda.md": ASDA, "fuel.pdf": FUEL.replace(" ", "  "), "news.docx": FUEL_NEWS})
    assert look(checker, folder=Folder(docs)).changed_files == []
    assert not Folder(docs).changes(checker.memory, versions(checker))

    write(docs / "asda.md", ASDA + "\n\nA new last line.")
    write(docs / "fuel.pdf", "Everything in here is new.")
    os.remove(docs / "news.docx")
    write(docs / "more.md", "A new file.")
    changes = Folder(docs).changes(checker.memory, versions(checker))
    assert changes.as_data() == {"added": ["more.md"], "edited": ["asda.md", "fuel.pdf"], "deleted": ["news.docx"], "renamed": {}}

    health = look(checker, folder=Folder(docs))
    needs = {n["what"]: n for n in health.summary()["needs_you"]}
    assert [x["name"] for x in needs["edited files"]["items"]] == ["asda.md", "fuel.pdf"]
    assert "still there" in needs["edited files"]["items"][0]["why"] and "weren't found" in needs["edited files"]["items"][1]["why"]
    assert needs["missing files"]["items"] == [{"name": "news.docx", "why": "It was deleted."}]
    labels = {(m["source"], m["changed"]) for m in checker.memory.mentions()}
    assert labels == {("asda.md", 0), ("fuel.pdf", 1), ("news.docx", 2)}
    assert [n["what"] for n in look(checker, folder=Folder(docs)).summary()["needs_you"]] == list(needs)  # looking settles nothing


def test_a_file_loaded_again_or_put_back_is_in_line_again(docs, checker):
    built(checker, {"asda.md": ASDA, "fuel.pdf": FUEL, "news.docx": FUEL_NEWS})
    look(checker, folder=Folder(docs))
    write(docs / "fuel.pdf", FUEL + " It cost six million.")
    write(docs / "asda.md", "Rewritten.")
    os.remove(docs / "news.docx")
    assert len(look(checker, folder=Folder(docs)).changed_files) == 2
    built(checker, {"fuel.pdf": FUEL + " It cost six million."})
    write(docs / "asda.md", ASDA)
    write(docs / "news.docx", FUEL_NEWS)
    assert not Folder(docs).changes(checker.memory, versions(checker))
    assert look(checker, folder=Folder(docs)).summary()["counts"]["edited"] == 0


def test_a_pdf_saved_again_with_the_same_words_was_not_edited(docs, checker):
    built(checker, {"fuel.pdf": FUEL})
    look(checker, folder=Folder(docs))
    before = (docs / "fuel.pdf").read_bytes()
    pdf(docs / "fuel.pdf", FUEL, title="another title")
    assert (docs / "fuel.pdf").read_bytes() != before
    assert look(checker, folder=Folder(docs)).changed_files == []


def test_a_pdf_edited_in_one_place_only_marks_what_came_from_there(docs, checker):
    one, two = "The Merger was blocked in April.", "Tesco opened a shop in Leeds."
    write(docs / "fuel.pdf", f"{one} {two}")
    checker.check([], {"fuel.pdf": f"{one} {two}"}, [Thing("Merger", "fuel.pdf", one), Thing("Tesco", "fuel.pdf", two)])
    look(checker, folder=Folder(docs))
    write(docs / "fuel.pdf", f"{one} Tesco opened a shop in York.")
    look(checker, folder=Folder(docs))
    assert {m["name"]: m["changed"] for m in checker.memory.mentions()} == {"Merger": 0, "Tesco": 1}


def test_a_renamed_file_is_not_a_new_one(docs, checker):
    built(checker, {"asda.md": ASDA, "fuel.pdf": FUEL})
    look(checker, folder=Folder(docs))
    (docs / "asda.md").rename(docs / "asda-2019.md")
    changes = Folder(docs).changes(checker.memory, versions(checker))
    assert changes.renamed == {"asda.md": "asda-2019.md"} and "asda-2019.md" not in changes.added and not changes.deleted
    (docs / "asda-2019.md").rename(docs / "asda.md")
    (docs / "old").mkdir()
    (docs / "asda.md").rename(docs / "old" / "asda.md")  # the graph knows it by its name, which is the same
    assert not Folder(docs).changes(checker.memory, versions(checker)).deleted


def test_files_that_programs_leave_behind_are_passed_over(docs):
    for name in ("~$news.docx", "big.pdf.part", ".hidden.md"):
        (docs / name).write_text("x")
    assert [p.name for p in Folder(docs).files] == ["asda.md", "fuel.pdf", "news.docx"]


def test_reading_a_folder(docs):
    write(docs / "page.html", "<html><head><title>t</title></head><body><p>Fish &amp; chips</p><script>x()</script><p>Two</p></body></html>")
    (docs / "scan.pdf").write_bytes(b"%PDF")
    (docs / "sheet.xlsx").write_bytes(b"x")
    texts, problems = Folder(docs).read()
    assert texts["page.html"] == "Fish & chips\n\nTwo" and "Arthur" in texts["fuel.pdf"] and texts["news.docx"] == FUEL_NEWS
    assert problems.keys() == {"scan.pdf", "sheet.xlsx"} and "No text" in problems["scan.pdf"]


# when to update

def watcher(docs, checker, clock=None):
    return Watcher(docs, checker.memory, lambda: versions(checker), clock=clock or (lambda: time.time() + 60))


def test_it_waits_until_files_are_left_alone(docs, checker):
    now = [time.time()]
    w = watcher(docs, checker, lambda: now[0])
    assert w.look().status == SETTLING and w.look().status == SETTLING    # written just now
    now[0] += 60
    assert w.look().status == READY
    with open(docs / "asda.md", "a") as file:   # one more line arrives
        file.write("more")
    assert w.look().status == SETTLING
    assert w.look().status == READY


def test_an_update_that_changes_nothing_is_not_run_for_ever(docs, checker):
    w = watcher(docs, checker)
    built(checker, {"asda.md": ASDA, "fuel.pdf": FUEL})
    w.look()
    ready = w.look()
    assert ready.status == READY and ready.changes.added == ["news.docx"]
    assert w.updated(ready) == []
    assert w.look().status == SAME                       # news.docx added nothing, and was read
    write(docs / "fuel.pdf", "Rewritten.")
    w.look()
    assert w.updated(w.look()) == ["fuel.pdf"]           # the command didn't load it again
    assert w.look().status == SAME and "fuel.pdf" in look(checker, folder=Folder(docs)).changed_files
    write(docs / "fuel.pdf", "Rewritten again.")
    w.look()
    assert w.look().status == READY


def test_what_could_not_be_done_is_tried_again(docs, checker):
    w = watcher(docs, checker)
    w.look()
    ready = w.look()
    w.updated(ready, leave=["fuel.pdf"])
    assert w.look().changes.added == ["fuel.pdf"]


def test_many_files_gone_at_once_need_a_person(docs, checker):
    for i in range(6):
        write(docs / f"{i}.md", f"{FUEL} {i}")
    built(checker, {f"{i}.md": f"{FUEL} {i}" for i in range(6)})
    w = watcher(docs, checker)
    w.look()
    w.updated(w.look())
    for i in range(4):
        os.remove(docs / f"{i}.md")
    w.look()
    assert w.look().status == ASK and "--deletes 4" in w.look().why
    w.allow = 4
    assert w.look().status == READY
    docs.rename(docs.with_name("away"))
    assert w.look().status == ASK and "isn't there" in w.look().why


def test_only_one_looks_after_a_graph(tmp_path):
    with only_one(tmp_path / "trust.db"):
        with pytest.raises(Paused, match="already"):
            with only_one(tmp_path / "trust.db"):
                pass
    with only_one(tmp_path / "trust.db"):
        pass


# the limit

def test_a_build_stops_at_the_limit_a_person_agreed_to(run, judge, tmp_path):
    ask = ("check", "--build", "--memory", "trust.db", "--limit", "0.0000126")   # 300 tokens
    code, said, shown = run(*ask)
    assert code == cli.AGREE and "300 tokens" in shown and "--limit" in shown
    assert run(*ask, "--agree", said["agree_code"])[0] == cli.DONE
    checker = checker_for("trust.db", judge, {"workers": 1})
    built(checker, {"asda.md": ASDA})
    with pytest.raises(OverLimit, match="30 days"):
        for i in range(9):
            built(checker, {f"{i}.md": f"{FUEL} {i}"})
    assert checker.judge.left == 0 and spent_lately(checker.memory, judge.host) == 300
    checker.close()
    checker = checker_for("trust.db", judge, {})          # and a new program doesn't start from nothing
    assert checker.judge.left == 0
    assert look(checker).summary()["checked"]["tokens"] == 300
    checker.close()
    code, said, _ = run("check", "--build", "--memory", "trust.db", "--limit", "5")
    assert code == cli.AGREE                              # a higher one is a new question
    run("check", "--build", "--memory", "trust.db", "--limit", "5", "--agree", said["agree_code"])
    checker = checker_for("trust.db", judge, {})
    assert checker.judge.left > 100_000_000
    checker.close()


def test_a_yes_from_before_there_were_limits_still_counts(judge, tmp_path):
    memory = Memory(tmp_path / "trust.db")
    memory.log("agreed", host=judge.host, model=judge.model, tokens=0, build=True)
    memory.close()
    checker = checker_for(tmp_path / "trust.db", judge, {})
    assert checker.judge.left is None
    checker.close()


def test_old_spending_drops_out(judge):
    memory = Memory()
    memory.spend("build", judge.host, 500)
    memory._write("UPDATE spent SET at = '2020-01-01T00:00:00+00:00'")
    memory.spend("build", judge.host, 7)
    assert spent_lately(memory, judge.host) == 7


# the command

BUILD = """
import csv, pathlib, sys
rows = [("id", "name", "document", "passage")]
for path in sorted(pathlib.Path("docs").iterdir()):
    for name in ("Merger", "CMA"):
        rows.append((name, name, path.name, path.read_text()))
csv.writer(open("export/things.csv", "w", newline="")).writerows(rows)
open("ran.txt", "a").write("x")
sys.exit(int(pathlib.Path("code.txt").read_text()) if pathlib.Path("code.txt").exists() else 0)
"""


@pytest.fixture
def auto(run, tmp_path, monkeypatch):
    (tmp_path / "build.py").write_text(BUILD)
    monkeypatch.setattr("graphsure.watch.SETTLE", 0)
    monkeypatch.setattr("graphsure.watch.Watcher.__init__.__defaults__", (0, time.time))
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    ask = ("watch", "--once", "--run", f"{shlex.quote(sys.executable)} build.py")

    def go(*more):
        code, said, shown = run(*ask, *more)
        if code == cli.AGREE and "agree_code" in said:
            return run(*ask, *more, "--agree", said["agree_code"])
        return code, said, shown
    go.ran = lambda: len((tmp_path / "ran.txt").read_text()) if (tmp_path / "ran.txt").exists() else 0
    return go


def test_nothing_runs_before_a_person_agrees(run, judge, tmp_path):
    code, said, shown = run("watch", "--once", "--run", "touch ran.txt")
    assert code == cli.AGREE and not (tmp_path / "ran.txt").exists() and judge.asked == []
    assert "touch ran.txt" in shown and "api.typesafe.ai" in shown and "about $1.00" in shown
    assert run("watch", "--once", "--run", "touch other.txt", "--agree", said["agree_code"])[0] == cli.AGREE
    assert run("watch", "--once", "--run", "touch ran.txt", "--limit", "9", "--agree", said["agree_code"])[0] == cli.AGREE
    assert run("check")[0] == cli.AGREE   # and it is no yes to anything else


def test_files_that_change_reach_the_graph_and_are_checked(auto, judge, tmp_path):
    (tmp_path / "docs" / "news.md").write_text(FUEL_NEWS)
    code, said, shown = auto()
    assert code == cli.DONE and auto.ran() == 1 and judge.asked
    memory = Memory(tmp_path / "graph.trust.db")
    assert "news.md" in memory.sources()
    asked = len(judge.asked)
    assert auto()[0] == cli.DONE and auto.ran() == 1 and len(judge.asked) == asked      # nothing changed, nothing run
    (tmp_path / "docs" / "news.md").unlink()
    assert auto()[0] == cli.DONE and auto.ran() == 2
    assert "news.md" not in memory.sources() and len(judge.asked) == asked
    memory.close()


def test_a_corrected_copy_is_kept_up_to_date(auto, run, tmp_path):
    def held():
        with open(tmp_path / "export-fixed" / "things.csv", newline="") as file:
            return {(r["name"], r["document"]) for r in csv.DictReader(file)}

    assert auto()[0] == cli.DONE and not (tmp_path / "export-fixed").exists()     # it never makes the first copy
    assert run("fix", "--agree", run("fix")[1]["agree_code"])[0] == cli.DONE
    assert ("Merger [fuel.md]", "fuel.md") in held()
    (tmp_path / "docs" / "news.md").write_text(FUEL_NEWS)
    code, said, shown = auto()
    assert code == cli.DONE, (said, shown)
    assert "The corrected copy is up to date" in shown      # though this build gave every thing a new id
    assert {"news.md", "asda.md"} <= {document for _, document in held()} and ("Merger", "asda.md") in held()


def test_a_command_that_fails_is_tried_again(auto, tmp_path):
    (tmp_path / "docs" / "news.md").write_text(FUEL_NEWS)
    (tmp_path / "code.txt").write_text("1")
    code, said, _ = auto()
    assert code == cli.WRONG and "code 1" in said["error"]
    checker = Checker(tmp_path / "graph.trust.db", quiet=True)
    assert "paused" in {n["what"] for n in look(checker).summary()["needs_you"]}
    checker.close()
    (tmp_path / "code.txt").unlink()
    assert auto()[0] == cli.DONE and auto.ran() == 2


def test_it_pauses_when_the_limit_is_too_low(auto, judge, tmp_path):
    (tmp_path / "docs" / "news.md").write_text(FUEL_NEWS)
    code, said, shown = auto("--limit-tokens", "5")
    assert code == cli.AGREE and "higher --limit" in said["paused"] and judge.asked == []
    assert auto("--limit", "1")[0] == cli.DONE and judge.asked


# no source text

def test_what_has_no_source_text_says_not_checked(run, tmp_path):
    with open(tmp_path / "export" / "things.csv", "a") as file:
        file.write("t99,Ask Me,,\n")
    run("check", "--agree", run("check")[1]["agree_code"])
    code, said, shown = run("report")
    assert said["counts"]["no source"] == 1 and "No source text" in shown
    found = run("labels", "--find", "Ask Me")[1]["found"]
    assert found[0]["label"] == NOT_CHECKED and "no source text" in found[0]["why"]
    run("labels", "--save")
    assert "t99,not checked" in (tmp_path / "export" / "graphsure_labels.csv").read_text()
