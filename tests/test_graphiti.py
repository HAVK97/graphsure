"""Real Graphiti on a real Neo4j and FalkorDB, with a pretend AI that reads the text and a pretend judge.

It empties the databases it is given, the same ones as test_stores.py."""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("GRAPHITI_TELEMETRY_ENABLED", "false")
pytest.importorskip("graphiti_core")
from graphiti_core import Graphiti
from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.embedder.client import EMBEDDING_DIM, EmbedderClient
from graphiti_core.llm_client import LLMRuntime, LLMTransport
from graphiti_core.llm_client.client import LLMClient
from graphiti_core.nodes import EpisodeType
from graphiti_core.utils.bulk_utils import RawEpisode

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge
from graphsure import Checker, Questions
from graphsure.connectors import connect
from graphsure.connectors.graphiti import protect
from graphsure.fixes import Fixes

GROUP = "trust-test"
NAMES = ("Merger", "CMA")
FACT = "The CMA led the review of the Merger"
OTHER = "Merger [fuel.md]"


class PretendAI(LLMClient):
    """Finds two names and one fact. Like the real one, it joins things that have the same name."""

    def __init__(self):
        super().__init__(None)

    async def _generate_response(self, messages, response_model=None, max_tokens=0, model_size=None, *, model=None):
        said = "\n".join(m.content for m in messages)
        kind = response_model.__name__ if response_model else ""
        fact = {"source_entity_name": "CMA", "target_entity_name": "Merger", "relation_type": "REVIEWED", "fact": FACT}
        text = re.search(r"<(TEXT|CURRENT_?\s?MESSAGE|EPISODE|JSON)>(.*?)</\1>", said, re.S)
        found = [{"name": n, "entity_type_id": 0} for n in NAMES if n in (text[2] if text else said)]
        if kind == "NodeResolutions":
            new, old = (json.loads(re.search(rf"<{tag}>(.*?)</{tag}>", said, re.S)[1])
                        for tag in ("ENTITIES", "EXISTING ENTITIES"))
            ids = {o["name"]: o["candidate_id"] for o in old}
            return {"entity_resolutions": [{"id": n["id"], "name": n["name"], "duplicate_candidate_id": ids.get(n["name"], -1)}
                                           for n in new]}
        return {
            "ExtractedEntities": {"extracted_entities": found},
            "ExtractedEdges": {"edges": [fact] if len(found) == 2 else []},
            "CombinedExtraction": {"extracted_entities": found, "edges": [fact] if len(found) == 2 else []},
            "EdgeDuplicate": {"duplicate_facts": [], "contradicted_facts": []},
            "SummarizedEntities": {"summaries": []},
            "BatchEdgeTimestamps": {"timestamps": []},
        }.get(kind, {})


class Alike(EmbedderClient):
    async def create(self, input_data):
        return [1.0] * EMBEDDING_DIM

    async def create_batch(self, input_data_list):
        return [[1.0] * EMBEDDING_DIM for _ in input_data_list]


class NoRanking(CrossEncoderClient):
    async def rank(self, query, passages):
        return [(p, 1.0) for p in passages]


def driver(tool):
    if tool == "neo4j":
        if not os.environ.get("TEST_NEO4J_URL"):
            pytest.skip("TEST_NEO4J_URL is not set")
        from graphiti_core.driver.neo4j_driver import Neo4jDriver

        return Neo4jDriver(os.environ["TEST_NEO4J_URL"], *os.environ["TEST_NEO4J_AUTH"].split("/"))
    if not os.environ.get("TEST_FALKORDB_PORT"):
        pytest.skip("TEST_FALKORDB_PORT is not set")
    from graphiti_core.driver.falkordb_driver import FalkorDriver

    return FalkorDriver(host="localhost", port=int(os.environ["TEST_FALKORDB_PORT"]))


