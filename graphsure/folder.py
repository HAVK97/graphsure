"""The folder your documents are in: which added nothing to the graph, and which came, changed or went since."""

import hashlib
import html
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .domain import ENDING
from .formats import fingerprint, squash

READABLE = {".txt", ".text", ".md", ".markdown", ".rst"}  # builders read these as they are
TAKEN_OUT = {".pdf", ".docx", ".html", ".htm"}            # their text can be taken out, but each builder does it its own way
UNFINISHED = {".tmp", ".part", ".crdownload", ".download", ".swp"}


@dataclass
class Changes:
    """How the folder differs from what the graph was built from. Every list holds paths inside the folder."""

    added: list = field(default_factory=list)
    edited: list = field(default_factory=list)
    deleted: list = field(default_factory=list)
    renamed: dict = field(default_factory=dict)     # old path -> new path, for a file whose content is the same
    sources: dict = field(default_factory=dict)     # path -> the document's name in the graph, for all but the added

    def __bool__(self):
        return bool(self.added or self.edited or self.deleted or self.renamed)

    def as_data(self):
        return {"added": self.added, "edited": self.edited, "deleted": self.deleted, "renamed": self.renamed}


class Folder:
    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_dir():
            raise ValueError(f"There is no folder of documents at {path}.")
        self.files = sorted(p for p in self.path.rglob("*") if p.is_file() and not _passing(p.relative_to(self.path)))

    def match(self, sources):
        """({source: its file}, files that no source came from, files too alike in name to tell apart).

        Sources are matched by path, then by file name, then without the ending, as some builders turn a PDF into text.
        """
        found, used, unclear = {}, set(), set()
        for name_of, bare in ((lambda p: p.relative_to(self.path).as_posix(), False), (lambda p: p.name, False),
                              (lambda p: p.stem, True)):
            named = defaultdict(list)
            for path in self.files:
                named[name_of(path).lower()].append(path)
            for source in sources:
                if source in found:
                    continue
                full = str(source).replace("\\", "/").lower()
                parts = full.split("/")
                tails = ["/".join(parts[i:]) for i in range(len(parts))]
                for tail in tails + [Path(parts[-1]).stem] * bare:
                    if tail in named:
                        if len(named[tail]) == 1:
                            found[source] = named[tail][0]
                            used.add(named[tail][0])
                        else:
                            unclear.update(named[tail])
                        break
        unclear -= used
        return found, [p for p in self.files if p not in used and p not in unclear], sorted(unclear)

    def missing(self, sources):
        """The sources with no file here, though others have one. None if no file here matches the graph at all."""
        found, _, unclear = self.match(sources)
        if not found:
            return None
        alike = {part.lower() for p in unclear for part in (p.name, p.stem)}
        return sorted(s for s in sources if s not in found
                      and not {(last := str(s).replace("\\", "/").lower().split("/")[-1]), Path(last).stem} & alike)

    def unused(self, sources):
        """[(file, why)] for the files that added nothing. None if no file here matches the graph at all."""
        found, unused, _ = self.match(sources)
        if not found and self.files and sources:
            return None
        return [(p.relative_to(self.path).as_posix(), self._why(p)) for p in unused]

    def lengths(self):
        """{file: how many characters it holds, or None if its text can't be read}"""
        return {p: len(_text(p)) if p.suffix.lower() in READABLE else len(text_of(p) or "") or None for p in self.files}

    @staticmethod
    def plain(path):
        """The text of a file that builders read as it is, or None."""
        return _text(path) if path.suffix.lower() in READABLE else None

    @staticmethod
    def _why(path):
        if path.stat().st_size == 0 or path.suffix.lower() in READABLE and not _text(path).strip():
            return "The file is empty."
        return "Nothing in the graph came from it. It may have been skipped, or failed to load."

    # What changed. Each file's fingerprint is kept in the memory file, beside the version the graph holds.

    def name(self, path):
        return path.relative_to(self.path).as_posix()

    def state(self, memory):
        """{path: what the file holds now}. A file whose size and time are as they were isn't read again."""
        saved, out = {row["path"]: row for row in memory.files()}, {}
        for path in self.files:
            name = self.name(path)
            try:
                stat = path.stat()
                old = saved.get(name)
                if old and (old["size"], old["time"]) == (stat.st_size, stat.st_mtime_ns):
                    out[name] = {key: old[key] for key in ("path", "size", "time", "bytes", "words")}
                    continue
                held, words = _held(path, stat.st_size, stat.st_mtime_ns)
            except OSError:  # it went, or is being written, while we looked. The next look will see it
                continue
            out[name] = {"path": name, "size": stat.st_size, "time": stat.st_mtime_ns, "bytes": held, "words": words}
        return out

    def changes(self, memory, versions, state=None):
        """What came, changed or went since the graph was built. Only reads.

        versions  {source: a fingerprint of the text the graph holds for it}. When it moves, the document was loaded again.
        """
        state = state if state is not None else self.state(memory)
        saved = {row["path"]: row for row in memory.files()}
        found, _, unclear = self.match(versions)
        matched, alike = {self.name(path): source for source, path in found.items()}, {self.name(path) for path in unclear}
        here = set(matched.values())
        out = Changes()
        for name, now in state.items():
            old, source = saved.get(name), matched.get(name)
            if source:
                out.sources[name] = source
            if old is None:
                if source is None and name not in alike:
                    out.added.append(name)
            elif now["bytes"] != old["bytes"] and not (now["words"] and now["words"] == old["words"]):
                if source:
                    loaded = now["words"] == versions[source] or versions[source] != old["version"]
                else:  # it was in the graph, and it isn't since it was edited, so its new text was read and added nothing
                    loaded = bool(old["source"]) and old["source"] not in versions
                if not loaded:
                    out.edited.append(name)
        for name, old in saved.items():
            if name in state or old["source"] not in versions or (self.path / name).exists():
                continue
            if old["source"] in here:   # the same document, in another folder now
                continue
            new = next((n for n in out.added if state[n]["bytes"] == old["bytes"]), None)
            out.sources[name] = old["source"]
            if new:
                out.added.remove(new)
                out.renamed[name] = new
            else:
                out.deleted.append(name)
        return out

    def remember(self, memory, versions, state=None, seen=False, leave=()):
        """Save what each file holds, for the documents that are in the graph as they are now.

        A file that was edited and not loaded again keeps its old row, so it stays listed until it is.
        `state` is how the folder was when the graph was updated, and `seen` is True if that update had every file to
        read, except the ones in `leave`. Then a file that added nothing isn't new any more either.
        """
        state = state if state is not None else self.state(memory)
        changes = self.changes(memory, versions, state)
        matched = {self.name(path): source for source, path in self.match(versions)[0].items()}
        waiting = {name for name in changes.edited if name in changes.sources or not seen} | set(leave)
        if not seen:
            waiting |= {*changes.added, *changes.renamed.values()}
        rows = [{**now, "source": matched.get(name, ""), "version": versions.get(matched.get(name), "")}
                for name, now in state.items() if name not in waiting and (seen or name in matched)]
        gone = [row["path"] for row in memory.files() if row["path"] not in state and row["path"] not in changes.deleted
                and row["path"] not in changes.renamed]
        memory.save_files(rows, gone)

    def now(self, sources, passages, memory, versions, changes=None):
        """{source: what to compare its passages with}, for the sources whose file we can speak for.

        That is the file's text where builders read files as they are. For a PDF, a Word file or a web page it is a
        test, `still there?`, as builders take the text out in their own ways. None is a file that was deleted.
        """
        saved = {row["path"]: row for row in memory.files()}
        changes = changes if changes is not None else self.changes(memory, versions)
        out = self.texts(sources, passages, memory, {changes.sources.get(name) for name in changes.edited})
        for name, source in changes.sources.items():
            if name in changes.deleted:
                out[source] = None
            elif source in out or name not in saved or Path(name).suffix.lower() in READABLE:
                continue
            elif name not in changes.edited:
                out[source] = lambda passage: True
            else:
                out[source] = _still_in(text_of(self.path / name))
        return out

    def read(self):
        """({file name: its text}, {file name: why it can't be read}), to give to a builder."""
        texts, problems = {}, {}
        for path in self.files:
            name = self.name(path)
            text = text_of(path)
            if text is None:
                problems[name] = (NO_READER if path.suffix.lower() == ".pdf" and not _pdf_reader() else
                                  f"This can't take the text out of {path.suffix or 'a file with no ending'}.")
            elif not text.strip():
                problems[name] = "No text was found in it. It may be empty, or a scan."
            else:
                texts[name] = text
        return texts, problems

    def texts(self, sources, passages, memory, edited=()):
        """{source: its file's text now}, for the sources whose passages are copied word for word from a file.

        sources   {source: its text in the graph}
        passages  {source: one passage from it}

        Some builders tidy the text first. Comparing those with the file would call every one of them edited. Once a
        check has used a file, it is followed from then on, so a file that is rewritten completely is noticed too.
        """
        followed = {source for row in memory.changes() if row["what"] == "checked" for source in row["detail"].get("files", ())}
        out = {}
        for source, path in self.match(sources)[0].items():
            if path.suffix.lower() in READABLE:
                text = _text(path)
                if source in followed or source in edited or squash(passages.get(source, "")) in squash(text):
                    out[source] = text
        return out


