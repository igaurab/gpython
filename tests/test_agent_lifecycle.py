"""Agent tools for the notebook as a whole: notebook_overview, notebook_open, notebook_close,
cell_move, cells_edit, package_install, environment."""

import asyncio
import json

import pytest

from gpython import agenttools, envs, notebook
from gpython.agenttools import CellView
from gpython.notebook import CellSpec
from test_notebooktools import CELLS, text_of, ui

needs_uv = pytest.mark.skipif(envs.uv() is None, reason="uv is not installed")

VIEWS = [
    CellView(1, "code", "ok", 0.012, "nums = [1, 3, 5]\nprint('made', len(nums))", "made 3\n", 0, ["nums"], [], True),
    CellView(2, "markdown", "markdown", None, "# Notes\nsome words", "", 0, [], [], False),
    CellView(3, "code", "error", 0.5, "a\nb\nc\nd\ne", "Traceback (most recent call last)\n  File x\nIndexError: list index out of range", 0, [], [("missing", ""), ("nums", "c1")], False),
    CellView(4, "code", "not run", None, "plot(nums)", "", 2, ["fig"], [("nums", "c1")], False),
]


def test_the_overview_as_text_keeps_each_cell_short():
    text = agenttools.overview("nb.py", 4, VIEWS)
    assert text.startswith("nb.py: 4 cells (1 ok, 1 markdown, 1 error, 1 not run)")
    assert "c1 code ok 0.01s checkpoint | defines nums\n  nums = [1, 3, 5]\n  print('made', len(nums))\n  > made 3" in text
    assert "c2 markdown\n  # Notes\n  some words" in text
    assert "c3 code error 0.50s | uses missing (no cell defines it), nums (c1)" in text
    assert "  > IndexError: list index out of range (+2 lines)" in text
    assert "c4 code not run | defines fig | uses nums (c1)\n  plot(nums)\n  > 2 pictures" in text
    head = agenttools.overview("nb.py", 4, VIEWS, sources="head", outputs="none")
    assert "  a\n  b\n  c\n  … +2 lines" in head and ">" not in head and "  d\n" not in head
    full = agenttools.overview("nb.py", 4, VIEWS, outputs="full")
    assert "  > Traceback (most recent call last)\n      File x\n    IndexError: list index out of range" in full and "  > 2 pictures" in full


def test_the_overview_as_json_and_what_does_not_fit():
    found = json.loads(agenttools.overview("nb.py", 4, VIEWS, form="json"))
    assert found["notebook"] == "nb.py" and found["cells_in_notebook"] == 4
    assert found["cells"][0] == {"cell": 1, "kind": "code", "state": "ok", "seconds": 0.012, "source": VIEWS[0].source, "output": "made 3", "defines": ["nums"], "checkpoint": True}
    assert found["cells"][1] == {"cell": 2, "kind": "markdown", "source": "# Notes\nsome words"}
    assert found["cells"][2]["uses"] == {"missing": "", "nums": "c1"} and "seconds" not in found["cells"][3]
    small = agenttools.overview("nb.py", 4, VIEWS, limit=150)
    assert "c1 code" in small and "c3 code" not in small
    assert 'not shown, the answer was full: cells 3-4. Ask again with `cells` "3-4"' in small
    assert json.loads(agenttools.overview("nb.py", 4, VIEWS, form="json", limit=150))["more"].startswith("not shown")
    assert agenttools.state_word("code", "idle", True, True) == "out of date"
    assert agenttools.state_word("code", "idle", False, True) == "not run"
    assert agenttools.state_word("code", "running", True, False) == "running"
    assert agenttools.output_summary("", 1, False) == "picture"


def test_the_overview_tool_shows_states_outputs_and_the_graph(tmp_path):
    async def test(app, pilot, tools):
        fresh = text_of(await tools.call("notebook_overview", {}))
        assert "nb.ipynb: 4 cells (3 not run, 1 markdown)" in fresh and "c1 code not run | defines nums" in fresh
        await tools.call("cells_run", {"cells": "all"})
        await tools.call("checkpoint", {"action": "save", "cell": "2"})
        text = text_of(await tools.call("notebook_overview", {}))
        assert "(2 ok, 1 markdown, 1 error)" in text and "  > made 3" in text
        assert "c2 code ok" in text and "checkpoint | defines total | uses nums (c1)" in text and "  > 9" in text
        assert "c4 code error" in text and "  > IndexError: list index out of range (+" in text
        await tools.call("cell_edit", {"cell": 1, "old": "5]", "new": "7]"})
        await pilot.pause()
        later = text_of(await tools.call("notebook_overview", {"cells": "1-2", "sources": "head", "outputs": "none"}))
        assert "c1 code out of date" in later and "c2 code ok" in later and "c4" not in later and "made 3" not in later
        found = json.loads(text_of(await tools.call("notebook_overview", {"format": "json", "outputs": "full"})))
        assert [cell["cell"] for cell in found["cells"]] == [1, 2, 3, 4] and "IndexError" in found["cells"][3]["output"]
        refused = await tools.call("notebook_overview", {"outputs": "all"})
        assert refused["isError"] and '"none", "short" or "full"' in text_of(refused)
        assert (await tools.call("notebook_overview", {"cells": "9"}))["isError"]

    ui(tmp_path, test)


