import asyncio
import json
import os
from urllib.parse import urlsplit

import pytest

pytest.importorskip("lightrag")
import numpy as np
from lightrag import LightRAG, QueryParam
from lightrag.base import DocStatus
from lightrag.utils import EmbeddingFunc, Tokenizer

from graphsure import BACKED, NOT_CHECKED, SOURCE_CHANGED, JudgeError, Questions, Thing
from graphsure.connectors import connect
from graphsure.connectors.building import NotAgreed
from graphsure.connectors.lightrag import protect
from graphsure.memory import Memory

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge


async def reader(prompt, system_prompt=None, history_messages=None, **kwargs):
    """Stands in for the AI that reads documents: finds the CMA and the Merger in each."""
    text = prompt + (system_prompt or "")
    if "keyword" in text.lower() and "high_level" in text:
        return json.dumps({"high_level_keywords": ["merger"], "low_level_keywords": ["Merger"]})
    if history_messages or "blank" in prompt.split("---Input Text---")[-1]:
        return "<|COMPLETE|>"
    if "Authority" in prompt.split("---Input Text---")[-1]:
        return ("entity<|#|>Competition and Markets Authority<|#|>organization<|#|>The regulator.\n"
                "entity<|#|>Bellis<|#|>organization<|#|>A buyer.\nrelation<|#|>Bellis<|#|>Competition and Markets "
                "Authority<|#|>review<|#|>The authority reviewed Bellis.\n<|COMPLETE|>")
    if "Tesco" in prompt.split("---Input Text---")[-1]:
        return "entity<|#|>Tesco<|#|>organization<|#|>A shop.\n<|COMPLETE|>"
    return ("entity<|#|>CMA<|#|>organization<|#|>The regulator.\n"
            "entity<|#|>Merger<|#|>event<|#|>A deal.\n"
            "relation<|#|>CMA<|#|>Merger<|#|>review<|#|>The CMA reviewed the Merger.\n<|COMPLETE|>")


async def embed(texts, **kwargs):
    return np.array([[1.0, len(t) % 7, len(t) % 5, 1.0] for t in texts])


class Letters:
    def encode(self, text):
        return [ord(c) for c in text]

    def decode(self, tokens):
        return "".join(map(chr, tokens))


def run(story, folder, **storage):
    """LightRAG allows one working folder at a time in a process, so always let go of it."""
    async def go():
        rag = await start(folder, **storage)
        try:
            await story(rag)
        finally:
            await rag.finalize_storages()
    asyncio.run(go())


async def start(folder, **storage):
    rag = LightRAG(working_dir=str(folder), llm_model_func=reader, entity_extract_max_gleaning=0,
                   embedding_func=EmbeddingFunc(embedding_dim=4, max_token_size=8000, func=embed),
                   tokenizer=Tokenizer("letters", Letters()), **storage)
    await rag.initialize_storages()
    return rag


async def labels(rag):
    return set(await rag.chunk_entity_relation_graph.get_all_labels())


def test_a_whole_build(tmp_path):
    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        await rag.ainsert([FUEL_NEWS, "This page is blank."], file_paths=["news.md", "blank.md"])
        assert await labels(rag) == {"CMA", "Merger", "Merger [fuel.md]"}
        assert await rag.chunk_entity_relation_graph.has_edge("CMA", "Merger [fuel.md]")

        report = await trust.report(expected=["asda.md", "lost.pdf"])
        assert dict(report["unused_files"]).keys() == {"blank.md", "lost.pdf"}
        assert list(report["kept_apart"]) == ["Merger [fuel.md]"]
        assert report["things"]["Merger"].label == BACKED

        answer = trust.annotate(await rag.aquery_data("Merger", QueryParam(mode="local")))
        assert {e["entity_name"]: e["trust"] for e in answer["data"]["entities"]}["Merger"] == BACKED
        assert {r["trust"] for r in answer["data"]["relationships"]} == {NOT_CHECKED}

        assert trust.source_changed({"asda.md": "Rewritten."})
        assert trust.label("Merger").label == SOURCE_CHANGED
        trust.source_changed({"asda.md": ASDA})

        # Deleting a document makes LightRAG rebuild from its saved answers. The names must come out the same.
        documents = await rag.doc_status.get_docs_by_statuses(list(DocStatus))
        await rag.adelete_by_doc_id(next(i for i, d in documents.items() if d.file_path == "fuel.md"))
        assert await labels(rag) == {"CMA", "Merger", "Merger [fuel.md]"}

        assert await trust.rejoin("Merger [fuel.md]") == "Merger"
        assert await labels(rag) == {"CMA", "Merger"}
    run(go, tmp_path / "graph")


