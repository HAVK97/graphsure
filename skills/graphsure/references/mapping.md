# The mapping file

A mapping file tells Graphsure where your graph keeps its names, types and source text. It is usually ten lines, and you only write it once.

```python
from graphsure.connectors import connect

store = connect("graph.toml")
print(store.describe())      # what the graph holds: its kinds of thing, or its tables and columns
print(store.preview())       # what the mapping finds in it
print(store.count())         # how much a check would read
```

None of these change the graph or send any text away. **Look at the preview first.** If each name sits beside a passage that mentions it, the mapping is right.

## Start here: is it one of these?

If your graph was made by one of these and you haven't changed its shape, one line replaces all the sections below.

| Made by | Line |
|---|---|
| Microsoft GraphRAG, its output folder | `layout = "graphrag"` with `tool = "files"` |
| LightRAG, its working folder | `layout = "lightrag"` with `tool = "files"` |
| LightRAG with its storage in Postgres | `layout = "lightrag-postgres"` with `tool = "postgres"` |
| Graphiti | `layout = "graphiti"` with `tool = "neo4j"` or `"falkordb"` |
| `neo4j-graphrag` | `layout = "neo4j-graphrag"` with `tool = "neo4j"` |
| FalkorDB `graphrag-sdk` | `layout = "falkordb-graphrag-sdk"` with `tool = "falkordb"` |

`graphsure connect` tries these by itself.

```toml
tool = "files"
folder = "my-project/output"
layout = "graphrag"
```

A section you add yourself replaces that whole section of the layout.

## Connecting

| `tool` | Settings |
|---|---|
| `neo4j`, `memgraph` | `url`, `user`, `password`, `database` |
| `neptune` | `url` (never run on the real service) |
| `falkordb` | `graph`, `host`, `port`, `user`, `password` |
| `postgres`, `mysql` | `url`, such as `"postgresql://me:${DB_PASSWORD}@localhost/graph"` |
| `sqlite` | `path` |
| `files` | `folder` |

`${NAME}` is filled in from the environment. A password written in the file is refused, so the file is safe to share.

## The sections

Only `[things]` is needed.

| Section | One row for each | Settings |
|---|---|---|
| `[things]` | passage that mentions a thing | `id`, `name`, `type`, `source`, `text` |
| `[links]` | link | `id`, `thing`, `link`, `other`, `source`, `text` |
| `[texts]` | passage, if things only list passage ids | `id`, `source`, `text` |
| `[documents]` | document | `id`, `name`, `text` |

- **`name`** is the thing's name, such as "Anna Clarke". **`source`** is the document it was found in. **`text`** is the passage that mentions it.
- **A thing seen in three passages is three rows** with the same `id`. This is what makes the check possible: it compares the passages.
- `type` can be left out. So can `source` and `text` on links.
- **`[documents]`** is optional. `name` shows people a file name in place of an id. `text` is the whole document, and lets the report list documents that added nothing to the graph.
- **`order`** (Cypher and SQL) puts the oldest document first. The first document to use a name keeps the plain name.

**No source text anywhere?** Then the graph can't be checked, because there is nothing to compare it with.

## Cypher: Neo4j, FalkorDB, Memgraph, Neptune

`match` is a pattern. Everything else is written with the names in it. Call the thing `thing` and the link `link`. Ids are filled in for you.

```toml
tool = "neo4j"
url = "neo4j://localhost:7687"
user = "neo4j"
password = "${NEO4J_PASSWORD}"

[things]
match = "(thing:Company)-[:SEEN_IN]->(chunk:Chunk)"
name = "thing.title"
type = "thing.kind"
source = "chunk.file"
text = "chunk.body"

[links]
match = "(thing:Company)-[link]->(other:Company)"
thing = "thing.title"
other = "other.title"
```

Leave out `type` to use the node's label, and `link` to use the relationship's type.

## SQL: Postgres, MySQL, SQLite

`from` is what follows FROM in a query, joins included.

```toml
tool = "postgres"
url = "postgresql://me:${DB_PASSWORD}@localhost/graph"

[things]
from = "entity e JOIN mention m ON m.entity = e.id JOIN chunk c ON c.id = m.chunk"
id = "e.id"
name = "e.name"
type = "e.kind"
source = "c.file"
text = "c.body"

[links]
from = "relation r JOIN entity a ON a.id = r.a JOIN entity b ON b.id = r.b"
id = "r.id"
thing = "a.name"
link = "r.word"
other = "b.name"
```

## Plain files

CSV, TSV, JSON, JSON Lines or Parquet, all in one folder. Settings are column names. JSON can be a list of rows, or named rows such as `{"Asda": {...}}`, where the name becomes a column called `key`.

```toml
tool = "files"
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
thing = "from"
link = "how"
other = "to"
```

## If a thing lists the ids of its passages

Some graphs keep a list of ids on each thing instead of the text. Use `texts` in place of `source` and `text`, and say where the passages are.

```toml
[things]
file = "entities.csv"
id = "id"
name = "title"
texts = "passage_ids"
separator = ";"            # only if the list is one piece of text, such as "p1;p2;p3"

[texts]
file = "passages.csv"
id = "id"
source = "document"
text = "body"
```

## If a pattern isn't enough

In Cypher and SQL, give a whole query instead. It must return the columns in the order shown in the table above, and nothing else goes in that section.

```toml
[things]
query = "SELECT id, name, 'thing', file, body FROM my_view"
```

## When something is wrong

`connect`, `preview` and `check` raise a `MappingError` that says what to change:

```text
graph.toml: [things] doesn't have a setting called 'tpye'. Did you mean 'type'?
[things] name: things.csv has no column called 'title'. It has: id, name, document, passage.
```

`store.skipped` counts rows that had no name, source or text. If it is large, the mapping is probably pointing at the wrong place.

A `[check]` section is ignored here. The `graphsure` command keeps its own settings in it. So is `[copy]`, which says where a [corrected copy](neo4j.md#a-corrected-copy) of a Neo4j or Memgraph graph goes.
