"""Fixing finished graphs: what is planned, the corrected copy in each kind of store, and undo."""

import csv
import json
import os
import sqlite3

import pytest

from graphsure import Checker, Thing
from graphsure.connectors import connect
from graphsure.connectors.copies import copier
from graphsure.fixes import Fixes, FixError
from graphsure.memory import DIFFERENT, SAME
from graphsure.questions import Questions

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge

BODY = "The regulator's page.\n\nThe Competition and Markets Authority (CMA) reviews mergers."
DOCUMENTS = {"asda.md": ASDA, "fuel.md": FUEL, "news.md": FUEL_NEWS, "body.md": BODY}
# (id, name, the documents that mention it). The Merger is two deals, and the regulator is there twice.
THINGS = [("1", "Merger", ["asda.md", "fuel.md", "news.md"]), ("2", "CMA", ["asda.md", "fuel.md", "news.md", "body.md"]),
          ("3", "Competition and Markets Authority", ["body.md"]), ("4", "Asda", ["asda.md", "fuel.md"])]
LINKS = [("7", "CMA", "blocked", "Merger", "asda.md"), ("8", "CMA", "cleared", "Merger", "news.md"),
         ("9", "Asda", "agreed", "Merger", "fuel.md"), ("10", "Competition and Markets Authority", "is", "CMA", "body.md")]


@pytest.fixture
def judge():
    return FakeJudge()


def export(folder, things=THINGS, links=LINKS):
    folder.mkdir(exist_ok=True)
    for name, columns, rows in (
            ("things.csv", ("id", "name", "description", "document", "passage"),
             [(id, name, f"All about {name}", d, DOCUMENTS[d]) for id, name, docs in things for d in docs]),
            ("links.csv", ("id", "a", "word", "b", "document"), links), ("other.csv", ("x",), [("1",)])):
        with open(folder / name, "w", newline="") as file:
            csv.writer(file).writerows([columns, *rows])
    return {"tool": "files", "folder": str(folder),
            "things": {"file": "things.csv", "id": "id", "name": "name", "source": "document", "text": "passage"},
            "links": {"file": "links.csv", "id": "id", "thing": "a", "link": "word", "other": "b", "source": "document"}}


def read(folder, name):
    with open(folder / name, newline="") as file:
        return list(csv.DictReader(file))


def checked(store, judge, memory=":memory:"):
    checker = Checker(memory, judge)
    store.check(checker)
    return Fixes(store, checker)


def story(store):
    """What a copy should say, whatever it is kept in: who is where, and which deal each link is about."""
    facts, _, things = store.read()
    names = {t.key: t.name for t in things}
    return ({(t.name, t.source) for t in things},
            sorted((names.get(f.thing, f.thing), f.link, names.get(f.other, f.other)) for f in facts))


FULL = "Competition and Markets Authority"
FIXED = ({("Merger", "asda.md"), ("Merger [fuel.md]", "fuel.md"), ("Merger [fuel.md]", "news.md"), ("Asda", "asda.md"),
          ("Asda", "fuel.md"), *((FULL, d) for d in DOCUMENTS)},
         [("Asda", "agreed", "Merger [fuel.md]"), (FULL, "blocked", "Merger"), (FULL, "cleared", "Merger [fuel.md]")])