def test_switched_on_after_the_graph_was_started(tmp_path):
    async def go(rag):
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        assert await labels(rag) == {"CMA", "Merger", "Merger [fuel.md]"}
        assert trust.label("Merger").label == NOT_CHECKED
    run(go, tmp_path / "graph")


def test_a_judge_that_is_down_joins_nothing(tmp_path):
    class Broken(FakeJudge):
        def same_thing(self, a, b):
            raise JudgeError("The judge did not answer.")

    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", Broken())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        assert await labels(rag) == {"CMA", "Merger"}
        node = await rag.chunk_entity_relation_graph.get_node("Merger")
        assert "fuel.md" not in node["file_path"]
        assert "did not answer" in dict((await trust.report())["unused_files"])["fuel.md"]
        trust.checker.judge = FakeJudge()
        await trust.retry()
        assert "Merger [fuel.md]" in await labels(rag)
    run(go, tmp_path / "graph")


def test_your_own_validator_still_runs(tmp_path):
    async def go(rag):
        rag.kg_extraction_validator = lambda key, text, nodes, edges: (
            {n: r for n, r in nodes.items() if n != "CMA"}, {})
        protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        assert await labels(rag) == {"Merger"}
    run(go, tmp_path / "graph")


def test_files_that_change_over_time(tmp_path):
    files = {"asda.md": ASDA, "fuel.md": FUEL}
    judge = FakeJudge()

    async def first(rag):
        trust = protect(rag, tmp_path / "trust.db", judge)
        assert (await trust.update(files))["added"] == ["asda.md", "fuel.md"]
        # The two are read side by side, so either may be first to the plain name.
        assert await labels(rag) in ({"CMA", "Merger", "Merger [fuel.md]"}, {"CMA", "Merger", "Merger [asda.md]"})
        trust.checker.close()

    async def weeks_later(rag):
        before = await labels(rag)
        asked = len(judge.asked)
        trust = protect(rag, tmp_path / "trust.db", judge)
        assert (await trust.update(files))["same"] == ["asda.md", "fuel.md"] and len(judge.asked) == asked

        # A small edit further down: nothing new for the judge, and the same names.
        files["asda.md"] = ASDA + "\n\n" + "Shops are open. " * 40
        await trust.update(files)
        asked = len(judge.asked)
        files["asda.md"] += "\n\nA late addition."
        done = await trust.update({"asda.md": files["asda.md"]})
        assert done["edited"] == ["asda.md"] and done["missing"] == ["fuel.md"]
        assert await labels(rag) == before and len(judge.asked) == asked

        # A new document is still compared with both.
        await trust.update({**files, "news.md": FUEL_NEWS})
        assert await labels(rag) == before
        node = trust.label("Merger")
        assert node.label == BACKED

        # An edit that changes the subject: the old things go, from the graph and from our memory.
        files["asda.md"] = "Tesco opened a shop."
        await trust.update(files)
        assert await labels(rag) == (before | {"Tesco"}) - {next(
            i for i in before if i.startswith("Merger") and not trust.checker.memory.of_identity(i))}
        assert {m["name"] for m in trust.checker.memory.mentions() if "asda.md" in m["source"]} == {"Tesco"}

        # Deleted through LightRAG itself, and through us.
        documents = await rag.doc_status.get_docs_by_statuses(list(DocStatus))
        await rag.adelete_by_doc_id(next(i for i, d in documents.items() if d.file_path == "asda.md"))
        assert not any("asda.md" in s for s in trust.checker.memory.sources())
        done = await trust.update({"fuel.md": FUEL}, remove_missing=True)
        assert done["removed"] == ["news.md"]
        assert {s.split("/")[1] for s in trust.checker.memory.sources()} == {"fuel.md"}
        trust.checker.close()

    async def deleted_while_not_watching(rag):
        trust = protect(rag, tmp_path / "trust.db", judge)
        await trust.update({"asda.md": ASDA})
        documents = await rag.doc_status.get_docs_by_statuses(list(DocStatus))
        await LightRAG.adelete_by_doc_id(rag, next(i for i, d in documents.items() if d.file_path == "fuel.md"))
        assert {s.split("/")[1] for s in trust.checker.memory.sources()} == {"asda.md", "fuel.md"}
        trust.checker.close()
        rag.kg_extraction_validator = None
        trust = protect(rag, tmp_path / "trust.db", judge)
        asked = len(judge.asked)
        await rag.ainsert([FUEL_NEWS], file_paths=["news.md"])
        assert {s.split("/")[1] for s in trust.checker.memory.sources()} == {"asda.md", "news.md"}
        assert not any("Foodstores. As" in "".join(seen) for seen in judge.asked[asked:])  # fuel.md isn't used

    for story in (first, weeks_later, deleted_while_not_watching):
        run(story, tmp_path / "graph")


