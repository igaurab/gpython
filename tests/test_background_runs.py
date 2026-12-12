"""Runs an agent follows: cells_run with background, run_status, run_wait (bgruns.py)."""

import asyncio

from gpython.notebook import CellSpec
from test_notebooktools import text_of, ui

LOOP = "import time\nfor step in range(8):\n    print('step', step, flush=True)\n    time.sleep(0.25)\nprint('trained')"
CELLS = [
    CellSpec("base = 10\nprint('base ready')"),
    CellSpec(LOOP),
    CellSpec("after = base + 1\nprint('after', after)"),
    CellSpec("print(1 / 0)"),
    CellSpec("never = base"),
]


def test_a_background_run_answers_at_once_and_is_followed_by_its_new_output(tmp_path):
    async def test(app, pilot, tools):
        none = await tools.call("run_status", {})
        assert none["isError"] and "No run was started" in text_of(none) and "cells_run" in text_of(none)
        assert (await tools.call("run_wait", {}))["isError"]
        loop = asyncio.get_running_loop()
        began = loop.time()
        started = await tools.call("cells_run", {"cells": "2-3", "background": True})
        assert not started["isError"], text_of(started)
        assert loop.time() - began < 1.0
        assert "Started run r1: c1, c2, c3" in text_of(started) and "run_wait" in text_of(started)

        first = text_of(await asyncio.wait_for(tools.call("run_wait", {"until": "output"}), 60))
        assert first.startswith("run r1 in nb.ipynb: running") and "-- new output of c" in first
        seen = first
        rounds = 0
        while rounds < 40:
            status = text_of(await tools.call("run_status", {"run": "r1"}))
            assert status.startswith("run r1 in nb.ipynb:")
            if "running: c2" in status and "step" in seen:
                assert "queued: c3" in status and "ok: c1" in status and "-- c2 output, the last" in status
            more = text_of(await asyncio.wait_for(tools.call("run_wait", {"until": "output", "timeout": 20}), 60))
            rounds += 1
            seen += "\n" + more
            if more.startswith("run r1 in nb.ipynb: ended"):
                break
        for word in ("base ready", *[f"step {n}" for n in range(8)], "trained", "after 11"):
            assert seen.count(word + "\n") + seen.endswith(word) == 1, word
        assert rounds >= 2
        done = text_of(await tools.call("run_wait", {}))
        assert done.startswith("run r1 in nb.ipynb: ended, took ") and "ok: c1 " in done and "c3 " in done
        assert "-- no new output since the last run_wait" in done
        status = text_of(await tools.call("run_status", {"run": 1}))
        assert "ended" in status and "-- c2 output" not in status

    ui(tmp_path, test, cells=CELLS)


def test_a_run_that_fails_asks_or_takes_long_says_so(tmp_path):
    cells = [CellSpec("import time\nprint('one')\ntime.sleep(1.5)\nprint('two')"), CellSpec("print(1 / 0)"), CellSpec("name = input('Who? ')\nprint('hello', name)")]

    async def test(app, pilot, tools):
        slow = text_of(await asyncio.wait_for(tools.call("cells_run", {"cells": "1", "timeout": 0.3}), 60))
        assert "Still running after 0.3 s" in slow and "This is run r1: run_wait" in slow
        waited = text_of(await asyncio.wait_for(tools.call("run_wait", {"timeout": 0.2}), 60))
        assert "run r1 in nb.ipynb: running" in waited and "Waited 0.2 s; the run goes on" in waited and "one" in waited
        ended = text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))
        assert "run r1 in nb.ipynb: ended" in ended and "-- new output of c1\ntwo" in ended and "one" not in ended.split("-- new output")[1]

        text_of(await tools.call("cells_run", {"cells": "2", "background": True}))
        failed = text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))
        assert failed.startswith("run r2 in nb.ipynb: failed") and "failed: c2" in failed and "ZeroDivisionError" in failed
        assert "run r1" in text_of(await tools.call("run_status", {"run": "r1"}))

        await tools.call("cells_run", {"cells": "3", "background": True})
        asks = text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))
        assert asks.startswith("run r3 in nb.ipynb: waiting for input") and "the prompt is 'Who? '" in asks and "input_reply" in asks
        assert "waiting for input" in text_of(await tools.call("run_status", {}))
        blocked = await tools.call("cells_run", {"cells": "1", "background": True})
        assert blocked["isError"] and "waits for input" in text_of(blocked)
        await asyncio.wait_for(tools.call("input_reply", {"text": "Ada"}), 60)
        over = text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))
        assert over.startswith("run r3 in nb.ipynb: ended") and "hello Ada" in over

        unknown = await tools.call("run_status", {"run": "r9"})
        assert unknown["isError"] and "No run r9" in text_of(unknown) and "r1, r2, r3" in text_of(unknown)
        assert '`until` must be "end" or "output"' in text_of(await tools.call("run_wait", {"until": "soon"}))

    ui(tmp_path, test, cells=cells)


def test_a_run_paused_by_the_debugger_shows_in_its_status(tmp_path):
    cells = [CellSpec("ready = 1\nbreakpoint()\nafter = 2")]

    async def test(app, pilot, tools):
        await tools.call("cells_run", {"cells": "1", "background": True})
        paused = text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))
        assert paused.startswith("run r1 in nb.ipynb: paused in the debugger") and "use debug with action" in paused
        assert "paused in the debugger" in text_of(await tools.call("run_status", {}))
        await asyncio.wait_for(tools.call("debug", {"action": "continue"}), 60)
        assert "run r1 in nb.ipynb: ended" in text_of(await asyncio.wait_for(tools.call("run_wait", {}), 60))

    ui(tmp_path, test, cells=cells)


def test_only_the_newest_runs_of_a_notebook_are_kept(tmp_path):
    from gpython import bgruns

    async def test(app, pilot, tools):
        for _ in range(bgruns.RUNS_PER_NOTEBOOK + 3):
            await asyncio.wait_for(tools.call("cells_run", {"cells": "1"}), 60)
        book = tools._run_book()
        assert len(book.runs) == bgruns.RUNS_PER_NOTEBOOK and book.runs[-1].id == f"r{bgruns.RUNS_PER_NOTEBOOK + 3}"
        assert (await tools.call("run_status", {"run": "r1"}))["isError"]
        newest = text_of(await tools.call("run_status", {}))
        assert newest.startswith(f"run r{bgruns.RUNS_PER_NOTEBOOK + 3} in nb.ipynb: ended") and "ok: c1" in newest

    ui(tmp_path, test, cells=[CellSpec("x = 1")])