def _text(path):
    return path.read_text("utf-8-sig", errors="replace")


NO_READER = "Reading PDFs needs one more package: pip install pypdf."


def text_of(path):
    """The words in a file, or None if this can't read that kind. A damaged file holds no words."""
    kind = path.suffix.lower()
    if kind in READABLE:
        return _text(path)
    if kind not in TAKEN_OUT or kind == ".pdf" and not _pdf_reader():
        return None
    try:
        if kind == ".pdf":
            return "\n\n".join(page.extract_text() or "" for page in _pdf_reader()(path).pages)
        if kind == ".docx":
            with zipfile.ZipFile(path) as file:
                marked = file.read("word/document.xml").decode("utf-8", "replace")
            marked = re.sub(r"<w:(?:tab|br)\b[^>]*>", " ", re.sub(r"</w:p>", "\n\n", marked))
        else:
            marked = re.sub(r"(?is)<(script|style|head)\b.*?</\1>|<!--.*?-->", " ", _text(path))
            marked = re.sub(r"(?i)</?(p|div|h[1-6]|li|tr|br|section|article|table|ul|ol|blockquote)\b[^>]*>", "\n\n", marked)
        text = html.unescape(re.sub(r"<[^>]+>", "", marked))
        return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()
    except Exception:  # a broken file can fail in any way its reader likes
        return ""


@lru_cache(4096)
def _held(path, size, time):
    """(a fingerprint of the file, one of its words). Saving a PDF again can change the first and not a word of it."""
    return hashlib.sha256(path.read_bytes()).hexdigest(), words_of(path)


def words_of(path):
    """A fingerprint of a file's words, or "" if they can't be read."""
    text = text_of(path)
    return fingerprint(text) if text and text.strip() else ""


def _pdf_reader():
    try:
        import logging

        from pypdf import PdfReader
    except ImportError:
        return None
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return PdfReader


def _still_in(text):
    """Is a passage still in this text? Goes by letters and numbers, as two readers never space a PDF alike. If they
    can't be read, nobody can say, so nothing is."""
    bare = _letters(text or "")

    def still_there(passage):
        return bool(_letters(passage)) and _letters(passage) in bare
    return still_there


def _letters(text):
    return re.sub(r"[\W_]+", "", text).lower()


def _passing(path):
    """Hidden files, the ones that programs leave beside a document while they work on it, and the domain file."""
    return (any(part.startswith(".") for part in path.parts) or path.name.startswith("~$") or path.name.endswith(ENDING)
            or path.suffix.lower() in UNFINISHED)
