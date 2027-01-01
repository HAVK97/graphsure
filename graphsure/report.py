"""How healthy is the graph, and what needs you? One page for a person, and labels for an AI.

`look` reads what has already been checked. It asks no judge, sends nothing and costs nothing.
"""

import html
import json
import re
from collections import Counter, defaultdict
from importlib.resources import files

from .cost import PRICES
from .folder import Changes
from .formats import (BACKED, NO_SOURCE, NOT_ALL, NOT_CHECKED, SOURCE_CHANGED, UNCONFIRMED, CheckedFact, CheckedThing, Report,
                      fingerprint, shorten, squash)
from .judge import caution
from .memory import YOU
from .questions import MOST, Questions, _quote, fact_counts

MEANINGS = {
    BACKED: "The document it came from names this thing, and nothing suggests that two things were mixed up. "
            "It doesn't mean that what is said about it is true.",
    UNCONFIRMED: "It may be two different things under one name, or one thing under two names. Use it with care, and "
                 "say so if an answer depends on it.",
    SOURCE_CHANGED: "The document has been edited or deleted since, and the passage this came from wasn't found in it. "
                    "Look at the document before relying on it.",
    NOT_CHECKED: "Nobody has looked at this, or it came with no source text to check it against. Every link between two "
                 "things says this for now.",
}
LINKS = ("The links between things, such as who bought whom, haven't been checked. Only the things have, for mix-ups "
         "between them. So nothing here says that a link is right.")
FIRST = 3   # examples in full view on the page. The rest are folded away
SHOWN = 10  # examples of each problem on the page. The labels file has all of them


