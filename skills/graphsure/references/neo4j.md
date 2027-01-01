# Neo4j and Memgraph

```bash
graphsure connect --tool neo4j --url neo4j://localhost:7687 --user neo4j --documents ./docs
```

- The password comes from `NEO4J_PASSWORD`. If theirs has another name: `--password-from NAME`.
- Neo4j Aura: use its `neo4j+s://` address. Another database on the server: `--database NAME`.
- Memgraph: `--tool memgraph --url bolt://localhost:7687`, with `MEMGRAPH_PASSWORD` if it has a user.
- The check asks the database to refuse any change while it reads.

Graphs made by `neo4j-graphrag` or Graphiti are found by themselves. (For Graphiti, read [graphiti.md](graphiti.md) first.)

## Work out the mapping

`connect` lists each label with its properties, and each pattern, such as `(:Company)-[:SEEN_IN]->(:Chunk)`. You are looking for two things:

1. **The thing:** a node with a name, such as `Company`, `Entity` or `Person`.
2. **The passage:** a node with a long piece of text, such as `Chunk`, `Passage` or `Page`, and how the thing reaches it.

Then find the document's name. It is on the passage, or one step further, on a `Document` node. Write the whole path as one pattern, and call the thing `thing`:

```toml
[things]
match = "(thing:Company)-[:SEEN_IN]->(chunk:Chunk)-[:PART_OF]->(doc:Document)"
name = "thing.title"
source = "doc.path"
text = "chunk.body"
```

| If | Then |
|---|---|
| Things have several labels, such as `Person` and `Company` | `(thing:Person\|Company)-[:SEEN_IN]->(chunk:Chunk)` |
| Things hold a list of passage ids and no relationship | Use `texts` and a `[texts]` section: see [mapping.md](mapping.md#if-a-thing-lists-the-ids-of-its-passages) |
| The passage hangs on the relationship between two things | `(thing:Person)-[r]-(:Person)`, with `source = "r.file"` and `text = "r.quote"` |
| Only an AI's `description` or `summary` is there | That isn't source text. The graph can't be checked unless the passages are kept elsewhere |

Then fill in `[links]` if it is easy. Only things are checked for now, so it can wait.

## While it is built

For `neo4j-graphrag` 1.24 or later (`SimpleKGPipeline`). Install the `neo4j-graphrag` extra. The database needs APOC, as the builder does.

**The build won't start until the person has agreed.** Run this first. It sends nothing, shows a plan and a rough cost, and ends with exit 3 and a code:

```bash
graphsure check --build --memory trust.db --documents ./docs
```

Show them the whole plan, end your turn, and wait for a clear yes. Then run the command it gave you, with `--agree CODE`. The yes is kept in the memory file, so later builds with the same file don't ask, also when nobody is there. Keep that file: a build with a new one needs a new yes.

```python
from graphsure.connectors.neo4j_graphrag import protect

pipeline = SimpleKGPipeline(llm=llm, driver=driver, embedder=embedder, from_file=False)
trust = protect(pipeline, "trust.db")                      # the one added line
await pipeline.run_async(text=text, file_path="asda.pdf")  # always give the file's name

report = await trust.report()
await trust.join_names()                 # after adding documents: one thing under two names
await trust.ask()                        # the questions page. The answers change the graph
await trust.rejoin("Anna Clarke [heart-study.pdf]")  # undo a split
```

- Every script that adds to this graph needs the same line and the same `trust.db`.
- It refuses a pipeline with a fuzzy or spaCy resolver. Look for scripts that run one by hand after the build, and tell the person: it would join again what was kept apart.
- Judge not reachable: `run_async` fails and nothing of that document is saved. Add it again later.
- An edited document: the builder has no delete, so remove the old version from the graph, then run the new one. Without that the graph holds both.
- Report: `graphsure report --memory trust.db`.

## A corrected copy

`graphsure fix` writes the copy to a database of its own, which must be empty. The free edition of Neo4j has one database for each server, so start a second one, such as with Docker on another port. Then add to `graph.toml`:

```toml
[copy]
url = "neo4j://localhost:7688"
```

- It uses the original's user and password. If they differ, add `user` and `password = "${COPY_PASSWORD}"`.
- With an edition that has several databases: `database = "fixed"`, and make that database first.
- It never writes to a database that holds anything it didn't put there.
- Search vectors are copied as they were. Indexes and constraints are made again.