def test_the_judge_fails_during_an_edit(tmp_path):
    class Moody(FakeJudge):
        down = False

        def same_thing(self, a, b):
            if self.down:
                raise JudgeError("The judge did not answer.")
            return super().same_thing(a, b)

    async def go(rag):
        judge = Moody()
        trust = protect(rag, tmp_path / "trust.db", judge)
        await trust.update({"asda.md": ASDA})
        await trust.update({"fuel.md": FUEL})
        judge.down = True
        await trust.update({"fuel.md": "New title. " + FUEL})
        assert "fuel.md" in dict((await trust.report())["unused_files"])
        judge.down = False
        await trust.retry()
        assert "Merger [fuel.md]" in await labels(rag)
        assert (await trust.report())["unused_files"] == []
    run(go, tmp_path / "graph")


def test_the_wrong_memory_file_is_not_emptied(tmp_path, capsys):
    async def one(rag):
        protect(rag, tmp_path / "trust.db", FakeJudge()).checker.check(
            [], {"doc-x/other.md": ASDA}, [Thing("Merger", "doc-x/other.md", ASDA)])
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await trust.report()
        assert trust.checker.memory.sources() == {"doc-x/other.md"}
        assert "Nothing was forgotten" in capsys.readouterr().err
    run(one, tmp_path / "graph")


async def picture(rag):
    """Everything in the graph, without the times, LightRAG's own notes and the order of the parts."""
    graph = rag.chunk_entity_relation_graph

    def tidy(data):
        return {k: sorted(v.split("<SEP>")) if isinstance(v, str) else v for k, v in data.items()
                if k not in ("created_at", "truncate")}

    names = await labels(rag)
    things = {n: tidy(await graph.get_node(n)) for n in names}
    links = {tuple(sorted(e)): tidy(await graph.get_edge(*e)) for n in names for e in await graph.get_node_edges(n) or ()}
    tracked = {n: sorted((await rag.entity_chunks.get_by_id(n))["chunk_ids"]) for n in names}
    return things, links, tracked


def test_answers_change_the_graph_and_undoing_them_puts_it_back(tmp_path):
    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", FakeJudge((0.5, 0.95)))
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        questions = Questions(trust.checker)
        before = await picture(rag)

        asked = questions.answer(questions.open()[0], "same")
        await trust.apply_answers()
        joined = await picture(rag)
        assert set(joined[0]) == {"CMA", "Merger"} and len(joined[2]["Merger"]) == 2
        await trust.apply_answers()
        assert await picture(rag) == joined

        questions.undo(asked)
        await trust.apply_answers()
        assert await picture(rag) == before
        assert {e["entity_name"] for e in (await rag.aquery_data("Merger", QueryParam(mode="local")))["data"]["entities"]
                } == {"CMA", "Merger", "Merger [fuel.md]"}

        # A document added after the join stays, and one deleted after it doesn't come back.
        asked = questions.answer(questions.open()[0], "same")
        await trust.apply_answers()
        await rag.ainsert([ASDA + " More on Asda."], file_paths=["more.md"])
        await trust.remove("fuel.md")
        questions.undo(asked)
        await trust.apply_answers()
        assert await labels(rag) == {"CMA", "Merger"}
        assert set((await rag.chunk_entity_relation_graph.get_node("Merger"))["file_path"].split("<SEP>")
                   ) == {"asda.md", "more.md"}
        assert len((await picture(rag))[2]["Merger"]) == 2

        # A file edited after a join goes back to its own piece.
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        asked = questions.answer(questions.open()[0], "same")
        await trust.apply_answers()
        done = await trust.update({"fuel.md": "Second edition. " + FUEL})
        assert done["edited"] == ["fuel.md"] and await labels(rag) == {"CMA", "Merger"}
        questions.undo(asked)
        await trust.apply_answers()
        assert await labels(rag) == {"CMA", "Merger", "Merger [fuel.md]"}
        things, links, _ = await picture(rag)
        assert things["Merger [fuel.md]"]["file_path"] == ["fuel.md"] and "fuel.md" not in things["Merger"]["file_path"]
        assert links["CMA", "Merger [fuel.md]"]["file_path"] == ["fuel.md"]
    run(go, tmp_path / "graph")


