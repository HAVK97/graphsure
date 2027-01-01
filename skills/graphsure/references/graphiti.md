# Graphiti

**First ask what the episodes are.** Documents can be checked. Chat messages can't: in a trial of 12 short messages, the check split one person into four, where Graphiti alone was right. To see what is there:

```cypher
MATCH (e:Episodic) RETURN e.source, count(*)
```

`text` is documents. `message` is chat, and `json` is data. If there is only chat, say it can't be checked yet, and stop.

## Finished graph

```bash
graphsure connect --tool neo4j --url neo4j://localhost:7687 --user neo4j --password-from NEO4J_PASSWORD
graphsure connect --tool falkordb --graph-name default_db --port 6379
```

Use the line for their database. The layout is found by itself. In FalkorDB each Graphiti group is its own graph, so check each one with its own `--graph` file.

**If there is chat as well as documents,** leave the chat out. Replace the `layout` line in `graph.toml` with:

```toml
[things]
match = "(thing:Entity)<-[:MENTIONS]-(episode:Episodic) WHERE episode.source = 'text'"
name = "thing.name"
type = "[label IN labels(thing) WHERE label <> 'Entity'][0]"
source = "episode.uuid"
text = "episode.content"
order = "episode.valid_at, episode.uuid"

[documents]
match = "(episode:Episodic) WHERE episode.source = 'text'"
id = "episode.uuid"
name = "episode.name"
text = "episode.content"
```

If the texts are missing, the graph was made with `store_raw_episode_content=False`, and can't be checked afterwards.

## While it is built

Graphiti 1.0 or later, on Neo4j or FalkorDB.

**The build won't start until the person has agreed.** Run this first. It sends nothing, shows a plan and a rough cost, and ends with exit 3 and a code:

```bash
graphsure check --build --memory trust.db --documents ./docs
```

Leave out `--documents` if the episodes don't come from files. The cost is then unknown, so say so.

Show them the whole plan, end your turn, and wait for a clear yes. Then run the command it gave you, with `--agree CODE`. The yes is kept in the memory file, so later builds with the same file don't ask, also when nobody is there. Keep that file: a build with a new one needs a new yes.

```python
from graphsure.connectors.graphiti import protect

graphiti = Graphiti(driver)
trust = protect(graphiti, "trust.db")        # the one added line
await graphiti.add_episode(...)              # with source=EpisodeType.text. Chat and JSON go in unchecked

report = await trust.report()                # report["not_checked"] lists what was skipped
await trust.ask()                            # the questions page. The answers change the graph
await trust.rejoin("John Smith [rovers.md]") # undo a split
```

- Judge not reachable: `add_episode` fails and nothing of that episode is saved. Add it again later.
- An edited document: remove the old episode, then add the new one.
- Report: `graphsure report --memory trust.db`.
