"""The mapping file: a few lines that say where a graph keeps its names, types and source text.

    tool = "neo4j"                        # neo4j, falkordb, memgraph, neptune, postgres, mysql, sqlite or files
    url = "neo4j://localhost:7687"
    user = "neo4j"
    password = "${NEO4J_PASSWORD}"        # read from the environment. Never write a password here

    [things]                              # one row for each passage that mentions a thing
    match = "(thing:Company)-[:SEEN_IN]->(chunk:Chunk)"
    name = "thing.title"
    type = "thing.kind"
    source = "chunk.file"
    text = "chunk.body"

`store = connect("graph.toml")` opens the graph, and `print(store.preview())` shows what was found, so a wrong
mapping is noticed before anything is checked. skills/graphsure/references/mapping.md lists every setting, with an example for each language.
"""

import difflib
import os
import re
from pathlib import Path

LAYOUTS = Path(__file__).parent / "layouts"

# What each section gives, in order, and which of it can be left out.
COLUMNS = {
    "things": ("id", "name", "type", "source", "text"),
    "links": ("id", "thing", "link", "other", "source", "text"),
    "texts": ("id", "source", "text"),
    "documents": ("id", "name", "text"),
}
OPTIONAL = {"things": {"type"}, "links": {"source", "text"}, "texts": set(), "documents": {"name", "text"}}
WHERE = {"cypher": "match", "sql": "from", "files": "file"}
CONNECTION = {
    "neo4j": {"url", "user", "password", "database"},
    "memgraph": {"url", "user", "password", "database"},
    "neptune": {"url", "user", "password"},
    "falkordb": {"graph", "host", "port", "user", "password"},
    "postgres": {"url"},
    "mysql": {"url"},
    "sqlite": {"path"},
    "files": {"folder"},
}
LANGUAGE = {"postgres": "sql", "mysql": "sql", "sqlite": "sql", "files": "files"}  # the rest speak Cypher


class MappingError(ValueError):
    """The mapping doesn't fit the graph. The message says which line, and what the graph has instead."""


def connect(mapping):
    """Open the graph that a mapping file (or a dict of the same shape) describes. Nothing is read yet."""
    where, given = "The mapping", mapping
    if not isinstance(mapping, dict):
        where = str(mapping)
        mapping = read(mapping)
        given = mapping
    mapping = dict(mapping)
    tool = mapping.pop("tool", None)
    if tool not in CONNECTION:
        raise MappingError(f'{where}: tool = "..." must be one of {", ".join(CONNECTION)}'
                           + (f", not {tool!r}." if tool else "."))
    language = LANGUAGE.get(tool, "cypher")
    layout = mapping.pop("layout", None)
    mapping.pop("check", None)  # settings for the graphsure command, kept in the same file. Nothing to do with the graph
    mapping.pop("copy", None)   # where to put a corrected copy. See copies.py
    sections = {name: mapping.pop(name) for name in COLUMNS if name in mapping}
    known = CONNECTION[tool] | {"layout", *COLUMNS}
    for key in mapping:
        if key not in known:
            raise MappingError(f"{where}: {key!r} isn't a setting for {tool}. " + _instead(key, known))
    settings = {key: _filled(value, f"{where}: {key}") for key, value in mapping.items()}
    if layout:
        # Your own sections win over the layout's, one whole section at a time.
        sections = {**_layout(layout, language, where), **sections}
    try:
        store = _open(tool, settings, sections)
        store.mapping = given
        return store
    except MappingError as error:
        raise MappingError(f"{where}: {error}") from error


def _open(tool, settings, sections):
    needed = {"falkordb": ("graph",), "sqlite": ("path",), "files": ("folder",)}.get(tool, ("url",))
    for key in needed:
        if key not in settings:
            raise MappingError(f'{tool} needs {key} = "...".')
    if tool == "files":
        from .files import Files

        return Files(**settings, **sections)
    if tool in LANGUAGE:
        from . import sql

        return {"postgres": sql.Postgres, "mysql": sql.MySQL, "sqlite": sql.SQLite}[tool](
            settings.popitem()[1], **sections)
    from . import cypher

    if tool == "falkordb":
        if "user" in settings:
            settings["username"] = settings.pop("user")
        return cypher.FalkorDB(**settings, **sections)
    user, password = settings.pop("user", ""), settings.pop("password", "")
    auth = (user, password) if user or password else None
    return {"neo4j": cypher.Neo4j, "memgraph": cypher.Memgraph, "neptune": cypher.Neptune}[tool](
        settings.pop("url"), auth, **settings, **sections)