def test_undoing_an_older_answer_when_two_joined_things_are_linked(tmp_path):
    class Unsure(FakeJudge):
        def same_thing(self, a, b):
            return 0.5, 0.95, 1

    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", Unsure())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        questions, before = Questions(trust.checker), await picture(rag)
        assert len(before[0]) == 4
        first, second = (questions.answer(q, "same") for q in questions.open())
        await trust.apply_answers()
        assert len((await picture(rag))[0]) == 2
        questions.undo(first)
        await trust.apply_answers()
        middle = await picture(rag)
        assert len(middle[0]) == 3 and len(middle[1]) == 2
        questions.undo(second)
        await trust.apply_answers()
        assert await picture(rag) == before
    run(go, tmp_path / "graph")


def test_two_names_become_one_thing_and_undoing_it_puts_them_back(tmp_path):
    full = "Competition and Markets Authority"

    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([f"Bellis.\n\nThe {full} (CMA) cleared Bellis."], file_paths=["bellis.md"])
        before = await picture(rag)
        assert set(before[0]) == {"CMA", full, "Merger", "Bellis"}

        assert await trust.join_names() == {full: ["CMA"]}
        assert await labels(rag) == {full, "Merger", "Bellis"}
        assert await rag.chunk_entity_relation_graph.has_edge(full, "Merger")
        report = await trust.report()
        assert report["other_names"] == {full: ["CMA"]} and report["kept_apart"] == {}
        answer = trust.annotate(await rag.aquery_data("CMA", QueryParam(mode="local")))
        assert {e["entity_name"]: e.get("other_names") for e in answer["data"]["entities"]}[full] == ["CMA"]
        assert await trust.join_names() == {}

        # A later document that says "CMA" goes to the full name while the build runs.
        await rag.ainsert([FUEL], file_paths=["fuel.md"])
        assert await labels(rag) == {full, "Merger", "Merger [fuel.md]", "Bellis"}
        await trust.remove("fuel.md")
        assert full in await labels(rag) and "CMA" not in await labels(rag)

        questions = Questions(trust.checker)
        questions.undo(questions.answered()[0]["id"])
        await trust.apply_answers()
        assert await picture(rag) == before
        assert await trust.join_names() == {}
    run(go, tmp_path / "graph")


def test_editing_the_domain_file_splits_and_joins_names_in_the_graph(tmp_path):
    full, file = "Competition and Markets Authority", tmp_path / "trust.domain.md"

    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.ainsert([f"Bellis.\n\nThe {full} (CMA) cleared Bellis."], file_paths=["bellis.md"])
        before = await picture(rag)
        await trust.join_names()
        joined, text = await picture(rag), file.read_text()
        assert joined != before and f"- {full} = CMA" in text
        file.write_text(text.replace(" = CMA", ""))
        assert await trust.join_names() == {}
        assert await picture(rag) == before
        file.write_text(text)
        assert await trust.join_names() == {full: ["CMA"]}
        assert await labels(rag) == {full, "Merger", "Bellis"}
    run(go, tmp_path / "graph")


async def build(rag):
    await rag.ainsert([ASDA, FUEL], file_paths=["asda.md", "fuel.md"])


def check_finished(store, checker):
    """A graph LightRAG built without the check, read through its layout."""
    report = store.check(checker)
    assert {id: sorted(len(s) for s in parts.values()) for id, (_, parts) in report.things.items()} == {
        "Merger": [1, 1], "CMA": [2]}
    assert list(report.doubtful_merges) == ["Merger"]
    assert all(source.endswith((".md",)) for source in store.read()[1])


def test_a_finished_graph_in_files(tmp_path, checker):
    run(build, tmp_path / "graph")
    check_finished(connect({"tool": "files", "folder": str(tmp_path / "graph"), "layout": "lightrag"}), checker)


