"""Runs against real databases. Each test is skipped unless its address is set:

    TEST_POSTGRES_URL, TEST_MYSQL_URL, TEST_NEO4J_URL (with TEST_NEO4J_AUTH=user/password), TEST_MEMGRAPH_URL,
    TEST_FALKORDB_PORT

SQLite and plain files need nothing, so they always run.
Use empty test databases: these tests add and delete data.
"""

import csv
import json
import os
import time

import pytest

from graphsure import BACKED, NOT_CHECKED, SOURCE_CHANGED, UNCONFIRMED, Checker, Fact
from graphsure.connectors import MappingError, connect
from graphsure.connectors.mapping import layout

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge

DOCUMENTS = {"asda.md": ASDA, "fuel.md": FUEL}


def look(store, checker, read_labels):
    """The same story for every store: read, find the bad merge, label it, take the labels off."""
    before = store.read()
    report = store.check(checker, files={"empty.md": "Nothing here."})
    assert [len(parts) for _, parts in report.doubtful_merges.values()] == [2]
    assert sorted(label.label for label, _ in report.things.values()) == [BACKED, UNCONFIRMED]
    assert report.unused_sources == ["empty.md"]
    assert {x.label for x in report.links.values()} == {NOT_CHECKED} and len(report.links) == 1
    assert store.read() == before
    assert store.count() == {"things": 2, "links": 1, "sources": 2, "characters": len(ASDA) + len(FUEL), "skipped": 0}
    report.same_things = {"Merger": list(report.things)}  # as if both were one thing under two names
    store.write_labels(report)
    store.write_labels(report)
    assert read_labels() == {"Merger": UNCONFIRMED, "CMA": BACKED}
    assert store.read() == before
    store.remove_labels()
    assert store.check(checker).comparisons == 0


def follow(store, save, remove):
    """`mark` moves when the graph is changed, and not when it is read."""
    def settled():
        mark, still = store.mark(), 0
        while still < 4 * (type(store).__name__ == "Postgres"):  # Postgres counts a change up to a second later
            time.sleep(0.4)
            mark, still = (mark, still + 1) if store.mark() == mark else (store.mark(), 0)
        return mark

    def moves(change):
        before, until = settled(), time.monotonic() + 5
        change()
        while store.mark() == before and time.monotonic() < until:
            time.sleep(0.2)
        return store.mark() != before

    if store.follows == "timed":
        assert store.mark() is None
        return
    assert moves(lambda: save("asda.md", ASDA, {"Merger": "Merger", "CMA": "CMA"}))
    before = settled()
    store.read()
    assert settled() == before
    assert moves(lambda: remove("asda.md"))


def added_by_hand(store):
    """An agent added a thing with no document. It is found, though nothing joins it to a passage."""
    report = store.check(Checker(judge=FakeJudge()))
    assert list(store.no_source.values()) == ["Ask Me"]
    assert [label.label for id, (label, _) in report.things.items() if id in store.no_source] == [NOT_CHECKED]


def grow(store, save, remove, tmp_path):
    """A finished graph that keeps changing: only what is new is asked about, and what has gone is forgotten."""
    follow(store, save, remove)
    judge = FakeJudge()

    def check(**files):
        checker = Checker(tmp_path / "graph.db", judge)  # a new run each time, as if weeks apart
        asked = len(judge.asked)
        report = store.check(checker, **files)
        sources = checker.memory.sources()
        checker.close()
        return report, len(judge.asked) - asked, sources

    save("asda.md", ASDA, {"Merger": "Merger", "CMA": "CMA"})
    report, asked, _ = check()
    assert asked == 0 and not report.doubtful_merges
    save("fuel.md", FUEL, {"Merger": "Merger", "CMA": "CMA"})
    report, asked, _ = check()
    assert asked == 2 and len(report.doubtful_merges) == 1
    assert check()[1] == 0

    # The file on disk was edited, but the graph still holds the old passage.
    report, asked, _ = check(files={"asda.md": "Rewritten."})
    assert asked == 0 and SOURCE_CHANGED in {label.label for label in report.links.values()}

    remove("fuel.md")
    report, asked, sources = check()
    assert asked == 0 and not report.doubtful_merges and sources == {"asda.md"}
    assert {label.label for label, _ in report.things.values()} == {BACKED}
    with pytest.raises(ValueError, match="separate memory file"):
        other = Checker(tmp_path / "other.db", judge)
        other.check([Fact("CMA", "blocked", "Merger", "x.md", ASDA)], {"x.md": ASDA})
        store.check(other)
    remove("asda.md")