def read(path):
    try:
        import tomllib
    except ImportError:  # Python 3.10
        import tomli as tomllib
    try:
        # utf-8-sig, because some Windows editors put a mark at the start of the file
        return tomllib.loads(Path(path).read_text("utf-8-sig"))
    except FileNotFoundError:
        raise MappingError(f"There is no mapping file at {path}.") from None
    except tomllib.TOMLDecodeError as error:
        raise MappingError(f"{path} isn't valid TOML: {error}. Put text in quotes, as in name = \"thing.name\".") from None


def layout(name):
    """The sections for a builder whose layout is already known."""
    return read(LAYOUTS / f"{name}.toml")


def _layout(name, language, where):
    fits = sorted(p.stem for p in LAYOUTS.glob("*.toml")
                  if WHERE[language] in read(p)["things"])
    if name not in fits:
        raise MappingError(f"{where}: there is no layout {name!r} for this tool. "
                           + (f"There is: {', '.join(fits)}." if fits else "Fill in [things] instead."))
    return layout(name)


def section(name, spec, language):
    """Check one section by itself, before the graph is asked anything. Returns it ready to use."""
    if isinstance(spec, str):
        spec = {"query": spec}
    if not isinstance(spec, dict):
        raise MappingError(f"[{name}] must be a section with settings under it.")
    spec = dict(spec)
    where, own = WHERE.get(language), language != "files"
    fields = {*COLUMNS[name], *(("texts", "separator") if name in ("things", "links") else ())}
    known = fields | ({where} if where else set()) | ({"query", "order"} if own else set())
    for key, value in spec.items():
        if key not in known:
            raise MappingError(f"[{name}] doesn't have a setting called {key!r}. " + _instead(key, known))
        if not isinstance(value, str) or not value.strip():
            raise MappingError(f"[{name}] {key} must be text in quotes, not {value!r}.")
    if "query" in spec:
        extra = sorted(set(spec) - {"query", "separator"})
        if extra:
            raise MappingError(f"[{name}] has a query, which says everything, so remove {', '.join(extra)}.")
        return spec
    if not where:
        raise MappingError(f"[{name}] must be a whole query.")
    if where not in spec:
        raise MappingError(f"[{name}] needs {where} = \"...\", to say where to look"
                           + (", or a whole query." if own else "."))
    if "texts" in spec and {"source", "text"} & set(spec):
        raise MappingError(f"[{name}] has both texts and source or text. Use texts if each row lists the ids of its "
                           "passages. Otherwise, use source and text.")
    filled_in = {"id"} | ({"link"} if name == "links" else set()) if language == "cypher" else set()
    if name in ("texts", "documents"):
        filled_in = set()
    missing = [c for c in COLUMNS[name] if c not in spec and c not in OPTIONAL[name] | filled_in
               and not ("texts" in spec and c in ("source", "text"))]
    if missing:
        raise MappingError(f"[{name}] needs {' and '.join(missing)}." + (
            " Without source text there is nothing to compare, so the graph can't be checked."
            if name == "things" and "text" in missing else ""))
    return spec


def columns(name, spec):
    """The columns to expect, in order. `texts` stands in for source and text."""
    if "texts" in spec:
        return (*(c for c in COLUMNS[name] if c not in ("source", "text")), "texts")
    return COLUMNS[name]


def _instead(key, known):
    close = difflib.get_close_matches(key, known, 1)
    return f"Did you mean {close[0]!r}?" if close else f"It can be: {', '.join(sorted(known))}."


def _filled(value, where):
    """Put environment variables in place of ${NAME}. A password written out is refused."""
    if not isinstance(value, str):
        return value

    def fill(found):
        if found[1] not in os.environ:
            raise MappingError(f"{where} uses ${{{found[1]}}}, but that isn't set. Set it first: export {found[1]}=...")
        return os.environ[found[1]]

    key = where.rsplit(" ", 1)[-1]
    written = re.search(r"://[^/@]*:([^/@]+)@", value)
    if (key == "password" and value and "${" not in value) or (written and "${" not in written[1]):
        raise MappingError(f'{where} has a password written in it. Keep it out of the file: use "${{MY_PASSWORD}}" in its '
                           "place, and set MY_PASSWORD in the environment.")
    return re.sub(r"\$\{(\w+)\}", fill, value)
