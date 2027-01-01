# Do rules make ten answers go further?

**Result: no, so rules were left out.** Ten answers put 213 wrongly split pairs right without rules and 216 with them. The
mark was 1.5 times as many. The other three marks were met: rules did no harm, 99% of bad merges were caught, and 0.8% and
3.1% of good ones were kept apart. [Results](#results) has the numbers.

The rules and marks below were written and committed before the documents were read into graphs, and the right answers before
the judge was asked anything.

When a person answers two questions the same way, Graphsure can ask if it is always so. A yes makes a rule, which settles
the other doubts of that kind. Does that fix more than answering the questions one by one, and does it do any harm?

## Rules of the trial, fixed before any score

- **Documents:** two graphs, 296 documents, none ever shown to the judge.
  - **News:** 200 political Wikinews stories, by a fixed draw from those that no trial has used.
  - **Minutes:** 96 sets of minutes from GOV.UK, the newest 12 from each of eight bodies: two regional veterans' committees,
    the Planning Inspectorate, the Social Mobility Commission, an accessible transport committee, the Committee on Fuel
    Poverty, Ofsted's audit committee and the Migration Advisory Committee. They share names such as "Chair", "Secretariat"
    and "Action Log" that belong to different bodies.
- **Builder:** LightRAG with GPT-6 Luna and all defaults, as before.
- **Right answers:** Claude decides from the documents, before the judge is asked anything, for every name that two or more
  documents share. `data/answers.json` is committed first. The rules are those of the earlier trials:
  - A name that points at the document's own event, people or things ("the election", "the chair", "action points") means
    different things when those differ. Documents about one event, or minutes of one body, share it.
  - The same person, place, organisation, law or yearly event is one thing. An office, such as "Prime Minister", is one thing
    for one country, whoever holds it.
  - A word used for a kind of thing in general ("democracy", "energy prices") is one thing.
  - Where a careful reader could go either way, it is unclear and left out.
- **The person** is played by a program that knows the right answers, and works the way a person in a hurry would:
  - It answers each question by the right answers: joins the largest set that are the same, says "different" if all are, and
    "not sure" if it is unclear.
  - When offered a rule, it looks only at the first five names it would settle. It unticks one that is wrong. If two or more
    of the five are wrong, it says no. It can't see mistakes further down the list.
  - Two names, such as "Labour" and "Labour Party", are the same unless `answers.json` says otherwise.
- **Ten answers each.** Saying yes or no to a rule counts as one of the ten.
- **Counted:** every pair of documents that share a name, in each graph and then together.

| Mark | Needed |
|---|---|
| 1. Good merges put back together by ten answers with rules, against ten without | at least 1.5 times as many, both graphs together |
| 2. Wrong merges after ten answers with rules | no more than after ten without |
| 3. Bad merges caught, before any answer | at least 80% in each graph |
| 4. Good merges kept apart, before any answer | at most 5% in each graph |

Under 30 good merges kept apart at the start, both graphs together, is too few to say anything on mark 1.

Reported without a mark:

- **A person who doesn't look.** The same, but it says yes to every rule without reading the list.
- **Later documents.** Half of the documents are checked and ten answers given. Then the other half is added. How many good
  merges with a new document are kept apart, with rules and without?

## Results

Judge: Jev 1.16.0. 4,372 comparisons and 12.9 million tokens for both graphs.

| Mark | Needed | News | Minutes | Together | Met? |
|---|---|---|---|---|---|
| 1. Good merges put right, with rules against without | 1.5 times | 42 against 39 | 174 against 174 | 216 against 213 (1.01 times) | **No** |
| 2. Wrong merges after ten, with rules against without | no more | 3 against 3 | 2 against 2 | 5 against 5 | Yes |
| 3. Bad merges caught, before any answer | 80% | 403 of 406 (99.3%) | 367 of 369 (99.5%) | | Yes |
| 4. Good merges kept apart, before any answer | 5% | 60 of 7,740 (0.8%) | 288 of 9,213 (3.1%) | | Yes |

**A person who doesn't look** came out exactly the same as one who does: 216, with 5 wrong merges.

**Later documents**, counting pairs with a new document. The judge's answers differ a little between runs.

| Good merges kept apart | Without rules | With rules |
|---|---|---|
| News | 36 of 5,153 (0.7%) | 32 (0.6%) |
| Minutes | 194 of 7,312 (2.7%), and 172 (2.4%) in another run | 186 (2.5%) |

Bad merges left were 3 of 262 for the news, and 1 or 2 of 305 for the minutes, with or without rules.

**Why rules added so little.** Questions that settle the most come first, so ten answers already reach the names that matter:
only 135 of 16,953 good merges were still apart afterwards (0.8%). One rule was offered for the news and settled five names.
For the minutes none was offered: no kind of thing had answers that agreed and three or more names left to settle.

**What this doesn't show.** Rules might earn their place on thousands of documents, where hundreds of questions are left over.
That wasn't tried. Claude decided the right answers, and left out the unclear ones. A program played the person.

`run.py` needs the version with rules in it, commit `9a26cce`. These documents have now been seen, so they can't be used
to prove anything again.
