"""A wrong mapping file must say what is wrong and what to write instead."""

import pytest

from graphsure.connectors import MappingError, connect
from graphsure.connectors.mapping import LAYOUTS, WHERE, layout, section

THINGS = """
[things]
file = "things.csv"
id = "id"
name = "name"
source = "document"
text = "passage"
"""
START = 'tool = "files"\nfolder = "."\n'


@pytest.mark.parametrize("text, said", [
    ('tool = "neo5j"', "must be one of neo4j, memgraph, neptune, falkordb, postgres, mysql, sqlite, files, not 'neo5j'"),
    ("", "tool = "),
    ("tool = files", "isn't valid TOML.*Put text in quotes"),
    ('tool = "files"\n' + THINGS, "files needs folder"),
    (START, r"fill in \[things\]"),
    (START + 'folders = "x"', "Did you mean 'folder'"),
    (START + THINGS + 'tpye = "kind"', r"\[things\] doesn't have a setting called 'tpye'. Did you mean 'type'"),
    (START + THINGS.replace('text = "passage"', ""), "needs text. Without source text there is nothing to compare"),
    (START + THINGS.replace('file = "things.csv"', ""), r"\[things\] needs file = "),
    (START + THINGS + 'texts = "ids"', "has both texts and source or text"),
    (START + THINGS.replace('source = "document"\ntext = "passage"', 'texts = "ids"'), r"a \[texts\] section is needed"),
    (START + THINGS.replace('"name"', "3"), "must be text in quotes, not 3"),
    (START + 'layout = "graphiti"', "no layout 'graphiti' for this tool. There is: graphrag, lightrag"),
    ('tool = "postgres"\nurl = "${NOT_SET_ANYWHERE}"' + THINGS, "NOT_SET_ANYWHERE.*isn't set"),
    ('tool = "postgres"\nurl = "postgresql://me:secret@host/db"', "Keep it out of the file"),
    ('tool = "neo4j"\nurl = "neo4j://host"\npassword = "secret"', "Keep it out of the file"),
    (START + THINGS, "there is no file at things.csv.*other.csv: a, b"),
    (START + THINGS.replace("things.csv", "other.csv"), "other.csv has no column called 'id'. It has: a, b"),
])
def test_wrong_files_explain_themselves(tmp_path, monkeypatch, text, said):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "other.csv").write_text("a,b\n1,2\n")
    (tmp_path / "graph.toml").write_text(text)
    with pytest.raises(MappingError, match=f"(?s){said}") as error:
        connect("graph.toml").read()
    assert "secret" not in str(error.value)


def test_settings_for_the_command_can_share_the_file(tmp_path):
    (tmp_path / "graph.toml").write_text(START + THINGS + '[check]\nmemory = "trust.db"\n')
    assert set(connect(tmp_path / "graph.toml").sections) == {"things"}


def test_no_file(tmp_path):
    with pytest.raises(MappingError, match="no mapping file"):
        connect(tmp_path / "missing.toml")


def test_a_right_one_reads_the_environment_and_fills_in_the_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPORTS", str(tmp_path))
    (tmp_path / "graph.toml").write_text('tool = "files"\nfolder = "${EXPORTS}"\nlayout = "graphrag"\n')
    store = connect(tmp_path / "graph.toml")
    assert store.folder == tmp_path and store.sections["things"]["name"] == "title"


@pytest.mark.parametrize("name", sorted(path.stem for path in LAYOUTS.glob("*.toml")))
def test_every_layout_is_a_valid_mapping(name):
    sections = layout(name)
    language = next(language for language, where in WHERE.items() if where in sections["things"])
    assert "things" in {n for n, spec in sections.items() if section(n, spec, language)}
