# LightRAG

There are two ways. **If a graph exists, start with the first.** It changes nothing.

| | Finished graph | While it is built |
|---|---|---|
| What it does | Finds things already mixed up | Stops them being joined |
| Needs | Its storage folder or Postgres | Python code that calls `rag.ainsert`, and LightRAG 1.5.8 or later |
| Cost shown first | Yes | A rough guess |

If they run `lightrag-server` or its Docker image, there is no code to change, so only the first way fits.

## Finished graph

**Its own files** (the default). Use the `working_dir`, the folder that holds `kv_store_entity_chunks.json`. With a workspace, that is a folder inside it.

```bash
graphsure connect --tool files --folder ./rag_storage --documents ./docs
```

**Postgres** (`PGKVStorage`), even when the graph itself is in Neo4j or elsewhere, because the source text is here:

```bash
graphsure connect --tool postgres --url 'postgresql://USER:${POSTGRES_PASSWORD}@localhost:5432/DATABASE' --documents ./docs
```

Both layouts are found by themselves. Things to know:

- If Postgres holds several workspaces (`SELECT DISTINCT workspace FROM lightrag_doc_full`), they would be mixed. Write the sections yourself, and add the workspace to every `from`:

  ```toml
  [things]
  from = "lightrag_entity_chunks e WHERE e.workspace = 'mine'"
  id = "e.id"
  name = "e.id"
  texts = "e.chunk_ids"

  [texts]
  from = "lightrag_doc_chunks c WHERE c.workspace = 'mine'"
  id = "c.id"
  source = "c.full_doc_id"
  text = "c.content"

  [documents]
  from = "lightrag_doc_full d WHERE d.workspace = 'mine'"
  id = "d.id"
  name = "d.doc_name"
  text = "d.content"
  ```

- No types are read, and with files no links either. Neither is needed.
- An older LightRAG may not have `kv_store_entity_chunks.json`. Then export things and passages: see [files.md](files.md).
- MongoDB, Redis and OpenSearch storage also need an export.

## A corrected copy

LightRAG writes one description and one search vector from everything a thing was joined from, so moving rows isn't enough. Instead a second graph is built from what LightRAG's AI already read. It isn't asked to read the documents again, only to write new descriptions, so it costs a fraction of the first build. Nothing goes to the judge.

1. `graphsure fix`, show the list, and get a yes. It saves the yes and makes nothing yet.
2. Then, in their own program:

```python
from graphsure import Checker
from graphsure.connectors import connect
from graphsure.connectors.lightrag import fixed_copy
from graphsure.fixes import Fixes

copy = LightRAG(working_dir="rag_storage_fixed", workspace="fixed", ...)   # and the same settings as `rag`
await copy.initialize_storages()
await fixed_copy(rag, copy, Fixes(connect("graph.toml"), Checker("graph.trust.db")))
```

**To go back,** use the first graph again: it was never changed. For an earlier round of fixes, run `graphsure fix --back`, then `fixed_copy` into another empty folder. Keep the older copy until they are happy, and going back needs no work at all.

With Postgres or another database, only the `workspace` has to differ.

## While it is built

**The build won't start until the person has agreed.** Run this first. It sends nothing, shows a plan and a rough cost, and ends with exit 3 and a code:

```bash
graphsure check --build --memory trust.db --documents ./docs
```

Show them the whole plan, end your turn, and wait for a clear yes. Then run the command it gave you, with `--agree CODE`. The yes is kept in the memory file, so later builds with the same file don't ask, also when nobody is there. Keep that file: a build with a new one needs a new yes.

Then show them the change and make it once they agree:

```python
from graphsure.connectors.lightrag import protect

rag = LightRAG(...)
trust = protect(rag, "trust.db")            # the one added line, before anything is inserted
await rag.initialize_storages()
await rag.ainsert(texts, file_paths=names)  # file_paths matter: they name the documents

await trust.join_names()                    # optional: "CMA" and its full name become one thing
report = await trust.report(expected=names)
```

- **To keep it in line with a folder,** the program can call `await trust.update("./docs", remove_missing="deleted")` in place of `ainsert`, and `graphsure watch` can run the program when files change. Installing `pypdf` lets it read PDFs. If the program stays open, as a server does, use `asyncio.create_task(trust.follow("./docs"))` in it instead.
- It can be switched on for a graph that already exists. New documents are compared with what is there. What was joined before stays joined.
- A thing kept apart gets its file in its name: `Anna Clarke [heart-study.pdf]`.
- Judge not reachable: that document fails and nothing is joined unchecked. Later, `await trust.retry()`.
- Documents changed: `await trust.update({"fuel.pdf": text_now})`.
- Questions: `await trust.ask()` opens the page, and the answers change the graph. With the command, `graphsure questions --memory trust.db`, run `await trust.apply_answers()` afterwards.
- Undo a split: `await trust.rejoin("Anna Clarke [heart-study.pdf]")`.
- Labels for their AI: `trust.annotate(await rag.aquery_data("..."))`.

There is no `graph.toml` for this way. Use the memory file: `graphsure report --memory trust.db --documents ./docs`. To watch a build as it runs, use `graphsure dashboard --memory trust.db --documents ./docs`.
