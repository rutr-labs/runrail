"""Values typed into a run form stay values when a shell command uses them.

A shell task's command is a template: `load.sh --region {{ region }}`. The
text that replaces `{{ region }}` becomes part of a command line, so a value
of `eu; rm -rf ~` would be two commands. Whoever may start a run could then
run anything, which is more than starting a run is meant to allow.

Quoting the value would not hold. `cmd.exe` has no quoting that survives
every case, and a command whose author already wrote `"{{ region }}"` would
get the quotes twice. So RunRail does the simpler thing: a value with a
character the shell acts on is not put into a shell command. Three ways
remain to pass one:

- read it from the environment, where it is always safe and already there
  as RUNRAIL_PARAM_<NAME> (and all of them as JSON in RUNRAIL_PARAMS);
- make the parameter a choice, a number, a date or yes/no, which are checked
  against what they can be;
- mark a text parameter `raw` in the run form, for a command written to take
  whatever it is given.

Only what a run was started with is checked. A task's own parameters and a
form's own defaults were written by whoever wrote the command.
"""

import os
from typing import Any

from jinja2 import Environment, TemplateSyntaxError, meta

from runrail.run_parameters import ParameterError

#: What lets text become more than one argument's worth of command: a new
#: command, a substitution, a redirect, or the end of the author's quotes.
SPECIAL = frozenset(";&|$`()<>\"'\\\n\r\0")
#: cmd.exe also expands %NAME% and !NAME!, and ^ escapes what follows it.
WINDOWS_SPECIAL = frozenset("%^!")
#: Types whose values are checked against what they can be when a run starts.
_CHECKED_TYPES = frozenset({"number", "date", "bool", "choice"})

_NAMES = {"\n": "a line break", "\r": "a line break", "\0": "a NUL character", " ": "a space"}
_parser = Environment()


class UnsafeValue(ParameterError):
    """A run's value that would be read by the shell as more than a value."""


def special_characters(text: str, *, windows: bool | None = None) -> list[str]:
    """The characters in `text` a shell acts on, each once, in order."""
    windows = os.name == "nt" if windows is None else windows
    special = SPECIAL | WINDOWS_SPECIAL if windows else SPECIAL
    return list(dict.fromkeys(char for char in text if char in special))


def names_used(template: str) -> set[str] | None:
    """The variables a template refers to. None means it reaches into
    `parameters` as a whole (or cannot be read), so every value counts."""
    try:
        used = meta.find_undeclared_variables(_parser.parse(template))
    except TemplateSyntaxError:
        return None  # rendering will say what is wrong with it
    return None if "parameters" in used else set(used)


def _exempt(name: str, value: Any, definitions: list[dict[str, Any]] | None) -> bool:
    if isinstance(value, (bool, int, float)) or value is None:
        return True
    for definition in definitions or ():
        if definition["name"] != name:
            continue
        if definition["type"] in _CHECKED_TYPES or definition.get("raw"):
            return True
        # The form's own default, untouched: its author wrote the command too.
        return "default" in definition and definition["default"] == value
    return False


def check(commands: list[str | None], given: dict[str, Any] | None,
          definitions: list[dict[str, Any]] | None, *, windows: bool | None = None) -> None:
    """Refuse `given`, the values a run starts with, if one of them would be
    put into a shell command with a character the shell acts on."""
    if not given:
        return
    reach: set[str] | None = set()
    for command in commands:
        if not command or "{" not in command:
            continue
        used = names_used(command)
        if used is None:
            reach = None
            break
        reach |= used
    for name, value in given.items():
        if (reach is not None and name not in reach) or _exempt(name, value, definitions):
            continue
        found = special_characters(str(value), windows=windows)
        if found:
            shown = ", ".join(_NAMES.get(char, char) for char in found[:6])
            env_name = "RUNRAIL_PARAM_" + "".join(c if c.isalnum() or c == "_" else "_" for c in name).upper()
            raise UnsafeValue(
                f"{name}: this value has characters a shell acts on ({shown}), and a command uses "
                f"{{{{ {name} }}}}. RunRail does not put such a value into a command, where it could "
                f"run as one. Read it in the script from {env_name}, which every task is given, or "
                f"mark {name} as raw in the run form if the command is written to take anything.")


def shell_commands(tasks) -> list[str | None]:
    """The templates of a workflow's tasks that a shell reads: a shell task's
    command, and a Python task's when it is given as a command."""
    return [task.command for task in tasks
            if getattr(task.task_type, "value", task.task_type) in ("shell", "python")]
