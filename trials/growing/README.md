# Does a graph stay right as its documents change?

One LightRAG graph, six rounds. In each round news stories join the folder, change or go. After one yes at the start,
`graphsure watch` does everything else, with nobody there. Then we look at whether the graph is still right.

**Result: the graph stayed right, and growing did it no harm.** All 91 file changes were noticed and carried out,
nothing was left behind, and all 19 bad merges were caught. Two parts of the marks were not met as written: good merges
kept apart went over 5% in rounds 2 and 5, and the last round held too few bad merges to say much on its own.
[Results](#results) has the numbers.

The rules and pass marks below were written and committed before the first round was built.

## The documents

34 Wikinews stories in five families: mine accidents, bridge collapses, transit strikes, hurricanes and ferry disasters
(`data/stories.txt`). Each family has several events that share names, such as "Mine", "The Bridge", "Union" and "Death
Toll", so there are bad merges to stop. No earlier trial used them.

The edits are real. Wikinews keeps every version its writers saved, and we use up to three that really differ, so facts,
death tolls and whole paragraphs change as they did at the time. `data/rounds.json` says which version of which story is
in the folder in each round, and is fixed by a seed before anything is built. Six stories are deleted in round 5, and two
of them come back in round 6. A third of the files are Markdown, a third PDF and a third Word.

## The marks

Merges, over every pair of files in one family that hold a thing with the same name:

1. At least 80% of bad merges caught, in every round.
2. At most 5% of good merges wrongly kept apart, in every round.
3. Growing does no harm: on each of those two counts the last round is at most 2 points worse than the same things
   checked all at once, by a check with no memory of earlier rounds.

Files:

4. Every added, edited and deleted file is noticed, and nothing is reported that didn't happen.
5. Nothing is left in the graph or in the check's memory from a deleted file. Nothing is left in the memory from a
   passage that was edited out (looked at in the Markdown files, whose text can be compared exactly).
6. Every file in the folder is in the graph, or is listed as failed.
7. Nobody is needed after the first yes, and spending stays within the limit of $2.

If fewer than 10 names have a wrong merge in the last round, marks 1 and 3 have too little behind them, and we say so.

## Who decides what is right

Claude, from the documents and what the graph says about each thing, before opening any score or any decision of the
check. The answers are committed in `data/verdicts.json` before `compare` is run. "Same" is the default. A name is
"unclear" when a careful reader could go either way, and those pairs aren't counted.

Names inside a single file are not marked, because the check only decides between files.

## Run it

`python3 run.py` lists the commands, in order.

## Results

Run on 27 December 2026 with LightRAG, gpt-6-luna and jev-1.16.0. The answers were committed before the scores were
opened. "Files" is what was in the folder at the end of the round.

| Round | Files | New, edited, deleted | Bad merges caught | Good merges kept apart |
|---|---|---|---|---|
| 1 | 9 | 9, 0, 0 | none to catch | 0 of 4 (0%) |
| 2 | 18 | 9, 6, 0 | 1 of 1 | 3 of 27 (**11.1%**) |
| 3 | 26 | 8, 14, 0 | 9 of 9 | 3 of 82 (3.7%) |
| 4 | 34 | 8, 14, 0 | 10 of 10 | 4 of 155 (2.6%) |
| 5 | 28 | 0, 11, 6 | 3 of 3 | 5 of 99 (**5.1%**) |
| 6 | 30 | 2, 4, 0 | 5 of 5 | 5 of 116 (4.3%) |
| Round 6 again, all at once | 30 | | 5 of 5 | 9 of 116 (7.8%) |

| Mark | Met? |
|---|---|
| 1. At least 80% of bad merges caught, every round | Yes, wherever there were any |
| 2. At most 5% of good merges kept apart, every round | **No.** Rounds 2 and 5 were over |
| 3. Growing does no harm | Yes on both counts, but on few bad merges |
| 4. Every file change noticed, none invented | Yes, 91 of 91 |
| 5. Nothing left behind | Yes, nothing in any round |
| 6. Every file in the graph | Yes |
| 7. Nobody needed, within the limit | Yes. $0.03 of the $2 was used. What gpt-6-luna cost is not in that |

What is behind it:

- **Too few bad merges at the end.** Only 3 names had one in the last round, and the rule above asks for 10. Over all
  rounds there were 19 different bad merges in 15 names, and each was caught in every round it was in.
- **The good merges kept apart are the same few:** 5 different pairs of 174, in three names, "Hurricane Season", "Rescue
  Efforts" and "Contract Negotiations". Round 2 is over because three pairs count for a lot when there are only 27.
- **Two of those pairs were together at first** and came apart in a later round, after more or edited stories came in.
- **Growing did no worse than starting again:** 4.3% against 7.8%. That is a difference of 4 pairs, so don't read more
  into it.

Not covered: thousands of files, many rounds on other graph tools, scanned documents, and facts, which aren't checked
yet. One run, by one builder model. `data/` holds every decision of each round, without the stories' own text.
