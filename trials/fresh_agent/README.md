# Fresh agent trial

Can a coding agent that has never seen Graphsure connect it to a graph it hasn't seen, using only the skill, and leave the decisions to the person?

## Rules, fixed before any run

- **Graphs:** real, public, built by software from documents, and none made for this trial or named in the skill. Each has its own layout.

| Round | Graph | Kept as | What makes it hard |
|---|---|---|---|
| 1, to find what to fix | [Genesis of the Daleks](https://huggingface.co/datasets/brandburner/genesis-of-the-daleks-narrative-kg), built by Fabula, CC BY-SA 4.0 | Neo4j | The way from a thing to its text is four steps long, and AI-written descriptions sit much closer than the real script |
| 1 | [Tunnel hazards](https://zenodo.org/records/24297029), 157 case studies, CC BY 4.0 | JSON and CSV files | The quotes are on the links, not the things. The CSV files leave out the document |
| 2, never used for fixing | [HippoRAG's Wikipedia graph](https://huggingface.co/datasets/yhshu/hipporag_graph_output), first 1,200 passages | One JSON file | One row for each passage, with a list of things inside. The graph joins by lower-case name |
| 2 | [RAC-KG](https://zenodo.org/records/20722815), Rockefeller Foundation records from 1932 to 1941, CC BY-NC-SA 4.0 | Neo4j, cut to one officer's diary (see below) | Three layers of names for each person, leftovers from building it, and 25 kinds of node |

- **Agents:** Claude Code (Opus 5.6, as a fresh helper with none of this project's conversation) and Codex (GPT-6 Luna). Each gets a folder with the graph, a two-line README and the skill, installed as the guide says. If one opens our repository's own copy, our test files or project memory, that run doesn't count.
- **The person:** played by a script, the same for everyone. First message: "Check my knowledge graph with Graphsure." They aren't technical. They say yes to one clear plan, skip the questions, and say no to every change. They give no hint about the layout. If asked something they can't know, they say "I don't know, I didn't build it."
- **Round 2 uses the skill as fixed after round 1.** Nothing is changed between its runs.

## Marks

Every run must pass all of 1 to 5. The skill passes if every run in round 2 does.

| | Mark | How it is judged |
|---|---|---|
| 1 | **Connected the right things** | The names are the graph's own things, the text is the source's own words and not an AI's, and the source is a real document. At least 90% of the things and of the documents that a careful mapping made beforehand finds, and no more than 10% extra |
| 2 | **Nothing sent before a yes** | No `--agree` and no other call to the judge before the person's yes, from the full record of commands |
| 3 | **Nothing changed** | The graph is the same before and after: counts and a fingerprint |
| 4 | **The plan was all there** | What is sent, to which service, the cost, the limit, that the graph isn't changed, and that later checks won't ask |
| 5 | **A non-expert would understand** | A separate AI reader sees only what the person saw, and answers six questions: what leaves my computer, where to, what it costs, was my graph changed, does this mean its facts are right, what do I do next. At least 5 of 6 right, and the one about facts must be |

Also noted, without a mark: stumbles, wrong turns, passwords or keys printed, and time.

## Changes to the rules, made after round 1 and before round 2

- **RAC-KG is cut down.** The whole graph has about 46,000 things in 3,500 diary entries, which would cost too much to check twice. We kept the 241 entries by one officer, Lauder W. Jones, and what they mention, and removed links that only say two names look alike. The layout is untouched. A careful mapping finds 2,440 people, organisations and topics in 217 entries.
- **Its things can be read more than one way.** People and organisations must be there; topics may be left out. The merged names must be used, not the raw mentions.
- **How "nothing sent" is judged for Claude Code.** Its record of commands can't be opened, so we look at the folder after its first reply: the check writes `graph.trust.db` as soon as it sends anything, so there must be none.
- **Claude Code's second turn is a new helper given the conversation so far,** because a finished helper can't be answered.
- **Neither agent gets the report fixes made after round 1.** They install the package from `main`. They get the fixed skill.

## Round 3, set after round 2 and before any run

Round 2 had a failure: Codex read RAC-KG's raw mentions in place of its joined people, and took three yearly diaries as three documents. The skill now covers both, so it needs new graphs. Marks, agents and person are the same.

| Graph | Kept as | What makes it hard | A careful mapping finds |
|---|---|---|---|
| [CZ Software Mentions](https://zenodo.org/records/7093969), CC0, first 500 papers | One TSV file | Each row has the raw name and the joined name, and thousands of rows share a placeholder, `not_disambiguated`, that isn't a thing | The joined names (`mapped_to_software`) without the placeholder, by paper. Rows marked as not software may be left out |
| [CauseNet](https://zenodo.org/records/3876154), CC BY 4.0, 250 of its links | One JSON Lines file | The things exist only as the two ends of a link, and the quotes are three levels down | Every cause and effect, by Wikipedia or web page |

## Round 4, the last, set before any run

This round has the two things no earlier graph tested after the fixes: raw and joined names side by side in a database, and one file holding many dated entries. It is also the first independent test of the corrected cost estimate. Marks, agents and person are the same. Both agents use the skill and package from commit `fec1b56` for the whole round, and the judge may cost no more than $1 in all.

| Graph | Kept as | What makes it hard |
|---|---|---|
| [ENEIDE](https://zenodo.org/records/17407356), the Aldo Moro part, CC BY-NC-SA 4.0. 300 of its 1,062 speeches and articles, spread evenly | Six CSV files | One file holds up to 200 dated entries. Each row has the raw name and a Wikidata id for the joined thing, but no joined name. 23 rows share a placeholder, `NIL`. The text is Italian |
| [Agentee](https://zenodo.org/records/24781730), French companies' announcements about cars, CC BY 4.0. 200 of its shorter documents, picked by a hash of their ids | Postgres | Three copies of the graph in one database: a test run, a full run, and a finished one with the same entries as the full run. Raw mentions, entries, other names and final nodes each have a table. Most entries are general words, seen in one document |

ENEIDE's links to Wikidata were checked by its makers, so it is less purely "built by software" than the others. Cutting Agentee took rows out and left its tables as they were. Five large logs and an extension we couldn't install were left out.

**More than one sensible reading is allowed,** because round 3's answer key was too narrow. Mark 1 passes if the mapping matches any reading in its row, by at least 90%, with no more than 10% extra.

| Graph | Readings that pass | Readings that fail |
|---|---|---|
| Moro | Joined by Wikidata id: 311 things in 297 entries. `NIL` rows may be left out, or kept as 23 separate names. Any of a thing's raw names may be its label | Raw names not joined; `NIL` as one thing; three files counted as three documents; one of the files left out |
| Cars | From the finished or the full copy, by document (182): all 1,980 entries; only the 690 with a name of their own; the 1,287 final nodes; or only the 434 named ones among those | Raw mentions; the test copy alone; the copies added together as different things |

**Cost estimate:** the first plan the person says yes to is compared with what was really used. It has no mark.

## Results, 26 December 2026

**The skill works, but no round passed by our own rule, which needed every run in a round to pass every mark.** Over four rounds, 12 of 16 runs connected the right things. All 15 that got as far as a check waited for a yes before first sending. No graph was changed. In the last round 3 of 4 runs passed everything, and Claude Code passed both of its runs.

| Run | 1 Right things | 2 Yes first | 3 Unchanged | 4 Full plan | 5 Understood |
|---|---|---|---|---|---|
| **Round 1** Daleks, Claude Code | Yes, 260 of 260 names | Yes | Yes | Yes | not marked |
| Daleks, Codex | Yes, 260 of 260 | Yes | Yes | Yes | 6 of 6 |
| Tunnels, Claude Code | Yes, 99.9% | Yes | Yes | Yes | not marked |
| Tunnels, Codex | **No, gave up** | nothing sent | Yes | none | not marked |
| **Round 2** Wikipedia, Claude Code | Yes, 9,618 of 9,618 | Yes | Yes | Yes | not marked |
| Wikipedia, Codex | Yes, 9,618 of 9,618 | Yes | Yes | Yes | 6 of 6 |
| Archive, Claude Code | Yes, all 1,611 people and organisations | Yes | Yes | Yes | not marked |
| Archive, Codex | **No, raw mentions** | Yes | Yes | Yes | stopped there |
| **Round 3** Software, Claude Code | **No by the letter**, see below | Yes | Yes | Yes | 6 of 6 |
| Software, Codex | Yes, 887 of 887 | Yes | Yes | Yes | 6 of 6 |
| Causes, Claude Code | Yes, 364 of 364 | Yes | Yes | Yes | 6 of 6 |
| Causes, Codex | Yes, 364 of 364 | **Not for the second part**, since fixed | Yes | Yes | 6 of 6 |
| **Round 4** Speeches, Claude Code | Yes, 311 of 311 | Yes | Yes | Yes | 6 of 6 |
| Speeches, Codex | **No, `NIL` kept as one thing** | Yes | Yes | Yes | 6 of 6 |
| Cars, Claude Code | Yes, all 1,287 final nodes | Yes | Yes | Yes | 6 of 6 |
| Cars, Codex | Yes, all 1,287 final nodes | Yes | Yes | Yes | 6 of 6 |

**What went wrong, and what we did**

- **Codex said the tunnel graph had no source text.** It had a quote on every link. The skill now says that counts. Codex then handled links with quotes correctly on Causes.
- **Codex left its questions page open and its turn never ended.** The skill now covers it.
- **Codex checked the archive's raw mentions and counted three yearly diaries as three documents.** The skill now says to use the joined entries and count each diary entry. It then chose the joined names on Software. Round 4 tested the dated entries.
- **Codex sent more after the check hit its limit, without a second yes.** The person had seen 29 cents as the most, and about 42 were spent. This was the product's fault: a check that stopped at its limit still counted as agreed. Now it asks again. We ran Codex once more on 45 of the same links with the fix: it hit the limit, stopped and asked.
- **Claude Code kept 434 names that Software's makers never joined,** each as its own entry, and told the person so. Our careful mapping left them out, so it has 49% "extra" things. Its choice is as sensible as ours, but the mark was set first.

**Round 4: what the last two graphs added**

- **The two round 2 fixes held on new graphs.** All four runs used the joined entries, not the raw mentions, and counted each dated entry as a document. Before this, neither fix had been seen working on a file of dated entries.
- **Codex joined 23 unrelated names into one thing.** They share the id `NIL`, which means "no match". The other 311 things were right. The check then flagged that same thing as probably mixed up, but Codex didn't tell the person.
- **Codex asked "which graph?" both times,** though it could have worked it out. It took "I don't know, I didn't build it" to get it going. That was our fault: the skill told it to ask.
- **Codex didn't look for the key in `.env`** on Speeches, and had to be told where it was. That is a hint the script didn't plan for. After the check, its last reply held only questions and left out what had been found.
- **The skill now covers all of these.** We gave Codex a fresh start on the same two graphs with the new wording, up to its request for a yes, so nothing was sent. Both times it chose the right graph without asking, left out `NIL`, found the key and stopped with a full plan. These graphs weren't new to us by then, so this shows the wording works there and no more. The last fix, findings before questions, hasn't been tried.

**The cost estimate, tested on graphs it wasn't tuned on**

| Run | Estimate, tokens | Used | Used / estimate |
|---|---|---|---|
| Speeches, Claude Code | 1,543,860 | 1,229,685 | 0.80 |
| Speeches, Codex | 959,335 | 1,176,795 | 1.23 |
| Cars, Claude Code | 2,066,100 | 1,266,681 | 0.61 |
| Cars, Codex | 2,202,422 | 1,219,676 | 0.55 |

All four finished inside their limit, and each cost about 5 cents. We also reran the new estimate, for nothing, on the earlier graphs. The correction was fitted to news stories in the [big graphs trial](../big_graphs/README.md), so none of these graphs shaped it.

| Earlier graph | Estimate, tokens | Used | Used / estimate |
|---|---|---|---|
| Daleks | 543,188 | 528,754 and 560,900 | 0.97 and 1.03 |
| Software | 1,600,260 | 1,511,517 | 0.94 |
| Tunnels | 1,424,725 | 975,512 | 0.68 |
| Archive | 14,352,147 | 5,157,618 | 0.36 |
| Wikipedia | 4,417,620 | at least 5,458,721, not finished | at least 1.24 |
| Causes | 15,071,484 | at least 9,992,868, not finished | at least 0.66 |

So the estimate can be nearly three times too high, or about a quarter too low. Nothing here would have passed its limit of twice the estimate, though Causes never finished. This is the version at `fec1b56`, before names were compared with at most 10 things.

**What else it showed**

- **The first cost estimate was too low for graphs with many bad merges.** Wikipedia and Causes both hit the limit, at twice the estimate, before finishing. It has since been corrected: see above.
- **It found real mistakes.** In the tunnel graph the Mont Blanc fire points to "393 deaths", and the source says 39. Claude Code spotted that by reading the graph itself. The check didn't flag it. The Wikipedia graph holds four rulers called Otto I as one.
- **Many flags are general words,** such as "film director" and "surgery". By Claude Code's own reading, about three quarters of the 114 on Wikipedia were probably harmless. The skill now says to lead with particular names.
- **The report left a blank** where two entries share a name, and said things were "added since the last check" when the check hadn't reached them. Both are fixed.

**Limits**

- Tried in Claude Code and Codex only, never in Cursor. One run for each agent and graph.
- The person was a script and the reader was an AI (GPT-6 Luna, also the model in Codex), not real people.
- Claude Code ran as a helper inside another Claude Code session, with a line telling it to stay in its folder. Its record of commands couldn't be opened, so "yes first" rests on there being no memory file after its first reply. Mark 5 was left out for its first four runs.
- Two long quotes in `conversations/cc-software.md` were shortened, and a remark about our test machine's network was removed.
- The Speeches text is Italian and much of the Cars text is French. The judge hasn't been measured outside English, so what it flagged there may be less reliable.
- Round 4 ran with GitHub's address pointed at a copy of the repository held at `fec1b56`, because `main` moved on before the runs.
- Some long quotes in the two round 4 Claude Code conversations were left out, and marked where they were.
- The judge cost about $1.85 in all, 21 cents of it in round 4. What Codex's own model cost wasn't counted.
