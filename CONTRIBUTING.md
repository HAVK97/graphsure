# Contributing

## The most useful thing: a mistake

Open an issue with:

1. **The name** that went wrong, such as "Anna Clarke".
2. **What happened:** two things joined, or one thing kept apart.
3. **A sentence or two from each document,** made up or changed if the real ones are private. Never post text you aren't allowed to share, or your `graph.trust.db`, report or domain file, because they quote your documents.
4. **Your graph tool** and its version.

## Changing the code

```bash
pip install -e ".[lightrag,postgres,mysql,neo4j,falkordb,parquet,test]"
pytest
```

- GraphRAG, Graphiti and Neo4j's builder can clash with LightRAG's packages. Give each its own environment: `.[graphrag,test]`, `.[graphiti,falkordb,neo4j,test]` or `.[neo4j-graphrag,neo4j,test]`.
- Tests for a tool you haven't installed are skipped. So are the database tests, unless you set the addresses that `tests/test_stores.py` reads. Use empty databases, because those tests add and delete data.
- The tests never ask the real judge, so they need no key.

**Rules we keep**

- Never change the person's own graph.
- Nothing is sent before a person has agreed to it.
- When unsure, keep things apart and say "unconfirmed".
- `checker.py` knows nothing about any graph tool.

**Changing how it decides** (the questions, the limits or the grouping) needs a new test on documents nobody has scored, with the aims and right answers saved first. [RESULTS.md](RESULTS.md) shows how that was done.

## Adding a graph tool

- **A database that speaks Cypher or SQL:** a small class in `graphsure/connectors/cypher.py` or `sql.py` that says how to connect.
- **A tool whose graphs always look the same:** a mapping file in `graphsure/connectors/layouts/`. No code.
- **A builder, to stop mix-ups before they are saved:** start from the closest one in `graphsure/connectors/`.
