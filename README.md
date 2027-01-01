# Graphsure

**Graphsure checks and fixes the knowledge graphs that AI builds from your documents.**

It finds different things saved as one, one thing saved twice, documents that added nothing, and entries whose source has changed.

Run it on a finished graph, and the fixes you approve go into a copy, so your original stays as it was. Or run it while your graph is being built, to keep different things apart before they are saved.

## What it finds

From the example you can try below:

| Problem | In the graph | What Graphsure does |
|---|---|---|
| Two people saved as one | **Anna Clarke**, an engineer and a heart surgeon | Splits them |
| Two places saved as one | **Riverside**, a housing estate and a theatre | Splits them |
| One organisation saved twice | **RFA** and **Regional Flood Agency** | Joins them |
| It isn't sure | **David Moss**, a harbour master and someone who opened a fair | Asks you |

![The Graphsure dashboard. It says "We found 2 likely mix-ups" and shows "Anna Clarke" with a quote about an engineer and a quote about a heart surgeon](docs/example-dashboard.png)

## Try it in a minute

You need [uv](https://docs.astral.sh/uv/), but no key. The graph is made up and nothing is sent.

```bash
uvx --from git+https://github.com/HAVK97/graphsure graphsure example
```

## Use it on your graph

1. Add the skill to Claude Code, Cursor or Codex:

   ```bash
   npx skills add HAVK97/graphsure --skill graphsure -a claude-code -a cursor -a codex
   ```

2. Tell your agent: **"Check my knowledge graph."**

It finds your graph, shows you the cost and asks for a key from [OpenRouter](https://openrouter.ai/keys) or TypeSafe. 58 documents cost us 12 cents.

**Passages from your documents go to an outside AI service to be checked.** Nothing is sent until you say yes.

More: [ten-minute guide](docs/guide.md) · [manual](docs/manual.md)

## Results

On 296 new documents:

- **99% of bad merges stopped** (770 of 775)
- **2% of good merges wrongly split** (348 of 16,953)

[Every test, including the ones it failed](RESULTS.md)

## Works with

- **While you build:** LightRAG, Microsoft GraphRAG, Graphiti, Neo4j's builder, or [your own](docs/manual.md#your-own-builder)
- **On a finished graph:** Neo4j, FalkorDB, Memgraph, Postgres, MySQL, SQLite, or CSV, JSON and Parquet files

## Limits

- It finds mix-ups. It doesn't check whether each fact is true.
- Your graph must keep some of the source text, because that is what it compares.
- Small graphs get more good merges wrongly split, about 5%.
- We tested it on English news and meeting notes, using TypeSafe. OpenRouter offers the same model, but we haven't tested that route.
- A cleaner graph didn't clearly improve an AI's answers in our two tests.

## Help out

Found a mix-up it missed? [Send it to us](CONTRIBUTING.md). Licence: [Apache 2.0](LICENSE).
