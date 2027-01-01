"""Microsoft GraphRAG: the check runs during the build, before two things with one name are joined.

    from graphsure.connectors.graphrag import protect

    trust = protect("trust.db")                 # before the build, in the same program
    await graphrag.api.build_index(config)      # as usual, and the same for an update run
    report = trust.report()

Or from the command line, with the same settings as GraphRAG's own command:

    python -m graphsure.connectors.graphrag index --root ./my-project

GraphRAG lets a program register its own step under a step's name. This replaces "extract_graph" with the same
step plus the check: GraphRAG's own code reads the text, joins the things and writes the summaries, and the check
renames things that must stay apart in between. The memory file is trust.db, one for each GraphRAG project.

The "fast" method joins things while it reads, so there is no gap for a check. Build with it as usual, then
check the finished graph with `layout = "graphrag"` in a mapping file.
"""

import asyncio
import shutil
import sys
from collections import defaultdict

from ..formats import Thing, shorten
from .building import NotAgreed, checker_for, learn, summary


def protect(memory="graphsure.db", judge=None, **options):
    """Put the check inside every GraphRAG build this program runs from now on. `trust.stop()` takes it out."""
    try:
        from graphrag.index.workflows.extract_graph import get_summarized_entities_relationships  # noqa: F401
        from graphrag.index.workflows.factory import PipelineFactory
    except ImportError as error:
        raise RuntimeError(f"This needs GraphRAG 3.3 or a version laid out like it ({error}).") from error
    return Trust(PipelineFactory, checker_for(memory, judge, options))


async def fixed_copy(root, fixes, to=None):
    """Build a second graph with the fixes you said yes to, in a new project folder. The first is only read.

        await fixed_copy("my-project", Fixes(connect("graph.toml"), Checker("graph.trust.db")))

    The new folder is `my-project-fixed` unless you say where. GraphRAG's AI doesn't read the documents again, because
    its cache is copied. It does write new descriptions and community reports for what changed. Nothing goes to the judge.
    """
    from pathlib import Path

    from graphrag.api import build_index
    from graphrag.config.load_config import load_config

    from ..fixes import FixError

    root = Path(root).resolve()
    to = Path(to).resolve() if to else root.with_name(root.name + "-fixed")
    if to.exists():
        raise FixError(f"There is already a folder at {to}, so nothing was done. Move it or delete it first.")
    old = load_config(root)
    made = {Path(x.base_dir).resolve() for x in (old.output_storage, old.update_output_storage, old.reporting) if x.base_dir}
    shutil.copytree(root, to, ignore=lambda folder, names: [n for n in names if (Path(folder) / n).resolve() in made])
    config = load_config(to)
    trust = with_fixes(fixes, config)
    try:
        for result in await build_index(config):
            if result.error:
                raise result.error
    finally:
        trust.stop()
    fixes.built(f"GraphRAG project {to}")
    return to


def with_fixes(fixes, config):
    """Like `protect`, but for builds that only follow the fixes. `config` must write to a folder of its own."""
    from pathlib import Path

    from graphrag.index.workflows.factory import PipelineFactory

    from ..fixes import FixError

    if Path(config.output_storage.base_dir or "").resolve() == fixes.store.folder.resolve():
        raise FixError("This would write over the original graph. Give the copy an output folder of its own.")
    return Planned(PipelineFactory, fixes)


