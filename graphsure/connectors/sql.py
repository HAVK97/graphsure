"""The SQL plug: Postgres, MySQL and SQLite, or any database with a standard Python driver.

    [things]
    from = "entity e JOIN mention m ON m.entity = e.id JOIN chunk c ON c.id = m.chunk"
    id = "e.id"
    name = "e.name"
    source = "c.file"
    text = "c.body"

Labels go in one new table of our own, graphsure_labels. Your tables are never touched.
"""

import json
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .mapping import MappingError
from .stores import Store


class Sql(Store):
    """`connect` opens a connection. For a database not listed here, pass your driver's own:

        Sql(lambda: some_driver.connect(...), things={...})

    Reading is only guaranteed not to change anything in the three classes below, which ask the database to refuse.
    """

    language = "sql"
    MARK = "%s"
    TABLE = """CREATE TABLE graphsure_labels (
        kind varchar(10) NOT NULL, id varchar(200) NOT NULL, label text NOT NULL, why text NOT NULL, parts text, same_as text,
        checked_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (kind, id))"""
    COLUMNS = """SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema NOT IN ('information_schema', 'pg_catalog', 'mysql', 'sys', 'performance_schema')
        ORDER BY table_name, ordinal_position"""

    def __init__(self, connect, things, links=None, texts=None, documents=None):
        super().__init__(things, links, texts, documents)
        self._connect = connect

    @contextmanager
    def _open(self, write=False):
        """A connection that saves on success and always closes."""
        db = self._connect()
        try:
            if not write:
                self._read_only(db)
            yield db
            db.commit() if write else db.rollback()
        finally:
            db.close()

    def _read_only(self, db):
        pass

    def _rows(self, query):
        with self._open() as db:
            cursor = db.cursor()
            cursor.execute(query)
            return cursor.fetchall()

    def _fetch(self, name, spec, wanted, limit=None):
        query = spec.get("query") or (
            f"SELECT {', '.join(spec.get(column, 'NULL') for column in wanted)} FROM {spec['from']}"
            + (f" ORDER BY {spec['order']}" if "order" in spec else "") + (f" LIMIT {int(limit)}" if limit else ""))
        try:
            return self._rows(query)[:limit]
        except self._refusals() as error:
            raise MappingError(f"[{name}] the database couldn't run this: {error}\nQuery: {query}\n"
                               f"{self.describe()}") from error

    def _all_things(self):
        """Things that the joins leave out, because nothing joins them to a passage, are in here too."""
        spec = self.sections["things"]
        first = re.match(r"\s*([\w.\"`]+)\s+(?:as\s+)?(\w+)\s+(?:left\s+|inner\s+)?join\b", spec.get("from", ""), re.I)
        if not first or not all(re.fullmatch(rf"{first[2]}\.\w+", spec[column]) for column in ("id", "name")):
            return []
        return self._rows(f"SELECT {spec['id']}, {spec['name']} FROM {first[1]} {first[2]}")

    def _refusals(self):
        return ()

    def describe(self):
        tables = {}
        for table, column in self._rows(self.COLUMNS):
            tables.setdefault(table, []).append(column)
        tables.pop("graphsure_labels", None)
        return "\n".join(["The database has:", *(f"  {table}: {', '.join(found)}" for table, found in tables.items())]
                         ) if tables else "The database has no tables."

    def write_labels(self, report):
        """Fill graphsure_labels. Your own tables are not touched. Join on kind and id (as text).

        Things with the same same_as are one thing under two names.
        """
        same = {id: name for name, ids in report.same_things.items() for id in ids}
        rows = [("thing", id, label.label, label.why, json.dumps(parts) if len(parts) > 1 else None, same.get(id))
                for id, (label, parts) in report.things.items()]
        rows += [("link", id, label.label, label.why, None, None) for id, label in report.links.items()]
        rows = list({row[:2]: row for row in rows}.values())
        with self._open(write=True) as db:
            cursor = db.cursor()
            cursor.execute("DROP TABLE IF EXISTS graphsure_labels")
            cursor.execute(self.TABLE)
            cursor.executemany("INSERT INTO graphsure_labels (kind, id, label, why, parts, same_as) "
                               f"VALUES ({', '.join([self.MARK] * 6)})", rows)

    def remove_labels(self):
        with self._open(write=True) as db:
            db.cursor().execute("DROP TABLE IF EXISTS graphsure_labels")


class Postgres(Sql):
    TABLE = """CREATE TABLE graphsure_labels (
        kind text NOT NULL, id text NOT NULL, label text NOT NULL, why text NOT NULL, parts jsonb, same_as text,
        checked_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (kind, id))"""

    def __init__(self, url, things, **sections):
        import psycopg

        self.address = _no_password(url)
        super().__init__(lambda: psycopg.connect(url), things, **sections)

    follows = "all"

    def mark(self):
        """Postgres counts the rows changed in each table. Emptying or rebuilding a table gives it a new file."""
        return self._rows("""SELECT s.relid::bigint, s.n_tup_ins, s.n_tup_upd, s.n_tup_del, c.relfilenode::bigint
            FROM pg_stat_user_tables s JOIN pg_class c ON c.oid = s.relid
            WHERE NOT starts_with(s.relname, 'graphsure_') ORDER BY 1""")

    def _read_only(self, db):
        db.read_only = True

    def _refusals(self):
        from psycopg.errors import DataError, ProgrammingError

        return ProgrammingError, DataError


class MySQL(Sql):
    """`url` is mysql://user:password@host:3306/database. Needs the pymysql package."""

    def __init__(self, url, things, **sections):
        import pymysql

        self.address, parts = _no_password(url), urlsplit(url)
        super().__init__(lambda: pymysql.connect(
            host=parts.hostname or "localhost", port=parts.port or 3306, user=unquote(parts.username or ""),
            password=unquote(parts.password or ""), database=parts.path.lstrip("/"), charset="utf8mb4"), things, **sections)

    def _read_only(self, db):
        db.cursor().execute("SET TRANSACTION READ ONLY")

    def _refusals(self):
        from pymysql.err import OperationalError, ProgrammingError

        return ProgrammingError, OperationalError


class SQLite(Sql):
    MARK = "?"
    COLUMNS = """SELECT m.name, c.name FROM sqlite_master m JOIN pragma_table_info(m.name) c
        WHERE m.type IN ('table', 'view') ORDER BY m.name, c.cid"""

    def __init__(self, path, things, **sections):
        import sqlite3

        if not Path(path).is_file():
            raise MappingError(f"There is no database file at {path}.")
        self.address = str(path)
        super().__init__(lambda: sqlite3.connect(path), things, **sections)

    follows = "all"

    def mark(self):
        found = [Path(self.address + end) for end in ("", "-wal")]  # changes can wait in the second file
        return [(p.stat().st_mtime_ns, p.stat().st_size) for p in found if p.is_file()]

    def _read_only(self, db):
        db.execute("PRAGMA query_only = ON")

    def _refusals(self):
        import sqlite3

        return sqlite3.OperationalError


def _no_password(url):
    parts = urlsplit(url)
    return f"{parts.hostname or 'localhost'}{f':{parts.port}' if parts.port else ''}{parts.path}" if parts.scheme else "Postgres"
