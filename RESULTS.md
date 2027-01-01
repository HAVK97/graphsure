# Test results

What the check gets right, what it gets wrong, and what we haven't tested. Each trial has its own page with the rules, the numbers and the code.

**A bad merge** is two different things saved as one. It is the mistake this exists to stop. **A good merge kept apart** is the price: one thing left as two. We count pairs of documents that share a name.

## The main test: 296 new documents

200 news stories and 96 sets of committee minutes. The judge had seen none of them, and the aims were set first.

| | Aim | News | Minutes | Together |
|---|---|---|---|---|
| Bad merges stopped | at least 80% | 403 of 406 | 367 of 369 | **770 of 775 (99.4%)** |
| Good merges kept apart | at most 5% | 60 of 7,740 (0.8%) | 288 of 9,213 (3.1%) | **348 of 16,953 (2.1%)** |

[The trial](trials/learned_rules/README.md) was also a test of learning rules from a person's answers. That missed its mark, so it isn't in the product.

## Where it is used

| What was tested | Result | Marks met? |
|---|---|---|
| [Inside Neo4j's own builder](trials/neo4j_builder/README.md), 56 news stories | 27 of 27 bad merges stopped. 5 of 136 good ones kept apart (3.7%) | Yes |
| [A LightRAG graph that grew and changed](trials/growing/README.md) over six rounds | All 19 bad merges caught, all 91 file changes noticed. Good ones kept apart: 0% to 11% in a round, 4.3% at the end | **Not all.** Two rounds of six went over 5% |
| [Acronyms and full names](trials/two_names/README.md), 59 GOV.UK pages | 64 of 77 joined (83%), 0 of 76 joins wrong | Yes, on names as written. On LightRAG's graph of the same pages, 1 of 48 joins was marked wrong (2.1%, just over the 2% aim), though it turned out to be right |
| [Fixing a finished graph](trials/fix_graphs/README.md), 77 news stories | One yes split 80% to 93% of the bad merges where links show their document, and 71% where they don't. No good merge was broken | Yes |
| [Fixing another one](trials/payoff/README.md), 144 news stories | One yes split 40 of 75 (53%). Most of the rest waited for an answer | No mark was set |
| [Big graphs](trials/big_graphs/README.md) | 1,000 stories cost $1.33. 5,000 would be about $13, an estimate | No mark was set |
| [A coding agent setting it up alone](trials/fresh_agent/README.md), 16 runs | 12 connected to the graph correctly. In the last round, 3 of 4 passed every mark | **Not all** |
| [A coding agent adding it to a home-made builder](trials/own_builder/README.md) | 2 of 2 passed, on made-up documents | Yes |

## Does a cleaner graph give better AI answers?

**We didn't find that it does.** [On LightRAG](trials/payoff/README.md), the AI got 99.5% of 316 ordinary questions right before and after. [On a Neo4j graph that keeps only names and links](trials/payoff_bare/README.md), it was 77.0% before and 77.9% after, where the mark was 5 points better. Questions aimed at the mix-ups went from 64.9% to 74.0%, just short of the 10 points we asked for.

The stories were short, and we tried few ways of searching the graph. So use this if you care what the graph itself says: people look things up in it, count from it and decide from it.

## What to keep in mind

- **Claude decided the right answers,** from the documents and before the check ran on them. No person has marked them. Claude also helped to build the check.
- **The tool was called graph-trust until 31 December 2026.** Recorded conversations and code from the trials still say so.
- **You can't see that order from here.** The aims and answers were saved before the scores in a private repository. This is a fresh copy without that history.
- **English only,** and mostly news stories, minutes and government pages. Emails, chat and contracts are untested.
- **The judge was Jev 1.16.0, called at TypeSafe directly.** OpenRouter's route hasn't been compared with it.
- **Facts aren't checked at all.** An earlier version tried, and caught none of 10 real mistakes, so it is left out for now.

## What is in the test files

- Code, right answers and results for every trial above, with the name or address of each document.
- **Text from Wikinews** in some trials, shared under [CC BY 2.5](https://creativecommons.org/licenses/by/2.5/). Each trial's `data/` lists the stories. Passages were cut and put into graphs.
- **Not the text of the minutes,** because they name many people. `trials/learned_rules/data/sources.txt` has their addresses.
- **Not the conversations** from the coding agent trial, because some quote datasets whose licences limit sharing.
- **Not three early trials** used while building the check. They hold company documents that we can't share.