def test_a_notebook_is_opened_made_and_closed(tmp_path):
    other = tmp_path / "other.py"
    notebook.save(other, [CellSpec("y = 2"), CellSpec("z = y + 1\nprint('z is', z)")])

    async def test(app, pilot, tools):
        first = app.pane
        missing = await tools.call("notebook_open", {"path": str(tmp_path / "none.py")})
        assert missing["isError"] and "create true" in text_of(missing)
        assert "must end in .py or .ipynb" in text_of(await tools.call("notebook_open", {"path": str(tmp_path / "x.txt"), "create": True}))
        assert "is a folder" in text_of(await tools.call("notebook_open", {"path": str(tmp_path)}))
        assert (await tools.call("notebook_open", {}))["isError"]
        exists = await tools.call("notebook_open", {"path": str(other), "create": True})
        assert exists["isError"] and "without `create`" in text_of(exists)

        opened = await tools.call("notebook_open", {"path": str(other)})
        await pilot.pause()
        assert not opened["isError"], text_of(opened)
        assert "2 cells" in text_of(opened) and 'notebook "other.py"' in text_of(opened) and "did not change" in text_of(opened)
        assert app.pane is first and len(app.workspace.notebooks()) == 2
        assert "already open" in text_of(await tools.call("notebook_open", {"path": str(other)}))
        listed = text_of(await tools.call("notebooks", {}))
        assert "* " + str(first.path) in listed and f"  {other}: 2 cells" in listed
        ran = text_of(await asyncio.wait_for(tools.call("cells_run", {"cells": "all", "notebook": "other.py"}), 90))
        assert "z is 3" in ran
        assert "No variable" not in text_of(await tools.call("variables", {"notebook": "other.py"}))
        assert first.kernel is not app.find_open(other).kernel

        new = tmp_path / "deep" / "fresh.ipynb"
        made = text_of(await tools.call("notebook_open", {"path": str(new), "create": True}))
        await pilot.pause()
        assert "Made and opened" in made and new.exists() and len(app.workspace.notebooks()) == 3
        await tools.call("cell_edit", {"cell": 1, "source": "w = 1", "notebook": "fresh.ipynb"})
        await pilot.pause()
        assert "not saved" in text_of(await tools.call("notebooks", {}))

        assert "`notebook` is needed" in text_of(await tools.call("notebook_close", {}))
        assert "No open notebook named" in text_of(await tools.call("notebook_close", {"notebook": "nope.py"}))
        dirty = await tools.call("notebook_close", {"notebook": "fresh.ipynb"})
        assert dirty["isError"] and "save true" in text_of(dirty) and "discard true" in text_of(dirty)
        closed = text_of(await tools.call("notebook_close", {"notebook": "fresh.ipynb", "save": True}))
        await pilot.pause()
        assert "after saving it" in closed and "w = 1" in new.read_text() and len(app.workspace.notebooks()) == 2
        kernel = app.find_open(other).kernel
        gone = text_of(await tools.call("notebook_close", {"notebook": str(other)}))
        await pilot.pause()
        assert "its kernel is stopped" in gone and str(first.path) in gone and app.pane is first
        for _ in range(100):
            if not await kernel.manager.is_alive():
                break
            await asyncio.sleep(0.1)
        assert not await kernel.manager.is_alive()
        last = await tools.call("notebook_close", {"notebook": "nb.ipynb"})
        assert last["isError"] and "only open notebook" in text_of(last)
        assert text_of(await tools.call("notebooks", {})).count("cells") == 1
        assert "== c1" in text_of(await tools.call("cells_read", {"cells": "1"}))

    ui(tmp_path, test, kernel=False)


