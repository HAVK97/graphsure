"""What this graph has learned about its person's words: one plain file they can read, edit and undo.

It lists the things that go by more than one name, with a sentence from a document that says what each one is. The names
are the ones that documents, a glossary, the judge or the person say are one thing. Nothing in it is written by AI.

The file counts. Take a name out and that join is undone at the next check. Write a line and it is used like a glossary.
"""

import os
import re
from collections import defaultdict
from pathlib import Path

from .formats import shorten
from .memory import AND, CARRIED, YOU
from .questions import Questions, _quote
from .spelled import singular

NAMES = "Names for one thing"
ENDING = ".domain.md"
START = f"""# What your graph has learned

Each line is one thing: its full name, then its other names. Under it is a sentence from a document that says what it is.
Edit it as you like. Take a name out, and the next check undoes that join. Add a line, and the next check uses it.
This quotes your documents, so keep it as safe as you keep them.

## {NAMES}
"""
LINE = re.compile(r"[-*]\s+(.+?)\s*(?:=\s*(.*))?$")
OURS, THEIRS = "names:", "own:"   # who wrote a line, in what is remembered of the file


class Domain:
    def __init__(self, checker):
        self.checker, self.memory = checker, checker.memory
        path = self.memory.path
        self.path = None if path == ":memory:" else Path(path).with_name(
            Path(path).name.removesuffix(".db").removesuffix(".trust") + ENDING)
        self._held = None   # the text, when it isn't kept in a file

    @property
    def file(self):
        """Where the file is, or None if there is none yet."""
        return self.path if self.path and self.path.is_file() else None

    def _text(self):
        if self._held is None and self.path and self.path.is_file():
            return self.path.read_text(encoding="utf-8-sig")
        return self._held or ""

    def _save(self, text):
        if not self.path or self.memory.trial:
            self._held = text
        elif text != self._text():
            new = self.path.with_name(self.path.name + ".new")
            new.write_text(text, encoding="utf-8")
            os.replace(new, self.path)

    def _parts(self):
        """(what comes before the names, the names' blocks, what comes after). A block is a line and those set in under it."""
        before, blocks, after = [], [], []
        now = before
        for line in self._text().splitlines():
            if line.startswith("## "):
                now = blocks if line[3:].strip() == NAMES else after if now is not before else before
                if now is not blocks:
                    now.append(line)
            elif now is blocks and line[:1] in (" ", "\t") and line.strip() and blocks and LINE.match(blocks[-1]):
                blocks[-1] += "\n" + line.rstrip()
            elif now is not blocks or line.strip():
                now.append(line.rstrip())
        return before, blocks, after

    def _put(self, before, blocks, after):
        text = "\n".join(before).strip() + f"\n\n## {NAMES}\n" if before else START
        self._save(text + "\n" + "".join(b + "\n" for b in blocks) + ("\n" + "\n".join(after).strip() + "\n" if after else ""))

    @property
    def names(self):
        """What the person wrote or changed themselves, as a glossary would list it: the names of each thing."""
        ours = {_names(block) for key, block in self.memory.learned().items() if key.startswith(OURS)}
        return [names for block in self._parts()[1] if len(names := _names(block)) > 1 and names not in ours]

    def write(self):
        """Bring the file up to date with the graph, leaving alone what a person wrote."""
        fresh, was = self._fresh(), self.memory.learned()
        before, blocks, after = self._parts()
        if not self._text():     # lost, so put back what the person had written
            blocks = [block for key, block in was.items() if key.startswith(THEIRS)]
        if not fresh and not blocks:
            return
        kept, now = [], {}
        for block in blocks:
            names, head = _names(block), block.split("\n")[0]
            ours = was.get(OURS + names[0]) if names else None
            if ours and ours.split("\n")[0] == head:
                new = fresh.pop(names[0], None)
                if new:
                    now[OURS + names[0]] = new
                    # A meaning that the person has changed or taken out stays as they left it.
                    kept.append(new if block == ours else "\n".join([new.split("\n")[0], *block.split("\n")[1:]]))
                continue
            for full in [k for k, new in fresh.items() if len(_same(_names(new)) & _same(names)) > 1]:
                missing = [n for n in _names(fresh.pop(full)) if singular(n) not in _same(names)]
                if missing:
                    block = "\n".join(["; ".join([head, *missing]), *block.split("\n")[1:]])
                    head, names = block.split("\n")[0], _names(block)
            if len(names) > 1:
                now[THEIRS + names[0]] = block
            kept.append(block)
        for full, block in fresh.items():
            now[OURS + full] = block
            kept.append(block)
        for key in was.keys() - now.keys():
            self.memory.learn(key, None)
        for key, block in now.items():
            if was.get(key) != block:
                self.memory.learn(key, block)
        self._put(before, kept, after)

    def _fresh(self):
        """{full name: its block} for each thing in the graph that goes by more than one name."""
        held, out = defaultdict(list), {}
        for m in self.memory.mentions():
            held[m["identity"]].append(m)
        for identity, mentions in sorted(held.items()):
            others = {}
            for m in mentions:
                if singular(m["name"]) != singular(identity):
                    others.setdefault(singular(m["name"]), m["name"])
            if others and identity in {m["name"] for m in mentions}:
                meaning = _meaning(mentions)
                out[identity] = f"- {identity} = {'; '.join(sorted(others.values()))}" + (f"\n  {meaning}" if meaning else "")
        return out

    def sync(self):
        """Do what the person has changed in the file since it was written. Returns how many joins that undid."""
        if not self._text():     # lost, or never written: that isn't asking for everything to be undone
            return 0
        listed = [_same(_names(block)) for block in self._parts()[1]]
        was = [_same(_names(block)) for block in self.memory.learned().values()]
        questions, undone = Questions(self.checker), 0
        for row in reversed([r for r in self.memory.asked() if AND in r["node"] and r["joined"]]):
            pair = {singular(n) for n in self._called(row)}
            together = any(pair <= names for names in listed)
            if not row["undone"] and not together and len(pair) > 1 and any(pair <= names for names in was):
                undone += questions.take_back(row["id"])
            elif row["undone"] == 1 and row["who"] != YOU and together:
                self.memory.mark_asked(row["id"], undone=CARRIED)     # written back in, so it may be joined again
        return undone

    def part(self, row):
        """Two names were split on the questions screen, so no line may say that they are one thing."""
        if AND not in row["node"] or not self._text():
            return
        pair, (before, blocks, after) = {singular(n) for n in self._called(row)}, self._parts()
        for i, block in enumerate(blocks):
            names = _names(block)
            if len(pair) > 1 and pair <= _same(names):
                out = singular(next(n for n in reversed(names) if singular(n) in pair))
                full, *others = [n for n in names if singular(n) != out]
                blocks[i] = "\n".join([f"- {full}" + (f" = {'; '.join(others)}" if others else ""), *block.split("\n")[1:]])
        self._put(before, blocks, after)

    def _called(self, row):
        """The names an answer was about, as the documents write them."""
        found = [self.memory.mentions(node) for node in row["node"].split(AND)]
        return [mentions[0]["name"] if mentions else node for mentions, node in zip(found, row["node"].split(AND))]


def _names(block):
    """("Competition and Markets Authority", "CMA") from a line such as "- Competition and Markets Authority = CMA"."""
    found = LINE.match(block.split("\n")[0])
    return tuple(n.strip() for n in (found[1], *(found[2] or "").split(";")) if n.strip()) if found else ()


def _same(names):
    return {singular(n) for n in names}


def _meaning(mentions):
    """A document's own sentence that says what this is, or nothing. Only a whole one that starts with the name."""
    for m in mentions:
        name = re.escape(m["name"]).replace(r"\ ", r"\s+")
        says = re.compile(rf"(?:the\s+)?{name}(?:\s*\([^()]{{1,60}}\))?,?\s+(?:is|are|was|were)\s+(?:an?|the)\s+\w", re.I)
        quote, _, named = _quote(m["name"], m["definition"], m["passage"])
        if named and "…" not in quote and says.match(quote):
            return f'"{quote}" ({shorten(m["source"])})'
    return ""
