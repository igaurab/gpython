"""What an agent may do with the notebook tools: read, edit, or everything.

The link's token (agentlink.py) lets an agent call every tool. A mode narrows that:

    full   every tool (the default)
    edit   read and change cells; no tool that touches the kernel
    read   only the tools that read

`TOOLS` names the class of every tool in notebooktools.SPECS, per `action` where a tool has
one: "read", "edit" or "run". A mode allows its own class and the ones before it. Apart from
the mode, `DESTRUCTIVE` names the calls that lose something for good (a cell, the kernel's
variables, a checkpoint, the experiment log); `[agent] destructive = false` refuses them in
every mode.

The mode comes from the config (`[agent] permission`, set with `:agent permission MODE`), or
for one launch from `gpython serve --permission MODE`. `gpython mcp --permission MODE` sends
its mode with the link's hello, and that connection gets the stricter of the two. The check is
made in one place, explog.guarded, around NotebookTools.call; a refusal is a tool answer with
isError and is written to the experiment log.
"""

from __future__ import annotations

from typing import NamedTuple

MODES = ("read", "edit", "full")
CLASSES = ("read", "edit", "run")
DEFAULT = "full"
SWITCH_WORDS = {"on": True, "off": False, "true": True, "false": False, "allow": True, "refuse": False}

TOOLS: dict[str, str | dict[str, str]] = {
    "notebooks": "read",
    "cells_read": "read",
    "cell_edit": "edit",
    "cell_insert": {"": "edit", "run": "run"},
    "cell_delete": "edit",
    "cells_run": "run",
    "variables": "read",
    "variable_value": "read",
    "python_eval": "run",
    "kernel": {"interrupt": "run", "restart": "run"},
    "notebook_save": "edit",
    "checkpoint": {"save": "run", "restore": "run", "list": "read", "delete": "edit"},
    "graph": "read",
    "input_reply": "run",
    "undo": "edit",
    "redo": "edit",
    "changes": "read",
    "cell_output": "read",
    "debug": {
        "postmortem": "run", "start": "run", "next": "run", "step": "run", "out": "run",
        "continue": "run", "locals": "read", "stop": "run",
    },
    "experiments": {"list": "read", "show": "read", "note": "read", "clear": "edit"},
    "notebook_overview": "read",
    "run_status": "read",
    "run_wait": "read",
    "notebook_open": "edit",
    "notebook_close": "edit",
    "cell_move": "edit",
    "cells_edit": "edit",
    "package_install": "run",
    "environment": {"list": "read", "switch": "run"},
    "dataframe": {
        "schema": "read", "head": "read", "tail": "read", "describe": "read", "sample": "read",
        "value_counts": "read", "filter": "run",
    },
    "memory": "read",
    "fork": {
        "create": "run", "list": "read", "compare": "run", "diff": "read", "promote": "edit",
        "drop": "edit", "pull": "edit", "sync": "run", "restart": "run",
    },
    "user_changes": "read",
    "notes": {"list": "read", "done": "edit"},
    "proposals": {"list": "read"},
}

DESTRUCTIVE = {
    ("cell_delete", ""), ("kernel", "restart"), ("checkpoint", "delete"), ("experiments", "clear"),
    ("notebook_close", ""), ("environment", "switch"),
    ("fork", "promote"), ("fork", "drop"), ("fork", "restart"),
}

WHAT = {"edit": "change the notebook", "run": "run code or touch the kernel"}

launch_mode: str | None = None
launch_destructive: bool | None = None


class Rule(NamedTuple):
    """What applies to one call: the mode, and whether destructive calls are allowed."""

    mode: str = DEFAULT
    destructive: bool = True


def variant(name: str, arguments: dict) -> str:
    """Which row of a tool's table a call is: its `action`, or "run" for cell_insert with `run`."""
    if name == "cell_insert":
        return "run" if arguments.get("run") else ""
    if isinstance(TOOLS.get(name), dict):
        return str(arguments.get("action") or "")
    return ""


def needed(name: str, arguments: dict) -> str:
    """The class of this call. An action the table does not know counts as the tool's strictest."""
    row = TOOLS.get(name, "run")
    if isinstance(row, str):
        return row
    found = row.get(variant(name, arguments))
    return found if found is not None else max(row.values(), key=CLASSES.index)


def is_destructive(name: str, arguments: dict) -> bool:
    return (name, variant(name, arguments)) in DESTRUCTIVE


def allows(mode: str, kind: str) -> bool:
    return CLASSES.index(kind) <= MODES.index(mode)


def stricter(first: str, second: str) -> str:
    return min(first, second, key=MODES.index)


def current(settings: dict | None = None) -> Rule:
    """The rule of this gpython: the launch flags, else the config, else everything allowed."""
    if settings is None:
        from . import config

        settings = config.load()
    mode = launch_mode or settings.get("agent.permission")
    destructive = settings.get("agent.destructive") if launch_destructive is None else launch_destructive
    return Rule(mode if mode in MODES else DEFAULT, destructive is not False)


def narrowed(rule: Rule, hello: dict) -> Rule:
    """The rule for one connection: what its hello asks for can only take away."""
    asked = hello.get("permission")
    mode = stricter(rule.mode, asked) if asked in MODES else rule.mode
    return Rule(mode, rule.destructive and hello.get("destructive") is not False)


def set_mode(mode: str) -> None:
    """`:agent permission MODE`: for this gpython from now on and, in the config, for the next ones."""
    global launch_mode
    from . import config

    config.save({"agent.permission": mode})
    launch_mode = None


def set_destructive(allowed: bool) -> None:
    global launch_destructive
    from . import config

    config.save({"agent.destructive": allowed})
    launch_destructive = None


def describe(rule: Rule) -> str:
    return f"agent permission = {rule.mode}, destructive tools {'allowed' if rule.destructive else 'refused'}"


def refusal(rule: Rule, name: str, arguments: dict) -> str | None:
    """Why this call is refused under `rule`, in words for the agent; None when it is allowed."""
    kind = needed(name, arguments)
    action = variant(name, arguments)
    call = f"{name} ({action})" if action else name
    if not allows(rule.mode, kind):
        wanted = "full" if kind == "run" else "edit"
        return (
            f'Refused: the agent permission is "{rule.mode}", and {call} would {WHAT[kind]}. '
            f"Only the user can change this: `:agent permission {wanted}` in gpython, `[agent] permission = \"{wanted}\"` in its config, "
            f"or `--permission {wanted}` for gpython serve and gpython mcp. Do not try another way; tell the user what you wanted to do"
        )
    if not rule.destructive and is_destructive(name, arguments):
        return (
            f"Refused: destructive tools are off, and {call} loses something for good. "
            "Only the user can change this: `:agent destructive on` in gpython, `[agent] destructive = true` in its config. "
            "Do not try another way; tell the user what you wanted to do"
        )
    return None


def flags(arguments: list[str]) -> tuple[list[str], dict]:
    """Take `--permission MODE` and `--no-destructive` out of a command line.
    Returns the other arguments and {"permission", "destructive"} for the ones given.
    Raises ValueError with a message for the user."""
    rest: list[str] = []
    found: dict = {}
    words = iter(arguments)
    for word in words:
        name, eq, value = word.partition("=")
        if name == "--permission":
            mode = value if eq else next(words, "")
            if mode not in MODES:
                raise ValueError(f"--permission takes one of: {', '.join(MODES)}")
            found["permission"] = mode
        elif word == "--no-destructive":
            found["destructive"] = False
        else:
            rest.append(word)
    return rest, found
