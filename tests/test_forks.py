"""Forks (forks.py): a notebook from a cell down, with its own kernel in the state of that cell."""

import asyncio

import pytest

from gpython import checkpoints, config, forks, notebook, notebooktools
from gpython.app import GPython
from gpython.notebook import CellSpec
from gpython.pane import needs_run


def cells_for(tmp_path) -> list[CellSpec]:
    """Four cells; the first one adds a letter to a file each time it runs, so a second run shows."""
    log = str(tmp_path / "runs.log")
    return [
        CellSpec(f"open({log!r}, 'a').write('x')\ndata = [5, 3, 1, 4]"),
        CellSpec("base = sum(data)\nprint('base', base)"),
        CellSpec("result = sorted(data)\nprint(result)"),
        CellSpec("score = len(result)\nscore"),
    ]


def runs(tmp_path) -> str:
    return (tmp_path / "runs.log").read_text()


def ui(tmp_path, *tests, cells=None, name="sort.ipynb", open_name=None):
    """Open the notebook once per test in `tests`, in turn: each is a new gpython on the same files."""
    path = tmp_path / name
    notebook.save(path, cells or cells_for(tmp_path))

    async def session(test, file):
        app = GPython(file)
        async with app.run_test(size=(150, 45)) as pilot:
            await app.loaded.wait()
            await asyncio.wait_for(app.kernel.ready.wait(), 60)
            await pilot.pause()
            await test(app, pilot)

    async def main():
        for number, test in enumerate(tests):
            await session(test, tmp_path / open_name if open_name and number else path)

    asyncio.run(asyncio.wait_for(main(), 300))


async def value(pane, code: str) -> str:
    printed = []
    await pane.kernel.execute(f"print(({code}))", lambda kind, content: printed.append(content.get("text", "")) if kind == "stream" else None, store_history=False)
    return "".join(printed).strip()


async def run_all(pane) -> None:
    await pane.run_cells([s.cid for s in pane.states if s.kind == "code"])


async def forked(app, name="quick", cell="2"):
    """Run the original and fork it at `cell`. Returns (the original's pane, the fork's pane, the fork)."""
    original = app.pane
    await run_all(original)
    fork, pane, message = await forks.create(app, original, name, cell)
    assert f"Fork {name} of sort.ipynb at c{cell}" in message
    return original, pane, fork


def text_of(answer) -> str:
    return "\n".join(block["text"] for block in answer["content"] if block["type"] == "text")


def test_a_fork_is_a_file_next_to_the_original_with_its_own_kernel_in_the_state_of_the_fork_point(tmp_path):
    async def test(app, pilot):
        original, pane, fork = await forked(app)
        file = tmp_path / "sort.fork-quick.ipynb"
        assert fork.path == file.resolve() and file.is_file() and fork.point == 2
        assert [spec.source for spec in notebook.load_cells(file)[0]] == [s.source for s in original.states]
        assert forks.record_file(file).is_file()
        assert app.pane is pane and pane.kernel is not original.kernel
        assert pane.kernel.pid != original.kernel.pid if hasattr(pane.kernel, "pid") else True
        c1, c2, c3, c4 = pane.states
        assert await value(pane, "data, base") == "([5, 3, 1, 4], 13)"
        assert await value(pane, "'result' in globals()") == "False"
        assert runs(tmp_path) == "x"
        assert c1.status == "ok" and c2.status == "ok" and "base 13" in c2.output_text
        assert not needs_run(c1) and not needs_run(c2) and needs_run(c3) and needs_run(c4)
        await pane.kernel.execute("data.append(99)\nbase = -1", store_history=False)
        assert await value(original, "data, base") == "([5, 3, 1, 4], 13)"
        await pane.run_cells([c3.cid, c4.cid])
        assert await value(pane, "score") == "5" and await value(original, "score") == "4"
        assert runs(tmp_path) == "x"

    ui(tmp_path, test)