def whole_story(store, judge, original):
    """The same for every store: plan, copy, undo one, put it back, and take the copy away. `original` reads it raw."""
    before, was = original(), story(store)
    fixes = checked(store, judge)
    asked = len(judge.asked)
    plan = fixes.plan()
    assert {(x["kind"], x["name"]) for x in plan["clear"]} == {("split", "Merger"), ("join", FULL)}
    assert not (plan["waiting"] or plan["cannot"] or plan["left"])
    split, join = sorted(plan["clear"], key=lambda x: x["kind"], reverse=True)
    assert split["into"] == ["Merger", "Merger [fuel.md]"] and split["moves"] >= 2 and not split["approved"]
    assert [s["file"] for s in split["says"]] == ["asda.md", "fuel.md"] and "Arthur" in split["says"][1]["quote"]
    assert join["into"] == [FULL] and set(join["from"]) == {"CMA", FULL} and "body.md says" in join["why"]

    done = fixes.make()
    assert (done["split"], done["joined"], done["things"], done["things_before"]) == (1, 1, 4, 4)
    copy = connect(done["mapping"])
    assert story(copy) == FIXED
    assert all(x["approved"] for x in fixes.plan()["clear"])

    fixes.leave(join["id"])
    fixes.make()
    names, links = story(copy)
    assert ("CMA", "body.md") in names and (FULL, "body.md") in names and ("Merger [fuel.md]", "news.md") in names
    assert (FULL, "is", "CMA") in links
    fixes.leave(split["id"])
    assert fixes.make(approve=False)["split"] == 0 and story(copy) == was
    fixes.put_back(split["id"]), fixes.put_back(join["id"])
    assert len(fixes.plan()["clear"]) == 2
    fixes.make()
    assert story(copy) == FIXED
    assert original() == before and len(judge.asked) == asked   # nothing changed, and nothing was sent
    return fixes, copy


# Plain files

def test_files(tmp_path, judge):
    mapping = export(tmp_path / "graph")
    folder = tmp_path / "graph"
    fixes, copy = whole_story(connect(mapping), judge, lambda: {p.name: p.read_bytes() for p in folder.iterdir()})
    rows = read(tmp_path / "graph-fixed", "things.csv")
    about = {r["name"]: r["description"] for r in rows}
    assert about["Asda"] == "All about Asda"
    # A description of the mixed-up entry is replaced by each document's own words.
    assert "Sainsbury" in about["Merger"] and "Arthur" not in about["Merger"]
    assert "Arthur" in about["Merger [fuel.md]"] and "Sainsbury" not in about["Merger [fuel.md]"]
    labels = {r["id"]: r for r in read(tmp_path / "graph-fixed", "graphsure_labels.csv") if r["kind"] == "thing"}
    assert labels["1"]["why"].startswith("Split from 'Merger'.") and len(labels) == 4
    fixes.remove()
    assert not (tmp_path / "graph-fixed").exists() and not any(x["approved"] for x in fixes.plan()["clear"])
    with pytest.raises(FixError, match="no corrected copy"):
        fixes.remove()


@pytest.mark.parametrize("kind", ["json", "jsonl", "parquet"])
def test_files_that_list_their_passages(tmp_path, judge, kind):
    tables = {"things": [{"id": int(id), "name": name, "seen": docs} for id, name, docs in THINGS],
              "links": [{"id": int(id), "a": int(next(i for i, n, _ in THINGS if n == a)), "word": w,
                         "b": int(next(i for i, n, _ in THINGS if n == b)), "seen": [d]} for id, a, w, b, d in LINKS],
              "texts": [{"id": d, "doc": d, "body": text} for d, text in DOCUMENTS.items()]}
    folder = tmp_path / "graph"
    folder.mkdir()
    for name, rows in tables.items():
        path = folder / f"{name}.{kind}"
        if kind == "parquet":
            pyarrow = pytest.importorskip("pyarrow")
            import pyarrow.parquet
            pyarrow.parquet.write_table(pyarrow.Table.from_pylist(rows), path)
        else:
            path.write_text(json.dumps(rows) if kind == "json" else "\n".join(map(json.dumps, rows)))
    store = connect({"tool": "files", "folder": str(folder),
                     "things": {"file": f"things.{kind}", "id": "id", "name": "name", "texts": "seen"},
                     "links": {"file": f"links.{kind}", "id": "id", "thing": "a", "link": "word", "other": "b", "texts": "seen"},
                     "texts": {"file": f"texts.{kind}", "id": "id", "source": "doc", "text": "body"}})
    whole_story(store, judge, lambda: {p.name: p.read_bytes() for p in folder.iterdir()})