class Health:
    """What is known about a graph. `built` is True for a finished graph, which has joined its things already."""

    def __init__(self, checker, report, built, folder=None, used=(), compared=(),
                 changes=None):
        self.checker, self.report, self.built, self.folder = checker, report, built, folder
        self.changes = changes or Changes()
        self.asking = Questions(checker, fact_counts(report) if report.facts else None)
        self.questions = self.asking.open(None)
        if built:  # a document can have left the graph since the check, and then its doubts don't matter
            here = {c.identity for c in report.things}
            self.questions = [q for q in self.questions if sum(s.identity in here for s in q.sides) > 1]
        self.mentions = {(m["node"], m["source"]): m for m in checker.memory.mentions()}
        groups = defaultdict(list)
        for c in report.things:
            groups[c.thing.key if built else c.identity].append(c)
        nodes = report.nodes() if built else {}
        labels = report.identities()
        self.things = []
        for key, checked in groups.items():
            parts = defaultdict(list)
            for c in checked:
                parts[c.identity].append(c)
            label = nodes[key][0] if built else labels[key]
            self.things.append({"key": key, "name": checked[0].thing.name if built else key, "label": label.label,
                                "why": label.why, "parts": dict(parts), "kind": _kind(label.label, parts)})
        self.things += [{"key": key, "name": name, "label": NOT_CHECKED, "why": NO_SOURCE, "parts": {}, "kind": "no source"}
                        for key, name in report.no_source.items() if key not in groups]
        self.unused = [(shorten(name), "Nothing in the graph came from it.") for name in report.unused_sources]
        self.unmatched = False
        if folder:
            found = folder.unused(used)
            self.unmatched = found is None
            have = {shorten(name) for name, _ in found or ()}
            self.unused = [x for x in self.unused if x[0] not in have] + (found or [])
        self.unclear = len(folder.match(used)[2]) if folder else 0
        self.missing = [(shorten(s), self._gone(s)) for s in folder.missing(used) or ()] if folder else []
        self.documents, self.compared = len(set(used)), len(set(compared) & set(used))  # compared with their own files
        self.files = len(folder.files) if folder and not self.unmatched else len({*used, *report.unused_sources})

    def of(self, kind):
        return [t for t in self.things if t["kind"] == kind]

    def _gone(self, source):
        name = next((name for name, held in self.changes.sources.items() if held == source), "")
        if name in self.changes.renamed:
            return f"It is called {self.changes.renamed[name]} now."
        return "It was deleted." if name in self.changes.deleted else ""

    @property
    def changed_files(self):
        """The files edited since the graph was built, also when nothing that the graph took from them has gone."""
        return sorted({shorten(name) for name in self.changes.edited} | self._parts_gone.keys())

    @property
    def _parts_gone(self):
        gone = {shorten(s) for name, s in self.changes.sources.items() if name in self.changes.deleted}
        found = Counter(shorten(m["source"]) for m in self.mentions.values() if m["changed"])
        for file in self._changed_parts - found.keys():
            found[file] = 1
        return {file: n for file, n in found.items() if file not in gone}

    @property
    def _changed_parts(self):
        return ({shorten(c.thing.source) for c in self.report.things if c.label == SOURCE_CHANGED}
                      | {shorten(m["source"]) for m in self.mentions.values() if m["changed"]}
                      | {shorten(f.fact.source) for f in self.report.facts if f.label == SOURCE_CHANGED})

    @property
    def limited(self):
        """{name: how many mentions of it were compared with only some of the things it stands for}, most first."""
        return dict(Counter(c.thing.name for c in self.report.things if NOT_ALL in c.why).most_common())

    @property
    def runs(self):
        return [row for row in self.checker.memory.changes() if row["what"] == "checked"]

    def summary(self):
        """Everything on the page, as plain data."""
        name = {t["key"]: t["name"] for t in self.things}
        same = self.report.same_nodes() if self.built else {}
        needs = []

        def need(what, count, title, why, do, items):
            if count:
                needs.append({"what": what, "count": count, "title": title, "why": why, "do": do, "items": items})

        mixed = sorted((self._parts(t) for t in self.of("mixed up")), key=self._plainness)
        need("mixed up", len(mixed), count(len(mixed), "entry looks", "entries look") + " like different things joined into one",
             "An AI reading the graph will treat them as one thing, and mix up what is said about each.",
             "Look at the quotes. `graphsure fix` splits the clear ones in a corrected copy, once you say yes.", mixed[:SHOWN])
        waiting = len(self.questions)
        need("questions", waiting, count(waiting, "question", "questions") + " only you can settle",
             "The check found a possible mix-up and wasn't sure. " + (
                 "Until you answer, " + ("they are" if waiting > 1 else "it is") + " marked as unconfirmed."),
             "Run `graphsure questions`. It shows "
             + (f"the {MOST} that matter most" if waiting > MOST else "a quote from each document")
             + ", and you can skip any of them.",
             [{"name": " or ".join(dict.fromkeys(s.name for s in q.sides)),
               "says": [{"file": s.file, "quote": s.quote, "named": s.named} for s in q.sides[:3]]} for q in self.questions[:3]])
        need("unused files", len(self.unused), count(len(self.unused), "file", "files") + " added nothing to the graph",
             "Your AI can't know anything that is only in " + ("them." if len(self.unused) > 1 else "it."),
             "Check that each one opens and holds text, then load it again in your graph tool.",
             [{"name": file, "why": why} for file, why in self.unused])
        changed, parts_gone = self.changed_files, self._parts_gone
        need("edited files", len(changed), count(len(changed), "file has", "files have") + " been edited since the graph was built",
             "What the graph says about them may be out of date, or miss something new.",
             "Load " + ("them" if len(changed) > 1 else "it") + " again in your graph tool, then run `graphsure check`.",
             [{"name": file, "why": "The graph uses passages that weren't found in it any more." if file in parts_gone else
               "Something was added or changed. What the graph took from it is still there."} for file in changed])
        need("missing files", len(self.missing), count(len(self.missing), "document", "documents") + " in the graph "
             + ("isn't" if len(self.missing) == 1 else "aren't") + " in your folder",
             "If the file was deleted or renamed, an AI will still use what it said.",
             "If a document is gone for good, take it out in your graph tool, then run `graphsure check`.",
             [{"name": file, "why": why} for file, why in self.missing])
        from .watch import watching

        auto = watching(self.checker.memory)
        need("paused", int(bool(auto) and auto["state"] == "paused"), "Automatic updates are paused",
             "Until they go on, new and edited files don't reach the graph.", (auto or {}).get("why", ""), [])
        need("two entries", len(same), count(len(same), "thing is", "things are") + " in the graph more than once",
             "What is known about each is split between its entries, so an AI may find only half of it.",
             "`graphsure fix` joins them in a corrected copy, once you say yes.",
             [{"name": kept, "why": _also(kept, [name.get(i, i) for i in ids])} for kept, ids in same.items()])
        new = self.of("new")
        need("new", len(new), count(len(new), "thing hasn't", "things haven't") + " been checked yet",
             "They were added after the last check, or it stopped before it reached them." if self.mentions else "The graph hasn't been checked.",
             "Run `graphsure check`.", [{"name": t["name"]} for t in new[:SHOWN]])
        kinds = ("clear", "mixed up", "unsure", "edited", "not written", "no source", "new")
        spent = [r["detail"] for r in self.runs]
        # A price is only added up for a judge whose price we know.
        built = self.checker.memory.spent_on("build")
        costs = [0 if r.get("local") else None if r["host"] not in PRICES else r["tokens"] * PRICES[r["host"]] / 1e6
                 for r in spent + built]
        return {
            "headline": self._headline(needs), "needs_you": needs,
            "things": len(self.things), "files": self.files, **{"counts": {k: len(self.of(k)) for k in kinds}},
            "links": len({f.fact.id for f in self.report.facts}) if self.built else None,
            "not_covered": LINKS, "files_unmatched": self.unmatched, "files_unclear": self.unclear,
            "not_compared_with_all": self.limited,
            "files_followed": bool(self.folder) and not self.unmatched,
            "documents": self.documents, "documents_compared": self.compared,
            "files_listed": bool(self.folder) or bool(self.report.unused_sources),
            "kept_apart": 0 if self.built else sum(all(c.thing.name != t["key"] for p in t["parts"].values() for c in p)
                                                   for t in self.things),
            "settled_by_you": sum(r["who"] == YOU and not r["undone"] for r in self.checker.memory.asked()),
            "checked": {"last": self.runs[-1]["at"] if self.runs else None,
                        "judges": sorted({f"{r['model']} at {r['host']}" for r in spent}) or sorted(
                            {a["judge"] for a in self.checker.memory.answers() if a["judge"] and a["judge"] != YOU}),
                        "tokens": sum(r["tokens"] for r in spent + built), "dollars": None if None in costs else sum(costs)},
        }

    def _headline(self, needs):
        if not self.things:
            return "There is nothing here to report on yet."
        if not self.mentions:
            return "This graph hasn't been checked yet."
        if not needs:
            return "Nothing needs you."
        return count(len(needs), "problem needs", "problems need") + " you."

    def _parts(self, t):
        return {"key": t["key"], "name": t["name"], "says": [self._says(checked) for checked in t["parts"].values()]}

    def _plainness(self, part):
        """Puts the mix-ups first that a person sees at a glance: each quote has the name in it, written as the name of
        something particular, there are only two sides, the judge was sure, and the quotes
        say something."""
        name, says = part["name"], part["says"]
        scores = [min(row["simple"], row["definition"]) for row in self.checker.memory.answers(part["key"])]
        return (not all(x["named"] for x in says), not all(name in x["quote"] for x in says) or name == name.lower(),
                len({x["quote"] for x in says}) < len(says), len(says), round(min(scores, default=1.0), 1), -min(len(x["quote"]) for x in says), name)

    def _says(self, checked):
        found = [m for c in checked[:5] if (m := self.mentions.get((c.thing.key, c.thing.source)))]
        files_ = [shorten(c.thing.source) for c in checked]
        if not found:
            return {"file": files_[0], "quote": "", "named": False, "files": len(files_)}
        quoted = [(shorten(m["source"]), *_quote(m["name"], m["definition"], m["passage"])) for m in found]
        file, quote, _, named = max(quoted, key=lambda q: q[3])
        return {"file": file, "quote": quote, "named": named, "files": len(files_)}

    def labels(self):
        """Every thing and its label, for an AI to read before it uses the graph."""
        same = {i: [x for x in ids if x != i] for ids in (self.report.same_nodes() if self.built else {}).values() for i in ids}
        out = []
        for t in self.things:
            row = {"name": t["name"], "label": t["label"], "why": t["why"],
                   "documents": sorted({shorten(c.thing.source) for p in t["parts"].values() for c in p})}
            some = {shorten(c.thing.source) for p in t["parts"].values() for c in p if NOT_ALL in c.why}
            if some:
                row["not_compared_with_all"] = sorted(some)
            if self.built:
                row = {"id": t["key"], **row}
                if len(t["parts"]) > 1:
                    row["may_be_different_things"] = [
                        sorted({shorten(c.thing.source) for c in p}) for p in t["parts"].values()]
                if t["key"] in same:
                    row["same_thing_as"] = same[t["key"]]
            else:
                others = sorted({c.thing.name for p in t["parts"].values() for c in p} - {t["name"]})
                if others:
                    row["other_names"] = others
            out.append(row)
        return {"about": "Trust labels for a graph made from documents. Look up a thing here before relying on it.",
                "labels": MEANINGS, "not_covered": LINKS,
                "not_compared_with_all": "Documents whose mention was compared with only some of the things that share its "
                                         "name. Kept apart there doesn't mean checked and found different.",
                "links": "Every link is 'not checked', except those whose document has since been edited.",
                "links_from_edited_documents": [
                    {"id": f.fact.id, "label": f.label, "why": f.why} for f in self.report.facts if f.label == SOURCE_CHANGED],
                "things": out}

    def find(self, name):
        """The labels of the things with this name, or another name for it."""
        def plain(text):
            return " ".join(re.findall(r"[^\W_]+", text.lower()))

        names = {t["key"]: {t["name"], t["key"], *(x for p in t["parts"].values() for c in p for x in (c.thing.name, c.identity))}
                 for t in self.things}
        return [row for t, row in zip(self.things, self.labels()["things"]) if plain(name) in map(plain, names[t["key"]])]


