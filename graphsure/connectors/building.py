"""What the checks inside a build share."""

import shlex
import sys

from ..checker import Checker
from ..cost import MeteredJudge, agreed_to_build
from ..formats import NOT_CHECKED, UNCONFIRMED, combine, fingerprint
from ..judge import goes_to
from ..text import definition, title_of


class NotAgreed(RuntimeError):
    """Nobody has agreed yet that passages may be sent to the judge. Nothing was sent, and no build was started."""


def checker_for(memory, judge, options):
    """The checker for a build, once a person has agreed to what it sends. The yes is kept in the memory file, so
    later builds that use the same file start without asking, also when nobody is there."""
    checker = Checker(memory, judge, **{"quiet": True, **options})
    judge, path = checker.judge, checker.memory.path
    if judge.is_local:
        return checker
    agreed = agreed_to_build(checker.memory, judge.host)
    if agreed:
        checker.judge = MeteredJudge(judge, checker.memory, limit=agreed.get("limit"))
        if not options.get("quiet"):
            print(f"graphsure: as agreed, passages from your documents go to {judge.host} to be checked.", file=sys.stderr)
        return checker
    checker.close()
    if path == ":memory:":
        raise NotAgreed("Give the check a memory file, such as \"trust.db\". It keeps the yes to sending your text.")
    raise NotAgreed(
        f"Nothing has been sent, and the build hasn't started. With this check on, passages from every document you add go "
        f"to {goes_to(judge.host)}. The person who owns the documents has to agree once. To see the cost and "
        f"agree, run:\n  graphsure check --build --memory {shlex.quote(path)} --documents YOUR-DOCUMENTS-FOLDER\nThen build again.")


def build_checker(memory="graphsure.db", judge=None, **options):
    """The checker for your own builder. Raises NotAgreed until a person has said yes with `graphsure check --build`."""
    return checker_for(memory, judge, options)


def learn(memory, node, name, kind, seen):
    """A thing the graph already had before the check was switched on. Remember what it stands for, so a new
    document's thing is compared with it, not quietly joined. `seen` is (source, full text, passage) for each document."""
    for source, document, passage in seen:
        memory.save_mention({
            "node": node, "source": source, "name": name, "type": kind, "title": title_of(document),
            "definition": definition(name, document, passage), "passage": passage,
            "fingerprint": fingerprint(document), "identity": name, "label": NOT_CHECKED,
            "why": "Joined before the check was switched on.", "changed": 0})


def summary(checker, documents):
    """What the check found. `documents` is {source: name} for everything that was read."""
    things, used = {}, set()
    for m in checker.memory.mentions():
        things.setdefault(m["identity"], []).append(checker.recall(m))
        used.add(m["source"])
    labels = {identity: combine(checked) for identity, checked in things.items()}
    apart = {i: labels[i] for i, checked in things.items() if all(c.thing.name != i for c in checked)}
    others = {i: sorted({c.thing.name for c in checked} - {i}) for i, checked in things.items() if i not in apart}
    return {"things": labels, "kept_apart": apart,
            "other_names": {i: names for i, names in others.items() if names},
            "unconfirmed": {i: label for i, label in labels.items() if label.label == UNCONFIRMED},
            "unused_files": [name for source, name in documents.items() if source not in used]}
