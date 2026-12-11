"""Checkpoints (checkpoints.py): the state up to a cell is kept on disk and comes back with :restore."""

import asyncio

from gpython import checkpoints, notebook, notebooktools
from gpython.app import GPython
from gpython.notebook import CellSpec
from gpython.pane import needs_run

CELLS = [
    CellSpec("nums = [1, 3, 5]\nalso = nums\nprint('made', len(nums))"),
    CellSpec("def double(x):\n    return 2 * x\n\ntotal = double(sum(nums))\ntotal"),
    CellSpec("# Notes", kind="markdown"),
    CellSpec("later = total + 1\nprint(later)"),
]


def ui(tmp_path, *tests, cells=CELLS):
    """Open the notebook once per test in `tests`, in turn: each is a new gpython on the same file."""
    path = tmp_path / "nb.ipynb"
    notebook.save(path, cells)

    async def session(test):
        app = GPython(path)
        async with app.run_test(size=(140, 45)) as pilot:
            await app.loaded.wait()
            await asyncio.wait_for(app.kernel.ready.wait(), 60)
            await pilot.pause()
            await test(app, pilot)

    async def main():
        for test in tests:
            await session(test)

    asyncio.run(asyncio.wait_for(main(), 200))


async def value(app, code: str) -> str:
    printed = []
    await app.pane.kernel.execute(f"print(({code}))", lambda kind, content: printed.append(content.get("text", "")) if kind == "stream" else None, store_history=False)
    return "".join(printed).strip()


async def run_all(app) -> None:
    await app.pane.run_cells([s.cid for s in app.pane.states if s.kind == "code"])


def test_a_checkpoint_brings_variables_and_outputs_back_after_a_restart(tmp_path):
    async def test(app, pilot):
        pane = app.pane
        c1, c2, _, c4 = pane.states
        await run_all(app)
        message = await checkpoints.act(pane, "save", "2")
        assert "Checkpoint at c2" in message and "saved" in message
        assert c2.checkpoint is not None and c1.checkpoint is None
        await pilot.pause()
        assert checkpoints.MARK in pane.widget_of(c2).header_text
        assert checkpoints.MARK not in pane.widget_of(c1).header_text
        await pane.kernel.execute("nums.append(99)\ntotal = -1", store_history=False)
        message = await checkpoints.act(pane, "restore", "2")
        assert "Restored the checkpoint at c2" in message
        assert await value(app, "nums, total, double(4)") == "([1, 3, 5], 18, 8)"
        assert await value(app, "also is nums") == "True"
        assert await value(app, "'later' in globals()") == "False"
        assert not needs_run(c1) and not needs_run(c2) and needs_run(c4)
        assert c1.status == "ok" and c2.status == "ok" and c4.status == "stale"
        assert "made 3" in c1.output_text and "18" in c2.output_text and "19" in c4.output_text
        assert {"nums", "total", "double"} <= set(pane._values)
        await pane.run_cells([c4.cid])
        assert c4.status == "ok" and await value(app, "later") == "19"

    ui(tmp_path, test)


def test_a_checkpoint_is_still_there_when_the_notebook_is_opened_again(tmp_path):
    async def first(app, pilot):
        await run_all(app)
        await checkpoints.act(app.pane, "save", "2")
        app.pane.write_file()

    async def second(app, pilot):
        pane = app.pane
        for _ in range(50):
            if pane.states[1].checkpoint is not None:
                break
            await pilot.pause(0.05)
        c1, c2, _, c4 = pane.states
        assert c2.checkpoint is not None and "c2" in checkpoints.listing(pane)
        assert await value(app, "'nums' in globals()") == "False"
        await checkpoints.act(pane, "restore")
        assert await value(app, "nums, total") == "([1, 3, 5], 18)"
        assert not needs_run(c1) and not needs_run(c2) and needs_run(c4)

    ui(tmp_path, first, second)