def test_a_folder_that_is_not_ours_is_never_touched(tmp_path, judge):
    fixes = checked(connect(export(tmp_path / "graph")), judge)
    (tmp_path / "graph-fixed").mkdir()
    (tmp_path / "graph-fixed" / "mine.txt").write_text("x")
    for act in (fixes.make, fixes.remove):
        with pytest.raises(FixError, match="didn't make it"):
            act()
    assert (tmp_path / "graph-fixed" / "mine.txt").read_text() == "x"
    assert not any(x["approved"] for x in fixes.plan()["clear"])


# What is left alone

def test_a_doubt_stays_together_until_it_is_answered(tmp_path):
    fixes = checked(connect(export(tmp_path / "graph")), FakeJudge(apart=(0.5, 0.5)))
    plan = fixes.plan()
    assert [x["name"] for x in plan["waiting"]] == ["Merger"] and [x["kind"] for x in plan["clear"]] == ["join"]
    fixes.make()
    rows = read(tmp_path / "graph-fixed", "things.csv")
    assert {r["name"] for r in rows if r["id"] == "1"} == {"Merger"}
    labels = {r["id"]: r["label"] for r in read(tmp_path / "graph-fixed", "graphsure_labels.csv")}
    assert labels["1"] == "unconfirmed"
    with pytest.raises(FixError, match="waits for an answer"):
        fixes.leave(plan["waiting"][0]["id"])

    questions = Questions(fixes.checker)
    questions.answer(questions.open()[0], DIFFERENT)
    plan = Fixes(fixes.store, fixes.checker).plan()
    assert ("split", "Merger") in {(x["kind"], x["name"]) for x in plan["clear"]} and not plan["waiting"]


def test_answering_the_same_leaves_nothing_to_split(tmp_path):
    fixes = checked(connect(export(tmp_path / "graph")), FakeJudge(apart=(0.5, 0.5)))
    questions = Questions(fixes.checker)
    questions.answer(questions.open()[0], SAME)
    plan = Fixes(fixes.store, fixes.checker).plan()
    assert not plan["waiting"] and [x["kind"] for x in plan["clear"]] == ["join"]


def test_an_entry_stays_whole_if_a_link_does_not_say_where_it_came_from(tmp_path, judge):
    links = [(*x[:4], "") if x[0] == "8" else x for x in LINKS]   # the regulator and the Merger share three documents
    fixes = checked(connect(export(tmp_path / "graph", links=links)), judge)
    plan = fixes.plan()
    assert [(x["name"], x["kind"]) for x in plan["cannot"]] == [("Merger", "split")]
    assert "'cleared'" in plan["cannot"][0]["why"] and [x["kind"] for x in plan["clear"]] == ["join"]
    fixes.make()
    assert {r["name"] for r in read(tmp_path / "graph-fixed", "things.csv")} == {"Merger", "Asda", FULL}


def test_a_link_with_no_document_is_placed_if_its_ends_only_meet_in_one_deal(tmp_path, judge):
    things = [(i, n, ["news.md"] if n == "Asda" else d) for i, n, d in THINGS]
    links = [(*x[:4], "") if x[0] == "9" else x for x in LINKS]
    fixes = checked(connect(export(tmp_path / "graph", things, links)), judge)
    assert not fixes.plan()["cannot"]
    fixes.make()
    assert ("Asda", "Merger [fuel.md]") in {(r["a"], r["b"]) for r in read(tmp_path / "graph-fixed", "links.csv")}


def test_two_entries_that_only_share_a_name_are_not_joined(tmp_path):
    """Two Mergers, already kept as two by the graph: the judge says they differ, so they stay two."""
    things = [("1", "Merger", ["asda.md"]), ("5", "Merger", ["fuel.md"])]
    fixes = checked(connect(export(tmp_path / "graph", things, [])), FakeJudge())
    assert fixes.plan() == {"clear": [], "waiting": [], "cannot": [], "left": []}
    with pytest.raises(FixError, match="nothing to fix"):
        fixes.make()