def test_the_title_and_the_headers_say_what_is_the_original_and_what_is_shared(tmp_path):
    async def test(app, pilot):
        original, pane, fork = await forked(app)
        await pilot.pause()
        assert "⑂ quick ← sort.ipynb @ c2" in pane.title and "⑂ quick ← sort.ipynb @ c2" in app.sub_title
        assert "● original · 1 fork" in original.title
        c1, c2, c3, c4 = pane.states
        assert "🔒" in pane.widget_of(c1).header_text and "fork point" not in pane.widget_of(c1).header_text
        assert "fork point" in pane.widget_of(c2).header_text
        assert "🔒" not in pane.widget_of(c3).header_text and "changed" not in pane.widget_of(c3).header_text
        assert not any(s.locked or s.fork_mark for s in original.states)
        editor = pane.widget_of(c3).editor
        editor.insert("# quicker\n", (0, 0))
        await pilot.pause(forks.MARK_DELAY + 0.3)
        assert "changed" in pane.widget_of(c3).header_text and "changed" not in pane.widget_of(c4).header_text
        await forks.create(app, original, "merge", "2")
        assert "● original · 2 forks" in original.title

    ui(tmp_path, test)


def test_the_shared_cells_of_a_fork_refuse_an_edit_a_delete_a_move_and_a_split(tmp_path):
    async def test(app, pilot):
        original, pane, fork = await forked(app)
        c1, c2, c3, c4 = pane.states
        before = c1.source
        editor = pane.widget_of(c1).editor
        editor.insert("zzz", (0, 0))
        editor.replace("gone", (0, 0), editor.document.end)
        assert c1.source == before and not pane.dirty
        c1.replace_source("other")
        assert c1.source == before
        pane.select(pane.widget_of(c1), "cell")
        await pilot.pause()
        await pane.delete_cell()
        pane.move_cell(1)
        await pane.add_cell()
        await pane.set_cell_kind(c1, "markdown")
        assert pane.states == [c1, c2, c3, c4] and c1.kind == "code"
        pane.select(pane.widget_of(c2), "cell")
        await pilot.pause()
        await pane.delete_cell()
        await pane.add_cell(above=True)
        assert pane.states == [c1, c2, c3, c4]
        pane.select(pane.widget_of(c3), "cell")
        await pilot.pause()
        pane.move_cell(-1)
        assert pane.states == [c1, c2, c3, c4]
        pane.move_cell(1)
        assert pane.states == [c1, c2, c4, c3]
        pane.select(pane.widget_of(c2), "cell")
        await pilot.pause()
        await pane.add_cell()
        assert len(pane.states) == 5 and pane.states[2] not in (c1, c2, c3, c4)
        pane.widget_of(c4).editor.insert("# mine\n", (0, 0))
        assert c4.source.startswith("# mine")
        tools = notebooktools.NotebookTools(app)
        refused = await tools.call("cell_edit", {"cell": 1, "source": "data = []", "notebook": fork.path.name})
        assert refused["isError"] and "locked in this fork" in text_of(refused)
        assert (await tools.call("cell_delete", {"cell": 2, "notebook": fork.path.name}))["isError"]
        assert (await tools.call("cell_insert", {"source": "x = 1", "after": 1, "notebook": fork.path.name}))["isError"]
        assert not (await tools.call("cell_insert", {"source": "x = 1", "after": 2, "notebook": fork.path.name}))["isError"]
        original.widget_of(original.states[0]).editor.insert("# free here\n", (0, 0))
        assert original.states[0].source.startswith("# free here")

    ui(tmp_path, test)


def test_compare_shows_run_times_and_values_side_by_side_and_diff_shows_what_a_fork_changed(tmp_path):
    async def test(app, pilot):
        original, quick, fork = await forked(app)
        c3 = quick.states[2]
        quick.widget_of(c3).editor.replace("result = sorted(data, reverse=True)\nprint(result)", (0, 0), quick.widget_of(c3).editor.document.end)
        await run_all(quick)
        _, merge, _ = await forks.create(app, original, "merge", "2")
        table = await forks.compare(app, original, None, ["result[0]", "score * 2", "missing"])
        lines = {line.split("   ")[0].strip(): line for line in table.splitlines()}
        head = table.splitlines()[0]
        assert "original" in head and "⑂ quick" in head and "⑂ merge" in head
        assert lines["state"].count("✓") == 2 and "○ not run" in lines["state"]
        assert "c3" in lines and "c4" in lines and "○ not run" in lines["c3"]
        assert lines["result[0]"].split()[1:3] == ["1", "5"] and "NameError" in lines["result[0]"]
        assert lines["score * 2"].split()[3:5] == ["8", "8"] and lines["missing"].count("NameError") == 3
        only = await forks.compare(app, merge, ["quick"], [])
        assert "⑂ quick" in only and "⑂ merge" not in only
        changed = forks.diff(app, original, "quick")
        assert "-result = sorted(data)" in changed and "+result = sorted(data, reverse=True)" in changed and "score" not in changed
        assert "no change" in forks.diff(app, merge)
        listed = forks.listing_text(app, quick)
        assert "● original   sort.ipynb" in listed and "⑂ quick   sort.fork-quick.ipynb   @ c2   ✓" in listed and "○ not run" in listed
        assert forks.split_expressions('accuracy len(result) d["a b"] f(1, 2)') == ["accuracy", "len(result)", 'd["a b"]', "f(1, 2)"]

    ui(tmp_path, test)