def look(checker, store=None, folder=None):
    """What is known about a graph, from what the check has saved. Without a store, only what the memory holds."""
    memory, changes = checker.memory, None
    if store is None:
        now = {}
        if folder:
            mentions = memory.mentions()
            versions = {m["source"]: m["fingerprint"] for m in mentions}
            changes = folder.changes(memory, versions)
            now = folder.now(versions, {}, memory, versions, changes) | {
                s: text for s, path in folder.match(versions)[0].items() if (text := folder.plain(path)) is not None}
            checker.source_changed(now)
            folder.remember(memory, versions)
        things = [checker.recall(m) for m in memory.mentions()]
        return Health(checker, Report(things), False, folder, {c.thing.source for c in things}, now, changes)
    facts, sources, items = store.read()
    versions = versions_of(sources)
    changes = folder.changes(memory, versions) if folder else None
    now = current_files(checker, folder, sources, items, changes)
    checker.source_changed(now)
    if folder:
        folder.remember(memory, versions)
    mentions = {(m["node"], m["source"]): m for m in checker.memory.mentions()}
    things = {}
    for t in items:
        m = mentions.get((t.key, t.source))
        if (t.key, t.source) not in things:
            things[t.key, t.source] = checker.recall(m) if m and m["name"] == t.name else CheckedThing(
                t, t.name, NOT_CHECKED, "It hasn't been checked yet.", "")
    squashed = {source: squash(text) for source, text in now.items() if isinstance(text, str)}

    def label(f):
        if not f.source:
            return CheckedFact(f, NOT_CHECKED, "The graph doesn't say which source it came from.")
        if f.source in now and now[f.source] is None:
            return CheckedFact(f, SOURCE_CHANGED, f"{shorten(f.source)} has been deleted from your documents.")
        if f.source in now and not (squash(f.text) in squashed[f.source] if f.source in squashed else now[f.source](f.text)):
            return CheckedFact(f, SOURCE_CHANGED, f"{shorten(f.source)} has been edited, and this passage wasn't found in it.")
        return CheckedFact(f, NOT_CHECKED, "Links aren't checked yet, only merges.")

    links = [label(f) for f in facts]
    used = {item.source for item in (*items, *facts) if item.source}
    report = Report(list(things.values()), links, [s for s in sources if s not in used], no_source=store.no_source)
    return Health(checker, report, True, folder, used, now, changes)