def test_two_entries_for_one_thing_with_one_name_are_joined_once_the_judge_says_so(tmp_path, judge):
    things = [("1", "Merger", ["fuel.md"]), ("5", "Merger", ["news.md"])]
    fixes = checked(connect(export(tmp_path / "graph", things, [])), judge)
    assert judge.asked
    [join] = fixes.plan()["clear"]
    assert join["kind"] == "join" and join["from"] == ["Merger", "Merger"]
    fixes.make()
    assert {(r["id"], r["document"]) for r in read(tmp_path / "graph-fixed", "things.csv")} == {("1", "fuel.md"), ("1", "news.md")}


def test_new_documents_wait_for_a_new_yes(tmp_path, judge):
    things = [(i, n, [d for d in docs if d not in ("fuel.md", "news.md")]) for i, n, docs in THINGS]
    links = [x for x in LINKS if x[4] in ("asda.md", "body.md")]
    memory = tmp_path / "m.db"
    fixes = checked(connect(export(tmp_path / "graph", things, links)), judge, memory)
    assert fixes.make()["joined"] == 1
    fixes = checked(connect(export(tmp_path / "graph")), judge, memory)
    done = fixes.make(approve=False)
    assert done["new"] >= 1 and done["split"] == 0
    rows = read(tmp_path / "graph-fixed", "things.csv")
    assert {r["name"] for r in rows if r["document"] == "news.md"} >= {"Merger"}   # the new document is there, not split yet
    assert fixes.make()["split"] == 1


def test_a_copy_that_comes_out_wrong_is_removed(tmp_path, judge, monkeypatch):
    from graphsure.connectors import copies
    fixes = checked(connect(export(tmp_path / "graph")), judge)
    real = copies._save
    monkeypatch.setattr(copies, "_save", lambda was, path, rows: real(was, path, rows[:-1]))
    with pytest.raises(FixError, match="didn't come out as planned"):
        fixes.make()
    assert not (tmp_path / "graph-fixed").exists()


def test_a_thing_with_no_source_text_is_copied_as_it_is(tmp_path, judge):
    mapping = export(tmp_path / "graph", [*THINGS, ("5", "Ask Me", ["asda.md"])])
    lines = (tmp_path / "graph" / "things.csv").read_text().splitlines()
    kept = [line for line in lines if not line.startswith("5,")] + ["5,Ask Me,An agent said so,,"]
    (tmp_path / "graph" / "things.csv").write_text("\n".join(kept) + "\n")
    store = connect(mapping)
    fixes = checked(store, judge)
    assert list(store.no_source.values()) == ["Ask Me"]
    done = fixes.make()
    assert (done["split"], done["joined"]) == (1, 1)
    assert [r["description"] for r in read(tmp_path / "graph-fixed", "things.csv") if r["name"] == "Ask Me"] == ["An agent said so"]
    assert story(connect(done["mapping"])) == FIXED


# SQL

def sql_story(mapping, judge):
    store = connect({**mapping, "things": {"from": "seen s JOIN doc d ON d.name = s.doc", "id": "s.id", "name": "s.name",
                                           "source": "d.name", "text": "d.body"},
                     "links": {"from": "link l JOIN doc d ON d.name = l.doc", "id": "l.id", "thing": "l.a", "link": "l.word", "other": "l.b",
                               "source": "d.name", "text": "d.body"}})
    rows = {"seen (id varchar(9), name varchar(99), doc varchar(99))": [(i, n, d) for i, n, docs in THINGS for d in docs],
            "doc (name varchar(99), body text)": list(DOCUMENTS.items()),
            "link (id varchar(9), a varchar(99), word varchar(99), b varchar(99), doc varchar(99))": LINKS}
    with store._open(write=True) as db:
        cursor = db.cursor()
        for table, held in rows.items():
            cursor.execute(f"DROP TABLE IF EXISTS {table.split()[0]}")
            cursor.execute(f"CREATE TABLE {table}")
            cursor.executemany(f"INSERT INTO {table.split()[0]} VALUES ({', '.join([store.MARK] * len(held[0]))})", held)
    fixes, copy = whole_story(store, judge, lambda: [sorted(store._rows(f"SELECT * FROM {t.split()[0]}")) for t in rows])
    assert ("Split from 'Merger'. " in dict(store._rows("SELECT name, why FROM graphsure_things"))["Merger"])
    fixes.remove()
    assert not fixes.copier.exists()


