"""Real GraphRAG builds, with a pretend AI that reads the text and a pretend judge."""

import asyncio
import re

import pytest

pytest.importorskip("graphrag")
from graphrag.api import build_index
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag.index.workflows.factory import PipelineFactory
from graphrag_llm.completion import register_completion
from graphrag_llm.completion.mock_llm_completion import MockLLMCompletion
from graphrag_llm.utils import create_completion_response

from conftest import ASDA, FUEL, FUEL_NEWS, FakeJudge
from graphsure import Questions
from graphsure.connectors import connect
from graphsure.connectors.graphrag import protect

FILES = {"asda.txt": ASDA, "fuel.txt": FUEL}
AUTHORITY = "Competition and Markets Authority"


class PretendAI(MockLLMCompletion):
    """Finds the names below in a passage, and links the regulator to the merger."""

    async def completion_async(self, /, messages, **_):
        said = messages if isinstance(messages, str) else str(messages[-1])
        text = said[said.rfind("PASSAGE:"):]
        found = [n for n in ("Merger", "CMA", AUTHORITY) if n in text]
        records = [f'("entity"<|>{n}<|>THING<|>{n} here)' for n in found]
        if "Merger" in found:
            records += [f'("relationship"<|>{n}<|>Merger<|>{n} led the review<|>5)' for n in found[1:]]
        return create_completion_response("##".join(records) or "a summary")


@pytest.fixture
def project(tmp_path):
    register_completion("pretend", PretendAI)
    (tmp_path / "prompt.txt").write_text("{entity_types} PASSAGE: {input_text}")
    (tmp_path / "input").mkdir()
    for name, text in FILES.items():
        (tmp_path / "input" / name).write_text(text)
    config = GraphRagConfig(**{
        "completion_models": {"default_completion_model": {
            "type": "pretend", "model_provider": "openai", "model": "x", "api_key": "x", "mock_responses": ["x"]}},
        "embedding_models": {"default_embedding_model": {"model_provider": "openai", "model": "x", "api_key": "x"}},
        "extract_graph": {"prompt": str(tmp_path / "prompt.txt"), "max_gleanings": 0},
        "input": {"type": "text"},
        "input_storage": {"base_dir": str(tmp_path / "input")},
        "output_storage": {"base_dir": str(tmp_path / "output")},
        "update_output_storage": {"base_dir": str(tmp_path / "update")},
        "cache": {"type": "none"},
        "reporting": {"base_dir": str(tmp_path / "logs")},
    })
    return config, tmp_path


READ = ["create_base_text_units", "create_final_documents", "extract_graph", "finalize_graph", "create_final_text_units"]


def build(project, update=False):
    """The steps up to the graph itself. What follows (community reports, embeddings) needs a real AI."""
    config, folder = project
    config.workflows = (["load_update_documents", *READ, "update_final_documents", "update_entities_relationships",
                         "update_text_units", "update_clean_state"] if update else ["load_input_documents", *READ])
    for result in asyncio.run(build_index(config, is_update_run=update)):
        if result.error:
            raise result.error
    store = connect({"tool": "files", "folder": str(folder / "output"), "layout": "graphrag"})
    links, _, things = store.read()
    return {t.name for t in things}, {(l.thing, l.other) for l in links}


def split(trust):
    """The two mergers. GraphRAG reads documents in its own order, so either of them can be the one that is renamed."""
    (other,) = trust.report()["kept_apart"]
    assert other in ("MERGER [asda.txt]", "MERGER [fuel.txt]")
    return {"MERGER", other}


@pytest.fixture
def trust(project):
    trust = protect(project[1] / "trust.db", FakeJudge())
    yield trust
    trust.stop()
    trust.checker.close()


def test_without_the_check_they_are_joined(project):
    assert build(project)[0] == {"MERGER", "CMA"}


def test_kept_apart_with_their_own_links(project, trust):
    things, links = build(project)
    assert things == split(trust) | {"CMA"}
    assert links == {("CMA", merger) for merger in split(trust)}
    assert not trust.report()["unused_files"]


def test_an_update_keeps_the_names(project, trust):
    before, _ = build(project)
    (project[1] / "input" / "news.txt").write_text(FUEL_NEWS)
    (project[1] / "input" / "empty.txt").write_text("Nothing here.")
    assert build(project, update=True)[0] == before
    assert trust.report()["unused_files"] == ["empty.txt"]


