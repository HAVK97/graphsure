"""An optional list of names that mean one thing. Nobody has to have one."""

import csv
import io
import re
from pathlib import Path

from .spelled import looks_short, plain, spells

BETWEEN = re.compile(r"\s*(?:=|\t|\||:\s|\s[-–—]\s)\s*")
HEADINGS = {"name", "names", "term", "terms", "acronym", "abbreviation", "short name", "full name", "other names",
            "also known as", "meaning", "definition", "description", "stands for"}


class Glossary:
    """`entries` is a list of tuples: the names of one thing.

    Give it a dictionary, {"Competition and Markets Authority": ["CMA"]}, or a text or CSV file with one thing
    to a line. An ordinary list of abbreviations works as it is:

        CMA = Competition and Markets Authority
        IBM: International Business Machines; Intl Business Machines
    """

    def __init__(self, given):
        if isinstance(given, dict):
            lines = [(name, *([others] if isinstance(others, str) else others)) for name, others in given.items()]
        else:
            path = Path(given)
            text = path.read_text(encoding="utf-8-sig")
            lines = _csv(text) if path.suffix.lower() == ".csv" else _lines(text)
        self.entries = [names for line in lines if len(names := _names(line)) > 1]


def _csv(text):
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]
    return [[rows_part for cell in row for rows_part in cell.split(";")] for row in rows
            if not {cell.lower() for cell in row if cell} <= HEADINGS]


def _lines(text):
    for line in text.splitlines():
        line = re.sub(r"\*\*|__|`", "", re.sub(r"^\s*(?:[-*•]\s+|\|\s*)", "", line)).strip().strip("|").strip()
        if line and not line.startswith("#"):
            first, *rest = BETWEEN.split(line, maxsplit=1)
            yield [first, *(part for part in "".join(rest).split(";"))]


def _names(line):
    """The names in one entry. A description after a full name is left off."""
    line = [part.strip().strip("\"'“”‘’").strip() for part in line]
    names = []
    for part in filter(None, line):
        for short in line:
            if part != short and looks_short(short) and not spells(part, short):
                # "CMA: Competition and Markets Authority, the UK's regulator" holds the name and then more.
                ends = [part[:m.start()] for m in re.finditer(r"[,.;(:]|\s[-–—]\s|$", part)]
                part = next((end.strip() for end in ends if spells(end.strip(), short)), part)
        if plain(part) and plain(part) not in map(plain, names):
            names.append(part)
    return tuple(names)
