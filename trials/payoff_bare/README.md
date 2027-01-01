# Better answers from a graph that keeps little text?

[The first test](../payoff/README.md) found no gain on LightRAG, which keeps each story's sentence apart inside a mixed entry.
Many Neo4j graphs keep only a name, a type and links. If two crashes share one entry there, nothing says which link belongs
to which. This test asks the same question of such a graph, with shorter and vaguer questions.

**No, not for ordinary questions.** With the graph alone, our check moved right answers from 77.0% to 77.9%. The mark was 5
points more, and the range tops out at 3.3. With the source text the AI was already at 98%. Questions aimed at mix-ups gained
9.1 points, just short of the 10 needed. The check itself did its job, so the reason is that mix-ups rarely matter to an answer.

## Results

Run on 27 December 2026 with neo4j-graphrag 1.24.0, GPT-6 Luna and Jev 1.16.0. Percent right:

| Questions | What the AI gets | Before | Checked | Perfect | Checked minus before, in points (range) |
|---|---|---|---|---|---|
| Normal, 384 | Graph alone, two steps | 77.0 | 77.9 | 77.6 | +0.9 (-1.4 to +3.3) |
| Normal, 384 | Graph alone, one step | 65.4 | 67.3 | 66.5 | +2.0 (+0.4 to +3.6) |
| Normal, 384 | Graph and passages | 97.9 | 98.6 | 98.2 | +0.7 (0.0 to +1.5) |
| Aimed at mix-ups, 77 | Graph alone, two steps | 64.9 | 74.0 | 68.8 | +9.1 (+0.8 to +17.4) |
| Aimed at mix-ups, 77 | Graph alone, one step | 53.9 | 51.9 | 50.0 | -1.9 (-6.9 to +2.9) |
| Aimed at mix-ups, 77 | Graph and passages | 94.8 | 94.8 | 96.1 | 0.0 (-2.7 to +2.6) |

| Mark | Needed | Result |
|---|---|---|
| A. Better answers to normal questions | +5, range above 0 | **Not met.** +0.9, at most +3.3 |
| B. Better answers where things are mixed up | +10, range above 0 | **Not met,** by a little. +9.1, range above 0 |
| C. No harm | at most 2 lower | Met. Not lower in any of the three setups |

By the rule set beforehand this is a "no". This time there was room: 23 points on the marked setup. The fixes didn't fill it.

**The check did what it should.** Counted in pairs of stories that shared an entry before, it kept apart 109 of the 110 that
mix different things, and split 30 of 1,106 good ones (2.7%). 25 of those 30 are one sports team filed as a place, "Scotland"
in cricket and "Australia" in rugby, kept apart from the country. These counts had no pass mark here.

**Story titles in the split names gave more:** +2.7 points on normal questions with two steps (-0.3 to +5.9) and +3.4 with one
(+1.1 to +5.7). So telling file names may be worth as much as the splitting. It wasn't a marked part of the test.

### Why

- **Mix-ups were rare in what the AI read.** 33 of 3,884 entries mix different things. One was among the nearest entries for 36
  of 384 normal questions (9%), and held something from the question's own story for 13 (3%).
- **Most facts never reached the graph.** Of 750 normal questions, 350 (47%) were dropped because the AI couldn't answer them
  from the story's own part of the graph. That is a far bigger hole than mix-ups. Counting those as no gain, the 0.9 becomes about 0.5.
- **The source text covers for the graph.** With passages the AI got 98% right before any fix.

### Looked at afterwards, so only hints

These come from the first round of marks, before the checked copy existed.

- **Joining split names may take back some of what splitting gives.** A copy with only the mix-ups split, and no names joined,
  gave -0.4 on normal questions (-2.8 to +2.0) and +9.7 on aimed ones (+2.9 to +16.3), two steps. So splitting helps when the
  question is about a mixed entry. People rarely ask those here.
- **It may matter where nearly all documents describe the same kind of event.** The practice run was like that, and 35% of its
  normal questions met a mixed entry, against 9% here. A perfect copy gave +12.7 with the search used here. But those
  were 45 old stories, the search was chosen on them, and that copy wasn't made by our check.

### Can the marking be trusted?

Claude marked 60 answers again without seeing the verdicts, 20 of each kind. They agreed on 51 (85%), and on 54 (90%) for right
or not right. In all 6 of those the marker was the stricter one. This was done on the first round of marks. All copies were then
marked again together, which moved the unfixed graph from 78.0% to 77.0%. So a point either way is noise.

