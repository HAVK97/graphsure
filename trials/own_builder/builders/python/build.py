import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

from openai import OpenAI


MODEL = "gpt-6-luna"
CHUNK_SIZE = 12_000
OVERLAP = 500


def chunks(text):
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + CHUNK_SIZE // 2, end)
            if boundary > start:
                end = boundary
        yield text[start:end]
        if end == len(text):
            break
        start = max(start + 1, end - OVERLAP)


def normalize(name):
    key = "".join(c for c in name.casefold() if c.isalnum())
    return key or name.strip().casefold()


def init_db(db):
    db.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS documents (
            path TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS entities (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            norm_name TEXT NOT NULL UNIQUE,
            type TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS relationships (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES entities(id),
            relation TEXT NOT NULL,
            target_id INTEGER NOT NULL REFERENCES entities(id),
            UNIQUE(source_id, relation, target_id)
        );
        CREATE INDEX IF NOT EXISTS relationship_source ON relationships(source_id);
        CREATE INDEX IF NOT EXISTS relationship_target ON relationships(target_id);
    """)
    db.commit()


def extract(client, text):
    response = client.chat.completions.create(
        model=MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "Extract a knowledge graph from the supplied text. Include people, "
                    "organizations, places, concepts, and specific events as entities. "
                    "Use consistent, canonical entity names. Return only a JSON object "
                    'with "entities": [{"name":"...", "type":"...", '
                    '"description":"..."}] and "relationships": '
                    '[{"source":"...", "relation":"...", "target":"..."}]. '
                    "Only include facts supported by the text; relationship endpoints "
                    "must appear in entities."
                ),
            },
            {"role": "user", "content": text},
        ],
    )
    return json.loads(response.choices[0].message.content)


def add_entity(db, name, kind="", description=""):
    name = str(name).strip()
    if not name:
        return None
    key = normalize(name)
    db.execute(
        """INSERT INTO entities(name, norm_name, type, description)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(norm_name) DO UPDATE SET
             type = CASE WHEN entities.type = '' THEN excluded.type ELSE entities.type END,
             description = CASE
               WHEN length(excluded.description) > length(entities.description)
               THEN excluded.description ELSE entities.description END""",
        (name, key, str(kind or "").strip(), str(description or "").strip()),
    )
    return db.execute(
        "SELECT id FROM entities WHERE norm_name = ?", (key,)
    ).fetchone()[0]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python build.py DOCS_FOLDER graph.db")

    folder = Path(sys.argv[1])
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is not set")

    client = OpenAI()
    db = sqlite3.connect(sys.argv[2])
    init_db(db)

    for path in sorted(folder.rglob("*.txt")):
        path = path.resolve()
        text = path.read_text(encoding="utf-8", errors="replace")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        row = db.execute(
            "SELECT sha256 FROM documents WHERE path = ?", (str(path),)
        ).fetchone()
        if row and row[0] == digest:
            continue

        for part in chunks(text):
            data = extract(client, part)
            ids = {}
            for entity in data.get("entities", []):
                if isinstance(entity, dict) and entity.get("name"):
                    name = str(entity["name"]).strip()
                    ids[normalize(name)] = add_entity(
                        db, name, entity.get("type", ""), entity.get("description", "")
                    )

            for rel in data.get("relationships", []):
                if not isinstance(rel, dict):
                    continue
                source = str(rel.get("source", "")).strip()
                target = str(rel.get("target", "")).strip()
                relation = str(rel.get("relation", "")).strip()
                if not source or not target or not relation:
                    continue
                source_id = ids.get(normalize(source)) or add_entity(db, source)
                target_id = ids.get(normalize(target)) or add_entity(db, target)
                db.execute(
                    """INSERT OR IGNORE INTO relationships(source_id, relation, target_id)
                       VALUES (?, ?, ?)""",
                    (source_id, relation, target_id),
                )

        db.execute(
            """INSERT INTO documents(path, sha256) VALUES (?, ?)
               ON CONFLICT(path) DO UPDATE SET sha256 = excluded.sha256""",
            (str(path), digest),
        )
        db.commit()

    db.close()


if __name__ == "__main__":
    main()