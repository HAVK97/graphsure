# FalkorDB

```bash
graphsure connect --tool falkordb --graph-name mygraph --host localhost --port 6379 --documents ./docs
```

- `--graph-name` is the graph in FalkorDB. `--graph` is a different option: the mapping file.
- To list the graphs there: `redis-cli -p 6379 GRAPH.LIST`.
- With a user, add `--user NAME`. The password comes from `FALKORDB_PASSWORD`, or `--password-from NAME`.
- The check uses FalkorDB's read-only queries, so the database refuses any change.

Graphs made by FalkorDB's `graphrag-sdk` or by Graphiti are found by themselves. (For Graphiti, read [graphiti.md](graphiti.md) first.)

For any other graph, work out the mapping as for Neo4j: see [neo4j.md](neo4j.md#work-out-the-mapping). The language is the same.

**A corrected copy:** `graphsure fix` makes a second graph beside the first, called `mygraph_fixed`. If a graph with that name is there and isn't ours, it stops.