def test_pull_copies_a_cell_of_a_fork_into_the_original(tmp_path):
    async def test(app, pilot):
        original, quick, fork = await forked(app)
        quick.widget_of(quick.states[3]).editor.replace("score = 100", (0, 0), quick.widget_of(quick.states[3]).editor.document.end)
        await app.open_file(original.path, "tab")
        original.select(original.widget_of(original.states[1]), "cell")
        await pilot.pause()
        message = await forks.pull(app, original, "quick", "c4")
        assert "Copied c4 of quick to c3" in message
        assert [s.source for s in original.states][2] == "score = 100" and len(original.states) == 5
        await original.undo()
        assert len(original.states) == 4
        with pytest.raises(forks.ForkError, match="c1 to c4"):
            await forks.pull(app, original, "quick", "c9")

    ui(tmp_path, test)


def test_a_fork_is_known_when_its_file_is_opened_again_and_restart_brings_its_state_back(tmp_path):
    async def first(app, pilot):
        await forked(app)

    async def second(app, pilot):
        pane = app.pane
        for _ in range(100):
            if pane.buffer.fork is not None:
                break
            await pilot.pause(0.05)
        fork = pane.buffer.fork
        assert fork is not None and fork.name == "quick" and fork.point == 2 and not fork.out_of_sync
        assert "⑂ quick ← sort.ipynb @ c2" in pane.title
        c1, c2, c3, _ = pane.states
        assert c1.locked and c2.locked and not c3.locked and "fork point" in pane.widget_of(c2).header_text
        assert await value(pane, "'data' in globals()") == "False"
        message = await forks.restart(pane)
        assert "Restored the checkpoint at c2" in message
        assert await value(pane, "data, base") == "([5, 3, 1, 4], 13)" and runs(tmp_path) == "x"
        assert c2.status == "ok" and "base 13" in c2.output_text and needs_run(c3)
        with pytest.raises(forks.ForkError, match="fork itself"):
            await forks.create(app, pane, "deeper")

    ui(tmp_path, first, second, open_name="sort.fork-quick.ipynb")


def test_sync_takes_the_changed_shared_cells_of_the_original_again(tmp_path):
    async def test(app, pilot):
        original, quick, fork = await forked(app)
        quick.widget_of(quick.states[3]).editor.insert("# mine\n", (0, 0))
        c2 = original.states[1]
        original.widget_of(c2).editor.replace("base = sum(data) * 10\nprint('base', base)", (0, 0), original.widget_of(c2).editor.document.end)
        original.write_file()
        assert quick.buffer.fork.out_of_sync and "the original changed" in quick.title
        await original.run_cells([c2.cid])
        message = await forks.sync(app, quick)
        assert "has the cells of sort.ipynb up to c2 again" in message and "state of c2" in message
        synced = forks._open_pane(app, fork.path)
        assert synced is not quick and synced.buffer.fork is not None and not synced.buffer.fork.out_of_sync
        assert "the original changed" not in synced.title
        assert synced.states[1].source == c2.source and synced.states[1].locked
        assert synced.states[3].source.startswith("# mine") and needs_run(synced.states[3])
        assert await value(synced, "base") == "130" and runs(tmp_path) == "x"
        assert "base 130" in synced.states[1].output_text

    ui(tmp_path, test)


def test_promote_makes_the_fork_the_original(tmp_path):
    async def test(app, pilot):
        original, quick, fork = await forked(app)
        quick.widget_of(quick.states[2]).editor.replace("result = sorted(data)[::-1]", (0, 0), quick.widget_of(quick.states[2]).editor.document.end)
        await run_all(quick)
        message = await forks.promote(app, quick)
        assert "quick is sort.ipynb now" in message and "kept as" in message
        assert not (tmp_path / "sort.fork-quick.ipynb").exists() and forks.records() == []
        assert app.pane is quick and quick.path == (tmp_path / "sort.ipynb").resolve() and quick.buffer.fork is None
        assert original not in app.workspace.buffers and len(app.workspace.notebooks()) == 1
        assert not any(s.locked or s.fork_mark for s in quick.states) and "⑂" not in quick.title and "original" not in quick.title
        assert "result = sorted(data)[::-1]" in (tmp_path / "sort.ipynb").read_text()
        assert await value(quick, "result") == "[5, 4, 3, 1]"
        kept = list((forks.folder() / "replaced").iterdir())
        assert len(kept) == 1 and "sorted(data)[::-1]" not in kept[0].read_text()
        quick.widget_of(quick.states[0]).editor.insert("# editable again\n", (0, 0))
        assert quick.states[0].source.startswith("# editable again")
        assert "Restored the checkpoint at c2" in await checkpoints.act(quick, "restore", "2")

    ui(tmp_path, test)


