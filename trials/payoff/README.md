# Does an AI give better answers from a fixed graph?

**No, not in this test.** The share of right answers was the same before and after the fixes, with and without the passages.
A perfect copy, with every mix-up put right by hand, did no better either. So the check isn't what held it back: in a
LightRAG graph of short stories, mixed-up names hardly ever cause a wrong answer.

## Results

Run on 27 December 2026 with LightRAG 1.5.8, GPT-6 Luna and Jev 1.16.0. 403 questions, percent right:

| Questions | What the AI gets | Before | Fixed | Perfect | Fixed minus before, in points (range) |
|---|---|---|---|---|---|
| Normal, 316 | Graph and passages | 99.5 | 99.5 | 99.8 | 0.0 (-0.5 to +0.5) |
| Normal, 316 | Graph alone | 89.7 | 89.7 | 90.5 | 0.0 (-1.3 to +1.3) |
| Aimed at mix-ups, 87 | Graph and passages | 98.9 | 98.9 | 98.9 | 0.0 (0.0 to 0.0) |
| Aimed at mix-ups, 87 | Graph alone | 88.5 | 89.7 | 87.4 | +1.1 (-1.1 to +3.6) |

| Mark | Needed | Result |
|---|---|---|
| 1. Better answers in ordinary use | +3, range above 0 | **Not met.** 0.0 |
| 2. Better answers where things are mixed up | +10, range above 0 | **Not met.** +1.1 |
| 3. No harm | at most 2 fewer | Met, 0.0 in both setups |

By the rule set beforehand this is a "no", because the top of each range is below what was needed.

**Mark 1 could not have been met.** The AI already got 99.5% right with the passages, so there were only 0.5 points to win.
The pass mark should have allowed for that. The test shows that fixes add nothing to a collection like this one. It doesn't
show what they add where answers are often wrong.

### Why the fixes changed so little

- **Mixed entries are common in what the AI reads.** One was shown for 260 of 316 normal questions (82%), and for 128 (41%) it
  held something from the question's own story. For ordinary stories that is 30 of 143, for similar ones 98 of 173.
- **They rarely mislead it.** LightRAG keeps each story's sentence apart inside the entry: "Car Crash" says that a Honda hit a
  tree *and* that a car fell from a collapsed road. The question names the crash, so the AI takes the right one. On the 128
  questions the graph alone gave 88.7% before, 87.5% fixed and 89.8% perfect.
- **Most wrong answers have another cause.** With the graph alone, 32 of 403 questions failed in every copy. In 20 of
  them the words of the right answer aren't in what the AI was given: LightRAG didn't pick the fact up, or didn't find it.
- **A few did change, both ways.** Fixed, it stopped giving another earthquake's aftershock (6.4) for Christchurch's (5.6), and
  found who led the 2007 championship. But it also gave the 5,427 deaths of the Yogyakarta earthquake as Christchurch's. That
  number is an entry of its own that never says which earthquake it means, so no check of names could catch it.

### What the check fixed here

One yes put right 23 of the 34 mixed entries in full, and one in part. Counted in pairs of documents, up to 10 an entry as in
[the finished graph trial](../fix_graphs/README.md), that is 40 of 75 (53%), **well below the 80 to 93% found there.** The other
10 wait for an answer, marked "unconfirmed". "Police" and "Emergency Services" are most of them. No good merge was broken.
This wasn't a marked test of the check, but the lower number should be quoted beside the higher one.

### Can the marking be trusted?

Claude marked 60 answers again without seeing the marker's verdict or the copy, picked so that wrong and missing answers were
well covered. They agreed on 54 (90%), just enough. On right or not right, they agreed on 57.

### Limits

- One builder, one answering model, one run. LightRAG is kind to mix-ups. A graph that keeps one short text or none for each
  thing, as many Neo4j graphs do, could suffer more. That hasn't been tested.
- Short news stories, and questions that name their event. Long reports, and questions such as "what happened to the merger?",
  may be harder.
