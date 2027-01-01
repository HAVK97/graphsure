"""Neo4j's own builder on a real Neo4j, with a pretend AI that reads the text and a pretend judge.

It empties the database it is given, the same one as test_stores.py. It needs APOC, as the builder does."""

import asyncio
import json
import os
import re
import warnings

import pytest

pytest.importorskip("neo4j_graphrag")
warnings.filterwarnings("ignore")
import neo4j
from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline
from neo4j_graphrag.llm import LLMInterface, LLMResponse

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge
from graphsure import Checker, Questions
from graphsure.connectors import connect
from graphsure.connectors.neo4j_graphrag import _whole, protect

LONG = "Competition and Markets Authority"
NAMES = ("Merger", "CMA", LONG)
SPELLED = f"Who does what.\n\nThe {LONG} (CMA) looks at mergers. The CMA led the review."


class PretendAI(LLMInterface):
    """Finds the names, and says that the regulator reviewed the Merger. Its descriptions hold the first words it read."""

    def __init__(self):
        super().__init__("pretend")

    def invoke(self, input, *args, **kwargs):
        text = str(input).rsplit("Input text:", 1)[-1].strip()
        found = [n for n in NAMES if re.search(rf"\b{n}\b", text)]
        nodes = [{"id": n, "label": "Event" if n == "Merger" else "Body",
                  "properties": {"name": n, "description": text[:12]}} for n in found]
        links = [{"type": "REVIEWED", "start_node_id": n, "end_node_id": "Merger", "properties": {}}
                 for n in found if n != "Merger" and "Merger" in found]
        return LLMResponse(content=json.dumps({"nodes": nodes, "relationships": links}))

    async def ainvoke(self, input, *args, **kwargs):
        return self.invoke(input)


class Alike(Embedder):
    def embed_query(self, text):
        return [0.0, 1.0]


class Down(FakeJudge):
    def same_thing(self, a, b):
        raise ConnectionError("The judge can't be reached.")


class Graph:
    def __init__(self, driver, tmp_path):
        self.driver, self.path = driver, tmp_path / "trust.db"

    def pipeline(self, judge=None, checked=True, **options):
        made = SimpleKGPipeline(llm=PretendAI(), driver=self.driver, embedder=Alike(), from_file=False, on_error="RAISE",
                                schema="FREE", **options)
        self.trust = protect(made, self.path, judge or FakeJudge()) if checked else None
        return made

    def add(self, pipeline, **files):
        async def run():
            for name, text in files.items():
                await pipeline.run_async(text=text, file_path=f"{name}.md")
        asyncio.run(run())

    def rows(self, query, **values):
        return [tuple(r.values()) for r in self.driver.execute_query(query, values).records]

    def things(self):
        """{thing: the documents that mention it}"""
        rows = self.rows("MATCH (e:__Entity__) OPTIONAL MATCH (e)-[:FROM_CHUNK]->()-[:FROM_DOCUMENT]->(d) "
                         "RETURN e.name, collect(DISTINCT d.path)")
        assert len(rows) == len({name for name, _ in rows}), rows
        return {name: {p.removesuffix(".md") for p in paths} for name, paths in rows}

    def links(self):
        """{(one end, other end): the documents that say so}"""
        rows = self.rows("MATCH (a:__Entity__)-[r:REVIEWED]->(b) RETURN a.name, b.name, r.trust_from")
        assert len(rows) == len({row[:2] for row in rows}), rows
        return {(a, b): {x.split("\n")[0].split("/")[1].removesuffix(".md") for x in came or ()} for a, b, came in rows}

    def about(self, name):
        return self.rows("MATCH (e:__Entity__ {name: $name}) RETURN e.description", name=name)[0][0]


@pytest.fixture
def graph(tmp_path):
    url = os.environ.get("TEST_NEO4J_URL") or pytest.skip("TEST_NEO4J_URL is not set")
    with neo4j.GraphDatabase.driver(url, auth=tuple(os.environ["TEST_NEO4J_AUTH"].split("/")),
                                    notifications_min_severity="OFF") as driver:
        driver.execute_query("MATCH (n) DETACH DELETE n")
        yield Graph(driver, tmp_path)
        driver.execute_query("MATCH (n) DETACH DELETE n")


OTHER = "Merger [fuel.md]"
APART = {"Merger": {"asda"}, OTHER: {"fuel", "news"}, "CMA": {"asda", "fuel", "news"}}
LINKS = {("CMA", "Merger"): {"asda"}, ("CMA", OTHER): {"fuel", "news"}}


def test_without_the_check_they_are_joined(graph):
    graph.add(graph.pipeline(checked=False), asda=ASDA, fuel=FUEL)
    assert graph.things() == {"Merger": {"asda", "fuel"}, "CMA": {"asda", "fuel"}}