def test_sqlite(tmp_path, judge):
    sqlite3.connect(tmp_path / "g.sqlite").close()
    (tmp_path / "g.sqlite").touch()
    sql_story({"tool": "sqlite", "path": str(tmp_path / "g.sqlite")}, judge)


@pytest.mark.parametrize("tool", ["postgres", "mysql"])
def test_sql_servers(judge, tool, monkeypatch):
    url = os.environ.get(f"TEST_{tool.upper()}_URL") or pytest.skip(f"TEST_{tool.upper()}_URL is not set")
    monkeypatch.setenv("SECRET", url.split("@")[0].rsplit(":", 1)[1])
    sql_story({"tool": tool, "url": url.replace(f":{os.environ['SECRET']}@", ":${SECRET}@")}, judge)


# Cypher

MATCH = "(thing:Entity)-[:SEEN_IN]->(chunk:Chunk)"


def cypher_story(store, judge, vectors):
    store._write("MATCH (n) DETACH DELETE n")
    store._write("UNWIND $rows AS row CREATE (:Chunk {file: row.d, body: row.t})", [{"d": d, "t": t} for d, t in DOCUMENTS.items()])
    for id, name, docs in THINGS:
        store._write(f"UNWIND $rows AS row CREATE (n:Entity:Kind {{uuid: row.id, name: row.name, summary: 'About ' + row.name, "
                     f"vector: {vectors}, passages: row.docs}}) WITH n, row UNWIND row.docs AS d MATCH (c:Chunk {{file: d}}) "
                     "CREATE (n)-[:SEEN_IN]->(c)", [{"id": id, "name": name, "docs": docs, "v": [0.1] * 60}])
    for id, a, word, b, d in LINKS:
        store._write("UNWIND $rows AS row MATCH (a:Entity {name: row.a}), (b:Entity {name: row.b}) "
                     f"CREATE (a)-[:{word.upper()} {{uuid: row.id, from_uuid: a.uuid, to_uuid: b.uuid, episodes: [row.d]}}]->(b)",
                     [{"id": id, "a": a, "b": b, "d": d}])

    def original():
        return (sorted(map(str, store._rows("MATCH (n) RETURN labels(n), properties(n)"))),
                sorted(map(str, store._rows("MATCH (a)-[r]->(b) RETURN type(r), properties(r), a.name, b.name"))))

    fixes, copy = whole_story(store, judge, original)
    held = {name: dict(p) for name, p in copy._rows("MATCH (n:Entity:Kind) RETURN n.name, properties(n)")}
    assert len({p["uuid"] for p in held.values()}) == 4 and "Arthur" not in held["Merger"]["summary"]
    assert "Arthur" in held["Merger [fuel.md]"]["summary"] and held["Asda"]["summary"] == "About Asda"
    assert all(len(p["vector"]) == 60 for p in held.values()) and "trust_label" in held["Asda"]
    assert held["Merger"]["trust_why"].startswith("Split from 'Merger'.")
    # Links that repeat the ids of their ends follow them, and nothing is attached twice.
    assert copy._rows("MATCH (a:Entity)-[r]->(b:Entity) WHERE a.uuid <> r.from_uuid OR b.uuid <> r.to_uuid RETURN count(r)")[0][0] == 0
    assert copy._rows("MATCH (:Entity)-[r:SEEN_IN]->(:Chunk) RETURN count(r)")[0][0] == len(FIXED[0])
    assert any("search vector" in note for note in fixes.make()["notes"])
    assert not copy._rows("MATCH (n) WHERE n.graphsure_was IS NOT NULL RETURN n")
    return fixes, copy


