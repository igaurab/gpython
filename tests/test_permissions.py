"""Agent permissions (permissions.py): read, edit and full, and the switch for destructive tools."""

import json
import subprocess
import sys

import pytest

from gpython import config, explog, notebooktools, permissions
from gpython.permissions import Rule
from test_notebooktools import CELLS, text_of, ui
from test_serve import RUN, call

READS = [
    ("notebooks", {}), ("cells_read", {}), ("graph", {}), ("changes", {}), ("checkpoint", {"action": "list"}),
    ("experiments", {"action": "list"}), ("experiments", {"action": "note", "text": "looked only"}),
]
EDITS = [("cell_edit", {"cell": 1, "source": "nums = [9]"}), ("cell_insert", {"source": "new = 1"}), ("undo", {}), ("redo", {})]
RUNS = [
    ("cells_run", {"cells": "1"}), ("python_eval", {"code": "1"}), ("cell_insert", {"source": "x = 1", "run": True}),
    ("debug", {"action": "start", "cell": 1}), ("input_reply", {"text": "y"}), ("kernel", {"action": "restart"}),
    ("kernel", {"action": "interrupt"}), ("checkpoint", {"action": "save"}), ("checkpoint", {"action": "restore"}),
]
DESTRUCTIVE = [("cell_delete", {"cell": 4}), ("kernel", {"action": "restart"}), ("checkpoint", {"action": "delete"}), ("experiments", {"action": "clear"})]


def test_every_tool_and_every_action_has_a_class():
    """A tool added to SPECS without a row in permissions.TOOLS fails here: no tool is allowed by default."""
    specs = {spec["name"]: spec for spec in notebooktools.SPECS}
    assert set(permissions.TOOLS) == set(specs), "give every tool in notebooktools.SPECS a class in permissions.TOOLS"
    for name, row in permissions.TOOLS.items():
        classes = [row] if isinstance(row, str) else list(row.values())
        assert classes and set(classes) <= set(permissions.CLASSES), name
        actions = specs[name]["inputSchema"]["properties"].get("action", {}).get("enum")
        if actions is not None:
            assert isinstance(row, dict) and set(row) == set(actions), f"{name}: give every action a class"
        elif name != "cell_insert":
            assert isinstance(row, str), name
    for name, action in permissions.DESTRUCTIVE:
        row = permissions.TOOLS[name]
        assert action in row if isinstance(row, dict) else action == ""


def test_each_mode_allows_its_classes_and_an_unknown_action_is_the_strictest():
    for name, arguments in READS:
        assert all(permissions.refusal(Rule(mode), name, arguments) is None for mode in permissions.MODES), name
    for name, arguments in EDITS + [("notebook_save", {}), ("cell_delete", {"cell": 1})]:
        assert permissions.refusal(Rule("read"), name, arguments) and not permissions.refusal(Rule("edit"), name, arguments), name
    for name, arguments in RUNS:
        assert permissions.refusal(Rule("read"), name, arguments) and permissions.refusal(Rule("edit"), name, arguments), (name, arguments)
        assert permissions.refusal(Rule("full"), name, arguments) is None
    assert permissions.needed("checkpoint", {"action": "bogus"}) == "run" and permissions.needed("no_such_tool", {}) == "run"
    for name, arguments in DESTRUCTIVE:
        assert permissions.refusal(Rule("full", destructive=False), name, arguments), name
        assert permissions.refusal(Rule("full"), name, arguments) is None
    assert permissions.refusal(Rule("full", destructive=False), "kernel", {"action": "interrupt"}) is None
    message = permissions.refusal(Rule("edit"), "cells_run", {"cells": "1"})
    assert '"edit"' in message and ":agent permission full" in message and "--permission full" in message
    assert ":agent permission edit" in permissions.refusal(Rule("read"), "cell_edit", {"cell": 1})
    assert ":agent destructive on" in permissions.refusal(Rule("full", destructive=False), "cell_delete", {"cell": 1})


def test_the_rule_comes_from_the_config_the_launch_flag_and_the_connection(monkeypatch):
    assert permissions.current() == Rule("full", True)
    config.save({"agent.permission": "edit", "agent.destructive": False})
    assert permissions.current() == Rule("edit", False)
    config.save({"agent.permission": "everything"})
    assert permissions.current().mode == "full"
    monkeypatch.setattr(permissions, "launch_mode", "read")
    monkeypatch.setattr(permissions, "launch_destructive", None)
    assert permissions.current() == Rule("read", False)
    permissions.set_mode("edit")
    permissions.set_destructive(True)
    assert permissions.launch_mode is None and permissions.current() == Rule("edit", True) and config.load()["agent.permission"] == "edit"
    assert permissions.narrowed(Rule("edit"), {"permission": "full"}) == Rule("edit")
    assert permissions.narrowed(Rule("full"), {"permission": "read", "destructive": False}) == Rule("read", False)
    assert permissions.narrowed(Rule("full", False), {"destructive": True, "permission": "nonsense"}) == Rule("full", False)


