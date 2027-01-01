# A small example

Five short made-up news stories and an empty file, and the graph an AI might build from them. It has each kind of problem.

`graphsure example` puts a copy of this folder where you are and checks it. It needs no key and sends nothing, because the AI's answers were saved beforehand (`answers.json`, from a real run). Then, in the copy:

```bash
graphsure dashboard    # one page with all of it
graphsure questions    # the one question
graphsure fix          # a corrected copy
```

What it finds:

| Found | Why |
|---|---|
| **"Anna Clarke" is two people** | An engineer building a harbour wall, and a heart surgeon |
| **"Riverside" is two places** | An estate of new homes, and a theatre |
| **"RFA" is there twice** | It is also in the graph as Regional Flood Agency |
| **"David Moss" may be two people** | A harbour master, and someone who opened a fair. This one is a question for you |
| **board-minutes.md added nothing** | The file is empty |

The other things are clear. Links aren't checked yet.
