# The manual

Everything Graphsure does, by hand. New here? Start with [the README](../README.md), or [the ten-minute guide](guide.md) if a coding agent will do the work.

## Works with

**While the graph is being built,** so a bad merge never gets in:

| Tool | Run on the real tool |
|---|---|
| **LightRAG** 1.5.8+ | Yes |
| **Microsoft GraphRAG** 3.3+, standard method | Yes, 3.3.0 |
| **Graphiti** 1.0+, on Neo4j or FalkorDB, for documents but not chat | Yes, 1.0.1 |
| **Neo4j's own builder**, `neo4j-graphrag` 1.24+ | Yes, 1.24.0 |
| **[Your own builder](#your-own-builder)**, in any language | Python and JavaScript, [added by a coding agent](../trials/own_builder/README.md) |

**On a graph you already have,** by language. A few lines in a [mapping file](../skills/graphsure/references/mapping.md) say where the names and source text are:

| Language | Run on the real tool | Should work, never run |
|---|---|---|
| **Cypher** | Neo4j 5, FalkorDB, Memgraph 3.15 | Amazon Neptune |
| **SQL** | Postgres 17, MySQL 8.4, SQLite | Any other with a standard Python driver |
| **Plain files** | CSV, TSV, JSON, JSON Lines, Parquet | |

**Anything else:** export two tables, things and links, and use plain files. Or call `Checker.check` yourself before you save.

**A graph that kept no source text can't be checked.** There is nothing to compare it with.

## The commands

For a graph you already have. Each one is finished in one go, so a coding agent can run them too.

```bash
graphsure connect --tool neo4j --url neo4j://localhost:7687 --user neo4j --documents my-docs
graphsure check
graphsure dashboard
graphsure fix
```

| Command | What it does | Sends anything? |
|---|---|---|
| `example` | Checks a tiny made-up graph, with saved answers. Needs no key | No |
| `connect` | Writes the mapping file, `graph.toml`, and shows the first few things so you can see it is read correctly. If it doesn't know your layout, it lists what the graph holds and leaves gaps to fill in | No |
| `check` | Looks for things that were mixed up | **Yes, once you agree** |
| `watch` | [Keeps the graph right by itself](#keep-it-right-by-itself) when files change, within a limit you set | **Yes, once you agree** |
| `questions` | Opens [the questions screen](#the-questions-screen). `--list` and `--answer ID=same` do it without a page | No |
| `report` | Makes one page: how healthy is the graph, and what needs you? | No |
| `dashboard` | Opens [one live page](#the-dashboard): health, questions, fixes and history | Only if you press "Check them" |
| `fix` | Makes [a corrected copy](#fixing-a-finished-graph) with the clear mistakes put right. Shows them and asks first. Your graph is never changed | No |
| `labels` | Writes the trust labels to a file for an AI. `--find "Anna Clarke"` gives one, `--save` puts them in your graph and `--remove` takes them out | No |

**Before the first check, you see what will be sent, to whom, and the cost:**

```text
Before anything is sent:
  What   passages from 58 of your 58 documents, with the names of things in them
  To     api.typesafe.ai, a hosted service, to be read by the AI model jev-1.16.0
  Cost   about 13 cents, for about 1,024 comparisons. It stops by itself at 6,090,730 tokens (about 26 cents)
```

In a terminal it asks you. Run by an agent, it stops there with a code, and the agent should show you the plan and ask. It goes on only with `--agree CODE`, and a code only fits the plan it came with. The tool can't tell who typed the code, so an agent that ignores this could agree for you. You are asked again if the judge moves to another service, or if a check could cost more than you agreed to. `check --plan` only shows the plan.

**The report** lists what needs you, in order: entries that look like two things joined, questions, files that added nothing, files edited or deleted since, and things listed under two names. To find files that added nothing, it needs the folder your documents are in (`--documents`). It says each time that links haven't been checked.

- Add `--json` to any command to get its result as data. It ends with 0 when done, 1 when something is wrong, and 3 when a person has to agree first.
- Settings live in a `[check]` section of `graph.toml`: `documents`, `glossary`, `memory` and `most_things`, [the limit for names with many meanings](#big-graphs).
- The report, the labels file, `graph.trust.db` and [the domain file](#the-domain-file) hold names or quotes from your documents. Keep them as safe as the documents.
- **LightRAG, GraphRAG, Graphiti and Neo4j's own builder,** checked while they build, have no mapping. Use the memory file: `graphsure report --memory trust.db --documents my-docs`. Before the first build, run `graphsure check --build --memory trust.db --documents my-docs`: see [below](#before-you-start-your-text-leaves-your-computer).

## The dashboard

```bash
graphsure dashboard
```

One page on your own computer that follows the graph as it changes.

- **Health** opens with the clearest mix-ups, each with the quotes that show it. Below are five areas: different things merged into one, one thing split under several names, documents that added nothing, what is out of date, and facts the source doesn't support. Nothing checks facts yet, so that one always says "Not checked yet". There is no overall score.
- **Questions** asks the 10 that matter most. You can skip any, and undo any.
- **Fixes** shows what a [corrected copy](#fixing-a-finished-graph) would put right, makes it when you press the button, and goes back to an earlier one. It ends with a message to paste into your coding agent, so that your app uses the copy and your builder gets the check.
- **History** lists what changed, when and why.

Your graph is only ever read, and following it sends nothing. When new things appear, the page shows what a check would send, to whom and the cost, and waits for you to press "Check them". That is a yes to that one check. If the graph changes in between, nothing is sent and you see the new cost.

**Ask first, or automatic.** You are asked before each check until you say otherwise. After the first check, the bottom of the Health tab lets you switch to automatic: new text is then checked by itself while the page is open, up to the amount you set for any 30 days. What was already spent on this graph counts. When a check would go over, it waits for you. Fixes always wait for your yes, and you can switch back at any time. To keep it going with the page closed, use `graphsure watch`. While that is running, the page shows it and leaves the checking to it.

How quickly a change shows depends on what your graph tool can say about itself:

| Graph | Added or deleted | Edited |
|---|---|---|
| Postgres, FalkorDB, SQLite, plain files | Within seconds | Within seconds |
| Neo4j | Within seconds | About once a minute, by reading the graph again |
| MySQL, Memgraph, Neptune | About once a minute | About once a minute |
| LightRAG, GraphRAG, Graphiti and Neo4j's own builder, checked while they build (`--memory trust.db`) | Within seconds, during a build | Changes made outside a build don't show |

A big graph takes longer to read, so it is read less often: 5,000 documents took about 45 seconds. MySQL, Memgraph and Neptune haven't been tried with the dashboard. Give it your documents folder (`--documents`) to see files that added nothing, and files edited or deleted since. If some can't be compared with a file, the page says how many. While a build or a check is running, questions wait until it has finished.

The page closes with its program: about a minute and a half after you close it, or with Ctrl+C. A check you agreed to finishes first.

## Before you start: your text leaves your computer

The default judge, Jev, is a hosted service. Passages from your documents are sent to `api.typesafe.ai`, or, with an OpenRouter key, to `openrouter.ai`, which passes them on to TypeSafe. The check says so each time it starts. To keep text on your computer, point it at a judge you run yourself.

```bash
pip install -e ".[lightrag]"      # or graphrag, graphiti, neo4j-graphrag, neo4j, falkordb, postgres, mysql, parquet, documents (PDFs)
export JUDGE_KEY=...              # your TypeSafe key, or: export OPENROUTER_API_KEY=...
```

**OpenRouter** is the way in for anyone who can't get a TypeSafe key. It asks for the same model, `typesafe/jev-1.16`, with the same limits, but its scores haven't been compared with calling Jev directly, and every test result here comes from calling it directly. If both keys are set, `JUDGE_KEY` is used.

**Nothing is sent until you agree.** For a finished graph, `graphsure check` asks. For a check inside a build (LightRAG, GraphRAG, Graphiti or Neo4j's own builder), `protect` refuses to start until you have run this once:

```bash
graphsure check --build --memory trust.db --documents my-docs
```

It shows what goes where and a rough cost, by the amount of text: about 11 cents for 350,000 characters. 1,000 news stories, 2 million characters, really cost $1.33. Each document costs more as the graph grows, because more documents share each name. Your yes is kept in the memory file, so later builds with the same file run without asking, also unattended ones. A new memory file or another service needs a new yes.

**Builds stop at a limit.** It covers what every build and check on this graph spent in the last 30 days: 1 dollar, or twice the estimate if that is more, unless you set `--limit DOLLARS`. After that, new documents fail and nothing is joined unchecked. A higher limit needs a new yes. If you agreed before there were limits, your builds have none until you set one. What your graph tool's own AI costs comes on top, and this can't limit it.

`JUDGE_URL` and `JUDGE_MODEL` change the judge. It must accept TypeSafe's request format. Limits are only set for `jev-1.16.0`, because the same score can mean something else from another model. Test another model first, then pass `Judge(limits=Limits(...))`.

## LightRAG

```python
from graphsure.connectors.lightrag import protect

rag = LightRAG(...)
trust = protect(rag, "trust.db")            # the one added line
await rag.initialize_storages()
await rag.ainsert(texts, file_paths=names)

await trust.join_names()                    # optional: "CMA" and its full name become one thing
report = await trust.report(expected=names)
report["kept_apart"]      # things that would have been joined
report["unconfirmed"]     # the ones it wasn't sure about
report["unused_files"]    # files that added nothing, and why
```

- A thing kept apart gets its file in its name: `Anna Clarke [heart-study.pdf]`.
- Give your AI the labels: `trust.annotate(await rag.aquery_data("..."))`.
- Undo a split: `await trust.rejoin("Anna Clarke [heart-study.pdf]")`.
- If the judge can't be reached, that document fails and nothing is joined unchecked. Then run `await trust.retry()`.

**Already have a LightRAG graph?** Check it as it is, with nothing changed: `graphsure connect --tool files --folder rag_storage`, or `--tool postgres` if LightRAG keeps its text there.

## GraphRAG

```bash
python -m graphsure.connectors.graphrag index --root ./my-project      # in place of: graphrag index --root ./my-project
```

Or in Python, before you build:

```python
from graphsure.connectors.graphrag import protect

trust = protect("trust.db")
await graphrag.api.build_index(config)       # as usual, and the same for an update
report = trust.report()                      # as for LightRAG
```

- `await trust.ask()` opens the questions screen. Build again to use the answers: GraphRAG reuses what its AI already read.
- An update to a graph first built without the check works too.
- The "fast" method joins things while it reads, which leaves no gap for a check. Build as usual, then check the finished graph with `layout = "graphrag"`.

## Graphiti

```python
from graphsure.connectors.graphiti import protect

graphiti = Graphiti(driver)
trust = protect(graphiti, "trust.db")        # the one added line
await graphiti.add_episode(...)              # as usual, and the same for add_episode_bulk

report = await trust.report()
await trust.ask()                            # your answers change the graph
await trust.rejoin("John Smith [rovers.md]") # undo a split
```

- A thing kept apart takes its own facts with it. A footballer's match reports don't end up on a finance director of the same name.
- If the judge can't be reached, `add_episode` fails and none of that episode's things or facts are saved. Add it again later.
- **Chat messages and JSON are not checked.** They go in as Graphiti decided, and `report["not_checked"]` lists them. In a trial of 12 short messages the check split "Sam" into four, where Graphiti alone was right: one message says too little to compare.

## Neo4j's own builder

```python
from graphsure.connectors.neo4j_graphrag import protect

pipeline = SimpleKGPipeline(llm=llm, driver=driver, embedder=embedder, from_file=False)
trust = protect(pipeline, "trust.db")                               # the one added line
await pipeline.run_async(text=text, file_path="asda.pdf")           # as usual. Always give the file's name

report = await trust.report()
await trust.join_names()                                            # one thing under two names, such as CMA
await trust.ask()                                                   # your answers change the graph
await trust.rejoin("Anna Clarke [heart-study.pdf]")                             # undo a split
```

The builder saves every mention by itself, then joins all that share a name and a type across the whole graph. The check runs just before the save, and takes the place of that joining step.

- Every link remembers which documents it came from, in `trust_from`. The builder alone doesn't keep that.
- If the judge can't be reached, `run_async` fails and nothing of that document is saved. Add it again later. Your graph tool's own AI then reads it again, and you pay for that again.
- Use the same `trust.db` for every pipeline that adds to the graph.
- **Don't run Neo4j's fuzzy or spaCy resolver on the graph afterwards.** They join names that look alike, so "Anna Clarke" and "Anna Clarke [heart-study.pdf]" would become one again. `protect` refuses a pipeline that has one.
- The builder joins only within a type. If its AI calls someone a "Player" in one document and a "Person" in the next, they stay two.

**How well it works so far:** on 55 news stories it hadn't seen, with the aims and the right answers fixed first, it stopped 27 of 27 bad merges and split 5 of 136 good ones (3.7%). Claude decided the right answers, and 27 is a small number. Details: [trials/neo4j_builder](../trials/neo4j_builder/README.md).

## A graph you already have

Write a mapping file, `graph.toml`:

```toml
tool = "neo4j"
url = "neo4j://localhost:7687"
user = "neo4j"
password = "${NEO4J_PASSWORD}"        # from the environment. A password written here is refused

[things]
match = "(thing:Company)-[:SEEN_IN]->(chunk:Chunk)"
name = "thing.title"
source = "chunk.file"
text = "chunk.body"
```

```python
from graphsure import Checker
from graphsure.connectors import connect

store = connect("graph.toml")
print(store.preview())       # the first few things found. If it looks wrong, fix the mapping before you check
report = store.check(Checker("trust.db"))
report.doubtful_merges       # one thing in the graph whose sources seem to mean two or more
```

[The mapping guide](../skills/graphsure/references/mapping.md) has an example for each language. Graphs made by LightRAG, GraphRAG, Graphiti, `neo4j-graphrag` or FalkorDB's `graphrag-sdk` need one line instead of the sections, such as `layout = "graphiti"`. A mistake in the file gives an error that says what to change and what the graph has.

Checking only reads: the database itself is told to refuse changes. To put right what it finds, [make a corrected copy](#fixing-a-finished-graph).

`store.write_labels(report)` is a separate step you choose. A SQL database gets one new table, `graphsure_labels`, and a folder of files gets one new file, `graphsure_labels.csv`. A Cypher database gets `trust_label`, `trust_why`, `trust_parts` and `trust_same_as` beside your own properties. `store.remove_labels()` takes them off.

## Fixing a finished graph

`graphsure fix` turns what the check found into fixes, and makes a corrected copy. **Your graph is never changed.** Plain code does it, not an AI, and nothing is sent anywhere.

- **Split:** "Anna Clarke" holds two people, so each gets her own entry, with its own passages and links.
- **Join:** "RFA" and "Regional Flood Agency" are one organisation, so they become one entry with everything both had.

```text
Clear: 3 fixes
  f4b065  Split 'Anna Clarke' into 2. 1 link moves.
          Anna Clarke, from harbour-wall.md and 1 more: "Anna Clarke, the civil engineer leading the work, said it would hold back the worst winter storms."
          Anna Clarke [heart-study.md], from heart-study.md: "Anna Clarke, a heart surgeon at Westhaven General since 2009, has started a study of 400 patients."
  f75424  Join 'Regional Flood Agency' and 'RFA'. harbour-wall.md says 'Regional Flood Agency' is 'RFA'. 1 link moves.
  d20e2e  Split 'Riverside' into 2.
          Riverside, from new-homes.md: "Riverside, an estate of 90 new homes on the old mill site, can go ahead."
          Riverside [town-news.md], from town-news.md: "Riverside, the town's only theatre, reopened on Friday after a year of repairs."
```

One yes covers every clear fix. What the check wasn't sure about stays as it is, marked "unconfirmed", until you answer the question.

**If you aren't happy with it:**

| You want | Run |
|---|---|
| One fix undone | `graphsure fix --leave ID` |
| The copy as it was before the last round | `graphsure fix --back` |
| Any earlier copy | `graphsure fix --copies`, then `--back NUMBER` |
| No fixes at all | `graphsure fix --remove`. Your original is as it always was |

Going back lasts until you say yes to more fixes. An earlier copy isn't kept as a file: it is made again from your graph, so if your graph has changed since, you get the same fixes on the graph as it is now, and it says so.

**Where the copy goes:**

| Your graph | The copy |
|---|---|
| FalkorDB | A second graph beside it, `NAME_fixed` |
| Neo4j, Memgraph | An empty database of its own, which you name in `graph.toml`: `[copy]`, then `url = "neo4j://localhost:7688"`. It uses the same user and password unless you give others |
| Postgres, MySQL, SQLite | Three new tables in the same database: `graphsure_things`, `graphsure_mentions` and `graphsure_links`. Your own tables can have any shape, so they aren't copied like for like |
| Files | A second folder beside it, `NAME-fixed` |
| LightRAG, GraphRAG | A second graph, built with `fixed_copy` from what their AI already read. See [LightRAG](../skills/graphsure/references/lightrag.md) and [GraphRAG](../skills/graphsure/references/graphrag.md) |
| Amazon Neptune | Not possible yet |

`graph.fixed.toml` is written beside `graph.toml`, so you can open or check the copy like any graph.

- **It needs to know where a link came from.** To split an entry, each link has to go to the right half. If the graph doesn't record the document of each link, the fix works it out from which documents mention both ends. If more than one answer is possible, the entry stays whole, and the reason is shown.
- **It is checked before you get it.** The copy is read back, and every passage and link must be where it was planned. If not, it is deleted and you are told.
- **Old descriptions:** where an AI's description mixed several things, the documents' own words replace it. Search vectors are copied as they were, so make them again if your tool uses them.
- **New documents:** `graphsure fix --update` makes the copy again with only the fixes you already said yes to. New ones wait for a new yes. `graphsure watch` does this by itself after each check, but it never makes the first copy.

From Python:

```python
from graphsure.fixes import Fixes

fixes = Fixes(store, checker)
fixes.plan()       # {"clear": [...], "waiting": [...], "cannot": [...], "left": [...]}
fixes.make()       # yes to all the clear ones. make(approve=False) only makes those that already have a yes
fixes.leave(id); fixes.make(approve=False)
fixes.go_back()
```

**How well it works so far:** on 77 news stories it hadn't seen, one yes split 80 to 93% of the bad merges where links show their document, and 71% where they don't. It broke none of 468 good merges and made no wrong join. The bad merges were few, 41 pairs, and Claude decided the right answers. Details: [trials/fix_graphs](../trials/fix_graphs/README.md).

On another 144 stories it did less: one yes split 40 of 75 bad pairs (53%). Most of the rest were "Police" and "Emergency Services", which wait for an answer.

**Do the fixes give better answers?** Not in the two tests so far. LightRAG's AI got 99.5% of 316 ordinary questions right both before and after, and a perfect copy did no better. LightRAG keeps each document's words apart inside an entry, so mix-ups rarely mislead it. A Neo4j graph that keeps only names and links came out much the same: 77.0% right before and 77.9% after, from the graph alone. Details: [trials/payoff](../trials/payoff/README.md) and [trials/payoff_bare](../trials/payoff_bare/README.md).

## Your own builder

Any program that saves a graph can ask for the right names just before it saves. In Python:

```python
from graphsure import Thing, build_checker

checker = build_checker("trust.db")          # once. Stops here until someone has agreed to what is sent
things = [Thing("Anna Clarke", "heart-study.pdf", passage, "person")]
report = checker.check([], {"asda.pdf": full_text}, things, complete=True, names=False)

report.names["Anna Clarke", "heart-study.pdf"]           # the name to save it under
```

In any other language, run `graphsure names --memory trust.db` with what was found, as JSON, and it prints the names. The skill's page for [your own builder](../skills/graphsure/references/own-builder.md) has the format, where to put it, and what to do when documents change.

Use one `trust.db` for each graph, and a separate one for checks made before saving. It remembers every decision, so later documents are compared with earlier ones and nothing is asked twice. It holds passages from your documents, so keep it as safe as you keep them.

## When your documents change

The memory file means a graph can grow over weeks. New documents are compared with what is already there, and only what is new or edited goes to the judge.

| | Document added | Document edited | Document deleted |
|---|---|---|---|
| **LightRAG** | Checked as it is read | `trust.update(...)` replaces the old version | Noticed by itself |
| **GraphRAG** | Run an update | Run a full index | Run a full index |
| **Graphiti** | Add the episode | Remove the old episode, add the new one | `graphiti.remove_episode(...)` |
| **Neo4j's own builder** | Run the pipeline on it | Delete the old version from the graph, then run the pipeline on the new one | Delete it from the graph. The next run notices |
| **Finished graph** in a database | Run `store.check(...)` again | Save the new version, then run it again | Remove it, then run it again |
| **Your own builder** | `checker.check(...)` | `checker.check(..., complete=True)`, then delete what `report.gone` lists | `checker.forget_source(name)` |

With LightRAG, one call brings the graph in line with your folder:

```python
done = await trust.update({"asda.pdf": text_now, "fuel.pdf": text_now})
done["added"], done["edited"], done["same"], done["failed"]
done["missing"]      # in LightRAG but not in your list. Deleted only with remove_missing=True
```

Instead of a list, you can give it the folder: `await trust.update("my-docs", remove_missing="deleted")`. It then reads text, PDF, Word and web pages itself, and deletes only the documents whose file was in that folder and has gone. An edited file is deleted and read again, so if reading it fails, it is out of the graph until the next `update` or `await trust.retry()` succeeds.

Deleting a document also wipes its passages from the memory file. The record of what was decided stays: names and scores, no passages.

### Keep it right by itself

```bash
graphsure watch --memory trust.db --documents my-docs --run "python build.py" --limit 5
```

When files are added, edited or deleted, it waits until they are left alone, then runs **your own update command**. It works with any tool, because you say what the command is: a program that calls `trust.update`, or `python -m graphsure.connectors.graphrag index --root ./my-project`.

For a graph you already have, leave out `--memory`. After your command, it checks what is new in the graph. Without `--run`, it checks whenever you have updated the graph yourself.

**You agree once, before anything runs.** It shows the folder, the command, where passages go and the limit. Changing any of those needs a new yes. After that it stops and waits for you only if:

- **The limit is reached.** Files that don't fit stay as they are in the graph. It carries on as older spending drops out of the 30 days, or when you agree to a higher limit.
- **Many files are gone at once:** 3 or more, and over a quarter of them. That can be a drive that isn't connected. If they are meant to go, start it once with `--deletes 12`.
- **Your command fails.** It tries again after 1 minute, then 5, 30 and 60.

The report says when it is paused, and why. It runs until you stop it, and it doesn't start again by itself after a restart of the computer. For that, let your scheduler run it with `--once`.

If your program keeps LightRAG open, use `asyncio.create_task(trust.follow("my-docs"))` in it instead, because two programs can't share LightRAG's files.

**How well it works so far:** one LightRAG graph went through six rounds of 91 real changes to news stories, with one yes at the start. Every change was noticed, nothing was left behind from deleted files, and all 19 bad merges were caught. Good merges kept apart ended at 4.3%, but went over our 5% mark in two of the six rounds. Details: [trials/growing](../trials/growing/README.md).

### Which changes it notices

| Change | How |
|---|---|
| **Edited** text and Markdown | Compares the passages with the file |
| **Edited** PDF, Word and web pages | Compares the file with how it was at the first look, so an edit made before that is missed. Saving a PDF again without changing a word doesn't count. PDFs need `pip install pypdf` |
| **Edited**, any other kind | Sees that the file changed but not where, so everything from it is marked |
| **Deleted or renamed** | The report lists it, and what came from a deleted file is marked "source changed" |

A scanned PDF holds no text, so it is listed as a file that can't be read.

## The questions screen

When the check isn't sure, you can settle it in a few minutes. A page opens on your own computer, shows a short quote from each document, and asks if the name means the same thing in both.

```python
await trust.ask()                    # LightRAG: your answers change the graph
report = store.ask(checker)          # a graph you already have: your answers change the labels
renamed = ask(checker, fact_counts(report))    # your own code: {old name: new name} to apply yourself
```

- **At most 10 questions,** those that affect the most facts first. Skip any or all of them: the graph still works, and those things stay "unconfirmed".
- **One answer settles the whole group,** and it is remembered. New documents and edited files don't overrule it.
- **"Not sure" is fine.** It changes nothing, and you aren't asked again unless a new document adds to the doubt.
- **Everything can be undone,** then or another day: earlier answers are listed on the same screen.
- **It stays on your computer.** The page has no account, loads nothing from the internet, and only this computer can open it.

A finished graph has already joined these things. "The same" clears the doubt. "Different" adds a split to [the fixes](#fixing-a-finished-graph).

On the 58 test documents there were 40 questions. Given the right answers, the first 10 cut the wrongly split pairs from 44 to 30 of 1,072, and all 40 cut them to none, with every bad merge still stopped. Those answers came from the trial's answer key, not from a person using the screen.

## One thing under two names

"CMA" and "Competition and Markets Authority" should be one thing. "CMA" the regulator and "CMA" the Country Music Association should not. Three things can join two names, surest first:

1. **A document says so,** as in "the Competition and Markets Authority (CMA)". Plain code reads this, with no AI.
2. **Your glossary says so,** if you have one.
3. **The names look alike and the judge is sure,** as with "Intl Business Machines" and "International Business Machines". It must be surer than for one name in two documents.

Joining two different things is the worse mistake. So things the check kept apart are never brought together this way, and a doubt becomes a question. The thing keeps its full name, and `other_names` in the report lists the rest. Any join can be undone from the questions screen.

- **LightRAG:** `await trust.join_names()` after adding documents. `trust.update(files)` does it for you.
- **GraphRAG:** a full index does it. An update leaves the names already in the graph alone.
- **Graphiti:** left to Graphiti's own AI, which already does this.
- **Neo4j's own builder:** `await trust.join_names()` after adding documents.
- **Before you save:** `Checker.check` does it. Save each thing under its `identity`. Pass `names=False` to switch it off.
- **A finished database:** nothing is joined in it. `report.same_things` lists the entries that are one thing, and [a corrected copy](#fixing-a-finished-graph) has them joined.

### The domain file

What it learns about your names is kept in one plain file beside the memory file: `graph.trust.db` has `graph.domain.md`. You, or your AI, can read it.

```text
## Names for one thing

- Competition and Markets Authority = CMA
  "The Competition and Markets Authority (CMA) is the UK's competition regulator." (a.txt)
- Kenneth Clarke = Ken Clarke
```

- **Take a name out** and the next check undoes that join, for good. Your later answers are kept.
- **Write a line** and the next check uses it, as it would [a glossary](#if-you-have-a-glossary).
- **Change a meaning** and it stays as you wrote it. A meaning is a document's own sentence, "The X is a …", or is left out. AI never writes one. Few documents have such a sentence: none of the 296 in our last trial did.
- Joining or undoing on the questions screen changes the file too.
- If the file is lost, nothing is undone. The next check writes it again, with your own lines.

It needs `join_names()` where the list above does: with LightRAG and Neo4j's own builder, an edit counts from the next call. GraphRAG uses it at a full index. Graphiti joins names with its own AI, so there an edit counts only for names you joined on the questions screen.

**Why it doesn't learn rules.** We built and tried one: after a pattern in your answers, it asked "is this always so?". On 296 new documents, ten answers put 213 wrongly split pairs right without rules, and 216 with them. The aim, set first, was half as many again, so rules were left out. [The trial](../trials/learned_rules/README.md).

### If you have a glossary

You don't need one. If you do, hand it over as it is:

```python
Checker("trust.db", glossary="terms.csv")            # or protect(rag, "trust.db", glossary=...)
```

```text
CMA = Competition and Markets Authority
IBM: International Business Machines; Intl Business Machines
```

One thing to a line, in a text, Markdown or CSV file, or a dictionary. Descriptions after the full name are ignored. A document that spells the acronym out differently overrules it. If the documents seem to use the name for something else, you are asked. It only joins names. It can't settle whether two documents mean the same "Merger".

### How well it works so far

On 59 new GOV.UK pages picked for acronyms with several meanings (HRA has four), with the aims and the right answers fixed first, no glossary, and names kept as the documents write them:

| | Aim | Result |
|---|---|---|
| Wrong joins | at most 2% | 0 of 76 |
| Acronyms joined to their full names | at least 70% | 64 of 77 (83%) |
| One acronym with two meanings, kept apart | at least 90% | 131 of 131 |

On the graph LightRAG built from the same pages, 22 of 27 were joined, and 1 of 48 joins was marked wrong (2.1%). That one, "Defra" and its full name, is right: it was missing from the answers. Government pages usually spell acronyms out, so expect fewer joins on emails and chat. The [full results](../trials/two_names/README.md) have the rest.

## The labels

| Label | Meaning |
|---|---|
| **backed** | The source names this thing, and no merge behind it is in doubt |
| **unconfirmed** | The check wasn't sure. Use with care |
| **source changed** | The file has been edited or deleted, and this passage wasn't found in it |
| **not checked** | Nothing has looked at it, or it came with no source text, as when an AI agent or a data feed adds it. **Every link says this for now**, because fact checking is paused |

"Backed" means the source says it, not that it is true.

To mark edited files without changing the graph, call `checker.source_changed({name: text_now})`, or `trust.source_changed(...)` with LightRAG. It uses no AI and costs nothing.

## How it decides

The first document to use a name keeps it. When another document uses the same name, the judge gets two questions:

1. **Simple:** with a passage from each, do they name the same real-world thing?
2. **Definition:** with each document's own opening lines and the sentences that introduce the name, do they mean the same one? Nothing here is written by AI.

They join only if both say yes (70% and 90%). Otherwise they stay apart. If either score is under 10%, that is a clear "different". Anything between is a doubt: it gets a second opinion from another document, and if still unsure, it stays apart as "unconfirmed".

### How well it works so far

**On new documents.** 58 news stories and sets of meeting notes, with the aims and the right answers fixed before any score was seen. Every pair of documents that share a name:

| | Aim | Result |
|---|---|---|
| Bad merges stopped | at least 80% | 50 of 51 (98%) |
| Good merges split | at most 5% | 51 of 1,072 (4.8%) |

**On 296 more,** 200 news stories and 96 sets of committee minutes, with Claude deciding the right answers before the check ran:

| | Aim | News | Minutes |
|---|---|---|---|
| Bad merges stopped | at least 80% | 403 of 406 (99.3%) | 367 of 369 (99.5%) |
| Good merges split | at most 5% | 60 of 7,740 (0.8%) | 288 of 9,213 (3.1%) |

Ten answers then cut the good merges still split, both sets together, from 348 to 135 (0.8%). [The full results](../trials/learned_rules/README.md).

**Small or growing graphs can do worse, often about 5%.** One round of [the growing trial](../trials/growing/README.md) reached 11%, 3 of only 27. On the first 58 documents, reading them in three other orders gave 4.9%, 5.0% and 5.3%. Nearly all of the wrong splits (47 of 51) have a side marked "unconfirmed", so look there first. They were mostly a few names, such as a rocket whose every story covers a different flight, or a person who changed jobs.

**On the documents it was built with,** which don't count as proof: 472 of 501 (94%) stopped and 17 of 1,505 (1.1%) split in the parts trial, then 41 of 41 and 39 of 980 (4.0%) in the hard merges trial.

It took about 550 to 770 comparisons, 20 to 30 seconds and 1.9 to 2.7 million tokens for each of those two.

## Big graphs

Tried on 4,956 news stories that share many names. Up to 1,000 used the real judge. Beyond that is an estimate from a stand-in fitted to its answers.

| Documents | First check, Jev's cost | Each document added later |
|---|---|---|
| 100 | $0.03 | |
| 1,000 | $1.33 | 0.2 cents |
| 5,000 | about $13, and under an hour | not measured with the limit below |

A few words that mean something else in every document, such as "Police", cost the most. So a mention is compared with at most 10 of the separate things its name stands for, the ones in most documents. At 5,000 documents that brings about $23 down to about $13. It changed nothing in the marked trials, and 6 of 29,779 mentions in 1,000 news stories.

**When a name reaches the limit, "kept apart" doesn't mean "checked and different".** Those mentions are marked "unconfirmed", and the report and labels name them. To compare with all, put `most_things = "all"` under `[check]` in `graph.toml`, or pass `most_things=None` to `Checker` or `protect`. The next check of the whole graph then finishes what was left out. While building, that only happens for documents you add again. [The full results](../trials/big_graphs/README.md).

## What it can't do yet

- Check whether a link is right.
- Join names that don't look alike, such as "Britain" and "UK", unless your glossary lists them.
- Notice one name used for two things inside a single document.
- Split a bad merge if the graph doesn't show which document each of its links came from.
- Check chat messages.
- Read a very large graph in pieces. Stores are read into memory.

To change the code or add a graph tool, see [CONTRIBUTING.md](../CONTRIBUTING.md).
