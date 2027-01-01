# Two names trial

Can the check join one thing under two names, such as "CMA" and "Competition and Markets Authority", without ever joining two different things that share an acronym?

## Rules, fixed before the build

- **Documents:** the 59 GOV.UK pages in `data/sources.txt`, none used before. They were picked by searching for acronyms with two or more meanings, so the traps are real: HRA (four meanings), NPS (three), BPA (three), PCR, ESA, MCA, DPA, CPS, SMP and LPA (two each). All 59 go into one graph.
- **Builder:** LightRAG 1.5.8 with GPT-6 Luna, all defaults, as before.
- **The check being marked:** `graphsure` as committed with these rules, no glossary, documents in file-name order.
- **A second graph, added after the build and before any check was run:** LightRAG's AI wrote out nearly every acronym, so none of the traps reached its graph. Other builders keep names as written. So the same documents also go through as a graph with every acronym and full name in `data/written.json`, exactly where a document writes it. All four marks apply to it. The LightRAG graph is marked on the first, and on the second and third if it has 20 pairs or more.
- **One fix, at the same time:** LightRAG's names showed that a name can carry its own acronym, "European Space Agency (ESA)". The check now reads those. No scores or joins had been seen.
- **What counts as one thing under two names:** an acronym and its full name, a shortened word and the full word, a company with and without its ending, or one name with different capitals or punctuation. Synonyms ("Britain" and "UK") and singular against plural are not looked for.
- **Right answers:** a wide list of name pairs that could be one thing is made by plain code, wider than the check's own. Claude decides each one from the documents, and commits the answers **before the check is run on them**. A join of two names that isn't on the list counts as wrong.
- **What is counted:** pairs of different names. A pair is joined if the check gives the two names one identity in any document. It is wrong if the documents it was joined for mean different things.

| Mark | Needed |
|---|---|
| Wrong joins, out of all the joins it makes by itself | at most 2% |
| Acronyms and full names that are one thing, joined by itself | at least 70% |
| The same, joined or asked about | at least 80% |
| One acronym with two meanings, kept apart (pairs of documents) | at least 90% |

Joining wrongly is the worse mistake, so the first and last marks decide whether this ships switched on.

## Results

Run once on 26 December 2026, at commit `c7f5457`, after the answers were committed.

| Mark | Needed | Names as written | LightRAG's names |
|---|---|---|---|
| Wrong joins | at most 2% | **0 of 76** | 1 of 48 (2.1%), see below |
| Acronyms and full names joined | at least 70% | **64 of 77 (83%)** | **22 of 27 (81%)** |
| Joined or asked about | at least 80% | **66 of 77 (86%)** | **23 of 27 (85%)** |
| Two meanings kept apart | at least 90% | **131 of 131** | no such pairs reached its graph |

- **The one "wrong" join is a slip in the answers, not in the check.** It joined "Defra" and "Department for Environment, Food and Rural Affairs", which are the same. The pair was missing from the list because the list's rule for acronyms needed two capitals. By the letter of the rules, that mark is missed by a hair. The answers have been left as they were.
- **Who decided:** 58 of the 68 as-written joins came from a document spelling the name out, 10 from the judge.
- **Splits:** 20 of 806 pairs of documents using one acronym in one meaning were kept apart (2.5%).
- **Missed:** some acronyms don't take one letter from each word, so the code didn't recognise them (UKHSA, UKHO, UKSPF, MHRA, ECtHR, CRC). For others (DHSC, MOU, LPA, NPS, SMP) the code saw the match, but the judge wasn't sure enough to join.
- **Cost:** 257 to 296 comparisons, about 0.85 million tokens and 13 seconds for 59 documents.

### Seen afterwards, so not proof

- **A small fix:** a word in capitals can now give all its letters, so "UK Hydrographic Office" gives UKHO. The as-written graph then has 0 of 80 wrong, 68 of 77 joined (88%) and 131 of 131 kept apart.
- **With a glossary:** 0 of 89 wrong, 74 of 77 joined (96%), 131 of 131 kept apart. The glossary was made from the right answers, so a real one will do worse.
- **With a glossary that knows only one meaning of each acronym:** 0 of 87 wrong and still 131 of 131 kept apart. A glossary that has never heard of the second meaning didn't cause a wrong join.

### What this doesn't show

- All the documents are UK government pages, in English. They usually spell acronyms out. Emails and chat often don't, so expect fewer joins there.
- Claude decided the right answers. No person has checked them.
- Zero wrong out of 76 still allows a true rate of up to about 4%.