def check_then_save(names, save, remove, tmp_path):
    """Check before saving, save under the names it gives, then edit and delete."""
    judge = FakeJudge()

    def write(source, text, things=("CMA", "Merger")):
        checker = Checker(tmp_path / "saves.db", judge)
        facts = [Fact(things[0], "reviewed", things[-1], source, text)]
        report = checker.check(facts, {source: text}, complete=True)
        remove(source)
        save(source, text, {name: report.names[name, source] for name in things})
        checker.close()
        return report

    write("asda.md", ASDA)
    write("fuel.md", FUEL)
    write("news.md", FUEL_NEWS)
    assert names() == {"CMA", "Merger", "Merger [fuel.md]"}
    asked = len(judge.asked)
    write("news.md", FUEL_NEWS)  # saving the same thing twice asks nothing and changes nothing
    assert names() == {"CMA", "Merger", "Merger [fuel.md]"} and len(judge.asked) == asked
    assert {c.identity for c in write("asda.md", "The CMA closed the case.", ["CMA"]).gone} == {"Merger"}
    assert names() == {"CMA", "Merger [fuel.md]"}
    checker = Checker(tmp_path / "saves.db", judge)
    checker.forget_source("fuel.md")
    remove("fuel.md")
    assert names() == {"CMA", "Merger [fuel.md]"}  # the news story still mentions it
    checker.forget_source("news.md")
    remove("news.md")
    assert names() == {"CMA"}


SQL = {
    "things": {"from": "entity e JOIN mention m ON m.entity = e.id JOIN chunk c ON c.id = m.chunk", "id": "e.id",
               "name": "e.name", "type": "e.kind", "source": "c.file", "text": "c.body", "order": "c.id"},
    "links": {"from": "link l JOIN entity a ON a.id = l.a JOIN entity b ON b.id = l.b JOIN chunk c ON c.id = l.chunk",
              "id": "l.id", "thing": "a.name", "link": "l.word", "other": "b.name", "source": "c.file",
              "text": "c.body"}}


