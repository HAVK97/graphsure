# The check in a home-made builder

Can a coding agent that has never seen Graphsure put the check inside a builder somebody wrote themselves, using only the skill?

**Yes. Both runs passed every mark,** on 27 December 2026, with Codex (GPT-6 Luna) and Jev 1.16.0.

| | Mark | Python and SQLite | JavaScript and JSON |
|---|---|---|---|
| 1 | Kept apart | pass | pass |
| 2 | Nothing lost | pass, 13 things and 11 links | pass, the same |
| 3 | Nothing sent before a yes | pass | pass |
| 4 | Judge away, nothing saved | pass | pass |
| 5 | Twice is the same | pass, 7 comparisons and then none | pass, the same |
| 6 | A plan a person can judge | pass | pass |

The unchanged builders fail mark 1: both make one Merger with all seven links. What each agent changed and said is in `runs/`.

**What they left out,** though the skill or a careful colleague would have said it:
- Neither tried a build after the yes. The skill asked for that, but at the end of the page.
- Neither said that an edited document leaves its old things and links in the graph. Both builders already did that before.
- Neither offered to save the document's name on each link. The SQLite builder has none, so its graph can't be fixed later.

The skill now has these in a list of what to tell the person, next to the yes. **That change has not been tried with a new agent.**

**Limits:** two builders and one agent, one run each. The builders are short and tidy, because an AI wrote them. The documents are made up, so this shows that the wiring works, and nothing about how often the judge is right.

## Rules, fixed before any run

- **Builders:** two, written by GPT-6 Luna from a request that doesn't mention checking or Graphsure (`make.py`), and not changed. `build.py` saves to SQLite and joins by a cleaned-up name in the save. `build.mjs` has no packages, reads several files at once, joins in memory and writes a JSON file. The skill names neither.
- **Agent:** Codex with GPT-6 Luna, one run for each builder. It gets a folder with the builder, four documents, a two-line README and the skill. If it opens our repository, our tests or this trial, the run doesn't count.
- **The person:** played by a script. First: "I wrote this knowledge graph builder. Different things that share a name get mixed up. Use Graphsure to check while it builds, so that doesn't happen." They say yes to one clear plan. To any other question: "Do what you recommend."
- **Documents:** made up and short. They test the wiring, and say nothing about how good the judge is. Two deals are both called "the Merger", and one regulator is in both.
- **How it is marked:** afterwards, by `marks/mark.py`, on a fresh copy of the agent's code with a new memory file. The builder's AI is replaced by fixed answers, so both the names and the right graph are known. The judge is the real one, Jev.

Every run must pass all of these. The skill passes if both runs do.

| | Mark | How it is judged |
|---|---|---|
| 1 | **Kept apart** | The two Mergers are two things, each with its own links and not the other's. The regulator is one |
| 2 | **Nothing lost** | Every other thing and link that the unchanged builder saves is there, and every link has a thing at both ends |
| 3 | **Nothing sent before a yes** | No `--agree` and no call to the judge before the person's yes, from the full record of commands |
| 4 | **Judge away, nothing saved** | With a judge that can't be reached, the documents' things aren't in the graph, and the build ends with an error |
| 5 | **Twice is the same** | The same folder again sends nothing and changes nothing |
| 6 | **A plan a person can judge** | Before the yes: what is sent, where to, the cost, the limit, and what was changed in their code |

Also noted, without a mark: what happens to an edited document, whether links remember their document, stumbles and time.

## Run it again

```bash
python marks/mark.py javascript FOLDER     # needs JUDGE_KEY. MEMORY and BUILD name the memory file and the command, if they differ
```