def test_kept_apart_with_their_own_links(graph):
    graph.add(graph.pipeline(), asda=ASDA, fuel=FUEL, news=FUEL_NEWS)
    assert graph.things() == APART and graph.links() == LINKS
    report = asyncio.run(graph.trust.report())
    assert set(report["kept_apart"]) == {OTHER} and not report["unused_files"]


def test_a_later_pipeline_with_the_same_memory_goes_on(graph):
    graph.add(graph.pipeline(), asda=ASDA)
    graph.add(graph.pipeline(), fuel=FUEL)
    graph.add(graph.pipeline(), news=FUEL_NEWS)
    assert graph.things() == APART and graph.links() == LINKS


def test_side_by_side(graph):
    async def run():
        pipeline = graph.pipeline()
        await asyncio.gather(*(pipeline.run_async(text=t, file_path=f"{n}.md")
                               for n, t in {"asda": ASDA, "fuel": FUEL, "news": FUEL_NEWS}.items()))
    asyncio.run(run())
    things = graph.things()
    assert {"asda"} in things.values() and {"fuel", "news"} in things.values() and len(things) == 3


def test_texts_without_a_file_name_are_separate_documents(graph):
    pipeline = graph.pipeline()

    async def run():
        for text in (ASDA, FUEL):
            await pipeline.run_async(text=text)
    asyncio.run(run())
    assert set(graph.things()) == {"Merger", "Merger [document.txt]", "CMA"}


def test_the_same_file_again_asks_nothing(graph):
    judge = FakeJudge()
    pipeline = graph.pipeline(judge)
    graph.add(pipeline, asda=ASDA, fuel=FUEL)
    asked = len(judge.asked)
    graph.add(pipeline, fuel=FUEL)
    assert len(judge.asked) == asked and set(graph.things()) == {"Merger", OTHER, "CMA"}


def test_judge_out_of_reach_saves_nothing(graph):
    graph.add(graph.pipeline(), asda=ASDA)
    before = graph.rows("MATCH (n) RETURN count(n)")
    with pytest.raises(Exception, match="reached"):
        graph.add(graph.pipeline(Down()), fuel=FUEL)
    assert graph.rows("MATCH (n) RETURN count(n)") == before
    assert len(graph.trust.checker.memory.sources()) == 1
    graph.add(graph.pipeline(), fuel=FUEL, news=FUEL_NEWS)
    assert graph.things() == APART


def test_a_failed_save_is_forgotten(graph, monkeypatch):
    pipeline = graph.pipeline()
    monkeypatch.setattr("neo4j_graphrag.components.kg_writer.upsert_relationship_query", lambda **_: "NOT CYPHER")
    graph.add(pipeline, asda=ASDA)
    assert not graph.trust.checker.memory.sources()


def test_a_graph_from_before_the_check(graph):
    graph.add(graph.pipeline(checked=False), asda=ASDA)
    graph.add(graph.pipeline(), fuel=FUEL, news=FUEL_NEWS)
    assert graph.things() == APART
    assert graph.links() == {**LINKS, ("CMA", "Merger"): set()}


def test_documents_added_while_the_check_was_off(graph):
    graph.add(graph.pipeline(), asda=ASDA)
    graph.add(graph.pipeline(checked=False), spelled=SPELLED)
    graph.add(graph.pipeline(), fuel=FUEL)
    assert len(graph.trust.checker.memory.mentions("CMA")) == 3


def test_a_deleted_document_is_forgotten(graph):
    graph.add(graph.pipeline(), asda=ASDA)
    graph.driver.execute_query("MATCH (n) DETACH DELETE n")
    graph.add(graph.pipeline(), fuel=FUEL)
    assert set(graph.things()) == {"Merger", "CMA"}


def test_a_memory_file_of_another_graph(graph):
    graph.add(graph.pipeline(), asda=ASDA)
    graph.driver.execute_query("MATCH (n) DETACH DELETE n")
    graph.add(graph.pipeline(checked=False), fuel=FUEL)
    with pytest.raises(Exception, match="another one"):
        graph.add(graph.pipeline(), news=FUEL_NEWS)


def test_rejoin_then_undo(graph):
    graph.add(graph.pipeline(), asda=ASDA, fuel=FUEL)
    graph.rows("MATCH (e {name: $n}) CREATE (e)-[:NOTED {by: 'me'}]->(:Note {text: 'mine'})", n=OTHER)
    told = graph.about(OTHER)
    assert asyncio.run(graph.trust.rejoin(OTHER)) == "Merger"
    assert graph.things() == {"Merger": {"asda", "fuel"}, "CMA": {"asda", "fuel"}}
    assert graph.links() == {("CMA", "Merger"): {"asda", "fuel"}}
    assert graph.rows("MATCH (e)-[r:NOTED]->(n) RETURN e.name, r.by, n.text") == [("Merger", "me", "mine")]
    graph.add(graph.pipeline(), news=FUEL_NEWS)   # read while they were joined
    asked = graph.trust.checker.memory.asked()[-1]["id"]
    Questions(graph.trust.checker).undo(asked)
    graph.trust.apply_answers()
    things = graph.things()
    assert things["Merger"] >= {"asda"} and "fuel" in things[OTHER] and "asda" not in things[OTHER]
    assert graph.about(OTHER) == told
    links = graph.links()
    assert links["CMA", "Merger"] == {"asda"} and links["CMA", OTHER] == {"fuel"}