def test_a_notebook_with_changes_closes_with_discard_and_not_while_it_runs(tmp_path):
    other = tmp_path / "other.py"
    notebook.save(other, [CellSpec("import time\ntime.sleep(30)")])

    async def test(app, pilot, tools):
        await tools.call("notebook_open", {"path": str(other)})
        await pilot.pause()
        started = await asyncio.wait_for(tools.call("cells_run", {"cells": "1", "notebook": "other.py", "background": True}), 90)
        assert not started["isError"], text_of(started)
        pane = app.find_open(other)
        for _ in range(600):
            if pane.states[0].status == "running":
                break
            await asyncio.sleep(0.1)
        busy = await tools.call("notebook_close", {"notebook": "other.py"})
        assert busy["isError"] and "cells running" in text_of(busy)
        await tools.call("kernel", {"action": "interrupt", "notebook": "other.py"})
        assert "failed" in text_of(await asyncio.wait_for(tools.call("run_wait", {"notebook": "other.py"}), 60))
        await tools.call("cell_edit", {"cell": 1, "source": "quick = 1", "notebook": "other.py"})
        await pilot.pause()
        closed = text_of(await tools.call("notebook_close", {"notebook": "other.py", "discard": True}))
        await pilot.pause()
        assert "without saving its changes" in closed and "time.sleep(30)" in other.read_text()
        assert "No run" in text_of(await tools.call("run_status", {}))

    ui(tmp_path, test, kernel=False)