CYPHER = {"things": {"match": MATCH, "name": "thing.name", "source": "chunk.file", "text": "chunk.body"},
          "links": {"match": "(thing:Entity)-[link]->(other:Entity)", "link": "toLower(type(link))", "thing": "thing.name",
                    "other": "other.name", "texts": "link.episodes"},
          "texts": {"match": "(chunk:Chunk)", "id": "chunk.file", "source": "chunk.file", "text": "chunk.body"}}


def test_falkordb(judge):
    port = os.environ.get("TEST_FALKORDB_PORT") or pytest.skip("TEST_FALKORDB_PORT is not set")
    store = connect({"tool": "falkordb", "graph": "graphsure_fix_test", "port": int(port), **CYPHER})
    fixes, copy = cypher_story(store, judge, "vecf32(row.v)")
    fixes.remove()
    assert "graphsure_fix_test_fixed" not in store._client.list_graphs()
    mine = store._client.select_graph("graphsure_fix_test_fixed")
    mine.query("CREATE (:Mine)")
    with pytest.raises(FixError, match="didn't make it"):
        fixes.make()
    mine.delete()


@pytest.mark.parametrize("tool", ["neo4j", "memgraph"])
def test_neo4j_and_memgraph(judge, tool, monkeypatch):
    url, to = (os.environ.get(f"TEST_{tool.upper()}{x}_URL") or pytest.skip("no test databases set") for x in ("", "_COPY"))
    mapping = {"tool": tool, "url": url, **CYPHER}
    if tool == "neo4j":
        user, password = os.environ["TEST_NEO4J_AUTH"].split("/")
        monkeypatch.setenv("SECRET", password)
        mapping |= {"user": user, "password": "${SECRET}"}
    store, target = connect(mapping), connect({**mapping, "url": to})
    target._write("MATCH (n) DETACH DELETE n")
    if tool == "neo4j":
        for db in (store, target):
            for what in ("CONSTRAINT", "INDEX"):
                for name, kind in db._rows(f"SHOW {what} YIELD name, type RETURN name, type"):
                    if kind != "LOOKUP":
                        db._change(f"DROP {what} `{name}` IF EXISTS")
        store._change("CREATE CONSTRAINT one_uuid FOR (n:Entity) REQUIRE n.uuid IS UNIQUE")
        store._change("CREATE FULLTEXT INDEX by_name FOR (n:Entity) ON EACH [n.name]")
    with pytest.raises(FixError, match="where the corrected copy should go"):
        copier(store).ready()
    store = connect({**mapping, "copy": {"url": to}})
    fixes, copy = cypher_story(store, FakeJudge(), "row.v")
    if tool == "neo4j":
        assert {"one_uuid", "by_name"} <= {n for n, in copy._rows("SHOW INDEXES YIELD name RETURN name")}
    # A copy can't be fixed into itself, which would delete what is being read.
    with pytest.raises(FixError, match="itself a corrected copy"):
        checked(connect({**mapping, "url": to, "copy": {"url": to}}), FakeJudge()).make()
    assert story(copy) == FIXED
    fixes.remove()
    target._write("CREATE (:Mine)")
    for act in (fixes.make, fixes.remove):
        with pytest.raises(FixError, match="isn't empty"):
            act()
    assert target._rows("MATCH (n:Mine) RETURN count(n)")[0][0] == 1
    target._write("MATCH (n:Mine) DELETE n")


