# Their own builder

For a program that reads documents, finds things in them and saves a graph itself, in any language and any database. Also for a tool with no page here, if you can change the code that saves.

**Contents:** [where it goes](#where-it-goes) · [the yes](#the-yes) · [Python](#python) · [any other language](#any-other-language) · [the graph they already have](#the-graph-they-already-have) · [try it](#try-it) · [later](#later)

## Where it goes

Read their code and find two places:

1. **Where a document's things have been found,** with the names already cleaned up the way the builder does it (lower case, trimmed, plurals).
2. **Where things with one name become one thing.** That is often hidden in the save: `MERGE (n {name: ...})`, `INSERT ... ON CONFLICT`, a dictionary with the name as its key, or an id made from the name.

The check goes between the two. It answers with the name to save each thing under. Two different things called "Anna Clarke" come back as `Anna Clarke` and `Anna Clarke [heart-study.md]`, so the builder's own joining keeps them apart.

- **Check one document at a time,** with everything that was found in it, just before it is saved. Don't run two checks at once from separate programs.
- **Use the new name everywhere:** for the thing, and at both ends of every link from that document. Ids made from the name must be made from the new one.
- **If the builder reads everything first and joins in memory,** do the check before that joining, while each thing still knows its document.
- **If something later joins names that look alike,** such as a clean-up step or a fuzzy match, it would undo this. Tell the person, and leave out names that end in `]`.

## The yes

**Nothing is sent, and nothing is saved, until the person has agreed.** Make the change first, then run this. It sends nothing, shows a plan and a rough cost, and ends with exit 3 and a code:

```bash
graphsure check --build --memory trust.db --documents ./docs
```

Show them the whole plan, and tell them:

- what you changed in their code
- what happens to an edited document. Many home-made builders add the new version and leave the old things and links in the graph. Offer to put that right: `gone` lists what the document no longer says
- whether links remember their document. If not, a mix-up can't be put right later, so offer to add it
- that you will try it on a few documents after their yes, and that the builder's own AI is paid for reading them

Then end your turn, and wait for a clear yes. After it, run the command it gave you, with `--agree CODE`, and go on to [try it](#try-it). Saving the yes isn't the end of the job. The yes is kept in the memory file, so later builds with the same file don't ask. Use one memory file for each graph, and keep it: it knows what every name stands for.

## Python

Install it in the builder's own environment: see [install.md](install.md#the-package).

```python
from graphsure import Thing, build_checker

checker = build_checker("trust.db")          # once. Stops here until the person has agreed

def names_for(document, text, found):        # found: (name, type, the passage it was read from)
    things = [Thing(name, document, passage, kind) for name, kind, passage in found]
    report = checker.check([], {document: text}, things, complete=True, names=False)
    return {name: report.names[name, document] for name, kind, passage in found}

save_as = names_for("fuel.md", text, found)
save_thing(save_as["Anna Clarke"], ...)           # their own code, with the new name
save_link(save_as["Anna Clarke"], "works at", save_as["Westhaven General"], ...)
```

`complete=True` means "this is all that this document says". When an edited document is read again, `report.gone` lists what it no longer says.

## Any other language

Run a command before each save, and give it what was found, as a JSON file. Without a file name it reads stdin:

```bash
graphsure names found.json --memory trust.db
```

```json
{"documents": {"fuel.md": "the full text"},
 "things": [{"name": "Anna Clarke", "document": "heart-study.md", "type": "person", "text": "the passage it was read from"}]}
```

It prints the names to use. Everything found in that document must be in one call:

```json
{"names": [{"name": "Anna Clarke", "document": "heart-study.md", "save_as": "Anna Clarke [heart-study.md]", "label": "backed", "why": "..."}],
 "gone": []}
```

Exit 0: use the names. **Anything else: don't save the document.** 3 means nobody has agreed yet, and 1 that something is wrong, such as the judge not answering. The reason is on stderr. Install it as for a finished graph: see [install.md](install.md#the-package).

## For both

- `text` is the document's own words, such as the chunk the thing was read from. Never an AI's description. If the builder doesn't keep which chunk, give the full text: the check finds the part around the name.
- `document` is the file's name, the same every time that file is read.
- If the judge can't be reached, or the agreed limit is reached, the check fails. Let it stop the save of that document. Never catch the error and save anyway.

## The graph they already have

The memory file starts empty, so it doesn't know what is already in the graph. Say so and let them choose:

- **Build it again from the start,** into a new, empty graph, with the check on. This is the clean way. It costs their AI's reading again, unless the builder keeps its answers.
- **Check the finished graph,** with `graphsure connect` and `graphsure check`, and make a corrected copy.

Don't switch the check on for an old graph and go on adding to it: a new "Anna Clarke" would be saved under the old one's name without being compared.

## Try it

After the yes, build into a throwaway graph from a few documents, and look:

- Every link still has a thing at both ends.
- Read the names that were kept apart, with `graphsure names --list --memory trust.db`. Show the person one or two, with a quote from each document.
- Read the same document twice. Nothing should be sent the second time, and no name should change.

If none was kept apart, that may be right: say so, and don't call it proof.

## Later

- **Questions:** `graphsure questions --memory trust.db`. Answers don't change the graph by themselves. `graphsure names --list --memory trust.db` gives the name everything should have now. Build the documents that changed again, or rename things and links by document.
- **One thing under two names,** such as "CMA" and its full name, isn't joined this way.
- **A deleted document:** remove it from the graph, then `graphsure names --forget fuel.md --memory trust.db`.
- **Report:** `graphsure report --memory trust.db --documents ./docs`.
