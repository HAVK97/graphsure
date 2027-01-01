# Install

**Contents:** [the package](#the-package) · [the key](#the-key) · [another judge](#another-judge) · [if something blocks it](#if-something-blocks-it)

## The package

It needs Python 3.10 or later. For a finished graph, give it its own environment, so it can't clash with the project:

```bash
python3 -m venv .graphsure
.graphsure/bin/pip install "graphsure[EXTRA] @ git+https://github.com/HAVK97/graphsure"
.graphsure/bin/graphsure --help
```

On Windows, the folder is `.graphsure\Scripts`. Where the other pages say `graphsure`, use this path to it.

| Graph | `EXTRA` |
|---|---|
| Neo4j, Memgraph | `neo4j` |
| FalkorDB | `falkordb` |
| Postgres | `postgres` |
| MySQL | `mysql` |
| GraphRAG output, or other Parquet files | `parquet` |
| SQLite, CSV, JSON, LightRAG's own files | none: leave out `[EXTRA]` |

To check **while a graph is built**, install it in the project's own environment instead, with the project's own installer. That adds a dependency, so ask first.

The repository is private for now. If the install says it can't be found, the person's GitHub account needs access to it. Don't ask them for a token in the chat.

## The key

`example`, `connect`, `check --plan`, `questions`, `report` and `labels` need no key. `check` does.

Show the plan first, so they know what the key is for. Without a key, `check` shows it and sends nothing. Then ask the person to do this in their own terminal:

1. Make a key at one of these. Either is enough.
   - **OpenRouter,** open to anyone: sign in at openrouter.ai/keys, make a key, and add a little credit at openrouter.ai/credits. Set it as `OPENROUTER_API_KEY`.
   - **TypeSafe,** who make the model: console.typesafe.ai. New sign-ups there have been paused at times. Set it as `JUDGE_KEY`.
2. Set it with `export OPENROUTER_API_KEY=...` or `export JUDGE_KEY=...` in the terminal that you run in, or in their shell's own settings file, then start you again from there. You only see what was set before you started.

Never ask them to paste the key to you. If they do anyway, don't use it, don't repeat it, and suggest they make a new one.

**What to tell them about OpenRouter:** passages go to openrouter.ai, which passes them on to TypeSafe, so two companies handle the text. It asks for the same model, but nobody has compared its answers with calling TypeSafe directly, which is how this tool was tested. The plan says both.

If they already have an `OPENROUTER_API_KEY` for something else, `check` finds and uses it. The plan names openrouter.ai, so they still agree first. If both keys are set, `JUDGE_KEY` is used.

**The plan changes with the key.** With no key set, it names api.typesafe.ai. If they choose OpenRouter, run `graphsure check` again once the key is set, show the new plan and ask again: a yes to one service doesn't cover the other.

## Another judge

`JUDGE_URL` and `JUDGE_MODEL` point the check at another service, or at a model on their own computer, which keeps all text there. It must accept TypeSafe's request format. The limits were only set for `jev-1.16.0`, and the command refuses other models, because the same score can mean something else. So this is a testing job, not a quick setting. Say that before you start on it.

## If something blocks it

- **Your sandbox has no network** (the default in some agents): `connect` can't reach a database, and `check` can't reach the judge. Ask the person to allow that one command. Don't look for a way round.
- **Your sandbox hides the key:** some agents remove settings with KEY in the name. If the person has set it and you can't see it, ask them to run the `check --agree` command themselves.
- **"There is no folder of documents":** paths in `graph.toml` count from where you run the command, so run every command in the same folder.
- **"belongs to another one":** the memory file is from a different graph. Use `--memory other.db`.
- **"Stopped at the agreed limit":** what was settled is saved, and their yes is used up. Say how much is done and what it has cost, run `graphsure check --plan`, show the new plan and ask again. `--plan` never sends anything.