def test_drop_closes_the_fork_and_removes_its_file_and_its_record(tmp_path):
    async def test(app, pilot):
        original, quick, fork = await forked(app)
        file = tmp_path / "sort.fork-quick.ipynb"
        assert checkpoints.folder_of(file).is_dir()
        message = await forks.drop(app, original, "quick")
        assert "Dropped the fork quick" in message
        assert not file.exists() and not forks.record_file(file).exists() and not checkpoints.folder_of(file).exists()
        assert quick not in app.workspace.buffers and app.pane is original
        assert "original" not in original.title and forks.forks_of(original.path) == []
        with pytest.raises(forks.ForkError, match="no forks"):
            await forks.drop(app, original, "")

    ui(tmp_path, test)


def test_open_forks_are_capped_and_a_notebook_without_a_file_cannot_be_forked(tmp_path):
    async def test(app, pilot):
        config.save({"fork.max_kernels": 1})
        assert forks.max_kernels() == 1
        original, quick, fork = await forked(app)
        with pytest.raises(forks.ForkError, match="that is the limit"):
            await forks.create(app, original, "second", "2")
        assert not (tmp_path / "sort.fork-second.ipynb").exists()
        with pytest.raises(forks.ForkError, match="already there"):
            await forks.create(app, original, "quick", "2")
        with pytest.raises(forks.ForkError, match="letters, digits"):
            await forks.create(app, original, "a b", "2")
        untitled = await app.new_pane("tab")
        with pytest.raises(forks.ForkError, match="no file yet"):
            await forks.create(app, untitled, "x")
        config.save({"fork.max_kernels": 4})
        original.widget_of(original.states[0]).editor.insert("# edited\n", (0, 0))
        with pytest.raises(forks.ForkError, match="Run c1 first"):
            await forks.create(app, original, "late", "2")

    ui(tmp_path, test)


def test_a_value_that_cannot_be_pickled_does_not_cross_and_its_cell_runs_again_in_the_fork(tmp_path):
    log = str(tmp_path / "runs.log")
    cells = [
        CellSpec(f"open({log!r}, 'a').write('x')\ndata = [1, 2]"),
        CellSpec(f"import threading\nopen({log!r}, 'a').write('L')\nlock = threading.Lock()"),
        CellSpec("total = sum(data)"),
    ]

    async def test(app, pilot):
        original, pane, fork = await forked(app)
        assert runs(tmp_path) == "xLL"
        assert await value(pane, "data, type(lock).__name__") == "([1, 2], 'lock')"
        assert not needs_run(pane.states[0]) and not needs_run(pane.states[1])

    ui(tmp_path, test, cells=cells)


def test_the_fork_tool_lets_an_agent_work_in_a_fork_by_its_file_name(tmp_path):
    async def test(app, pilot):
        original = app.pane
        tools = notebooktools.NotebookTools(app)
        await tools.call("cells_run", {"cells": "all"})
        made = await tools.call("fork", {"action": "create", "name": "quick", "cell": "2"})
        assert not made["isError"] and "notebook: 'sort.fork-quick.ipynb'" in text_of(made)
        assert app.pane is original and len(app.workspace.notebooks()) == 2
        inside = {"notebook": "sort.fork-quick.ipynb"}
        assert "sort.fork-quick.ipynb: 4 cells" in text_of(await tools.call("notebooks", {}))
        await tools.call("cell_edit", {"cell": 3, "source": "result = sorted(data, reverse=True)", **inside})
        ran = await tools.call("cells_run", {"cells": "3,4", **inside})
        assert not ran["isError"] and "c4 [code] ok" in text_of(ran)
        assert text_of(await tools.call("python_eval", {"code": "result[0]", **inside})) == "5"
        assert text_of(await tools.call("python_eval", {"code": "result[0]"})) == "1"
        assert runs(tmp_path) == "x"
        listed = text_of(await tools.call("fork", {"action": "list"}))
        assert "⑂ quick" in listed and "● original" in listed
        table = text_of(await tools.call("fork", {"action": "compare", "expressions": ["result[0]"]}))
        assert [line for line in table.splitlines() if line.startswith("result[0]")][0].split()[1:] == ["1", "5"]
        assert "+result = sorted(data, reverse=True)" in text_of(await tools.call("fork", {"action": "diff", "name": "quick"}))
        wrong = await tools.call("fork", {"action": "diff", "name": "nope"})
        assert wrong["isError"] and "No fork named nope" in text_of(wrong)
        dropped = await tools.call("fork", {"action": "drop", "name": "quick"})
        assert not dropped["isError"] and not (tmp_path / "sort.fork-quick.ipynb").exists()
        assert app.pane is original and len(app.workspace.notebooks()) == 1
        assert "fork" in [spec["name"] for spec in notebooktools.SPECS] and notebooktools.SPECS[-1]["name"] == "fork"

    ui(tmp_path, test)


