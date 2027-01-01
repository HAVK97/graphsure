"""Finds where a document says that two names are one thing, as in "the Competition and Markets Authority (CMA)".

Plain code: nothing here is decided by AI.
"""

import re
from functools import lru_cache

SMALL = {"a", "an", "and", "at", "by", "de", "for", "from", "in", "of", "on", "or", "the", "to", "with"}
ENDINGS = {"limited": "ltd", "corporation": "corp", "incorporated": "inc", "company": "co"}
COMPANY = {"ltd", "corp", "inc", "co", "plc", "llc", "llp", "lp", "ag", "sa", "nv", "bv", "gmbh"}
WORD = r"[^\W_]+(?:['’.][^\W_]+)*"


@lru_cache(100_000)  # these four are asked about each name many times while looking for names that are alike
def plain(name):
    """A name without capitals, punctuation or a leading "the", and with "&" written out.

    An acronym that a name gives itself, as in "European Space Agency (ESA)", is left out too.
    """
    itself = re.fullmatch(r"(.+?)\s*\(([^()\s]+)\)\s*", name)
    if itself and spells(itself[1], itself[2]):
        name = itself[1]
    parts = re.findall(r"[^\W_]+", re.sub(r"['’.]", "", name.lower().replace("&", " and ")))
    return " ".join(parts[1:] if len(parts) > 1 and parts[0] == "the" else parts)


@lru_cache(100_000)
def singular(name):
    """`plain`, with the last word's plural taken off, so "IFCAs" and "IFCA" match."""
    name = plain(name)
    if name.endswith("ies") and len(name) > 5:
        return name[:-3] + "y"
    return name[:-1] if len(name) > 3 and name.endswith("s") and not name.endswith("ss") else name


@lru_cache(100_000)
def looks_short(name):
    """Could this be an acronym? "CMA", "DfT", "CD&R" and "Defra" could. "Merger Notice" couldn't."""
    return bool(re.fullmatch(r"[^\W\d_][\w&.\-/]{1,11}", name)) and name[0].isupper()


def letters(short):
    """The letters each word must start with. The s of a plural such as "IFCAs" is left off."""
    short = re.sub(r"(?<=[A-Z])['’]?s$", "", short)
    return re.sub(r"[^\w]", "", short).lower()


def _starts(phrase):
    """(first letter, may it be skipped?) for each word. A number counts in full."""
    out = []
    for word in re.finditer(r"[^\W_]+", re.sub(r"['’.]", "", phrase)):
        before = phrase[word.start() - 1] if word.start() else " "
        if word[0].isdigit():
            out += [(digit, False) for digit in word[0]]
        else:
            out.append((word[0][0].lower(), word[0].lower() in SMALL or before == "-"))
    return out


def spells(full, short):
    """Do the first letters of the words in `full` spell `short`? Small words, such as "of", may be left out."""
    return _spells(full, short) or _spells(_apart(full), short)


def _apart(name):
    """ "UK Hydrographic Office" is UKHO: a word in capitals can give all its letters."""
    return re.sub(r"(?<!\w)[A-Z]{2,4}(?!\w)", lambda m: " ".join(m[0]), name)


def _spells(full, short):
    want, starts = letters(short), _starts(full)
    if len(want) < 2 or len(starts) < 2 or not want.isalnum() or starts[0][1]:
        return False
    reach = {0}
    for letter, optional in starts:
        reach = {n + 1 for n in reach if n < len(want) and want[n] == letter} | (reach if optional else set())
    return len(want) in reach


def initials(name):
    """The acronyms a name would usually have: "Department for Transport" gives "dt" and "dft"."""
    return {"".join(first for first, skip in starts if keep or not skip)
            for starts in (_starts(name), _starts(_apart(name))) for keep in (True, False)} - {""}


def outline(name):
    """What any shortened form of a name keeps: the first letter of each word, and whole numbers."""
    return tuple(w if w.isdigit() else w[0] for w in plain(name).split())


