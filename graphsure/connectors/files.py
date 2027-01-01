"""The plain files plug: a table of things and a table of links, as CSV, TSV, JSON, JSON Lines or Parquet.

Almost any graph tool can export these, so this is the way in for a tool with no plug of its own.

    tool = "files"
    folder = "export"

    [things]                    # one row for each passage that mentions a thing
    file = "things.csv"
    id = "id"
    name = "name"
    source = "document"
    text = "passage"

Labels go in a new file beside them, graphsure_labels.csv. Your files are never changed.
"""

import csv
import json
import sys
from pathlib import Path

from .mapping import MappingError
from .stores import Store

KINDS = (".csv", ".tsv", ".json", ".jsonl", ".parquet")
LABELS = "graphsure_labels.csv"


class Files(Store):
    language = "files"

    def __init__(self, folder, things=None, links=None, texts=None, documents=None):
        super().__init__(things, links, texts, documents)
        self.folder, self.address = Path(folder), str(folder)
        if not self.folder.is_dir():
            raise MappingError(f"There is no folder at {folder}.")

    def _fetch(self, name, spec, wanted, limit=None):
        path = self.folder / spec["file"]
        if not path.is_file():
            raise MappingError(f"[{name}] there is no file at {path}.\n{self.describe()}")
        rows = _table(path)
        have = _columns(rows)
        for column in wanted:
            if column in spec and rows and spec[column] not in have:
                raise MappingError(f"[{name}] {column}: {spec['file']} has no column called {spec[column]!r}. "
                                   f"It has: {', '.join(have)}.")
        return [tuple(row.get(spec[column]) if column in spec else None for column in wanted) for row in rows[:limit]]

    follows = "all"

    def mark(self):
        found = [self.folder / spec["file"] for spec in self.sections.values()]
        return [(p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in found if p.is_file()]

    def describe(self):
        found = sorted(p for p in self.folder.iterdir() if p.suffix.lower() in KINDS and p.name != LABELS)
        lines = []
        for path in found:
            try:
                lines.append(f"  {path.name}: {', '.join(_columns(_table(path)))}")
            except MappingError as error:
                lines.append(f"  {path.name}: {error}")
        return "\n".join(["The folder has:", *lines]) if found else f"The folder has no {', '.join(KINDS)} files."

    def write_labels(self, report):
        """Write graphsure_labels.csv in the same folder. Join on kind and id."""
        same = {id: name for name, ids in report.same_things.items() for id in ids}
        with open(self.folder / LABELS, "w", newline="", encoding="utf-8") as file:
            out = csv.writer(file)
            out.writerow(("kind", "id", "label", "why", "parts", "same_as"))
            for id, (label, parts) in report.things.items():
                out.writerow(("thing", id, label.label, label.why,
                              json.dumps(parts, ensure_ascii=False) if len(parts) > 1 else "", same.get(id, "")))
            for id, label in report.links.items():
                out.writerow(("link", id, label.label, label.why, "", ""))

    def remove_labels(self):
        (self.folder / LABELS).unlink(missing_ok=True)


def _columns(rows):
    return list(dict.fromkeys(key for row in rows[:100] for key in row))


def _table(path):
    """A file's rows, as dicts."""
    kind = path.suffix.lower()
    if kind == ".parquet":
        try:
            import pyarrow.parquet
        except ImportError:
            raise MappingError(f"Reading {path.name} needs one more package: pip install pyarrow.") from None
        return pyarrow.parquet.read_table(path).to_pylist()
    if kind in (".csv", ".tsv"):
        csv.field_size_limit(min(sys.maxsize, 2**31 - 1))  # passages are longer than the usual limit
        with open(path, newline="", encoding="utf-8-sig") as file:
            return list(csv.DictReader(file, delimiter="\t" if kind == ".tsv" else ","))
    if kind not in (".json", ".jsonl"):
        raise MappingError(f"{path.name} isn't a kind of file this can read. It can read {', '.join(KINDS)}.")
    try:
        text = path.read_text("utf-8-sig")
        rows = [json.loads(line) for line in text.splitlines() if line.strip()] if kind == ".jsonl" else json.loads(text)
    except json.JSONDecodeError as error:
        raise MappingError(f"{path.name} isn't valid JSON: {error}.") from None
    if isinstance(rows, dict) and rows and all(isinstance(row, dict) for row in rows.values()):
        rows = [{"key": key, **row} for key, row in rows.items()]  # {"Asda": {...}}: the key becomes a column
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise MappingError(f'{path.name} must be a list of rows, such as [{{"id": 1, "name": "Asda"}}].')
    return rows
