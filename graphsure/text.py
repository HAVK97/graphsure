"""Finds a document's own words for a thing. Plain code: nothing here is written by AI.

`sentences`, `evidence`, `title_of` and `definition` decide what the judge is shown, so the merge
check's test results only hold while they stay as they are.
"""

import math
import re
from functools import lru_cache


def sentences(text):
    return list(_sentences(text))


@lru_cache(64)  # a document is asked for once for each thing it mentions
def _sentences(text):
    text = re.sub(r"\s+", " ", re.sub(r"\n\s*\n", " ¶ ", text))
    text = re.sub(r"\b(Inc|Ltd|Co|Corp|No|Mr|Ms|Dr|St|v|eg|ie)\. ", r"\1.~", text)
    parts = re.split(r"(?<=[.!?:;])\s+(?=[A-Z“\"‘(\[#*•-])|\s*¶\s*", text)
    return tuple(p.strip().replace(".~", ". ") for p in parts if len(p.strip()) > 3)


def words(text):
    return [w[:6] for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 or w.isdigit()]


def evidence(fact, text, best=2, around=1):
    """The sentences that share the most telling words with the fact, and their neighbours."""
    parts = sentences(text)
    bags = [set(words(p)) for p in parts]
    seen = {w: sum(w in bag for bag in bags) for w in sorted(set(words(fact)))}
    score = [sum(math.log(1 + len(parts) / seen[w]) for w in seen if w in bag) / (len(bag) + 8) ** 0.3
             for bag in bags]
    top = sorted(range(len(parts)), key=lambda i: -score[i])[:best]
    keep = sorted({j for i in top for j in range(i - around, i + around + 1) if 0 <= j < len(parts)})
    out, last = [], None
    for j in keep:
        if last is not None and j != last + 1:
            out.append("[...]")
        out.append(parts[j])
        last = j
    return " ".join(out)


def title_of(document):
    """The first lines of a document, which say what it is about."""
    return re.sub(r"\s+", " ", document[:2500].strip())[:500]


def _named(name):
    return re.escape(name).replace(r"\ ", r"\s+")


def definition(name, document, chunk="", most=900):
    """The sentence that introduces the name, such as 'the purchase of X by Y (the Merger)', then the
    first sentences that use it. If the name never appears as written, the closest sentences in the
    passage it came from."""
    plain = _named(name)
    uses = re.compile(rf"(?<!\w){plain}(?!\w)", re.I)
    parts = [p for p in sentences(document) if uses.search(p)]
    if not parts:
        return evidence(name, chunk or document, best=1, around=1)[:most]
    first = []
    if any("(" in p for p in parts):
        introduces = re.compile(rf"\((?:[^()]*\b)?(?:the\s+)?[“\"‘']?{plain}[”\"’']?\s*\)", re.I)
        first = [p for p in parts if introduces.search(p)][:1]
    chosen = first + [p for p in parts if p not in first][:3 - len(first)]
    text = ""
    for p in chosen:
        if text and len(text) + len(p) > most:
            break
        text += p[:most] + " "
    return text.strip()


def appears(name, text):
    """Is the name written in the text? Ignores case and punctuation."""
    return bool(_plain(name).strip()) and _plain(name) in _plain(text)


@lru_cache(256)
def _plain(text):
    return f" {' '.join(re.findall(r'[^\W_]+', text.lower()))} "


def passage_around(name, text, most=8000):
    """The passage itself, or the part around the name if someone's passages are whole documents."""
    if len(text) <= most:
        return text
    found = re.search(_named(name), text, re.I)
    start = max(0, min((found.start() if found else 0) - most // 2, len(text) - most))
    return text[start:start + most]


def for_judge(m):
    """What the judge is shown of a saved mention."""
    return {"name": m["name"], "type": m["type"], "title": m["title"], "definition": m["definition"],
            "passage": passage_around(m["name"], m["passage"])}