def test_a_value_that_cannot_be_written_is_left_out_and_its_cell_runs_again(tmp_path):
    cells = [
        CellSpec("base = 10"),
        CellSpec("stream = (n * base for n in range(3))\nprint('made stream')"),
        CellSpec("kept = base + 1"),
    ]

    async def test(app, pilot):
        pane = app.pane
        c1, c2, c3 = pane.states
        await run_all(app)
        message = await checkpoints.act(pane, "save", "3")
        assert "not saved: stream" in message and "runs c2 again" in message
        assert set(c3.checkpoint.skipped) == {"stream"} and set(c3.checkpoint.saved) == {"base", "kept"}
        count = c2.exec_count
        message = await checkpoints.act(pane, "restore", "3")
        assert "Ran c2 again for stream" in message
        assert await value(app, "list(stream), kept") == "([0, 10, 20], 11)"
        assert c2.exec_count > count and c2.status == "ok"
        assert not needs_run(c1) and not needs_run(c3) and c3.status == "ok"

    ui(tmp_path, test, cells=cells)


def test_a_cell_changed_since_the_checkpoint_stays_out_of_date(tmp_path):
    async def test(app, pilot):
        pane = app.pane
        c1, c2, _, _ = pane.states
        await run_all(app)
        await checkpoints.act(pane, "save", "2")
        c1.replace_source("nums = [2]\nalso = nums")
        pane.source_changed()
        await pilot.pause()
        message = await checkpoints.act(pane, "restore", "2")
        assert "c1 changed since the checkpoint" in message
        assert needs_run(c1) and c2.ran_source == c2.source
        assert await value(app, "nums") == "[1, 3, 5]"

    ui(tmp_path, test)


def test_the_mark_follows_its_cell_and_refusals_say_why(tmp_path):
    async def test(app, pilot):
        pane = app.pane
        tools = notebooktools.NotebookTools(app)
        c2 = pane.states[1]
        refused = await tools.call("checkpoint", {"action": "save", "cell": "2"})
        assert refused["isError"] and "Run c1, c2 first" in refused["content"][0]["text"]
        await run_all(app)
        made = await tools.call("checkpoint", {"action": "save", "cell": 2})
        assert not made["isError"] and "Checkpoint at c2" in made["content"][0]["text"]
        await tools.call("cell_insert", {"source": "# first", "kind": "markdown", "after": 0})
        assert pane.states[2] is c2 and c2.label == "c3" and c2.checkpoint is not None
        listed = await tools.call("checkpoint", {"action": "list"})
        assert listed["content"][0]["text"].startswith("c3 ")
        nothing = await tools.call("checkpoint", {"action": "restore", "cell": "1"})
        assert nothing["isError"] and "no checkpoint" in nothing["content"][0]["text"]
        restored = await tools.call("checkpoint", {"action": "restore"})
        assert not restored["isError"] and await value(app, "total") == "18"
        gone = await tools.call("checkpoint", {"action": "delete", "cell": "3"})
        assert "Removed" in gone["content"][0]["text"] and c2.checkpoint is None
        assert checkpoints.read_all(pane.path) == []

    ui(tmp_path, test)


def test_ex_commands_make_list_and_restore(tmp_path):
    async def test(app, pilot):
        pane = app.pane
        await run_all(app)
        pane.select(pane.widget_of(pane.states[1]), "cell")
        await pilot.pause()
        await app._run_ex("checkpoint")
        for _ in range(100):
            if pane.states[1].checkpoint is not None:
                break
            await pilot.pause(0.05)
        assert pane.states[1].checkpoint is not None
        await pane.kernel.execute("total = 0", store_history=False)
        await app._run_ex("restore")
        for _ in range(200):
            if await value(app, "globals().get('total')") == "18":
                break
            await pilot.pause(0.05)
        assert await value(app, "total") == "18"
        await app._run_ex("checkpoint delete all")
        for _ in range(100):
            if pane.states[1].checkpoint is None:
                break
            await pilot.pause(0.05)
        assert pane.states[1].checkpoint is None

    ui(tmp_path, test)


def test_a_stored_checkpoint_finds_its_cell_by_text_then_by_place():
    record = checkpoints.Checkpoint("k", 0.0, 1, [], {}, [{"source": "a"}, {"source": "b"}])
    assert checkpoints.place_of(record, ["a", "b", "c"]) == 1
    assert checkpoints.place_of(record, ["new", "a", "b", "b"]) == 2
    assert checkpoints.place_of(record, ["a", "changed"]) == 1
    assert checkpoints.place_of(record, ["a"]) is None
    assert checkpoints.size_text(10) == "10 B" and checkpoints.size_text(2048) == "2.0 KB"