def versions_of(sources):
    """{source: a fingerprint of the text the graph holds for it}, which moves when a document is loaded again."""
    return {source: fingerprint(text) for source, text in sources.items()}


def remember(memory, summary):
    """Save the counts, so that a later look can say what got better or worse."""
    now = figures(summary)
    if now != (figures_before(memory) or {}).get("figures"):
        memory.log("health", figures=now)


def figures(s):
    needs = {n["what"]: n["count"] for n in s["needs_you"]}
    return {"things": s["things"], **s["counts"], "questions": needs.get("questions", 0), "two entries": needs.get("two entries", 0)}


def figures_before(memory):
    """The last counts saved, as {"at", "figures"}, or None."""
    return next(({"at": r["at"], "figures": r["detail"]["figures"]} for r in reversed(memory.changes()) if r["what"] == "health"), None)


def current_files(checker, folder, sources, things, changes=None):
    """{source: what its file holds now}, for the sources that have a file we can compare. See Folder.now."""
    if not folder:
        return {}
    passages = {}
    for t in things:
        passages.setdefault(t.source, t.text)
    return folder.now(sources, passages, checker.memory, versions_of(sources), changes)


def _kind(label, parts):
    """Which line of the page a thing is counted on."""
    if len(parts) > 1:
        # The first part keeps the name. A part the judge was sure about, or you settled, isn't "unconfirmed".
        rest = list(parts.values())[1:]
        return "unsure" if all(any(c.label == UNCONFIRMED for c in p) for p in rest) else "mixed up"
    if label == NOT_CHECKED:
        return "new" if any("hasn't been checked" in c.why for p in parts.values() for c in p) else "not written"
    return {BACKED: "clear", UNCONFIRMED: "unsure", SOURCE_CHANGED: "edited"}[label]