class Graph:
    def __init__(self, tool, graphiti, trust):
        self.tool, self.graphiti, self.trust, self.ids = tool, graphiti, trust, {}
        self.db = graphiti._resolve_request_scope(GROUP)[1]

    async def add(self, name, text, source=EpisodeType.text):
        day = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=len(self.ids))
        result = await self.graphiti.add_episode(name=name, episode_body=text, source_description="test",
                                                 reference_time=day, source=source, group_id=GROUP)
        self.ids[name] = result.episode.uuid

    async def things(self):
        """{thing: the episodes that mention it}"""
        rows, _, _ = await self.db.execute_query(
            "MATCH (n:Entity {group_id: $g}) OPTIONAL MATCH (e:Episodic)-[:MENTIONS]->(n) "
            "RETURN n.name AS name, collect(e.name) AS episodes", g=GROUP)
        assert len(rows) == len({r["name"] for r in rows}), rows
        return {r["name"]: set(r["episodes"]) for r in rows}

    async def facts(self, joined=False):
        """{thing the regulator reviewed: the episodes that say so}. Joined things keep a copy of the fact each."""
        names = {id: name for name, id in self.ids.items()}
        rows, _, _ = await self.db.execute_query(
            "MATCH (a:Entity {group_id: $g})-[r:RELATES_TO]->(b:Entity) WHERE a.name = 'CMA' "
            "RETURN b.name AS name, r.episodes AS episodes", g=GROUP)
        assert joined or len(rows) == len({r["name"] for r in rows}), rows
        return {r["name"]: {names[e] for x in rows if x["name"] == r["name"] for e in x["episodes"]} for r in rows}

    async def clear(self):
        await self.db.execute_query("MATCH (n) DETACH DELETE n")


@asynccontextmanager
async def graph(tool, tmp_path, checked=True):
    graphiti = Graphiti(driver(tool), embedder=Alike(), cross_encoder=NoRanking(),
                        llm_runtime=LLMRuntime(LLMTransport(PretendAI()).model("pretend")))
    trust = protect(graphiti, tmp_path / "trust.db", FakeJudge()) if checked else None
    it = Graph(tool, graphiti, trust)
    await graphiti.build_indices_and_constraints()
    await it.clear()
    try:
        yield it
    finally:
        await it.clear()
        await graphiti.close()


@pytest.fixture(params=["neo4j", "falkordb"])
def tool(request):
    return request.param


APART = {"Merger": {"asda.md"}, OTHER: {"fuel.md", "news.md"}}


def test_without_the_check_they_are_joined(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path, checked=False) as g:
            await g.add("asda.md", ASDA)
            await g.add("fuel.md", FUEL)
            assert (await g.things())["Merger"] == {"asda.md", "fuel.md"}

    asyncio.run(run())


def test_kept_apart_rejoined_undone_and_removed(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path) as g:
            for name, text in (("asda.md", ASDA), ("fuel.md", FUEL), ("news.md", FUEL_NEWS)):
                await g.add(name, text)
            await g.add("empty.md", "Nothing here.")
            everyone = {"asda.md", "fuel.md", "news.md"}
            assert await g.things() == {**APART, "CMA": everyone}
            assert await g.facts() == APART
            report = await g.trust.report()
            assert list(report["kept_apart"]) == [OTHER]
            assert report["unused_files"] == ["empty.md"] and report["not_checked"] == []

            await g.trust.rejoin(OTHER)
            assert await g.things() == {"Merger": everyone, "CMA": everyone}
            assert await g.facts(joined=True) == {"Merger": everyone}
            Questions(g.trust.checker).undo(g.trust.checker.memory.asked()[-1]["id"])
            await g.trust.apply_answers()
            assert await g.things() == {**APART, "CMA": everyone}
            assert await g.facts() == APART

            await g.graphiti.remove_episode(g.ids["news.md"], GROUP)
            assert (await g.things())[OTHER] == {"fuel.md"}
            assert not any("news" in s for s in g.trust.checker.memory.sources())

    asyncio.run(run())


def test_added_in_bulk(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path) as g:
            day = datetime(2026, 1, 1, tzinfo=timezone.utc)
            await g.graphiti.add_episode_bulk(
                [RawEpisode(name=n, content=t, source_description="test", source=EpisodeType.text, reference_time=day)
                 for n, t in (("asda.md", ASDA), ("fuel.md", FUEL), ("news.md", FUEL_NEWS))], group_id=GROUP)
            things = await g.things()
            assert things.pop("CMA") == {"asda.md", "fuel.md", "news.md"}
            assert sorted(map(sorted, things.values())) == [["asda.md"], ["fuel.md", "news.md"]]

    asyncio.run(run())