def test_a_cell_moves_like_a_move_by_hand_and_undo_takes_it_back(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cells_run", {"cells": "1-2"})
        sources = [state.source for state in pane.states]
        assert "already there" in text_of(await tools.call("cell_move", {"cell": 2, "after": 2}))
        assert "already there" in text_of(await tools.call("cell_move", {"cell": 2, "after": 1}))
        assert (await tools.call("cell_move", {"cell": 2, "after": 5}))["isError"]
        assert (await tools.call("cell_move", {"cell": 9, "after": 1}))["isError"]
        assert (await tools.call("cell_move", {"cell": 2}))["isError"]
        moved = text_of(await tools.call("cell_move", {"cell": 1, "after": 3}))
        await pilot.pause()
        assert "Moved c1: it is c3 now" in moved and "c1 to c3" in moved
        assert [state.source for state in pane.states] == [sources[1], sources[2], sources[0], sources[3]]
        assert [state.label for state in pane.states] == ["c1", "c2", "c3", "c4"] and pane.dirty
        assert "moved: c3 (was c1)" in text_of(await tools.call("changes", {}))
        first = text_of(await tools.call("cell_move", {"cell": 4, "after": 0}))
        await pilot.pause()
        assert "it is c1 now" in first and pane.states[0].source == sources[3]
        await tools.call("undo", {"steps": 2})
        await pilot.pause()
        assert [state.source for state in pane.states] == sources
        up = text_of(await tools.call("cell_move", {"cell": 4, "after": 1}))
        await pilot.pause()
        assert "it is c2 now" in up and [state.source for state in pane.states] == [sources[0], sources[3], sources[1], sources[2]]

    ui(tmp_path, test)


def test_many_edits_in_one_call_apply_all_or_nothing(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        sources = [state.source for state in pane.states]
        bad = await tools.call("cells_edit", {"edits": [{"cell": 1, "old": "[1, 3, 5]", "new": "[2]"}, {"cell": 2, "old": "nothing here", "new": "x"}]})
        assert bad["isError"] and "Edit 2 of 2 cannot be done" in text_of(bad) and "occurs 0 times" in text_of(bad) and "Nothing was changed" in text_of(bad)
        assert [state.source for state in pane.states] == sources
        assert "Edit 1 of 1" in text_of(await tools.call("cells_edit", {"edits": [{"cell": 9, "source": "x"}]}))
        assert "Edit 1 of 1" in text_of(await tools.call("cells_edit", {"edits": [{"cell": 1}]}))
        assert "Edit 2 of 2" in text_of(await tools.call("cells_edit", {"edits": [{"cell": 1, "source": "x"}, "c2"]}))
        assert (await tools.call("cells_edit", {"edits": []}))["isError"] and (await tools.call("cells_edit", {}))["isError"]
        assert [state.source for state in pane.states] == sources
        done = await tools.call("cells_edit", {"edits": [
            {"cell": 1, "old": "[1, 3, 5]", "new": "[2, 4]"},
            {"cell": 1, "old": "'made'", "new": "'built'"},
            {"cell": 4, "source": "print(nums[0])"},
            {"cell": 3, "source": sources[2]},
        ]})
        await pilot.pause()
        assert not done["isError"], text_of(done)
        assert "Changed c1 (2 lines), c4 (1 lines). They have not run yet" in text_of(done) and "c3 already had this text" in text_of(done)
        assert pane.states[0].source == "nums = [2, 4]\nprint('built', len(nums))" and pane.states[3].source == "print(nums[0])"
        ran = text_of(await tools.call("cells_run", {"cells": "4"}))
        assert "built 2" in ran and "== c4 [code] ok" in ran
        await tools.call("undo", {"steps": 2})
        await pilot.pause()
        assert [state.source for state in pane.states] == sources

    ui(tmp_path, test)


def test_packages_install_through_the_installer_and_say_if_a_restart_is_needed(tmp_path, monkeypatch):
    calls = []

    async def fake_install(env, packages, on_line=None, tool="uv"):
        calls.append((env.name, list(packages)))
        if "broken-package" in packages:
            raise envs.EnvError("uv pip install broken-package  (exit code 1)\nNo solution found")
        for line in ("Resolved 2 packages in 3ms", "Installed 1 package in 5ms", " + tiny==1.0"):
            on_line(line)

    monkeypatch.setattr(envs, "install", fake_install)

    async def test(app, pilot, tools):
        assert "must be a list" in text_of(await tools.call("package_install", {}))
        assert "must be a list" in text_of(await tools.call("package_install", {"packages": [""]}))
        flags = await tools.call("package_install", {"packages": ["--index-url", "http://x"]})
        assert flags["isError"] and "not installer flags" in text_of(flags) and calls == []
        done = await asyncio.wait_for(tools.call("package_install", {"packages": ["psutil>=5", "tiny"]}), 60)
        text = text_of(done)
        assert not done["isError"], text
        assert calls == [("built-in", ["psutil>=5", "tiny"])]
        assert "Installed into built-in" in text and "install psutil>=5 tiny`" in text
        assert "Installed 1 package in 5ms\n + tiny==1.0" in text and "Kernel restart: not needed" in text
        failed = await tools.call("package_install", {"packages": ["broken-package"]})
        assert failed["isError"] and "The install into built-in failed" in text_of(failed) and "No solution found" in text_of(failed)
        assert app.pane.kernel_state == "kernel ready"

    ui(tmp_path, test)


def test_a_restart_is_asked_for_when_an_imported_package_changed():
    from gpython import lifecycle

    before = {"numpy": ["1.0", ["numpy"]], "tiny": [None, []], "same": ["2.0", ["same"]]}
    after = {"numpy": ["2.0", ["numpy"]], "tiny": ["1.0", []], "same": ["2.0", ["same"]]}
    text = lifecycle._restart_text(["numpy", "tiny", "same"], before, after)
    assert "needed for numpy (imported as numpy, was 1.0, now 2.0)" in text and "tiny" not in text and "same" not in text
    assert "not needed" in lifecycle._restart_text(["tiny", "same"], before, after)
    assert "could not be checked" in lifecycle._restart_text(["tiny"], None, after)


def test_environments_are_listed_and_a_switch_is_refused_when_it_cannot_be_done(tmp_path):
    async def test(app, pilot, tools):
        listed = text_of(await tools.call("environment", {"action": "list"}))
        assert "* built-in: Python " in listed and "builtin" in listed and "action switch" in listed
        assert "`action` must be list or switch" in text_of(await tools.call("environment", {"action": "make"}))
        assert "`name` is needed" in text_of(await tools.call("environment", {"action": "switch"}))
        none = await tools.call("environment", {"action": "switch", "name": "no-such-environment-xyz"})
        assert none["isError"] and "No environment matches" in text_of(none)
        assert "already runs in built-in" in text_of(await tools.call("environment", {"action": "switch", "name": "built-in"}))

    ui(tmp_path, test)


@needs_uv
def test_the_kernel_switches_to_another_environment(tmp_path):
    async def test(app, pilot, tools):
        await envs.create(tmp_path / ".venv", "uv")
        await tools.call("cells_run", {"cells": "1"})
        listed = text_of(await tools.call("environment", {"action": "list"}))
        assert "/.venv: Python " in listed and str(tmp_path / ".venv") in listed
        switched = await asyncio.wait_for(tools.call("environment", {"action": "switch", "name": ".venv"}), 120)
        text = text_of(switched)
        assert not switched["isError"], text
        assert "The kernel runs in .venv now" in text and "it ran in built-in" in text and "All variables are gone" in text
        where = text_of(await tools.call("python_eval", {"code": "import sys; print(sys.prefix)"}))
        assert where.strip().endswith(".venv")
        assert "c1 code out of date" in text_of(await tools.call("notebook_overview", {"cells": "1"}))
        assert "/.venv: Python" in text_of(await tools.call("environment", {"action": "list"}))

    ui(tmp_path, test)
