"""The commands the README names are the commands `runrail` has.

0.9.0 moved a decorator one function up: `runrail api` stopped existing and a
private helper became a command in its place. No test noticed, because none
looked at the list."""

import re
from pathlib import Path

import typer

from runrail.cli import app

README = Path(__file__).resolve().parents[1] / "README.md"


def _commands() -> set[str]:
    return set(typer.main.get_command(app).commands)


def _documented() -> set[str]:
    """`runrail <word>` at the start of a line inside a fenced code block."""
    found, fenced = set(), False
    for line in README.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        match = re.match(r"\s*(?:\$ )?runrail ([a-z][a-z-]*)\b", line) if fenced else None
        if match:
            found.add(match.group(1))
    return found


def test_every_command_the_readme_shows_exists():
    documented = _documented()
    assert {"serve", "api", "worker", "scheduler"} <= documented, "the README parse found too little"
    assert documented - _commands() == set()


def test_no_private_helper_is_a_command():
    assert [name for name in _commands() if not re.fullmatch(r"[a-z][a-z-]*", name)] == []


def test_api_takes_a_host_and_a_port():
    command = typer.main.get_command(app).commands["api"]
    assert {param.name for param in command.params} >= {"host", "port"}
