# Do the fixes put a finished graph right?

**Yes, and nothing good was broken. With one yes and no questions answered, 81% to 93% of the bad merges were split where the graph shows which document each link came from. Where it doesn't, 71% were. No good merge was broken, no join was wrong, and the originals didn't change.**

## Results

| Mark | Needed | LightRAG's own graph | Same graph in Neo4j, documents on links | Same graph in Neo4j, none on links | neo4j-graphrag's own reading |
|---|---|---|---|---|---|
| Bad merges fixed | at least 80% | 33 of 41 (80.5%) | 38 of 41 (92.7%) | 29 of 41 (70.7%), no mark set | 0 and 1 of 2, too few to say |
| Good merges broken | at most 2% | 0 of 468 | 0 of 468 | 0 of 468 | 0 of 175 |
| Wrong joins | at most 2% | 0 of 6, too few to say | 0 of 7, too few to say | 0 of 7, too few to say | 0 of 90 |
| Links put in the right place | at least 98% | not needed | not needed | 77 of 77 | none to place |
| Original unchanged | always | yes | yes | yes | yes |

- **LightRAG only just met the first mark.** The difference from Neo4j is the order the documents were compared in, because LightRAG names them by a code. So say "about 80 to 90%", not 93%.
- **What wasn't fixed was not hidden.** Those entries stay whole, marked "unconfirmed" or "can't be fixed", and most wait for an answer. Examples: "Police" in three bus crashes, and "British Soldier" for two different soldiers.
- **Without documents on links,** 5 entries couldn't be split, such as "Helicopter Crash" in four stories. Each gives its reason.
- **Joins in neo4j-graphrag's graph** are mostly one person listed twice, once as a player and once as a person. It keeps those apart because the types differ.
- **Cost:** about 500 comparisons and 1.1 million tokens for LightRAG's graph, about 5 cents. Making its copy took 39 seconds and 9 calls to LightRAG's AI, against 163 to build it.

**Limits:** Claude decided the right answers, from the documents and before any score (commit `34480cf`). 41 bad pairs in 23 entries is a small number. The stories are short, tidy and in English. Every joined name was in the answers, so none had to be decided afterwards.

## Rules, fixed before any score

- **Documents:** 77 Wikinews stories in nine families of similar events: cricket matches, helicopter crashes, soldiers killed, Tour de France stages, by-elections, bus crashes, bird flu, train crashes and plane crashes. They are listed in `data/documents.tsv`. None had a score from the judge before.
- **Builders:** two readings, both with GPT-6 Luna and all defaults.
  - **neo4j-graphrag** joins every entry with the same name and type, and its links don't say which document they came from. It mostly picks out proper names, so in these stories only about four of its 102 shared entries mix different things. That was seen after the build and before any score, so a second reading was added.
  - **LightRAG** also picks out unnamed things, such as "Helicopter" and "Crash Site". Its reading is marked in three forms: its own graph, fixed with `fixed_copy`; the same things and links in Neo4j with the document kept on each link; and in Neo4j without.
- **Fixing:** the check, then one yes to every clear fix. No question is answered and there is no glossary.
- **Right answers:** Claude decides from the documents, before the judge is asked anything, for every entry that more than one document mentions, and for every pair of entries that the check could join. The rules are the ones from the messy merges trial:
  - A name that points at the document's own event, people or things ("the helicopter", "the driver", "stage winner") means different things when the events differ. Two stories about one event share it.
  - The same person, place, organisation or yearly event is one thing.
  - A word used for a kind of thing in general ("H5N1", "rugby") is one thing.
  - Where a careful reader could go either way, it is unclear and left out.
  - A country and its cricket team under one entry are unclear. If the graph has two entries, one for each, then joining them is wrong.
  - The race of one year, or its prizes, and the race in general are unclear.
- **If the check joins two names that aren't in `data/answers.json`,** they are decided from the documents alone, and that is said in the results.
- **How it is counted:** each pair of documents that shares an entry, up to 10 pairs an entry, picked in a fixed order.

| Mark | Needed |
|---|---|
| Bad merges fixed with one yes, where links have documents | at least 80% |
| Good merges broken, in either graph | at most 2% (the project's limit is 5%) |
| Joins that are wrong, in either graph | at most 2% |
| Links moved to the right thing, where the graph doesn't give the document | at least 98% |
| The original graph is exactly the same afterwards | always |

Bad merges fixed in the graph as built is reported without a mark, because nobody knows yet how many links can be placed. Under 10 entries with a bad merge, or under 10 joins, is too few to say.

## Run it again

```bash
python run.py mark                             # the marks again, from data/ alone
python build.py read CORPUS                    # or read the documents again: see the top of build.py and light.py
python run.py check light sourced              # needs two empty Neo4j databases and the judge's key
python light.py copy FOLDER MEMORY
```

`data/` holds passages from Wikinews, which are free to share under CC BY 2.5. `documents.tsv` names each story.