- The file name in a split name ("Car Crash [salvage-crew...]") could itself help the AI. It wasn't enough to show.
- Claude decided which entries are mixed, and an AI wrote and marked the questions. Nobody checked by hand.

## Rules

*The rules below were written and committed before any question was written, before the check had seen these documents, and
before any answer was read.*

## The documents

144 Wikinews stories in one LightRAG graph (`data/documents.tsv`). None had a score from the judge before.

- **72 ordinary stories,** picked by a seed from the 3,822 that no trial had used.
- **72 in eight families of similar events:** earthquakes, car crashes, cricket matches, Formula One races, strikes, killings,
  ships and aircraft. They stand for a folder where many documents describe the same kind of thing. The two halves are
  reported apart as well as together.

## The graphs

LightRAG reads the documents once, with all defaults. Three copies are then made from that one reading, in the same way and
order. The same request to its AI gets the same reply in all three, so only the names differ.

| Copy | What it is |
|---|---|
| **Before** | Nothing fixed |
| **Fixed** | What a user gets from the check and one yes to every clear fix. No question answered, no glossary |
| **Perfect** | Every mix-up and split name in `data/answers.json` put right. It shows the most that any check of names could add |

`data/answers.json` was made by Claude from the documents, before any score: 34 entries that mix different things, and 34
names that belong with another. It isn't used to mark the check here. It makes the perfect copy, and says what to aim at.

## The questions

An AI writes them (GPT-6.1 Terra), from the documents alone. It never sees a graph, so it can't favour one.

- **Normal:** two for each story, that a person using the collection would most likely ask. And four for each family that need
  more than one story.
- **Aimed:** one for each thing in each mixed entry, about that thing in that story. Reported apart, because only asking
  these would flatter us. They cover every mixed entry, whether or not the check goes on to fix it.

A question is dropped if an AI given the right documents, with the rest of the family beside them, can't get the written
answer. That happens before any graph is asked. `data/questions.json` is committed before the check runs.

## The answers

GPT-6 Luna answers with LightRAG's own search and prompt, in its default "mix" mode, asked for a single paragraph. The search
words are worked out once for each question and used for all copies. Each question is answered twice in each of two setups:

- **As shipped:** the graph and the passages, which is what LightRAG gives by default.
- **Graph alone:** the same, with the passages and the list of files taken out. Some tools work this way.

If two copies give the AI exactly the same text, they share the same answers.

## The marking

GPT-6.1 Terra marks all answers to one question together, shuffled, without being told which copy each came from. File names
in square brackets are taken out first. Each is right, wrong, or no answer. Claude marks 60 of them again, also without
knowing the copy, to see if the marker can be trusted: they should agree on at least 90%.

## The marks

The number is the share of answers that are right, fixed minus before, in points. The range is 95%, from drawing whole
documents again 10,000 times (whole entries for the aimed questions).

| Mark | Needed |
|---|---|
| 1. Better answers in ordinary use: normal questions, as shipped | at least 3 points more, and the range above 0 |
| 2. Better answers where things are mixed up: aimed questions, graph alone | at least 10 points more, and the range above 0 |
| 3. No harm: normal questions, each setup | at most 2 points fewer |

- **"Yes, it gives better answers"** needs mark 1. If only mark 2 is met, we say that it helps on mixed-up things and not that
  it helps in general.
- **"No"** is when the top of the range is below what is needed. Anything between is **"can't tell"**.
- Also reported, with no mark: normal questions with the graph alone, aimed questions as shipped, the perfect copy, and wrong
  answers apart from "no answer".
- **How often a normal question is touched:** the share where the text from the before copy holds an entry that mixes things,
  and the share where that entry includes the question's own story. Worked out by plain code.

## Run it again

```bash
python ask.py result                 # the numbers above, from data/ alone
python build.py plain CORPUS WORK    # or everything: see the top of build.py and ask.py. About $4 and half an hour
```

`data/names.json` holds the names that the two copies changed, `data/marks.json` every mark, and `data/second-marks.json` the
60 marked twice.