def test_the_fork_commands_make_list_and_drop_a_fork_from_the_command_line(tmp_path):
    async def until(pilot, done, what):
        for _ in range(400):
            if done():
                return
            await pilot.pause(0.05)
        raise AssertionError(f"timed out: {what}")

    async def test(app, pilot):
        from gpython.forklist import ForkList
        from gpython.textview import TextView

        original = app.pane
        await run_all(original)
        await app._run_ex("fork quick")
        await until(pilot, lambda: app.pane is not original and app.pane.buffer.fork is not None and not needs_run(app.pane.states[0]), "the fork opens in its state")
        quick = app.pane
        assert quick.path.name == "sort.fork-quick.py" and quick.states[0].locked and not quick.states[1].locked
        assert await value(quick, "data") == "[5, 3, 1, 4]" and runs(tmp_path) == "x"
        await app._run_ex("forks")
        await until(pilot, lambda: isinstance(app.screen, ForkList), "the list opens")
        rows = [line for _, line in app.screen.rows]
        assert rows[0].startswith("  ● original") and rows[1].startswith("* ⑂ quick")
        await pilot.press("k", "enter")
        await until(pilot, lambda: not isinstance(app.screen, ForkList) and app.pane is original, "enter goes to the original")
        await app._run_ex("fork compare -- len(data) base")
        await until(pilot, lambda: isinstance(app.screen, TextView), "the table opens")
        assert "len(data)" in app.screen.body.plain and "⑂ quick" in app.screen.body.plain
        await pilot.press("q")
        await app._run_ex("fork drop quick")
        await pilot.pause()
        await pilot.press("y", "enter")
        await until(pilot, lambda: not (tmp_path / "sort.fork-quick.py").exists() and len(app.workspace.notebooks()) == 1, "the fork goes")
        assert "original" not in original.title

    cells = cells_for(tmp_path)
    ui(tmp_path, test, cells=[cells[0], cells[2]], name="sort.py")


def test_an_agent_without_a_window_forks_the_notebook_and_runs_cells_in_the_fork(tmp_path):
    import json
    import subprocess
    import sys

    start = "import sys; sys.argv = ['gpython', *sys.argv[1:]]; from gpython import main; main()"
    file = tmp_path / "work.py"
    file.write_text("x = 21\n", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-c", start, "mcp", str(file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=tmp_path)

    def call(number: int, name: str, arguments: dict) -> dict:
        request = {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        server.stdin.write(json.dumps(request) + "\n")
        server.stdin.flush()
        return json.loads(server.stdout.readline())["result"]

    try:
        assert not call(1, "cells_run", {"cells": "all"})["isError"]
        made = call(2, "fork", {"action": "create", "name": "double", "cell": "1"})
        assert not made["isError"] and "work.fork-double.py" in text_of(made)
        added = call(3, "cell_insert", {"source": "y = x * 2\ny", "run": True, "notebook": "work.fork-double.py"})
        assert not added["isError"] and "42" in text_of(added)
        table = text_of(call(4, "fork", {"action": "compare", "expressions": ["x", "y"]}))
        assert [line.split()[1:3] for line in table.splitlines() if line.startswith("x ")] == [["21", "21"]]
        assert any(line.startswith("y ") and "NameError" in line and line.rstrip().endswith("42") for line in table.splitlines())
    finally:
        server.stdin.close()
        server.wait(20)
