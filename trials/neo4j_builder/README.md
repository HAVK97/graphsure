# The check inside Neo4j's own builder

Does the check stop bad merges when it runs inside Neo4j's own builder (neo4j-graphrag 1.24.0), on real documents?

**Yes, both marks are met.** Run on 27 December 2026 with Jev 1.16.0.

| Mark | Needed | Result |
|---|---|---|
| Bad merges stopped | at least 80% | 27 of 27, in 13 entries |
| Good merges split | at most 5% | 5 of 136 (3.7%) |
| Links with no document recorded | none | none |

It made 136 comparisons, and the whole checked build took 17 seconds with the AI's replies already saved.

**What was split:** "fuel duty" in three yearly budgets (3 pairs), the football club Moe, and the State Emergency Service. The last may well be right to split, because each Australian state has its own. The answers say otherwise and were left alone.

**Limits:** Claude decided the right answers, from the documents and before any score (commit `5ac19d5`). 27 bad pairs is a small number. The stories are short, tidy and in English, and one type list was tried.

## Rules, fixed before any score

- **Documents:** 56 Wikinews stories in nine families of similar events: budgets, floods, cyclones, grand finals, fires, strikes, explosions, referendums and bushfires. They are listed in `data/documents.tsv`. None had a score from the judge before. One can't be saved by the builder, with or without the check, because the AI gave a map as a property, so 55 count.
- **Builder:** GPT-6 Luna reads each story once, and both builds use the same replies. The list of types was chosen so that events are picked out, because proper names alone give almost no bad merges. So this graph has more of them than a default one would.
- **Order:** the checked build adds the stories one after another, in the order of the list.
- **Right answers:** Claude decides from the documents, before the judge is asked anything, for every entry that more than one document mentions. The rules are the ones from [the finished graph trial](../fix_graphs/README.md). They are in `data/answers.json`: 13 entries mix different things and 53 don't. Caloundra's rugby club and its cricket club are different.
- **How it is counted:** each pair of documents that shares an entry in the plain build, up to 10 pairs an entry, picked in a fixed order.

| Mark | Needed |
|---|---|
| Bad merges stopped | at least 80% |
| Good merges split | at most 5% |
| Links with no document recorded | none |

Under 10 entries with a bad merge is too few to say.

## Run it again

```bash
python run.py mark              # the marks again, from data/ alone
python run.py read CORPUS       # or build it again: see the top of run.py. `check` first needs `graphsure check --build`
```

`data/` holds passages from Wikinews, which are free to share under CC BY 2.5. `documents.tsv` names each story.