def test_a_graph_first_built_without_the_check(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path, checked=False) as g:
            await g.add("asda.md", ASDA)
            g.trust = protect(g.graphiti, tmp_path / "late.db", FakeJudge())
            await g.add("fuel.md", FUEL)
            assert {n: e for n, e in (await g.things()).items() if n != "CMA"} == {"Merger": {"asda.md"}, OTHER: {"fuel.md"}}

    asyncio.run(run())


def test_chat_is_left_as_graphiti_decided_and_reported(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path) as g:
            await g.add("asda.md", ASDA)
            await g.add("chat 1", "Ann: " + FUEL, EpisodeType.message)
            assert (await g.things())["Merger"] == {"asda.md", "chat 1"}
            assert not any("chat" in s for s in g.trust.checker.memory.sources())
            assert (await g.trust.report())["not_checked"] == ["chat 1"]

    asyncio.run(run())


def test_nothing_is_saved_when_the_judge_fails(tool, tmp_path):
    async def run():
        async with graph(tool, tmp_path) as g:
            await g.add("asda.md", ASDA)
            before, judge = (await g.things(), await g.facts()), g.trust.checker.judge

            class Broken(FakeJudge):
                def same_thing(self, a, b):
                    raise ConnectionError("no answer")

            g.trust.checker.judge = Broken()
            with pytest.raises(Exception, match="no answer"):
                await g.add("fuel.md", FUEL)
            assert (await g.things(), await g.facts()) == before
            g.trust.checker.judge = judge
            await g.add("fuel.md", FUEL)
            assert (await g.things())[OTHER] == {"fuel.md"}

    asyncio.run(run())


def test_checking_a_finished_graph(tool, tmp_path, monkeypatch):
    async def build():
        async with graph(tool, tmp_path, checked=False) as g:
            await g.add("asda.md", ASDA)
            await g.add("fuel.md", FUEL)
            await g.add("empty.md", "Nothing here.")
            await asyncio.to_thread(check)

    def check():
        if tool == "neo4j":
            user, password = os.environ["TEST_NEO4J_AUTH"].split("/")
            monkeypatch.setenv("NEO4J_PASSWORD", password)
            where = {"url": os.environ["TEST_NEO4J_URL"], "user": user, "password": "${NEO4J_PASSWORD}"}
        else:
            where = {"graph": GROUP, "port": int(os.environ["TEST_FALKORDB_PORT"])}
        store = connect({"tool": tool, "layout": "graphiti", **where})
        checker = Checker(judge=FakeJudge())
        report = store.check(checker)
        assert [label.label for label, parts in report.things.values() if len(parts) > 1] == ["unconfirmed"]
        assert len(report.links) == 1
        assert [s.split("/")[-1] for s in report.unused_sources] == ["empty.md"]
        fix(store, checker)
        checker.close()

    def fix(store, checker):
        """A corrected copy: one fact for each deal, and every id that Graphiti repeats on its links still fits."""
        to = os.environ.get("TEST_NEO4J_COPY_URL")
        if tool == "neo4j":
            if not to:
                return
            store = connect({**store.mapping, "copy": {"url": to}})
            connect({**store.mapping, "url": to})._write("MATCH (n) DETACH DELETE n")
        fixes = Fixes(store, checker)
        done = fixes.make()
        assert done["split"] == 1 and done["things"] == done["things_before"] + 1
        copy = connect(done["mapping"])
        rows = copy._rows("MATCH (a:Entity)-[r:RELATES_TO]->(b:Entity) RETURN b.name, r.uuid, r.episodes, b.uuid, "
                          "r.source_node_uuid, a.uuid, r.target_node_uuid")
        assert len(rows) == len({r[1] for r in rows}) == 2 and len({r[0] for r in rows}) == 2
        assert all(len(r[2]) == 1 for r in rows) and not {*rows[0][2]} & {*rows[1][2]}
        for _, _, _, b, source, a, target in rows:
            assert source in (None, a) and target in (None, b)
        assert len(copy._rows("MATCH (:Episodic)-[r:MENTIONS]->(n) RETURN r.uuid")) == len(
            store._rows("MATCH (:Episodic)-[r:MENTIONS]->(n) RETURN r.uuid"))
        fixes.remove()

    asyncio.run(build())
