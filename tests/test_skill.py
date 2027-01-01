"""The agent skill has to stay true: every command it gives must exist, every mapping must be valid, every link must work."""

import re
import shlex
import textwrap
from pathlib import Path

import pytest

from graphsure import cli
from graphsure.connectors.mapping import COLUMNS, LANGUAGE, WHERE, read, section

from test_cli import HostedJudge

ROOT = Path(__file__).parent.parent
SKILL = ROOT / "skills" / "graphsure"
EXAMPLE = ROOT / "graphsure" / "example"
PAGES = sorted([*SKILL.rglob("*.md"), *(ROOT / "docs" / f"{page}.md" for page in ("guide", "manual")),
                *(ROOT / f"{page}.md" for page in ("README", "RESULTS", "CONTRIBUTING")), EXAMPLE / "README.md"])


def name(path):
    return str(path.relative_to(ROOT))


def blocks(path, language):
    for found in re.findall(rf"^( *)```{language}\n(.*?)^\1```", path.read_text(), re.S | re.M):
        yield textwrap.dedent(found[0] + found[1].removeprefix(found[0]))


def test_agents_can_find_it():
    start, front, _ = (SKILL / "SKILL.md").read_text().split("---\n", 2)
    said = dict(line.split(": ", 1) for line in front.splitlines())
    assert start == "" and said["name"] == SKILL.name
    assert len(said["description"]) <= 1024 and "Use when" in said["description"] and ": " not in said["description"]


@pytest.mark.parametrize("page", PAGES, ids=name)
def test_every_command_exists(page):
    text = page.read_text()
    given = [line for block in blocks(page, "bash") for line in block.splitlines()] + re.findall(r"`(graphsure [^`]+)`", text)
    for line in given:
        if line.startswith("graphsure "):
            args = shlex.split(line, comments=True)[1:]
            cli.parser().parse_args(args)  # ends the test if there is no such command or option


@pytest.mark.parametrize("page", PAGES, ids=name)
def test_every_link_goes_somewhere(page):
    for link in re.findall(r"\]\(([^)]+)\)", page.read_text()):
        if link.startswith("http"):
            continue
        path, _, heading = link.partition("#")
        to = (page.parent / path).resolve() if path else page
        assert to.exists(), link
        if SKILL in page.parents:
            assert SKILL in to.parents, f"{link} leaves the skill, which is copied away from this repository"
        if heading:
            made = [re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", to.read_text(), re.M)]
            assert heading in made, link


@pytest.mark.parametrize("page", PAGES, ids=name)
def test_every_mapping_is_valid(page, tmp_path):
    for i, block in enumerate(blocks(page, "toml")):
        (tmp_path / f"{i}.toml").write_text(block)
        found = read(tmp_path / f"{i}.toml")
        for part in set(found) & set(COLUMNS):
            language = LANGUAGE.get(found.get("tool"), "cypher") if "tool" in found else next(
                (language for language, where in WHERE.items() if where in found[part]), "sql")
            section(part, found[part], language)


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the example tried to send something")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    for key in ("JUDGE_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)


def test_the_example_needs_no_key_and_shows_one_of_each(tmp_path, monkeypatch, capsys, no_network):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["example"]) == cli.DONE
    said = capsys.readouterr().out
    for expected in ("Split 'Anna Clarke' into 2", "Anna Clarke [heart-study.md]", "Split 'Riverside' into 2", "Join 'Regional Flood Agency' and 'RFA'",
                     "David Moss", "board-minutes.md", "haven't been checked"):
        assert expected in said
    assert cli.main(["example"]) == cli.WRONG  # never writes over a folder
    monkeypatch.chdir("graphsure-example")
    assert cli.main(["report"]) == cli.DONE
    assert cli.main(["fix"]) == cli.AGREE
    code = re.search(r"--agree (\w+)", capsys.readouterr().out)[1]
    assert cli.main(["fix", "--agree", code]) == cli.DONE
    assert "2 entries split and 1 thing joined" in capsys.readouterr().out


def test_the_saved_answers_fit_the_example(monkeypatch, tmp_path, no_network):
    """After an edit to the stories, or to how passages are picked, ask the real judge again and save its answers."""
    monkeypatch.chdir(tmp_path)
    assert cli.main(["example", "here"]) == cli.DONE
    monkeypatch.chdir("here")
    judge = HostedJudge()
    judge.same_thing = lambda a, b: pytest.fail("something was left unanswered")
    monkeypatch.setattr(cli, "Judge", lambda: judge)
    assert cli.main(["check"]) == cli.DONE