def _also(kept, names):
    """Where else a thing is in the graph. Two entries can share a name, such as one listed as two types."""
    others = [repr(n) for n in dict.fromkeys(names) if n != kept]
    return f"Also there as {', '.join(others)}." if others else f"There are {len(names)} entries with this name."


def count(number, one, many):
    return f"{number:,} {one if number == 1 else many}"


LINES = (("clear", "Clear", "The document names it, and nothing suggests a mix-up."),
         ("mixed up", "Probably mixed up", "One entry seems to hold two or more different things."),
         ("unsure", "Unconfirmed", "There may be a mix-up. Use with care."),
         ("edited", "Document edited since", "The sentence it came from has gone."),
         ("not written", "Name not found", "Its document doesn't write the name this way, so there was little to compare."),
         ("no source", "No source text", "Not checked. Added without a document, such as by an AI agent or a data feed."),
         ("new", "Not checked yet", "Added since the last check."))


def notes(s):
    """What the page doesn't cover, and how far to trust it."""
    out = [LINKS + (f" This graph has {count(s['links'], 'link', 'links')}." if s["links"] else "")]
    if s["not_compared_with_all"]:
        out.append(_limited(s))
    if not s["files_listed"]:
        out.append("Files that added nothing. Say where your documents are to see those: "
                   "`graphsure report --documents FOLDER`.")
    if s["files_unmatched"]:
        out.append("Files that added nothing. None of the file names in your folder match the names in the graph, so "
                   "they can't be compared.")
    if s["files_unclear"]:
        out.append(f"{count(s['files_unclear'], 'file', 'files')} that can't be told apart, because their names match and "
                   "the graph doesn't keep their folders.")
    return out


def _limited(s):
    names = s["not_compared_with_all"]
    many = sum(names.values())
    listed = ", ".join(f'"{name}" ({number:,})' for name, number in list(names.items())[:5])
    listed += f" and {count(len(names) - 5, 'other name', 'other names')}" if len(names) > 5 else ""
    out = (f"Every pair with the same name. Some names stand for so many different things that "
           f"{count(many, 'mention was', 'mentions were')} compared with only some of them: {listed}. "
           f"{'It is' if many == 1 else 'They are'} kept apart and marked unconfirmed, which doesn't mean checked and "
           "found different.")
    if s["links"] is not None:
        out += ' To compare with all, put `most_things = "all"` under `[check]` in the mapping file and check again. It costs more.'
    return out


def sure(s):
    by_another_way = next((c for j in s["checked"]["judges"] if (c := caution(j.rsplit(" at ", 1)[-1]))), "")
    return ("It can be wrong. In tests on news stories and meeting notes, it caught 50 of 51 mix-ups, and wrongly doubted "
            "about 1 in 20 pairs that were fine. Your documents may differ. " + by_another_way).strip()