def _full_before(text, short):
    """The words just before a bracket that spell `short`, taking as few as will do."""
    words = list(re.finditer(WORD, text))
    for start in reversed(words[-(2 * len(letters(short)) + 6):]):
        phrase = text[start.start():]
        if spells(phrase, short):
            return phrase
    return ""


def _name_before(text, short):
    """The full name just before a bracket that holds its first words: "Asda Stores Limited (Asda)"."""
    found = None
    for found in re.finditer(rf"(?<!\w){re.escape(short)}(?!\w)", text):
        pass
    if not found:
        return ""
    rest = re.findall(WORD, text[found.end():])
    if not 1 <= len(rest) <= 5 or re.search(r"[;:()\n]|\. (?!$)", text[found.end():]):
        return ""
    return text[found.start():] if all(w[0].isupper() or w in SMALL for w in rest) else ""


def spelled_out(text):
    """[(short name, full name, the passage that says so)] for each short name the document explains.

    A short name that the document explains in two ways is left out.
    """
    text = re.sub(r"[*_`]+", "", re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text))
    text = re.sub(r"[ \t\r\f\v]*\n[ \t\r\f\v]*(?=\S)", lambda m: " " if m[0].count("\n") == 1 else m[0], text)
    found = {}

    def add(short, full, at):
        full = re.sub(r"\s+", " ", full).strip(" ,;:.-–—\"'“”‘’")
        if short and full and plain(short) != plain(full):
            found.setdefault(plain(short), []).append((short, full, at))

    for bracket in re.finditer(r"\(([^()\n]{2,120})\)", text):
        inside, before = bracket[1], text[max(0, bracket.start() - 250):bracket.start()]
        before = re.split(r"\n\s*\n", before)[-1].rstrip(" ,\"'“”‘’")
        first = re.split(r"[;,]|\bor\b|\band\b", inside)[0]
        first = re.sub(r"^(?:the|hereafter|hereinafter|or|collectively|together)\s+", "", first.strip(" \"'“”‘’"), flags=re.I)
        first = first.strip(" \"'“”‘’")
        if looks_short(first) and (full := _full_before(before, first)):
            add(first, full, bracket.start())
        elif first[:1].isupper() and len(first) > 2 and (full := _name_before(before, first)):
            add(first, full, bracket.start())
        else:
            last = re.search(r"([^\s(\"“‘]+)$", before)
            if last and looks_short(last[1]) and spells(inside, last[1]):
                add(last[1], inside, bracket.start())
    return [(short, full, text[max(0, at - 1500):at + 1500].strip()) for (short, full, at), *more in found.values()
            if {singular(x[1]) for x in more} <= {singular(full)}]


@lru_cache(100_000)
def base(name):
    """`plain`, without a company ending: "Microsoft Corporation" and "Microsoft Corp." give "microsoft"."""
    parts = [ENDINGS.get(w, w) for w in plain(name).split()]
    while len(parts) > 1 and parts[-1] in COMPANY:
        parts.pop()
    return " ".join(parts)


def _shortened(a, b):
    """Is one word a shortening of the other, as "intl" is of "international"?"""
    if len(a) > len(b):
        a, b = b, a
    if not 2 <= len(a) <= len(b) - 2 or a[0] != b[0] or not a.isalpha() or not b.isalpha():
        return False
    at = 0
    for letter in b:
        at += at < len(a) and a[at] == letter
    return at == len(a)


def may_be_same(a, b):
    """Could these two names be one thing, going by their spelling alone? Returns why, or ""."""
    if singular(a) == singular(b):
        return "spelling" if plain(a) == plain(b) and a != b else ""
    for short, full in ((a, b), (b, a)):
        if looks_short(short) and spells(full, short):
            return "acronym"
    if base(a) == base(b):
        return "company ending"
    one, two = plain(a).split(), plain(b).split()
    if len(one) == len(two) > 1 and all(x == y or _shortened(x, y) for x, y in zip(one, two)):
        return "shortened word"
    return ""