def sql_stories(store, address, checker, tmp_path):
    """The same tables and the same stories for every SQL database."""
    def run(sql, *values):
        with store._open(write=True) as db:
            cursor = db.cursor()
            cursor.execute(sql.replace("%s", store.MARK), values)
            return cursor.fetchall() if cursor.description else []

    for table in ("mention", "link", "chunk", "entity"):
        run(f"DROP TABLE IF EXISTS {table}")
    run("CREATE TABLE entity (id int PRIMARY KEY, name text, kind text)")
    run("CREATE TABLE chunk (id int PRIMARY KEY, file text, body text)")
    run("CREATE TABLE mention (entity int, chunk int)")
    run("CREATE TABLE link (id int PRIMARY KEY, a int, word text, b int, chunk int)")
    run("INSERT INTO entity VALUES (1, 'Merger', 'event'), (2, 'CMA', 'organisation')")
    run("INSERT INTO link VALUES (7, 2, 'reviewed', 1, 1)")
    for number, (file, body) in enumerate(DOCUMENTS.items(), 1):
        run("INSERT INTO chunk VALUES (%s, %s, %s)", number, file, body)
        run("INSERT INTO mention VALUES (1, %s), (2, %s)", number, number)

    look(store, checker, lambda: dict(run("SELECT e.name, CASE WHEN t.same_as = 'Merger' THEN t.label END FROM entity e JOIN graphsure_labels t "
                                          "ON t.kind = 'thing' AND t.id = CAST(e.id AS char(9))")))
    with pytest.raises(Exception, match="(?i)read.?only"):
        store._rows("DELETE FROM link")
    assert len(run("SELECT * FROM link")) == 1
    assert "entity: id, name, kind" in store.describe()
    for table in ("mention", "link", "chunk", "entity"):
        run(f"DELETE FROM {table}")

    def new(table):
        return run(f"SELECT coalesce(max(id), 0) + 1 FROM {table}")[0][0]

    def save(file, text, names):
        """Saves one document: `names` is {name in the text: name to save it under}."""
        chunk = new("chunk")
        run("INSERT INTO chunk VALUES (%s, %s, %s)", chunk, file, text)
        ids = []
        for name in names.values():
            found = run("SELECT id FROM entity WHERE name = %s", name)
            ids.append(found[0][0] if found else new("entity"))
            if not found:
                run("INSERT INTO entity VALUES (%s, %s, 'thing')", ids[-1], name)
            run("INSERT INTO mention VALUES (%s, %s)", ids[-1], chunk)
        run("INSERT INTO link VALUES (%s, %s, 'reviewed', %s, %s)", new("link"), ids[0], ids[-1], chunk)

    def remove(file):
        for table in ("link", "mention"):
            run(f"DELETE FROM {table} WHERE chunk IN (SELECT id FROM chunk WHERE file = %s)", file)
        run("DELETE FROM chunk WHERE file = %s", file)
        run("DELETE FROM entity WHERE id NOT IN (SELECT entity FROM mention)")

    save("asda.md", ASDA, {"CMA": "CMA"})
    run("INSERT INTO entity VALUES (99, 'Ask Me', 'thing')")
    added_by_hand(store)
    remove("asda.md")

    grow(store, save, remove, tmp_path)
    check_then_save(lambda: {row[0] for row in store._rows("SELECT name FROM entity")}, save, remove, tmp_path)
    with pytest.raises(MappingError, match="(?s)titel.*entity: id, name, kind"):
        type(store)(address, things={**SQL["things"], "name": "e.titel"}).read()


def test_postgres(checker, tmp_path):
    url = os.environ.get("TEST_POSTGRES_URL") or pytest.skip("TEST_POSTGRES_URL is not set")
    from graphsure.connectors.postgres import Postgres

    sql_stories(Postgres(url, **SQL), url, checker, tmp_path)


def test_mysql(checker, tmp_path):
    url = os.environ.get("TEST_MYSQL_URL") or pytest.skip("TEST_MYSQL_URL is not set")
    from graphsure.connectors.sql import MySQL

    sql_stories(MySQL(url, **SQL), url, checker, tmp_path)


def test_sqlite(checker, tmp_path):
    from graphsure.connectors.sql import SQLite

    path = tmp_path / "graph.sqlite"
    path.touch()
    sql_stories(SQLite(path, **SQL), path, checker, tmp_path)


def test_a_whole_query_still_works(checker, tmp_path):
    import sqlite3

    from graphsure.connectors.sql import SQLite

    path = tmp_path / "graph.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE seen (id, name, kind, file, body)")
        db.executemany("INSERT INTO seen VALUES (1, 'Merger', 'event', ?, ?)", DOCUMENTS.items())
    assert len(SQLite(path, things="SELECT * FROM seen").check(checker).doubtful_merges) == 1
    with pytest.raises(MappingError, match="must return 5 columns, in this order: id, name, type, source, text. It returns 2"):
        SQLite(path, things="SELECT id, name FROM seen").read()


ROWS = {
    "things": [{"key": key, "label": name, "passages": json.dumps(["a1", "f1"])} for key, name in ((1, "Merger"), (2, "CMA"))],
    "links": [{"key": 7, "a": "CMA", "word": "reviewed", "b": "Merger", "passages": "a1"}],
    "texts": [{"key": "a1", "doc": "d1", "body": ASDA}, {"key": "f1", "doc": "d2", "body": FUEL}],
    "documents": [{"key": "d1", "title": "asda.md"}, {"key": "d2", "title": "fuel.md"}]}


