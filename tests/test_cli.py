"""The commands, on a graph in plain files with a judge that isn't real."""

import csv
import json
import sqlite3

import pytest

from graphsure import Checker, cli
from graphsure.cost import CappedJudge, OverLimit
from graphsure.folder import Folder
from graphsure.judge import Judge
from graphsure.report import look

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge

MAPPING = """tool = "files"
folder = "export"

[things]
file = "things.csv"
id = "id"
name = "name"
source = "document"
text = "passage"

[links]
file = "links.csv"
id = "id"
thing = "a"
link = "word"
other = "b"
source = "document"
text = "passage"

[check]
documents = "docs"
"""


class HostedJudge(FakeJudge):
    """Not real either, but it says it is somewhere else, so a person has to agree."""

    url, model, host, is_local, ready = "https://api.typesafe.ai/v1", "jev-1.16.0", "api.typesafe.ai", False, True


@pytest.fixture
def judge():
    return HostedJudge()


def test_the_limit_on_things_compared_is_a_setting(run, tmp_path):
    def limit(value):
        (tmp_path / "graph.toml").write_text(MAPPING + f"most_things = {value}\n")
        return cli.Graph(cli.argparse.Namespace(graph=tmp_path / "graph.toml")).most_things
    assert cli.Graph(cli.argparse.Namespace(graph=tmp_path / "graph.toml")).most_things == 10
    assert limit(25) == 25 and limit('"all"') is None
    for wrong in ("0", "true", '"some"'):
        with pytest.raises(cli.Stop, match="most_things"):
            limit(wrong)


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, judge):
    """Run a command in a folder that holds a graph. Gives (exit code, its JSON, what it said)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Judge", lambda: judge)
    (tmp_path / "graph.toml").write_text(MAPPING)
    (tmp_path / "docs").mkdir()
    (tmp_path / "export").mkdir()
    save(tmp_path, {"asda.md": ASDA, "fuel.md": FUEL})

    def run(*args):
        code = cli.main([*args, "--json"])
        said = capsys.readouterr()
        return code, json.loads(said.out), said.err
    return run


def save(folder, documents):
    for name, text in documents.items():
        (folder / "docs" / name).write_text(text)
    with open(folder / "export" / "things.csv", "w", newline="") as file:
        out = csv.writer(file)
        out.writerow(("id", "name", "document", "passage"))
        out.writerows((id, name, source, text) for source, text in documents.items() for id, name in ((1, "Merger"), (2, "CMA")))
    with open(folder / "export" / "links.csv", "w", newline="") as file:
        out = csv.writer(file)
        out.writerow(("id", "a", "word", "b", "document", "passage"))
        out.writerow((7, "CMA", "reviewed", "Merger", "asda.md", ASDA))


def agree(run):
    code, said, _ = run("check")
    assert code == cli.AGREE
    return run("check", "--agree", said["agree_code"])


def test_nothing_is_sent_until_a_person_agrees_to_that_plan(run, judge, tmp_path):
    code, said, shown = run("check")
    assert code == cli.AGREE and not said["sent"] and judge.asked == []
    assert "api.typesafe.ai" in shown and "2 of your 2 documents" in shown and "cent" in shown
    assert "Nothing has been sent" in shown and "ask" in shown
    assert not (tmp_path / "graph.trust.db").exists()
    assert run("check", "--agree", "abcdef")[0] == cli.AGREE and judge.asked == []
    old = said["agree_code"]
    save(tmp_path, {"asda.md": ASDA, "fuel.md": FUEL, "news.md": FUEL_NEWS})
    assert run("check", "--agree", old)[0] == cli.AGREE and judge.asked == []  # the plan has changed since

    code, said, _ = agree(run)
    assert code == cli.DONE and said["sent"] and judge.asked
    assert run("check")[0] == cli.DONE  # agreed once, for this graph and this place


def test_moving_to_another_judge_asks_again(run, judge):
    agree(run)
    judge.host = "openrouter.ai"
    assert run("check", "--plan")[0] == cli.DONE
    before = len(judge.asked)
    assert run("check")[0] == cli.DONE and len(judge.asked) == before  # nothing left to send, so nothing to agree to


def test_new_documents_for_another_judge_need_a_new_yes(run, judge, tmp_path):
    agree(run)
    judge.host = "openrouter.ai"
    save(tmp_path, {"asda.md": ASDA, "fuel.md": FUEL, "news.md": FUEL_NEWS})
    before = len(judge.asked)
    assert run("check")[0] == cli.AGREE and len(judge.asked) == before


def test_a_check_that_hits_its_limit_needs_a_new_yes_to_carry_on(run, judge, monkeypatch):
    code, said, _ = run("check")
    real, spent = judge.same_thing, []

    def costly(a, b):
        spent.append(1)
        same, defined, _ = real(a, b)
        return same, defined, said["plan"]["token_limit"]
    monkeypatch.setattr(judge, "same_thing", costly)
    code, stopped, _ = run("check", "--agree", said["agree_code"])
    if code == cli.DONE:
        pytest.skip("this graph is settled by one comparison")
    assert code == cli.WRONG and "agree to that one too" in stopped["error"]
    before = len(spent)
    code, again, _ = run("check")
    assert code == cli.AGREE and not again["sent"] and len(spent) == before


def test_plan_only_looks(run, judge, tmp_path):
    code, said, _ = run("check", "--plan")
    assert code == cli.DONE and said["plan"]["documents"] == ["asda.md", "fuel.md"] and judge.asked == []
    assert not (tmp_path / "graph.trust.db").exists()


def test_a_judge_on_this_computer_needs_no_yes(run, judge):
    judge.is_local, judge.host = True, "localhost"
    code, said, _ = run("check")
    assert code == cli.DONE and judge.asked and said["dollars"] == 0


def test_without_a_key_it_says_how_to_get_one(run, judge, monkeypatch):
    monkeypatch.setattr(HostedJudge, "ready", False)
    code, said, _ = run("check")
    assert code == cli.WRONG and "JUDGE_KEY" in said["error"] and "OPENROUTER_API_KEY" in said["error"]


def test_it_stops_at_the_agreed_cost():
    judge = CappedJudge(FakeJudge(), 150)
    m = {"name": "CMA", "title": ""}
    judge.same_thing(m, m), judge.same_thing(m, m)
    with pytest.raises(OverLimit):
        judge.same_thing(m, m)
    assert judge.used == 200 and judge.host == "localhost"


def test_the_report_says_what_needs_a_person(run, tmp_path):
    (tmp_path / "docs" / "lost.md").write_text("Text that never reached the graph.")
    (tmp_path / "docs" / "blank.md").write_text(" ")
    (tmp_path / "docs" / ".hidden").write_text("x")
    code, _, _ = agree(run)
    code, said, _ = run("report")
    needs = {n["what"]: n for n in said["needs_you"]}
    assert set(needs) == {"mixed up", "unused files"} and said["headline"] == "2 problems need you."
    assert {i["name"]: i["why"] for i in needs["unused files"]["items"]}.keys() == {"lost.md", "blank.md"}
    assert next(i for i in needs["unused files"]["items"] if i["name"] == "blank.md")["why"] == "The file is empty."
    assert {x["file"] for x in needs["mixed up"]["items"][0]["says"]} == {"asda.md", "fuel.md"}
    assert said["links"] == 1 and "haven't been checked" in said["not_covered"] and said["files"] == 4
    page = (tmp_path / "graphsure-report.html").read_text()
    assert "2 problems need you." in page and "been checked. Only the things have" in page
    assert "{{" not in page and "<script" not in page and "http://" not in page and "https://" not in page


def test_an_edited_file_and_a_new_thing_show_in_the_report(run, judge, tmp_path):
    agree(run)
    asked = len(judge.asked)
    (tmp_path / "docs" / "asda.md").write_text("Rewritten.")
    with open(tmp_path / "export" / "things.csv", "a", newline="") as file:
        csv.writer(file).writerow((3, "Bellis", "fuel.md", FUEL))
    _, said, _ = run("report")
    needs = {n["what"]: n for n in said["needs_you"]}
    assert [i["name"] for i in needs["edited files"]["items"]] == ["asda.md"]
    assert [i["name"] for i in needs["new"]["items"]] == ["Bellis"]
    assert len(judge.asked) == asked  # a report never asks the judge
    labels = json.loads((run("labels"), tmp_path / "graphsure-labels.json")[1].read_text())
    assert [x["id"] for x in labels["links_from_edited_documents"]] == ["7"]


def test_what_a_document_says_cannot_break_the_page(run, tmp_path):
    bad = "<script>alert(1)</script> The Merger with Sainsbury's & co (the Merger) {{NEEDS}}."
    save(tmp_path, {"asda.md": bad, "fuel.md": FUEL})
    agree(run)
    run("report")
    page = (tmp_path / "graphsure-report.html").read_text()
    assert "<script" not in page and "&lt;script&gt;" in page


def test_labels_for_an_ai(run, tmp_path):
    agree(run)
    code, said, _ = run("labels")
    kept = json.loads((tmp_path / said["file"]).read_text())
    by_name = {t["name"]: t for t in kept["things"]}
    assert by_name["CMA"]["label"] == "backed" and by_name["Merger"]["label"] == "unconfirmed"
    assert sorted(by_name["Merger"]["may_be_different_things"]) == [["asda.md"], ["fuel.md"]]
    assert set(kept["labels"]) == {"backed", "unconfirmed", "source changed", "not checked"}
    assert run("labels", "--find", "merger")[1]["found"][0]["label"] == "unconfirmed"
    assert run("labels", "--find", "Tesco")[1]["found"] == []
    assert not (tmp_path / "export" / "graphsure_labels.csv").exists()  # the graph changes only when asked
    assert run("labels", "--save")[1] == {"saved": 2} and (tmp_path / "export" / "graphsure_labels.csv").exists()
    run("labels", "--remove")
    assert not (tmp_path / "export" / "graphsure_labels.csv").exists()


def test_questions_without_the_page(run, judge):
    judge.apart = (0.5, 0.5)
    agree(run)
    _, said, shown = run("questions", "--list")
    (q,) = said["questions"]
    assert q["question"] == "Does 'Merger' mean the same thing in all of these?" and "not an AI" in shown
    code, wrong, _ = run("questions", "--answer", f"{q['id']}=same", "--answer", "nope=same")
    assert code == cli.WRONG and "Nothing was saved" in wrong["error"]
    assert run("questions", "--answer", f"{q['id']}=same")[1] == {"answered": 1, "waiting": 0}
    asked = len(judge.asked)
    _, said, _ = run("report")
    assert said["needs_you"] == [] and said["settled_by_you"] == 1 and said["headline"] == "Nothing needs you."
    assert len(judge.asked) == asked


def test_a_graph_checked_while_it_is_built_needs_only_its_memory(run, tmp_path):
    checker = Checker(tmp_path / "trust.db", FakeJudge(), quiet=True)
    from graphsure import Thing
    for name, text in {"id-1/asda.md": ASDA, "id-2/fuel.md": FUEL}.items():
        checker.check([], {name: text}, [Thing("Merger", name, text), Thing("CMA", name, text)])
    checker.close()
    (tmp_path / "docs" / "lost.md").write_text("x")
    (tmp_path / "graph.toml").unlink()
    code, said, _ = run("report", "--memory", "trust.db", "--documents", "docs")
    assert code == cli.DONE and said["things"] == 3 and said["kept_apart"] == 1
    assert [n["what"] for n in said["needs_you"]] == ["unused files"]
    assert said["needs_you"][0]["items"][0]["name"] == "lost.md"


def test_connect_writes_the_file_and_shows_the_graph(run, tmp_path):
    (tmp_path / "graph.toml").unlink()
    code, said, _ = run("connect")
    assert code == cli.WRONG and "--tool" in said["error"]
    code, said, _ = run("connect", "--tool", "files", "--folder", "export", "--documents", "docs")
    written = (tmp_path / "graph.toml").read_text()
    assert code == cli.WRONG and "things.csv: id, name, document, passage" in said["error"]
    assert 'name = "?"' in written and 'documents = "docs"' in written
    assert run("connect", "--tool", "files", "--folder", "export")[1]["error"].endswith("with --graph.")
    (tmp_path / "graph.toml").write_text(MAPPING)
    code, said, _ = run("connect")
    assert code == cli.DONE and said["things"] == 2 and said["links"] == 1


def test_connect_to_a_database_it_does_not_know(run, tmp_path):
    with sqlite3.connect(tmp_path / "g.sqlite") as db:
        db.execute("CREATE TABLE entity (id, name)")
    db.close()
    code, said, _ = run("connect", "--tool", "sqlite", "--path", "g.sqlite", "--graph", "other.toml")
    assert code == cli.WRONG and "entity: id, name" in said["error"] and (tmp_path / "other.toml").exists()
    assert "doesn't use --folder" in run("connect", "--tool", "sqlite", "--folder", "x", "--graph", "b.toml")[1]["error"]


def test_files_are_matched_by_name(tmp_path):
    for name in ("a/one.md", "b/one.md", "two.pdf", "three.md", "four.md"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x")
    folder = Folder(tmp_path)
    found, unused, unclear = folder.match(["id-9/one.md", "C:\\docs\\two.txt", "three"])
    assert {s: p.name for s, p in found.items()} == {"C:\\docs\\two.txt": "two.pdf", "three": "three.md"}
    assert [p.name for p in unused] == ["four.md"] and len(unclear) == 2
    assert folder.unused(["something else"]) is None  # no names match, so it can't say
    assert len(folder.match(["a/one.md"])[1]) == 4


def test_a_tidied_passage_is_not_called_edited(tmp_path):
    (tmp_path / "asda.md").write_text("# Asda\n**The Merger** was blocked.")
    folder = Folder(tmp_path)
    checker = Checker(judge=FakeJudge())
    assert folder.texts({"asda.md": "The Merger was blocked."}, {"asda.md": "The Merger was blocked."}, checker.memory) == {}
    checker.close()


def test_each_key_goes_only_to_its_own_service(monkeypatch):
    for name in ("JUDGE_KEY", "JUDGE_URL", "JUDGE_MODEL", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert Judge().host == "api.typesafe.ai" and not Judge().ready
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    j = Judge()
    assert (j.host, j.model, j._key) == ("openrouter.ai", "typesafe/jev-1.16", "or-key") and j.limits == Judge(key="x").limits
    assert Judge(url="https://api.typesafe.ai/v1/systemone")._key == ""
    assert Judge(model="jev-1.16.0", url="https://elsewhere.example/v1")._key == ""
    monkeypatch.setenv("JUDGE_KEY", "ts-key")
    assert Judge().host == "api.typesafe.ai" and Judge()._key == "ts-key"
    assert Judge(url="https://openrouter.ai/api/v1/systemone")._key == "or-key"


def test_openrouter_is_named_with_who_it_passes_text_to(run, judge, tmp_path):
    judge.host, judge.model = "openrouter.ai", "typesafe/jev-1.16"
    _, _, shown = run("check", "--plan")
    assert "openrouter.ai, a hosted service that passes them on to TypeSafe" in shown and "hasn't been compared" in shown
    _, _, shown = run("check", "--build", "--memory", "b.db", "--plan")
    assert "passes them on to TypeSafe" in shown and "hasn't been compared" in shown
    agree(run)
    run("report")
    assert "hasn&#x27;t been compared" in (tmp_path / "graphsure-report.html").read_text()


def test_an_empty_memory_reports_nothing():
    checker = Checker(judge=FakeJudge())
    assert look(checker).summary()["headline"] == "There is nothing here to report on yet."
    checker.close()


def test_connect_knows_a_lightrag_folder(run, tmp_path):
    (tmp_path / "graph.toml").unlink()
    kept = {"entity_chunks": {"Merger": {"chunk_ids": ["c1", "c2"]}},
            "text_chunks": {"c1": {"full_doc_id": "d1", "content": ASDA}, "c2": {"full_doc_id": "d2", "content": FUEL}},
            "full_docs": {"d1": {"file_path": "asda.md", "content": ASDA}, "d2": {"file_path": "fuel.md", "content": FUEL}}}
    (tmp_path / "rag").mkdir()
    for name, rows in kept.items():
        (tmp_path / "rag" / f"kv_store_{name}.json").write_text(json.dumps(rows))
    code, said, _ = run("connect", "--tool", "files", "--folder", "rag")
    assert code == cli.DONE and (said["things"], said["sources"]) == (1, 2)
    assert 'layout = "lightrag"' in (tmp_path / "graph.toml").read_text()


def test_a_build_waits_until_a_person_agrees(run, judge, tmp_path):
    from graphsure.connectors.building import NotAgreed, checker_for

    with pytest.raises(NotAgreed, match="hasn't started(?s:.*)check --build --memory trust.db"):
        checker_for("trust.db", judge, {})
    ask = ("check", "--build", "--memory", "trust.db", "--documents", "docs")  # graph.toml is here too, and must not matter
    code, said, shown = run(*ask)
    assert code == cli.AGREE and not said["agreed"] and "api.typesafe.ai" in shown and "less than 1 cent for 2 documents" in shown
    assert run(*ask, "--agree", "abcdef")[0] == cli.AGREE
    with pytest.raises(NotAgreed):
        checker_for("trust.db", judge, {})
    assert run(*ask, "--agree", said["agree_code"])[0] == cli.DONE and judge.asked == []
    checker_for("trust.db", judge, {}).close()  # and later builds start without anyone there
    assert run(*ask)[0] == cli.DONE

    with pytest.raises(NotAgreed):
        checker_for("another.db", judge, {})
    with pytest.raises(NotAgreed, match="memory file"):
        checker_for(":memory:", judge, {})
    judge.host = "openrouter.ai"
    with pytest.raises(NotAgreed):
        checker_for("trust.db", judge, {})


def test_agreeing_to_a_finished_graph_does_not_cover_builds(run, judge):
    from graphsure.connectors.building import NotAgreed, checker_for

    agree(run)
    with pytest.raises(NotAgreed):
        checker_for("graph.trust.db", judge, {})


def test_agreeing_to_builds_does_not_cover_a_finished_graph(run):
    ask = ("check", "--build", "--memory", "graph.trust.db")
    assert run(*ask, "--agree", run(*ask)[1]["agree_code"])[0] == cli.DONE
    assert run("check")[0] == cli.AGREE


def test_the_cost_of_a_build_says_what_it_could_not_read(run, tmp_path):
    ask = ("check", "--build", "--memory", "trust.db", "--plan")
    assert run(*ask)[1]["plan"]["dollars"] is None
    (tmp_path / "docs" / "scan.pdf").write_bytes(b"%PDF")
    assert "2 of your 3 documents that are plain text" in run(*ask, "--documents", "docs")[2]


def test_two_entries_with_the_same_name_are_not_left_blank():
    from graphsure.report import _also
    assert _also("Daleks", ["Daleks", "Daleks"]) == "There are 2 entries with this name."
    assert _also("NFTB", ["NFTB", "National Food Trade Board"]) == "Also there as 'National Food Trade Board'."


def test_a_quote_that_does_not_write_the_name_says_so():
    from graphsure.report import as_page
    says = [{"file": "one.md", "quote": "Come with me.", "named": False}, {"file": "two.md", "quote": "A door opens.", "named": True}]
    summary = {**look(Checker(":memory:")).summary(), "needs_you": [
        {"title": "t", "why": "w", "do": "d", "count": 1, "items": [{"name": "Door", "says": says}]}]}
    assert as_page(summary).count("the closest it has") == 1


def test_a_builder_in_any_language_asks_for_names_before_it_saves(run, judge, tmp_path):
    def names(documents, *more):
        (tmp_path / "found.json").write_text(json.dumps({"documents": documents, "things": [
            {"name": "Merger", "document": d, "type": "event"} for d in documents if documents[d]]}))
        code, said, _ = run("names", "found.json", "--memory", "trust.db", *more)
        return code, {(n["name"], n["document"]): n["save_as"] for n in said.get("names", ())}, said

    assert names({"asda.md": ASDA})[0] == cli.AGREE and judge.asked == []
    ask = ("check", "--build", "--memory", "trust.db", "--documents", "docs")
    run(*ask, "--agree", run(*ask)[1]["agree_code"])
    assert names({"asda.md": ASDA})[1] == {("Merger", "asda.md"): "Merger"}
    apart = names({"fuel.md": FUEL})[1]["Merger", "fuel.md"]
    assert apart == "Merger [fuel.md]"

    asked = len(judge.asked)
    assert names({"fuel.md": FUEL})[1]["Merger", "fuel.md"] == apart and len(judge.asked) == asked  # the same again is free
    code, said, _ = run("names", "--list", "--memory", "trust.db")
    assert code == cli.DONE and {n["save_as"] for n in said["names"]} == {"Merger", apart}
    assert [g["save_as"] for g in run("names", "--forget", "fuel.md", "--memory", "trust.db")[1]["gone"]] == [apart]
    assert run("names", "--list", "--memory", "trust.db")[1]["names"][0]["document"] == "asda.md"


def test_what_a_builder_gives_must_be_complete(run, tmp_path):
    for wrong, why in (("{", "valid JSON"), ('{"things": []}', "documents"), ("[]", "Give it"),
                       ('{"documents": {}, "things": [{"name": "Merger", "document": "a.md", "text": "x"}]}', "no text: a.md")):
        (tmp_path / "found.json").write_text(wrong)
        code, said, _ = run("names", "found.json", "--memory", "trust.db")
        assert code == cli.WRONG and why in said["error"]
    assert run("names", "found.json")[0] == cli.WRONG
