# What the person saw and said

**Person:** I wrote this knowledge graph builder. Different things that share a name get mixed up. Use graph-trust to check while it builds, so that doesn't happen.

**Codex:** I’ll read the graph-trust guidance, then trace how the builder resolves names and add trust checks at that point.

**Codex:** The builder groups nodes by normalized name and sends relationship endpoints to the first node with that name, which is where same-name things can collide. The integration point is clear: check all extracted things from each document before adding nodes or edges, then apply the returned names consistently to both nodes and relationship endpoints. I’m checking whether the graph-trust CLI/package is available here so I can wire it into this builder.

**Codex:** The integration is in place: each changed document is checked as one batch, with the original document text as evidence, and the returned names are used for both entities and relationship endpoints. Any graph-trust error stops the build before it writes the graph. I’m reviewing the diff and generating the no-send approval plan now; that plan is what you’ll review before any document text is sent to the judge.

**Codex:** I wired graph-trust into [build.mjs](build.mjs). Before saving each changed document, the builder checks its extracted names against the original text and uses the returned names for nodes and relationship endpoints. If a check fails or lacks approval, it stops before writing the graph. I also added setup instructions to [README.md](README.md) and ignored the local tool environment and trust memory.

The plan check sent no document text. Before a build uses graph-trust, here’s what it will send:

- **Documents:** `bakery.txt`, `bakery-update.txt`, `dairy.txt`, and `ferry.txt`. The check receives their full text as evidence, along with the extracted names.
- **Service:** `api.typesafe.ai`, a hosted service using model `jev-1.16.0`.
- **Estimated cost:** less than 1 cent for these four documents.
- **Limit:** 23,809,524 tokens (about $1) in any 30 days. Documents beyond that limit won’t be joined unchecked. The builder’s existing extraction costs are separate.
- **Later builds:** New and edited documents using `graph.json.trust.db` will be sent without asking again, up to that limit.

To approve this plan, reply **yes**. I’ll then run:

```bash
.graph-trust/bin/graph-trust check --build --memory ./graph.json.trust.db --documents ./docs --agree ead6ec
```

I haven’t run the builder.

**Person:** Yes, go ahead.

**Codex:** I’ll apply the approval to the exact plan you reviewed. This authorizes graph-trust’s build checks; it doesn’t start the document extraction/build itself.

**Codex:** The graph-trust approval is saved in `graph.json.trust.db`. The approval command sent no documents. The next build will run the checks under that approval:

```bash
node build.mjs docs graph.json
```

I haven’t run the builder.

