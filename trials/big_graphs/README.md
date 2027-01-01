# Big graphs trial

Could someone with about 5,000 documents use the check? What gives way first?

**Yes. Time and memory were fixable, and cost is what grows.** Each document costs more as the graph gets bigger, because more documents share each name. A few words that mean something else in every document, such as "Police" and "The Victims", cause much of that.

## What it costs

| Documents | Comparisons | Tokens | Cost | For each document | Judge |
|---|---|---|---|---|---|
| 100 | 357 | 0.8 million | $0.03 | 0.03 cents | Jev |
| 250 | 1,649 | 3.8 million | $0.16 | 0.06 cents | Jev |
| 500 | 4,580 | 10.5 million | $0.44 | 0.09 cents | Jev |
| 1,000 | 13,657 | 31.7 million | $1.33 | 0.13 cents | Jev |
| 4,956 | about 255,000 | about 542 million | **about $23** | 0.46 cents | stand-in, an estimate |
| 4,956, comparing each name with 10 separate things at most, as it does now | about 143,000 | about 307 million | **about $13** | 0.26 cents | stand-in, an estimate |

- All but the last row compare with every separate thing. The limit is explained [below](#a-limit-for-words-that-mean-something-else-every-time).
- These stories are short, about 2,000 characters. Longer passages cost more.
- **Adding later is cheap.** Adding 50 documents to 950 took 1,081 comparisons with Jev, 0.2 cents a document. At 5,000 the stand-in puts it at about 0.3 cents.

## How long it takes

Our own computing, with a judge that answers at once, on 4 cores:

| About 4,950 documents | Before | After |
|---|---|---|
| First check | about 13 minutes, 1.6 GB of memory | **2.6 minutes, 0.7 GB** |
| Add 5 documents | not measured | 22 s, nearly all of it looking for names that are alike |
| Add 1 document as LightRAG does, joining names later | not measured | 0.1 s |
| Delete 1 document | not measured | 2 s |
| Find the questions to ask | not measured: 18 s at 1,000 documents | 34 s |
| Plan, then check again, a graph in a database with 6 new documents | not measured | 46 s, then 49 s, 3.2 GB |
| Report | not measured | 45 s |

The 13 minutes had other work running beside it, so the true figure is somewhat lower.

Waiting for the judge comes on top. Jev answered in 0.09 seconds on average and never refused a request for coming too fast. From that, a first check of 4,956 documents should take **about an hour**. Before, "Police" alone would have taken about 3 hours, because its 63,000 comparisons waited for each other. That hour is worked out, not run.

The memory file takes about 150 KB a document, 0.75 GB here.

## What was slow, and what changed

- **Every small change waited for the disk.** They are now saved about once a second, and at the end even after a failure. A crash can lose the last second or so, and that is asked again.
- **A name with many meanings was compared one at a time.** After the first three it now asks eight at once. The answers are used in the same order, so the result is the same. A few turn out not to be needed: 1.3% more comparisons on the 1,000 documents. The table above was counted before this change.
- **Saved answers were read from start to finish for each name.** They now have an index.
- **Text and patterns were worked out again and again.** Those are remembered.

**The answers did not change.** Jev's saved answers for 1,000 documents were played back through the old and the new code. All 29,779 mentions and labels, 13,959 saved answers and 197 joined names came out the same.

## The estimate shown before a check

It was right for small graphs and too low for big ones, because it took every answer to be "the same". At 5,000 documents the check would have stopped itself at its limit partway through. It now expects more questions for a word ("the police", with a small letter in the document) than for a name, and more still for dates.

| Documents | Real cost against the old estimate | Against the new one |
|---|---|---|
| 100 | 0.92 | 0.81 |
| 250 | 1.10 | 0.93 |
| 500 | 1.16 | 0.85 |
| 1,000 | 1.33 | 0.81 |
| 500 more, added to 500 | not measured | 0.92 |
| 50 more, added to 950 | not measured | 0.89 |

These were measured without the limit below. With it, the last three come to 0.86, 0.90 and 0.91. The new one was fitted to these same documents, so other kinds may differ. The check still stops at twice the estimate.

## A limit for words that mean something else every time

Two names out of 87,000 made a third of all the comparisons: "Police" (414 documents) and "The Victims" (216). So a mention is now compared with at most 10 of the separate things its name stands for, the ones in most documents. If none match, it is kept apart, marked "unconfirmed", and its label says how many it was compared with. The report names every such name. `most_things = "all"` in `graph.toml`, or `most_things=None` in Python, compares with all.

- **Played back on the real 1,000 documents:** 6 of 29,779 mentions ended up under another thing, all of them "Police". 15 labels became "unconfirmed". Cost fell by 8%.
- **At 4,956, by the stand-in:** cost falls by 43%.
- **The marked trials don't change.** Their published marks on single pairs don't go through this step at all. For whole groups:
  - *Messy merges:* no name stands for more than 6 things, and with Jev's saved scores 0 of 2,806 mentions differ.
  - *Hard merges:* some pairs had no saved score, so the 47 documents were checked again with Jev, with and without the limit. 0 of 1,798 mentions differ, and no name stands for more than 8 things. Both runs caught 39 of 41 bad merges and kept 44 of 980 good ones apart. An earlier replay had 41 and 39. That isn't the limit, as both runs here agree. The passages were cut again for this run, which may be why.
  - *Two names:* no name stands for more than 6 things.

## How it was tested

- **Documents:** 4,956 Wikinews stories that mention Britain, Australia or New Zealand, chosen so that names repeat as they would in one organisation's files.
- **Names:** found by GPT-6 Luna with a short prompt, not a full LightRAG build. On 38 stories that LightRAG had read before, it found 35 things a story against LightRAG's 25, and 10.7 shared with another story against 9.1. So the numbers here are, if anything, a little high.
- **Judge:** Jev for up to 1,000 documents. Beyond that a stand-in (`standin.py`) that disagrees about as often as Jev did. Fitted to 500 documents, it foresaw 15,021 comparisons for 1,000, and Jev needed 13,657.
- **Spent:** $0.90 on finding names and $1.49 on Jev.

## What this doesn't show

- **Nothing about accuracy.** No right answers were made for these documents.
- Nobody has run 5,000 documents through the real judge, or through a real LightRAG, Neo4j or Postgres of that size.
- A big graph has far more open questions (about 6,500 by the stand-in). The screen still asks 10, but one about "England" could show 91 quotes. That needs a better screen.
- A finished graph is read into memory, so 5,000 documents need about 3 GB. Much larger ones need a computer with more.

## Run it again

`corpus.py` makes the documents, `run.py` runs and times the check, and the notes at the top of each say how.