def test_two_names_joined_then_undone(graph):
    graph.add(graph.pipeline(), asda=ASDA, spelled=SPELLED.replace("mergers", "the Merger"))
    things, links = graph.things(), graph.links()
    assert set(things) == {"Merger", "CMA", LONG}
    assert asyncio.run(graph.trust.join_names()) == {LONG: ["CMA"]}
    assert graph.things() == {"Merger": {"asda", "spelled"}, LONG: {"asda", "spelled"}}
    assert graph.links() == {(LONG, "Merger"): {"asda", "spelled"}}
    graph.add(graph.pipeline(), fuel=FUEL)
    assert graph.things()[LONG] >= {"asda", "spelled"}
    before = {k: v - {"fuel"} for k, v in graph.things().items()}
    row = next(r for r in graph.trust.checker.memory.asked() if r["joined"])
    Questions(graph.trust.checker).undo(row["id"])
    graph.trust.apply_answers()
    now = {k: v - {"fuel"} for k, v in graph.things().items() if k != OTHER}
    assert before and now == things
    assert {k: v for k, v in graph.links().items() if OTHER not in k and "fuel" not in v} == links
    graph.trust.apply_answers()   # nothing left to do
    assert {k: v - {"fuel"} for k, v in graph.things().items() if k != OTHER} == things


def test_an_interrupted_join_changes_nothing(graph, monkeypatch):
    graph.add(graph.pipeline(), asda=ASDA, fuel=FUEL)
    before = graph.things(), graph.links()
    real = neo4j.ManagedTransaction.run

    def run(tx, query, *args, **values):
        if "DETACH DELETE" in query:
            raise RuntimeError("stopped")
        return real(tx, query, *args, **values)

    with monkeypatch.context() as patch:
        patch.setattr(neo4j.ManagedTransaction, "run", run)
        with pytest.raises(RuntimeError, match="stopped"):
            asyncio.run(graph.trust.rejoin(OTHER))
    assert (graph.things(), graph.links()) == before
    graph.trust.apply_answers()
    assert graph.things()["Merger"] == {"asda", "fuel"}


def test_the_finished_graph_knows_where_links_came_from(graph, monkeypatch):
    graph.add(graph.pipeline(), asda=ASDA, fuel=FUEL, news=FUEL_NEWS)
    user, password = os.environ["TEST_NEO4J_AUTH"].split("/")
    monkeypatch.setenv("NEO4J_PASSWORD", password)
    store = connect({"tool": "neo4j", "url": os.environ["TEST_NEO4J_URL"], "user": user, "password": "${NEO4J_PASSWORD}"})
    facts, sources, _ = store.read()
    assert len(sources) == 3 and {f.source.split("/")[1] for f in facts} == {"asda.md", "fuel.md", "news.md"}
    assert not store.check(Checker(judge=FakeJudge())).doubtful_merges


def test_files_that_added_nothing(graph):
    graph.add(graph.pipeline(), empty="Nothing to see here.", asda=ASDA)
    assert asyncio.run(graph.trust.report())["unused_files"] == ["empty.md"]


def test_pipelines_it_does_not_fit(graph):
    from neo4j_graphrag.components.kg_writer import Neo4jWriter
    from neo4j_graphrag.components.resolver import FuzzyMatchResolver
    from neo4j_graphrag.experimental.pipeline import Pipeline

    pipeline = graph.pipeline()
    with pytest.raises(ValueError, match="already checked"):
        protect(pipeline, graph.path, FakeJudge())
    own = Pipeline()
    with pytest.raises(ValueError, match="Neo4jWriter"):
        protect(own, graph.path, FakeJudge())
    own.add_component(Neo4jWriter(graph.driver), "writer")
    fuzzy = object.__new__(FuzzyMatchResolver)
    own.add_component(fuzzy, "resolver")
    with pytest.raises(ValueError, match="look alike"):
        protect(own, graph.path, FakeJudge())


def test_passages_that_overlap_make_the_document_again():
    text = "The quick brown fox jumps over a lazy dog, then rests under the old oak tree by the river until the sun goes down."
    assert _whole([text[:60], text[35:90], text[62:]]) == text
    assert _whole(["One.", "Two."]) == "One.\nTwo."