class Trust:
    def __init__(self, factory, checker):
        self.checker = checker
        self._factory = factory
        self._documents = {}
        self._before = {name: factory.workflows[name] for name in ("extract_graph", "extract_graph_nlp")}
        factory.register("extract_graph", self._extract_graph)
        factory.register("extract_graph_nlp", _no_gap)

    def stop(self):
        self._factory.register_all(self._before)

    def report(self):
        """What the check found: things, kept_apart, unconfirmed other_names, and unused_files (read in the last build)."""
        return summary(self.checker, self._documents)

    async def ask(self, **options):
        """Open the questions screen. Then build again: GraphRAG reuses what its AI already read, and the answers
        are used in place of the check. Returns {old name: new name} for what was joined."""
        from ..screen import ask

        counts = defaultdict(int)
        for m in self.checker.memory.mentions():
            counts[m["node"], m["identity"]] += 1
        return await asyncio.to_thread(ask, self.checker, dict(counts), **options)

    async def _extract_graph(self, config, context):
        """GraphRAG's own extract_graph step, with the check between reading and joining."""
        from graphrag.cache.cache_key_creator import cache_key_creator
        from graphrag.data_model.data_reader import DataReader
        from graphrag.index.operations.extract_graph.extract_graph import (_merge_entities, _merge_relationships,
                                                                           _run_extract_graph)
        from graphrag.index.operations.extract_graph.utils import filter_orphan_relationships
        from graphrag.index.typing.workflow import WorkflowFunctionOutput
        from graphrag.index.utils.derive_from_rows import derive_from_rows
        from graphrag.index.workflows.extract_graph import get_summarized_entities_relationships
        from graphrag_llm.completion import create_completion

        def model(settings):
            return create_completion(config.get_completion_model_config(settings.completion_model_id),
                                     cache=context.cache.child(settings.model_instance_name),
                                     cache_key_creator=cache_key_creator)

        reader, tables = DataReader(context.output_table_provider), context.output_table_provider
        reading, prompt = config.extract_graph, config.extract_graph.resolved_prompts().extraction_prompt
        reading_model = model(reading)

        async def read(row):
            things, links = await _run_extract_graph(
                text=row["text"], source_id=row["id"], entity_types=reading.entity_types, model=reading_model,
                prompt=prompt, max_gleanings=reading.max_gleanings)
            return row["document_id"], row["text"], things, links

        found = await derive_from_rows(
            await reader.text_units(), read, context.callbacks, num_threads=config.concurrent_requests,
            async_type=config.async_mode, progress_msg="extract graph progress: ")
        found = await self._check([f for f in found if f], await reader.documents(), context.previous_table_provider)

        entities = _merge_entities([things for things, _ in found])
        relationships = filter_orphan_relationships(_merge_relationships([links for _, links in found]), entities)
        for name, table in (("Entities", entities), ("Relationships", relationships)):
            if table.empty:
                raise ValueError(f"Graph Extraction failed. No {name.lower()} detected during extraction.")
        if config.snapshots.raw_graph:
            await tables.write_dataframe("raw_entities", entities.copy())
            await tables.write_dataframe("raw_relationships", relationships.copy())
        shorter = config.summarize_descriptions
        entities, relationships = await get_summarized_entities_relationships(
            extracted_entities=entities, extracted_relationships=relationships, callbacks=context.callbacks,
            model=model(shorter), max_summary_length=shorter.max_length, max_input_tokens=shorter.max_input_tokens,
            summarization_prompt=shorter.resolved_prompts().summarize_prompt, num_threads=config.concurrent_requests)
        await tables.write_dataframe("entities", entities)
        await tables.write_dataframe("relationships", relationships)
        return WorkflowFunctionOutput(result={"entities": entities, "relationships": relationships})

    async def _check(self, found, documents, previous):
        """Rename the things that must stay apart. GraphRAG joins by name, so that is all it takes."""
        texts = {row.id: (_source(row.id, row.title), row.text) for row in documents.itertuples()}
        self._documents = {source: str(row.title) for row, (source, _) in zip(documents.itertuples(), texts.values())}
        if previous is None:
            self._sync({source for source, _ in texts.values()})
        things = {}
        for document, passage, entities, links in found:
            for name, kind in zip(entities.get("title", ()), entities.get("type", ())):
                things[name, document, passage] = Thing(name, texts[document][0], passage, kind or "thing")
            for name in (*links.get("source", ()), *links.get("target", ())):
                things.setdefault((name, document, passage), Thing(name, texts[document][0], passage))
        if previous is not None:
            await self._learn({name for name, _, _ in things}, previous)
        # A full build holds every document, so one thing under two names can be joined here as well. In an update,
        # the older half is already saved under its names, so that waits for the next full build.
        report = await asyncio.to_thread(self.checker.check, [], dict(texts.values()), things.values(), complete=True,
                                         names=previous is None)
        names, out = report.names, []
        for document, _, entities, links in found:
            new = {name: identity for (name, source), identity in names.items() if source == texts[document][0]}
            out.append((entities.assign(title=entities["title"].map(new)) if len(entities) else entities,
                        links.assign(source=links["source"].map(new), target=links["target"].map(new))
                        if len(links) else links))
        return out

    def _sync(self, sources):
        """A full build replaces the graph, so forget documents that have gone. An edited one keeps its history."""
        known = self.checker.memory.sources() - sources
        fresh = {_file(s): s for s in sources - self.checker.memory.sources()}
        if known and len(known) == len(self.checker.memory.sources()) and not {_file(s) for s in known} & set(fresh):
            raise ValueError(f"No document in {self.checker.memory.path} is in this GraphRAG project, so it belongs to "
                             "another one. Use a separate memory file for each.")
        for old in known:
            if _file(old) in fresh:
                self.checker.memory.move_source(old, fresh.pop(_file(old)))
            else:
                self.checker.forget_source(old)

    async def _learn(self, names, previous):
        """An update to a graph that was first built without the check."""
        from graphrag.data_model.data_reader import DataReader

        memory = self.checker.memory
        names = {n for n in names if not memory.mentions(n) and not memory.of_identity(n)}
        reader = DataReader(previous)
        entities = await reader.entities()
        entities = entities[entities["title"].isin(names)]
        if entities.empty:
            return
        documents = {row.id: (_source(row.id, row.title), row.text) for row in (await reader.documents()).itertuples()}
        units = {row.id: (*documents[row.document_id], row.text) for row in (await reader.text_units()).itertuples()
                 if row.document_id in documents}
        for row in entities.itertuples():
            seen = {}
            for unit in row.text_unit_ids:
                if unit in units:
                    seen.setdefault(units[unit][0], units[unit])
            learn(memory, row.title, row.title, row.type or "thing", seen.values())


