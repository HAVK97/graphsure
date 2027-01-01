# Check your graph in ten minutes

An AI read your documents and built a graph. Somewhere in it, two different things have probably been saved as one. This finds them.

You don't need to know how it works. Your coding agent does the work, and asks you when something is yours to decide.

## 1. Give your agent the skill

In your project's folder:

```bash
npx skills add HAVK97/graphsure --skill graphsure -a claude-code -a cursor -a codex
```

That covers Claude Code, Cursor and Codex. Without Node, copy the folder yourself:

```bash
git clone --depth 1 https://github.com/HAVK97/graphsure /tmp/graphsure
mkdir -p .claude/skills .agents/skills
cp -r /tmp/graphsure/skills/graphsure .claude/skills/      # Claude Code
cp -r /tmp/graphsure/skills/graphsure .agents/skills/      # Cursor and Codex
```

The repository is private for now, so your GitHub account needs access. Start your agent again afterwards.

## 2. Try the example, without a key

> Run the Graphsure example and show me what it finds.

It uses made-up stories and saved answers, so nothing is sent. [What it shows](#the-example).

## 3. Get a key

The check asks a hosted AI model, Jev, small questions such as "is this the same Anna Clarke?". You need a key from one of these:

- **[OpenRouter](https://openrouter.ai/keys)**, open to anyone. Add a little credit too: checking 58 news stories and meeting notes took about 12 cents.
- **TypeSafe**, who make Jev, at console.typesafe.ai. New sign-ups there have been paused at times.

Set it in the terminal you start your agent from:

```bash
export OPENROUTER_API_KEY=...     # or, for a TypeSafe key: export JUDGE_KEY=...
```

Don't paste it into the chat. With OpenRouter, your text goes through OpenRouter and then to TypeSafe. Our tests called TypeSafe directly, and we haven't compared the two yet, so answers may differ.

## 4. Ask

> Check my knowledge graph.

## 5. What you'll be asked

| Your agent asks | What it means |
|---|---|
| **"May I send this?"** | Passages from your documents go to a hosted service. You see how many documents, where to and the cost. Nothing is sent until you say yes |
| **"Is this the same thing?"** | At most 10 questions the check wasn't sure about, each with quotes. Skip any you like |
| **"Shall I make a corrected copy?"** | You see each fix with quotes. Your own graph is never changed, and you can undo one fix, go back to an earlier copy, or delete it |
| **"May I change this?"** | Only if you want labels saved in your graph, or bad merges stopped while it is built |

## See it all on one page

> Open the Graphsure dashboard.

It shows how healthy the graph is, asks the questions, lists what changed, and follows the graph while it is open. It sends nothing unless you press "Check them", or switch on automatic checks with a limit you set.

## See and change what it has learned

> Show me the names Graphsure has learned.

They are in `graph.domain.md`, a plain file: "Competition and Markets Authority = CMA". Take a name out or add one, and the next check uses it.

## The example

Five short made-up news stories, and the graph an AI might build from them. The AI's answers are real and were saved beforehand, so it needs no key. The report on it starts like this:

```text
8 things from 6 files.

       5  Clear: The document names it, and nothing suggests a mix-up.
       2  Probably mixed up: One entry seems to hold two or more different things.
       1  Unconfirmed: There may be a mix-up. Use with care.

1. 2 entries look like different things joined into one
   - Anna Clarke: harbour-wall.md / heart-study.md
   - Riverside: new-homes.md / town-news.md
```

Anna Clarke is an engineer in one story and a heart surgeon in another. In the graph they were one person, so an AI could say that the surgeon built the harbour wall.

It also found one agency listed twice, as "RFA" and by its full name, and a file that added nothing. And it asked one question: is the David Moss who runs the harbour the one who opened the harvest fair?

## What it doesn't tell you

- **Whether links are right.** It checks things for mix-ups. It doesn't check "A bought B" yet.
- **Everything.** On 296 test documents it stopped 770 of 775 bad merges and wrongly kept apart 2 in 100 good ones. On small graphs that second number is often nearer 5. [All the results](../RESULTS.md).

By hand, with every option: [the manual](manual.md#the-commands).