def test_the_flags_are_taken_out_of_a_command_line():
    assert permissions.flags(["--permission", "read", "nb.py"]) == (["nb.py"], {"permission": "read"})
    assert permissions.flags(["--child", "--permission=edit", "--no-destructive", "nb.py"]) == (["--child", "nb.py"], {"permission": "edit", "destructive": False})
    assert permissions.flags(["nb.py"]) == (["nb.py"], {})
    for wrong in (["--permission", "all"], ["--permission"], ["--permission="]):
        with pytest.raises(ValueError, match="read, edit, full"):
            permissions.flags(wrong)


def test_read_and_edit_refuse_the_right_tools_and_the_refusal_is_logged(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await app._ex_agent("permission read")
        assert config.load()["agent.permission"] == "read"
        for name, arguments in READS:
            assert not (await tools.call(name, arguments))["isError"], name
        for name, arguments in EDITS + RUNS + DESTRUCTIVE + [("notebook_save", {})]:
            answer = await tools.call(name, arguments, {"client": "codex"})
            assert answer["isError"] and 'the agent permission is "read"' in text_of(answer), name
        assert [state.source for state in pane.states] == [cell.source for cell in CELLS] and not pane.dirty
        refused = [entry for entry in explog.read(explog.folder_of(pane.path)) if entry["status"] == "refused"]
        assert len(refused) == len(EDITS + RUNS + DESTRUCTIVE) + 1
        first = refused[0]
        assert (first["who"], first["tool"], first["mode"], first["cells"]) == ("codex", "cell_edit", "read", []) and "Refused" in first["answer"]
        assert "refused cell_edit (permission read)  ⊘" in explog.row_text(first)

        await app._ex_agent("permission edit")
        for name, arguments in READS + EDITS:
            assert not (await tools.call(name, arguments))["isError"], name
        for name, arguments in RUNS:
            answer = await tools.call(name, arguments)
            assert answer["isError"] and 'the agent permission is "edit"' in text_of(answer), name
        assert all(not state.exec_count for state in pane.states)
        assert not (await tools.call("cell_delete", {"cell": 5}))["isError"]

        assert not (await tools.call("cells_read", {}, {"permission": "read"}))["isError"]
        assert 'is "read"' in text_of(await tools.call("cell_edit", {"cell": 1, "source": "x"}, {"permission": "read"}))

        await app._ex_agent("permission full")
        await app._ex_agent("destructive off")
        assert permissions.current() == Rule("full", False)
        count = len(pane.states)
        for name, arguments in DESTRUCTIVE:
            answer = await tools.call(name, arguments)
            assert answer["isError"] and "destructive tools are off" in text_of(answer), name
        assert len(pane.states) == count
        assert explog.read(explog.folder_of(pane.path))[-1]["destructive"] is False
        await app._ex_agent("destructive on")
        assert not (await tools.call("cell_delete", {"cell": 4}))["isError"] and len(pane.states) == count - 1
        await app._ex_agent("permission sometimes")
        await app._ex_agent("permission")
        assert permissions.current() == Rule("full", True)
        assert (await tools.call("no_such_tool", {}))["isError"]

    ui(tmp_path, test, kernel=False)


def test_serve_refuses_a_wrong_permission():
    done = subprocess.run([sys.executable, "-c", RUN, "serve", "--permission", "all", "nb.py"], capture_output=True, text=True, timeout=30)
    assert done.returncode == 2 and "--permission takes one of: read, edit, full" in done.stderr
    done = subprocess.run([sys.executable, "-c", RUN, "mcp", "--permission", "all"], capture_output=True, text=True, timeout=30)
    assert done.returncode != 0 and "--permission takes one of" in done.stderr


def test_mcp_with_permission_edit_changes_cells_and_runs_nothing(tmp_path):
    file = tmp_path / "work.py"
    file.write_text("x = 21\nprint('hello', x * 2)\n", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-c", RUN, "mcp", "--permission", "edit", "--no-destructive", str(file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=tmp_path)
    try:
        server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"clientInfo": {"name": "claude-code"}}}) + "\n")
        server.stdin.flush()
        assert json.loads(server.stdout.readline())["id"] == 0
        edited = call(server, 1, "cell_edit", {"cell": 1, "old": "x = 21", "new": "x = 4"})
        assert not edited["isError"]
        ran = call(server, 2, "cells_run", {"cells": "1"})
        assert ran["isError"] and 'the agent permission is "edit"' in text_of(ran)
        removed = call(server, 3, "cell_delete", {"cell": 1})
        assert removed["isError"] and "destructive tools are off" in text_of(removed)
        assert "x = 4" in text_of(call(server, 4, "cells_read", {})) and "not run" in text_of(call(server, 5, "cells_read", {}))
        listing = text_of(call(server, 6, "experiments", {"action": "list"}))
        assert "claude-code  edited c1" in listing and "refused cells_run (permission edit, destructive off)" in listing and "refused cell_delete" in listing
    finally:
        server.stdin.close()
        server.wait(20)
    entries = explog.read(explog.folder_of(file))
    assert [(entry["who"], entry["tool"], entry["status"]) for entry in entries] == [
        ("claude-code", "cell_edit", "ok"), ("claude-code", "cells_run", "refused"), ("claude-code", "cell_delete", "refused"),
    ]