class Planned(Trust):
    """Names each thing as the fixes say, and asks no judge."""

    def __init__(self, factory, fixes):
        super().__init__(factory, fixes.checker)
        self._names = fixes.new_names()

    async def _check(self, found, documents, previous):
        sources = {row.id: _source(row.id, row.title) for row in documents.itertuples()}
        out = []
        for document, _, entities, links in found:
            def name_of(name):
                return self._names.get((name, sources[document]), name)
            entities = entities.assign(title=entities["title"].map(name_of)) if len(entities) else entities
            if len(links):
                before = links["source"] == links["target"]
                links = links.assign(source=links["source"].map(name_of), target=links["target"].map(name_of))
                links = links[before | (links["source"] != links["target"])]
            out.append((entities, links))
        return out


async def _no_gap(config, context):
    raise RuntimeError('GraphRAG\'s fast method joins things while it reads, so graphsure can\'t check it during the '
                       'build. Use the standard method, or build without protect() and check the finished graph with '
                       'layout = "graphrag" in a mapping file.')


def _source(id, title):
    return f"{id}/{shorten(str(title or 'unknown'))}"


def _file(source):
    return source.split("/", 1)[-1]


def main():
    from graphrag.cli.main import app

    if not {"index", "update"} & set(sys.argv[1:]):  # the other commands build nothing
        return app()
    try:
        trust = protect()
    except NotAgreed as error:
        print(error, file=sys.stderr)
        sys.exit(3)
    try:
        app()
    finally:
        found = trust.report()
        if trust._documents:
            print(f"graphsure: {len(found['things'])} things checked, {len(found['kept_apart'])} kept apart, "
                  f"{len(found['unconfirmed'])} unconfirmed.", file=sys.stderr)


if __name__ == "__main__":
    main()