def test_going_back_to_an_earlier_copy(tmp_path, judge):
    """Two rounds of fixes, then back, forward, and back from nothing."""
    mapping = export(tmp_path / "graph")
    store = connect(mapping)
    fixes = checked(store, judge)
    with pytest.raises(FixError, match="no earlier"):
        fixes.go_back()
    join = next(x for x in fixes.plan()["clear"] if x["kind"] == "join")
    fixes.leave(join["id"])
    first = story(connect(fixes.make()["mapping"]))
    files = {p.name: p.read_bytes() for p in (tmp_path / "graph-fixed").iterdir()}
    with pytest.raises(FixError, match="remove the copy"):
        fixes.go_back()
    fixes.put_back(join["id"])
    copy = connect(fixes.make()["mapping"])
    assert story(copy) == FIXED != first
    assert [(c["id"], c["now"], c["split"], c["joined"]) for c in fixes.copies()] == [(2, True, 1, 1), (1, False, 1, 0)]

    done = fixes.go_back()
    assert (done["id"], done["split"], done["joined"]) == (1, 1, 0) and story(copy) == first
    assert not any("changed since" in note for note in done["notes"])
    assert {n: b for n, b in files.items() if n.endswith(".csv")} == {
        p.name: p.read_bytes() for p in (tmp_path / "graph-fixed").iterdir() if p.suffix == ".csv"}
    # Keeping it up to date doesn't bring the undone fix back. A new yes does.
    fixes.make(approve=False)
    assert story(copy) == first and [x["name"] for x in fixes.plan()["left"]] == [FULL]
    fixes.go_back(2)
    assert story(copy) == FIXED
    fixes.remove()
    assert not any(c["now"] for c in fixes.copies())
    fixes.go_back()
    assert story(copy) == FIXED
    with pytest.raises(FixError, match="no corrected copy 9"):
        fixes.go_back(9)


def test_going_back_when_the_graph_and_the_answers_have_changed(tmp_path, judge):
    folder = tmp_path / "graph"
    fixes = checked(connect(export(folder)), judge, tmp_path / "trust.db")
    copy = connect(fixes.make()["mapping"])
    # Someone says the two deals are one after all, so the next copy has one Merger.
    fixes.memory.save_asked("1", SAME, ["asda.md", "fuel.md"], True, "Merger", [])
    fixes.memory._write("UPDATE mentions SET identity = 'Merger' WHERE node = '1'")
    fixes = Fixes(connect(export(folder, links=LINKS + [("11", "Asda", "runs", "CMA", "asda.md")])), fixes.checker)
    fixes.make()
    assert "Merger [fuel.md]" not in {name for name, _ in story(copy)[0]}
    done = fixes.go_back()
    names, links = story(copy)
    assert names == FIXED[0] and links == sorted([*FIXED[1], ("Asda", "runs", FULL)]) and "changed since" in done["notes"][-1]
    fixes.make(approve=False)
    assert story(copy) == (names, links)
    fixes.make()
    assert "Merger [fuel.md]" not in {name for name, _ in story(copy)[0]}


def test_the_fix_command(tmp_path, judge, capsys):
    from graphsure.cli import main

    def run(*more):
        code = main(["fix", "--graph", str(graph), "--json", *more])
        return code, json.loads(capsys.readouterr().out)

    folder = tmp_path / "graph"
    graph = tmp_path / "graph.toml"
    mapping = export(folder)
    graph.write_text("".join(f"[{k}]\n" + "".join(f"{a} = {json.dumps(b)}\n" for a, b in v.items()) if isinstance(v, dict)
                             else f"{k} = {json.dumps(v)}\n" for k, v in mapping.items()))
    checked(connect(mapping), judge, tmp_path / "graph.trust.db")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    code, said = run("--plan")
    assert code == 0 and len(said["plan"]["clear"]) == 2 and not (tmp_path / "graph-fixed").exists()
    code, said = run()
    assert code == 3 and not (tmp_path / "graph-fixed").exists()
    assert run("--agree", "nope")[0] == 3
    code, made = run("--agree", said["agree_code"])
    assert code == 0 and (made["split"], made["joined"]) == (1, 1)
    copy = connect(made["mapping_file"])
    assert story(copy) == FIXED
    join = next(x["id"] for x in said["plan"]["clear"] if x["kind"] == "join")
    assert run("--leave", join)[1]["joined"] == 0
    assert run("--back")[1]["joined"] == 1 and story(copy) == FIXED
    assert [c["now"] for c in run("--copies")[1]["copies"]] == [False, True]
    assert run("--leave", "zzzzzz")[0] == 1
    assert run("--remove")[0] == 0 and not (tmp_path / "graph-fixed").exists()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