def footer(s):
    checked = s["checked"]
    if not checked["last"] and not checked["judges"]:
        return ""
    parts = [f"Checked {'on ' + checked['last'][:10] + ' ' if checked['last'] else ''}by {', '.join(checked['judges']) or 'no judge'}."]
    if checked["tokens"]:
        parts.append(f"Spent so far: {checked['tokens']:,} tokens"
                     + (f", about ${checked['dollars']:.3f}." if checked["dollars"] is not None else "."))
    if s["settled_by_you"]:
        parts.append(f"You have settled {count(s['settled_by_you'], 'question', 'questions')}.")
    return " ".join(parts)


def as_text(s):
    """The short version, for a terminal."""
    out = [s["headline"], f"{s['things']:,} things from {count(s['files'], 'file', 'files')}.", ""]
    out += [f"  {s['counts'][key]:>6,}  {name}: {what}" for key, name, what in LINES if s["counts"][key]]
    if s["kept_apart"]:
        out.append(f"  {s['kept_apart']:>6,}  kept apart that would have been joined.")
    for number, n in enumerate(s["needs_you"], 1):
        out += ["", f"{number}. {n['title']}", f"   {n['why']}", f"   {n['do']}"]
        out += [f"   - {_one_line(item)}" for item in n["items"][:5]]
        if n["count"] > len(n["items"][:5]):
            out.append(f"   - and {n['count'] - len(n['items'][:5]):,} more")
    out += ["", "Not covered:"] + [f"  - {note}" for note in notes(s)]
    return "\n".join(out)


def _one_line(item):
    if item.get("says"):
        return f"{item['name']}: " + " / ".join(f"{x['file']}" for x in item["says"])
    return item["name"] + (f": {item['why']}" if item.get("why") else "")


def as_page(s, title=""):
    """The same as one HTML page that loads nothing from the internet."""
    e = html.escape

    def code(text):
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", e(text, quote=False))

    def item(x):
        if not x.get("says"):
            return f"<li><b>{e(x['name'])}</b>{' <span>' + e(x['why']) + '</span>' if x.get('why') else ''}</li>"
        sides = "".join(
            f"<figure><blockquote>{e(y['quote']) or 'No passage was kept.'}</blockquote><figcaption>{e(y['file'])}"
            + (f" and {count(y['files'] - 1, 'other file', 'other files')}" if y.get("files", 1) > 1 else "")
            + ("" if y.get("named", True) or not y["quote"] else ". It doesn't write the name, so this is the closest it has")
            + "</figcaption></figure>" for y in x["says"])
        return f"<li class=\"sides\"><b>{e(x['name'])}</b><div>{sides}</div></li>"

    def section(n):
        shown, rest = n["items"][:FIRST], n["items"][FIRST:]
        more = n["count"] - len(n["items"])
        return (f"<section><h2>{e(n['title'])}</h2><p>{code(n['why'])}</p><p class=\"do\">{code(n['do'])}</p>"
                f"<ul>{''.join(map(item, shown))}</ul>"
                + (f"<details><summary>Show {len(rest):,} more</summary><ul>{''.join(map(item, rest))}</ul></details>" if rest else "")
                + (f"<p class=\"soft\">And {more:,} more, listed by <code>graphsure labels</code>.</p>" if more > 0 else "") + "</section>")

    rows = "".join(f"<tr><td>{s['counts'][key]:,}</td><th>{name}</th><td>{what}</td></tr>"
                   for key, name, what in LINES if s["counts"][key])
    if s["kept_apart"]:
        rows += (f"<tr><td>{s['kept_apart']:,}</td><th>Kept apart</th><td>These share a name with something else, and "
                 "would have been joined to it. They are counted above too.</td></tr>")
    parts = {
        "TITLE": e(title), "HEADLINE": e(s["headline"]),
        "LEAD": e(f"The graph holds {count(s['things'], 'thing', 'things')}, such as people, companies and events, "
                  f"from {count(s['files'], 'file', 'files')}."),
        "ROWS": rows, "NEEDS": "".join(map(section, s["needs_you"])),
        "NOTES": "".join(f"<li>{code(note)}</li>" for note in notes(s)), "SURE": e(sure(s)), "FOOTER": e(footer(s))}
    page = files("graphsure").joinpath("report.html").read_text("utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda found: parts[found[1]], page)


def as_json(data):
    return json.dumps(data, ensure_ascii=False, indent=1)