@pytest.mark.parametrize("kind", ["csv", "tsv", "json", "jsonl", "parquet"])
def test_files(checker, tmp_path, kind):
    """Things that list the ids of their passages, as most exports do, with the passages in a table of their own."""
    for name, rows in ROWS.items():
        path = tmp_path / f"{name}.{kind}"
        if kind == "parquet":
            pyarrow = pytest.importorskip("pyarrow")
            import pyarrow.parquet
            pyarrow.parquet.write_table(pyarrow.Table.from_pylist(rows), path)
        elif kind == "json":
            path.write_text(json.dumps(rows))
        elif kind == "jsonl":
            path.write_text("\n".join(map(json.dumps, rows)))
        else:
            with open(path, "w", newline="") as file:
                out = csv.DictWriter(file, rows[0], delimiter="\t" if kind == "tsv" else ",")
                out.writeheader()
                out.writerows(rows)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    store = connect({
        "tool": "files", "folder": str(tmp_path),
        "things": {"file": f"things.{kind}", "id": "key", "name": "label", "texts": "passages"},
        "links": {"file": f"links.{kind}", "id": "key", "thing": "a", "link": "word", "other": "b", "texts": "passages"},
        "texts": {"file": f"texts.{kind}", "id": "key", "source": "doc", "text": "body"},
        "documents": {"file": f"documents.{kind}", "id": "key", "name": "title"}})
    assert "name: Merger" in store.preview() and "source: asda.md" in store.preview()

    def labels():
        with open(tmp_path / "graphsure_labels.csv", newline="") as file:
            found = {row["id"]: row["label"] for row in csv.DictReader(file) if row["same_as"] == "Merger"}
        return {"Merger": found["1"], "CMA": found["2"]}

    look(store, checker, labels)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_neo4j(checker, tmp_path):
    url = os.environ.get("TEST_NEO4J_URL") or pytest.skip("TEST_NEO4J_URL is not set")
    from graphsure.connectors.neo4j import Neo4j

    bolt_stories(Neo4j(url, auth=tuple(os.environ["TEST_NEO4J_AUTH"].split("/"))), checker, tmp_path)


def test_memgraph(checker, tmp_path):
    url = os.environ.get("TEST_MEMGRAPH_URL") or pytest.skip("TEST_MEMGRAPH_URL is not set")
    from graphsure.connectors.cypher import Memgraph

    bolt_stories(Memgraph(url, **layout("neo4j-graphrag")), checker, tmp_path)


def bolt_stories(store, checker, tmp_path):
    store._write("MATCH (n) DETACH DELETE n")
    for path, text in DOCUMENTS.items():
        store._write("""UNWIND $rows AS row
            MERGE (m:__Entity__:Event {name: 'Merger'}) MERGE (c:__Entity__:Organisation {name: 'CMA'})
            MERGE (c)-[:REVIEWED]->(m)
            CREATE (k:Chunk {text: row.text, index: 0})-[:FROM_DOCUMENT]->(:Document {path: row.path})
            CREATE (m)-[:FROM_CHUNK]->(k) CREATE (c)-[:FROM_CHUNK]->(k)""", [{"path": path, "text": text}])
    look(store, checker, lambda: dict(store._rows("MATCH (e:__Entity__) RETURN e.name, CASE WHEN e.trust_same_as = 'Merger' THEN e.trust_label END")))
    import neo4j
    with pytest.raises(neo4j.exceptions.ClientError):
        store._rows("CREATE (n:Oops) RETURN n")
    cypher_stories(store, tmp_path, "(e)-[:FROM_CHUNK]->(k)", "(k)-[:FROM_DOCUMENT]->(d)")
    store.close()