def test_an_update_of_a_graph_built_without_the_check(project, trust):
    trust.stop()
    (project[1] / "input" / "fuel.txt").unlink()
    build(project)
    late = protect(project[1] / "late.db", FakeJudge())
    try:
        (project[1] / "input" / "fuel.txt").write_text(FUEL)
        assert build(project, update=True)[0] == {"MERGER", "MERGER [fuel.txt]", "CMA"}
    finally:
        late.stop()


def test_edited_and_deleted_documents(project, trust):
    before, _ = build(project)
    (project[1] / "input" / "fuel.txt").write_text(FUEL + " It closed in May.")
    assert build(project)[0] == before
    (project[1] / "input" / "asda.txt").unlink()
    assert not any("asda" in s for s in (build(project), trust.checker.memory.sources())[1])


def test_another_projects_memory_is_refused(project, trust):
    build(project)
    for name in FILES:
        (project[1] / "input" / name).rename(project[1] / "input" / f"other-{name}")
        (project[1] / "input" / f"other-{name}").write_text(FILES[name] + " Changed.")
    with pytest.raises(ValueError, match="separate memory file"):
        build(project)


def test_an_acronym_joins_its_full_name(project, trust):
    (project[1] / "input" / "asda.txt").write_text(ASDA.replace("The CMA led", f"The {AUTHORITY} (CMA) led"))
    things, _ = build(project)
    assert len(things) == 3 and split(trust) < things, "the regulator is one thing, in both documents"
    trust.stop()
    assert len(build(project)[0]) == 3 and {"CMA", AUTHORITY.upper()} < build(project)[0], "GraphRAG alone has two"


def test_an_answer_is_used_in_the_next_build(project, trust):
    before, _ = build(project)
    trust.checker.rejoin(*split(trust) - {"MERGER"})
    assert build(project)[0] == {"MERGER", "CMA"}
    Questions(trust.checker).undo(trust.checker.memory.asked()[-1]["id"])
    assert build(project)[0] == before


def test_the_fast_method_says_what_to_do_instead(project, trust):
    project[0].workflows = ["load_input_documents", "create_base_text_units", "create_final_documents", "extract_graph_nlp"]
    results = asyncio.run(build_index(project[0]))
    assert re.search('layout = "graphrag"', str(results[-1].error))


def test_stop_puts_graphrag_back(project):
    before = dict(PipelineFactory.workflows)
    trust = protect(project[1] / "trust.db", FakeJudge())
    assert PipelineFactory.workflows != before
    trust.stop()
    assert PipelineFactory.workflows == before


def test_a_finished_graph_is_fixed_by_building_a_second_one(project):
    from graphsure import Checker
    from graphsure.connectors.graphrag import with_fixes
    from graphsure.fixes import Fixes, FixError

    config, folder = project
    (folder / "input" / "body.txt").write_text(f"The {AUTHORITY} (CMA) blocked the Merger with Arthur.")
    assert build(project)[0] == {"MERGER", "CMA", AUTHORITY.upper()}
    before = {p.name: p.read_bytes() for p in (folder / "output").iterdir() if p.is_file()}
    judge = FakeJudge()
    store, checker = connect({"tool": "files", "folder": str(folder / "output"), "layout": "graphrag"}), Checker(judge=judge)
    store.check(checker)
    fixes = Fixes(store, checker)
    assert {x["kind"] for x in fixes.plan()["clear"]} == {"split", "join"}
    fixes.agree()
    asked = len(judge.asked)
    with pytest.raises(FixError, match="write over"):
        with_fixes(fixes, config)
    config.output_storage.base_dir = str(folder / "fixed" / "output")
    trust = with_fixes(fixes, config)
    try:
        things, links = build((config, folder / "fixed"))
    finally:
        trust.stop()
    assert AUTHORITY.upper() in things and "CMA" not in things and len(things) == 3
    assert {a for a, _ in links} == {AUTHORITY.upper()} and len(links) == 2 and len(judge.asked) == asked
    assert {p.name: p.read_bytes() for p in (folder / "output").iterdir() if p.is_file()} == before