@pytest.mark.skipif("TEST_POSTGRES_URL" not in os.environ, reason="needs TEST_POSTGRES_URL")
def test_a_finished_graph_in_postgres(tmp_path, checker, monkeypatch):
    pytest.importorskip("asyncpg")
    psycopg = pytest.importorskip("psycopg")
    url = os.environ["TEST_POSTGRES_URL"]
    parts = urlsplit(url)
    for name, value in {"HOST": parts.hostname, "PORT": parts.port or 5432, "USER": parts.username,
                        "PASSWORD": parts.password, "DATABASE": parts.path.lstrip("/"), "ENABLE_VECTOR": "false"}.items():
        monkeypatch.setenv(f"POSTGRES_{name}", str(value))
    with psycopg.connect(url) as db:  # left by an earlier run
        for table in ("entity_chunks", "relation_chunks", "doc_chunks", "doc_full", "full_entities", "full_relations",
                      "llm_cache"):
            db.execute(f"DROP TABLE IF EXISTS lightrag_{table}")
    run(build, tmp_path / "graph", kv_storage="PGKVStorage")
    store = connect({"tool": "postgres", "url": "${TEST_POSTGRES_URL}", "layout": "lightrag-postgres"})
    check_finished(store, checker)
    assert [(f.thing, f.other) for f in store.read()[0]] == [("CMA", "Merger")]


def pages(folder, files):
    folder.mkdir(exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text)
        os.utime(folder / name, (1, 1 + len(text)))   # long ago, so it isn't taken for a file still being written
    return folder


def test_a_folder_is_followed(tmp_path):
    async def go(rag):
        trust, docs = protect(rag, tmp_path / "trust.db", FakeJudge()), tmp_path / "docs"
        await rag.ainsert(["Tesco was put in by hand."], file_paths=["elsewhere.md"])   # never in the folder
        pages(docs, {"asda.md": ASDA, "fuel.md": FUEL, "blank.md": "This page is blank.", "copy.md": FUEL})
        (docs / "scan.pdf").write_bytes(b"%PDF")

        async def turn():
            return await trust.follow(docs, every=0, once=True)

        done = await turn()
        assert done["added"] == ["asda.md", "blank.md", "copy.md"] and done["copies"] == {"fuel.md": "copy.md"}
        assert done["unreadable"].keys() == {"scan.pdf"} and done["missing"] == ["elsewhere.md"]
        assert await turn() is None

        pages(docs, {"asda.md": ASDA + " Tesco watched.", "news.md": FUEL_NEWS})
        (docs / "copy.md").unlink()
        done = await turn()
        assert done["edited"] == ["asda.md"] and done["added"] == ["fuel.md", "news.md"] and done["removed"] == ["copy.md"]
        assert "Tesco" in await labels(rag)    # its document was never in the folder, so it wasn't for us to remove
        assert await turn() is None

        (docs / "news.md").rename(docs / "report.md")
        done = await turn()
        assert done["added"] == ["report.md"] and done["removed"] == ["news.md"] and not done["failed"]
        assert await turn() is None
        assert {s.split("/")[1] for s in trust.checker.memory.sources()} == {"asda.md", "fuel.md", "report.md", "elsewhere.md"}
    run(go, tmp_path / "graph")


def test_files_that_do_not_fit_the_limit_wait(tmp_path):
    class Hosted(FakeJudge):
        host, is_local = "api.typesafe.ai", False

    def agree(limit):
        memory = Memory(tmp_path / "trust.db")
        memory.log("agreed", host=Hosted.host, model="m", tokens=0, build=True, limit=limit)
        memory.close()

    async def go(rag):
        docs = pages(tmp_path / "docs", {"asda.md": ASDA})
        agree(None)
        with pytest.raises(NotAgreed, match="--limit"):
            await protect(rag, tmp_path / "trust.db", Hosted()).follow(docs, once=True)
        agree(500)
        trust = protect(rag, tmp_path / "trust.db", Hosted())
        await trust.update(docs)
        pages(docs, {"asda.md": ASDA + " x" * 9000, "fuel.md": FUEL})
        with pytest.raises(Exception, match="wait for the next try: asda.md, fuel.md"):
            await trust.follow(docs, every=0, once=True)
        assert "Merger" in await labels(rag)      # the old version stays until there is room for the new one
        agree(10**9)
        trust = protect(rag, tmp_path / "trust.db", Hosted())
        done = await trust.follow(docs, every=0, once=True)
        assert done["edited"] == ["asda.md"] and done["added"] == ["fuel.md"]
    run(go, tmp_path / "graph")


