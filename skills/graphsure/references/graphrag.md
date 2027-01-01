# Microsoft GraphRAG

Start with the finished graph if `output/` has `entities.parquet`. It only reads.

## Finished graph

```bash
graphsure connect --tool files --folder ./my-project/output --documents ./my-project/input
```

Install with `[parquet]`. The layout is found by itself. If `settings.yaml` keeps the output somewhere else, use that folder. For output in Azure or another cloud, download the four files first: `entities`, `relationships`, `text_units` and `documents`.

`labels --save` adds one file, `graphsure_labels.csv`, to that folder.

## A corrected copy

GraphRAG writes descriptions and community reports from everything a thing was joined from, so a second graph is built, in a folder of its own. Its cache is copied, so its AI doesn't read the documents again, but it does write new reports for what changed.

1. `graphsure fix`, show the list, and get a yes. It saves the yes and makes nothing yet.
2. Then:

```python
from graphsure import Checker
from graphsure.connectors import connect
from graphsure.connectors.graphrag import fixed_copy
from graphsure.fixes import Fixes

await fixed_copy("my-project", Fixes(connect("graph.toml"), Checker("graph.trust.db")))   # makes my-project-fixed
```

**To go back,** use the first project folder again: it was never changed. For an earlier round of fixes, run `graphsure fix --back`, then `fixed_copy` with another folder: `to="my-project-earlier"`.

## While it is built

GraphRAG 3.3 or later, with the standard method. The "fast" method has no gap for a check, so check the finished graph.

**The build won't start until the person has agreed.** Run this first. It sends nothing, shows a plan and a rough cost, and ends with exit 3 and a code:

```bash
graphsure check --build --memory graphsure.db --documents ./my-project/input
```

Show them the whole plan, end your turn, and wait for a clear yes. Then run the command it gave you, with `--agree CODE`. The yes is kept in the memory file, so later builds with the same file don't ask, also when nobody is there. Keep that file: a build with a new one needs a new yes.

A full index also costs what GraphRAG's own AI costs, so say that too.

```bash
python -m graphsure.connectors.graphrag index --root ./my-project     # in place of: graphrag index --root ./my-project
```

To run it by itself when files change: `graphsure watch --memory graphsure.db --documents ./my-project/input --run "python -m graphsure.connectors.graphrag index --root ./my-project"`. A full index each time costs more of GraphRAG's own AI than an update, though it reuses what it already read.

This writes its memory to `graphsure.db` in the folder you run it from. Or in Python, before the build:

```python
from graphsure.connectors.graphrag import protect

trust = protect("graphsure.db")
await graphrag.api.build_index(config)
report = trust.report()
```

- Install it in GraphRAG's own environment, not one shared with LightRAG. Their packages can clash.
- After answering questions, build again. GraphRAG reuses what its AI already read.
- Edited or deleted documents need a full index. New ones can use an update.
- Report: `graphsure report --memory graphsure.db --documents ./my-project/input`.
