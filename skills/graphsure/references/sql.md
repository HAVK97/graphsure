# Postgres, MySQL and SQLite

```bash
graphsure connect --tool postgres --url 'postgresql://USER:${PGPASSWORD}@localhost:5432/DATABASE' --documents ./docs
graphsure connect --tool mysql --url 'mysql://USER:${MYSQL_PASSWORD}@localhost:3306/DATABASE' --documents ./docs
graphsure connect --tool sqlite --path graph.sqlite --documents ./docs
```

Use single quotes, so `${PGPASSWORD}` is saved as a name and not as the password. A password written in the file is refused. The check asks the database to refuse any change while it reads.

LightRAG in Postgres is found by itself: see [lightrag.md](lightrag.md). Apache AGE hasn't been tried. Export its graph instead: see [files.md](files.md).

## Work out the mapping

`connect` lists every table and its columns. Find:

1. **The things table,** with a name for each: `entity`, `node`, `concept`.
2. **The passages table,** with long text: `chunk`, `passage`, `document_section`.
3. **What joins them.** Usually a table with both ids, such as `mention`. Sometimes a passage id on the thing, or a list of ids.

One row for each passage that mentions a thing:

```toml
[things]
from = "entity e JOIN mention m ON m.entity_id = e.id JOIN chunk c ON c.id = m.chunk_id JOIN document d ON d.id = c.document_id"
id = "e.id"
name = "e.name"
type = "e.kind"
source = "d.file_name"
text = "c.body"
```

| If | Then |
|---|---|
| The thing has a column of passage ids, as an array, JSON or `p1;p2` | Use `texts` and a `[texts]` section: see [mapping.md](mapping.md#if-a-thing-lists-the-ids-of-its-passages) |
| Each mention is its own row in the things table, with the same name | `id` must be the same for one thing. If the graph joins by name, use `id = "e.name"` |
| Only some rows count, such as one project | Add `WHERE` at the end of `from` |
| Things and passages have nothing in common | The graph can't be checked. Don't match names against text yourself, because that invents mentions |

## A corrected copy

`graphsure fix` adds three tables to the same database: `graphsure_things`, `graphsure_mentions` and `graphsure_links`. Their own tables aren't changed or copied, so an AI that should use the fixes has to read these three. The user in `graph.toml` must be allowed to make tables.