### Repairs and limits

- The marker once left an answer out of its reply, which stopped the run. It's now asked again. Nothing had been read by then.
- The judge's account ran out of credit, so the unfixed and perfect copies were answered and marked first. After a top-up the
  check ran, with its code, the questions, the search and the pass marks unchanged. `ideal` was split from `check` for this.
- One builder, one answering model, one run, short news stories. Claude decided which entries are mixed. For the perfect copy,
  national teams in different sports count as different things.
- It cost roughly $7, over the $4 that was planned, because of a stopped run, an extra copy and marking twice.

## Rules

*Written and committed before the graph was built, any question was written, the check had seen these documents, or any answer
was read.*

### The documents

171 Wikinews stories in one graph (`data/documents.tsv`). No earlier trial used them and the judge has seen none of them.

- **70 ordinary stories,** picked by a seed.
- **101 in eleven families of similar events:** fires, storms, bombings, product recalls, shootings and stabbings, kidnappings,
  deaths of well-known people, court cases, sport, resignations and elections. They were picked by their titles.

They are filed as `doc-017.txt` and so on. The check puts the file name in a split name, and a title there would help the AI.

### The graphs

Neo4j's own builder (neo4j-graphrag 1.24.0, GPT-6 Luna) reads each story. Every copy comes from that one reading.

| Copy | What it is |
|---|---|
| **Before** | The builder as shipped: the same name and type becomes one entry |
| **Checked** | The same build with our check in it, plus joining names that mean one thing. No question answered, no glossary |
| **Perfect** | Joined by `data/answers.json`: every mix-up and split name put right by Claude, before the check runs |
| **Titles** | Checked, with story titles in the split names as a user's own file names might be. Reported, not marked |

The list of types is the one from [the builder trial](../neo4j_builder/README.md). It asks for events under the name the text
uses, such as "the crash", so this graph has more mix-ups than one that holds only people and companies.

### The questions

GPT-6.1 Terra writes them from the documents alone, told to type like someone in a hurry.

- **Normal:** four for each story, the ones a person would most likely ask, and six for each family that need several stories.
- **Aimed:** two for each story in each mixed entry. Reported apart, because only asking these would flatter us.

A question stays only if GPT-6 Luna (1) gets it right from the documents, and (2) gets it right twice from that story's own part
of the graph, before anything is joined. Without the second rule most misses would be facts that the builder never picked up,
which no check of names can bring back. **It also makes the gain look larger than a user would see over all their questions.**
So the share dropped is reported, and the gain is also given as if the dropped questions gained nothing.

### The answers

GPT-6 Luna answers each question twice from each copy, in three setups:

- **Graph alone, two steps:** the 15 entries whose names are nearest the question, their links, and the links of what those lead
  to, up to 300. This is the one that is marked.
- **Graph alone, one step:** 10 entries and their own links. Reported.
- **Graph and passages:** the 5 nearest passages, with the entries in them and their links.

Terra marks each answer right, wrong or missing, shuffled and without knowing the copy. Claude marks 60 again, blind.

### The practice run

45 stories from the first test were used to try the code and to choose the search. Before any fix, graph alone got 45.5% of
normal questions right with one step from 10 entries, 63.2% with two steps from 15, and 55.0% with two steps from 30. The best
was chosen. The perfect copy was also seen then: it changed normal questions by -0.5, +12.7 and +17.3 points. **So whether fixes
matter depends on how far the search walks,** and both are run here. With passages the practice run got 95.9% before any fix,
so there is little room to gain there. That is why the pass mark is on the graph alone.

### The pass marks

| Mark | Needed |
|---|---|
| **A. Better answers to normal questions** | Graph alone, two steps: checked at least 5 points above before, and the whole 95% range above 0 |
| **B. Better answers where things are mixed up** | The same setup, aimed questions: at least 10 points, and the whole range above 0 |
| **C. No harm** | Normal questions: at most 2 points lower in each of the three setups |

- **Yes** needs A and C. It covers graphs like these, read without the source text, and nothing wider.
- **No** if A fails and the top of its range is below 5. Otherwise it's **can't tell**.
- With passages, a gain counts only if it is 3 points or more with the range above 0. If before is above 95% there is no room.
- Ranges come from drawing stories again 10,000 times, not questions, because questions about one story go together.
- Nothing is tuned after the first answers. If a step breaks, the repair is written down here.