def test_a_file_that_failed_is_run_again_by_the_next_update(tmp_path):
    class Away(FakeJudge):
        away = True

        def same_thing(self, a, b):
            if self.away:
                raise JudgeError("away")
            return super().same_thing(a, b)

    async def go(rag):
        judge = Away()
        trust, docs = protect(rag, tmp_path / "trust.db", judge), pages(tmp_path / "docs", {"asda.md": ASDA})
        await trust.update(docs)
        pages(docs, {"fuel.md": FUEL})
        done = await trust.update(docs)
        assert [name for name, _ in done["failed"]] == ["fuel.md"]
        judge.away = False
        done = await trust.update(docs)
        assert done["retried"] == ["fuel.md"] and not done["failed"]
        assert "Merger [fuel.md]" in await labels(rag)
        assert (await trust.update(docs))["same"] == ["asda.md", "fuel.md"]
    run(go, tmp_path / "graph")


def test_what_an_agent_adds_says_not_checked(tmp_path):
    async def go(rag):
        trust = protect(rag, tmp_path / "trust.db", FakeJudge())
        await rag.ainsert([ASDA], file_paths=["asda.md"])
        await rag.acreate_entity("Bellis", {"entity_type": "company", "description": "Said to be a buyer."})
        await rag.acreate_relation("Bellis", "CMA", {"description": "Said to be under review.", "keywords": "review"})
        report = await trust.report()
        assert report["no_source"].keys() == {"Bellis"} and report["things"]["Bellis"].label == NOT_CHECKED
        assert "no source text" in report["things"]["Bellis"].why and report["things"]["CMA"].label == BACKED
        answer = trust.annotate(await rag.aquery_data("Merger", QueryParam(mode="local")))
        why = {e["entity_name"]: e["trust_why"] for e in answer["data"]["entities"]}
        assert "no source text" in why["Bellis"] and "no source text" not in why["CMA"]
        links = {frozenset((r["src_id"], r["tgt_id"])): r["trust_why"] for r in answer["data"]["relationships"]}
        assert "no source text" in links[frozenset(("Bellis", "CMA"))]


def test_a_finished_graph_is_fixed_by_building_a_second_one(tmp_path):
    from graphsure import Checker
    from graphsure.connectors.copies import rebuilds
    from graphsure.connectors.lightrag import fixed_copy
    from graphsure.fixes import Fixes, FixError

    joined = "The Competition and Markets Authority (CMA) reviewed Bellis."

    async def go(rag):
        await rag.ainsert([ASDA, FUEL, FUEL_NEWS, joined], file_paths=["asda.md", "fuel.md", "news.md", "bellis.md"])
        assert await labels(rag) == {"CMA", "Merger", "Bellis", "Competition and Markets Authority"}

        def held():   # all but the file where LightRAG lists its workspaces
            return {p.name: p.read_bytes() for p in (tmp_path / "graph").glob("*.*")
                    if p.is_file() and "lock" not in p.name and p.name != "config_storage_anchor.json"}
        before = held()
        judge = FakeJudge()
        store, checker = connect({"tool": "files", "folder": str(tmp_path / "graph"), "layout": "lightrag"}), Checker(judge=judge)
        store.check(checker)
        fixes = Fixes(store, checker)
        with pytest.raises(FixError, match="fixed_copy"):
            fixes.make()
        assert rebuilds(store) == "lightrag" and {x["kind"] for x in fixes.plan()["clear"]} == {"split", "join"}
        fixes.agree()
        asked, read = len(judge.asked), []

        async def no_reader(prompt, **kwargs):
            read.append(prompt)
            return await reader(prompt, **kwargs)
        copy = LightRAG(working_dir=str(tmp_path / "graph"), workspace="fixed", llm_model_func=no_reader,
                        entity_extract_max_gleaning=0, tokenizer=Tokenizer("letters", Letters()),
                        embedding_func=EmbeddingFunc(embedding_dim=4, max_token_size=8000, func=embed))
        await copy.initialize_storages()
        done = await fixed_copy(rag, copy, fixes)
        assert done == {"documents": 4, "failed": {}} and len(judge.asked) == asked
        assert not [p for p in read if "Input Text" in p], "the documents were read again"
        full, graph = "Competition and Markets Authority", copy.chunk_entity_relation_graph
        merger = await labels(copy) - {full, "Bellis"}
        assert len(merger) == 2 and "Merger" in merger
        assert all([await graph.has_edge(full, m) for m in merger])
        with pytest.raises(FixError, match="already"):
            await fixed_copy(rag, copy, fixes)
        with pytest.raises(FixError, match="workspace of its own"):
            await fixed_copy(rag, rag, fixes)
        await copy.finalize_storages()
        assert held() == before
    run(go, tmp_path / "graph")