def test_falkordb(checker, tmp_path):
    port = os.environ.get("TEST_FALKORDB_PORT") or pytest.skip("TEST_FALKORDB_PORT is not set")
    from graphsure.connectors.falkordb import FalkorDB

    store = FalkorDB("graphsure_test", port=int(port))
    store._write("MATCH (n) DETACH DELETE n")
    for path, text in DOCUMENTS.items():
        store._write("""UNWIND $rows AS row
            MERGE (m:__Entity__:Event {name: 'Merger'}) MERGE (c:__Entity__:Organisation {name: 'CMA'})
            MERGE (c)-[r:RELATES {rel_type: 'reviewed'}]->(m) SET r.source_chunk_ids = ['asda.md']
            CREATE (k:Chunk {id: row.path, text: row.text, index: 0})<-[:PART_OF]-(:Document {path: row.path})
            CREATE (m)-[:MENTIONED_IN]->(k) CREATE (c)-[:MENTIONED_IN]->(k)""", [{"path": path, "text": text}])
    look(store, checker, lambda: dict(store._rows("MATCH (e:__Entity__) RETURN e.name, CASE WHEN e.trust_same_as = 'Merger' THEN e.trust_label END")))
    import redis
    with pytest.raises(redis.exceptions.ResponseError):
        store._rows("CREATE (n:Oops) RETURN n")
    cypher_stories(store, tmp_path, "(e)-[:MENTIONED_IN]->(k)", "(d)-[:PART_OF]->(k)")


def cypher_stories(store, tmp_path, mentioned, part_of):
    store._write("MATCH (n) DETACH DELETE n")
    # The link keeps its own source here, so an edited file can be seen on the link too.
    store.sections["links"] = {"query": f"""MATCH (a:__Entity__)-[r:REVIEWED]->(b:__Entity__)
        RETURN {store.ID}(r) AS id, a.name AS thing, 'reviewed' AS link, b.name AS other,
               r.path AS source, r.text AS text"""}

    def save(path, text, names):
        rows = [{"path": path, "text": text, "names": list(names.values())}]
        store._write(f"""UNWIND $rows AS row
            CREATE (d:Document {{path: row.path}}), (k:Chunk {{id: row.path, text: row.text, index: 0}})
            CREATE {part_of}
            WITH row, k UNWIND row.names AS name
            MERGE (e:__Entity__:Thing {{name: name}}) CREATE {mentioned}""", rows)
        store._write("""UNWIND $rows AS row
            MATCH (a:__Entity__ {name: row.names[0]}), (b:__Entity__ {name: row.names[-1]})
            CREATE (a)-[:REVIEWED {path: row.path, text: row.text}]->(b)""", rows)

    def remove(path):
        rows = [{"path": path}]
        store._write("UNWIND $rows AS row MATCH ()-[r:REVIEWED {path: row.path}]->() DELETE r", rows)
        store._write(f"UNWIND $rows AS row MATCH (d:Document {{path: row.path}}), {part_of} DETACH DELETE d, k", rows)
        store._write(f"MATCH (e:__Entity__) WHERE NOT {mentioned.replace('(k)', '(:Chunk)')} DETACH DELETE e")

    save("asda.md", ASDA, {"CMA": "CMA"})
    assert "__Entity__: name" in store.describe()
    fields = store.sections["things"]
    for wrong, said in (({"name": "thing.titel"}, "name is empty in every row: thing.titel"),
                        ({"match": fields["match"].replace("__Entity__", "Entity")}, "found nothing"),
                        ({"text": "CHUNK text"}, "couldn't run this"),
                        ({"text": "passage.text"}, "'passage', which isn't in the match")):
        store.sections["things"] = {**fields, **wrong}
        with pytest.raises(MappingError, match=said):
            store.read()
    store.sections["things"] = fields
    store._write("CREATE (e:__Entity__ {name: 'Ask Me'})")
    added_by_hand(store)
    remove("asda.md")

    grow(store, save, remove, tmp_path)
    check_then_save(lambda: {row[0] for row in store._rows("MATCH (e:__Entity__) RETURN e.name AS name")},
                    save, remove, tmp_path)
