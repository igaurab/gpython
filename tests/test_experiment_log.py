"""The experiment log (explog.py): what agents ran and changed, kept per notebook; :experiments shows it."""

import asyncio
import base64
import io
import json
import os
import stat
import time

from textual.widgets import OptionList

from gpython import config, explog, mcpserver, notebook, notebooktools
from gpython.app import GPython
from gpython.expview import ExperimentsView
from gpython.notebook import CellSpec
from gpython.textview import TextView
from test_agent_tools import PNG
from test_notebooktools import text_of, ui

CELLS = [
    CellSpec("rate = 1\nprint('accuracy =', rate / 2)"),
    CellSpec("total = rate + 1\ntotal"),
    CellSpec("# Notes", kind="markdown"),
]
CLAUDE = {"client": "claude-code"}
DAY = 24 * 3600


def entry_at(when: float, text: str = "", who: str = "claude-code") -> dict:
    cell = {"cell": "c1", "id": "c1", "kind": "code", "source": "x = 1", "status": "ok", "seconds": 0.5, "output": text}
    return {"id": 0, "time": when, "session": "other", "who": who, "tool": "cells_run", "args": {"cells": "1"}, "status": "ok", "seconds": 0.6, "cells": [cell]}


def stored(app) -> list[dict]:
    return explog.read(explog.folder_of(app.pane.path))


def test_a_row_says_when_who_what_and_the_first_line_of_the_output():
    entry = entry_at(time.time(), "accuracy = 0.86\nmore")
    row = explog.row_text(entry)
    assert row.endswith("claude-code  ran c1  ✓ 0.5s  accuracy = 0.86") and row[2] == ":"
    assert explog.row_text(entry_at(time.time() - 3 * DAY))[2] == "-"
    failed = entry_at(time.time(), "Traceback (most recent call last)\nZeroDivisionError: division by zero")
    failed["status"] = failed["cells"][0]["status"] = "error"
    assert "✗" in explog.row_text(failed) and explog.row_text(failed).endswith("ZeroDivisionError: division by zero")
    edit = {**entry, "tool": "cell_edit", "cells": [{"cell": "c2", "id": "c2", "source": "b = 2", "before": "b = 1"}]}
    assert "edited c2" in explog.row_text(edit)
    text = explog.entry_text(edit)
    assert "-b = 1" in text and "+b = 2" in text and "== c2 [code] edited" in text
    assert len(explog.row_text(entry_at(time.time(), "x" * 500), width=80)) == 80


def test_an_entry_is_capped_and_a_password_is_not_kept():
    huge = entry_at(time.time(), "o" * 150_000)
    huge["cells"][0]["source"] = "s" * 150_000
    assert explog._bytes(huge) > explog.ENTRY_CAP
    small = explog.fitted(huge)
    assert explog._bytes(small) <= explog.ENTRY_CAP and "left out" in small["cells"][0]["output"] and huge["cells"][0]["output"] == "o" * 150_000
    many = entry_at(time.time())
    many["cells"] = [dict(many["cells"][0]) for _ in range(20_000)]
    fewer = explog.fitted(many)
    assert explog._bytes(fewer) <= explog.ENTRY_CAP and fewer["cells_left_out"] == 20_000 - len(fewer["cells"]) > 0 and fewer["cells"]
    assert explog._arguments("input_reply", {"text": "hunter2"}, secret=True) == {"text": "(a password, not kept)"}
    assert explog._arguments("input_reply", {"text": "yes"}, secret=False) == {"text": "yes"}
    assert len(explog._arguments("cell_edit", {"cell": 1, "source": "x" * 5000}, False)["source"]) < 400
    assert "code" not in explog._arguments("python_eval", {"code": "1 + 1", "timeout": 5}, False)


def test_old_entries_and_their_pictures_are_pruned_and_the_folder_is_capped(tmp_path):
    now = time.time()
    log = explog.Log(tmp_path / "nb.py")
    png = base64.b64decode(PNG)
    old = log.append(entry_at(now - 40 * DAY, "old"), [(0, png)])
    new = log.append(entry_at(now - DAY, "new"), [(0, png)])
    folder = log.folder
    assert old["cells"][0]["images"] == ["1-1.png"] and (folder / "1-1.png").read_bytes() == png and (folder / "2-1.png").is_file()
    assert stat.S_IMODE((folder / explog.LOG).stat().st_mode) == 0o600 and stat.S_IMODE((folder / "1-1.png").stat().st_mode) == 0o600
    assert explog.prune(now) == 0
    assert explog.prune(now + 2 * DAY) == 1
    assert [entry["id"] for entry in log.entries()] == [new["id"]] and not (folder / "1-1.png").exists() and (folder / "2-1.png").is_file()
    assert log.append(entry_at(now, "next"))["id"] == 3
    for _ in range(20):
        log.append(entry_at(now, "x" * 1000))
    before = len(log.entries())
    removed = explog.trim(folder, now, cap=8000)
    kept = log.entries()
    assert removed > 0 and len(kept) == before - removed and explog._folder_size(folder) <= 8000
    assert kept[-1]["id"] == 23 and not (folder / "2-1.png").exists()
    assert log.clear() == len(kept) and log.entries() == [] and not (folder / explog.LOG).exists()
    assert log.append(entry_at(now))["id"] == 1
    gone = explog.Log(tmp_path / "gone.py")
    gone.append(entry_at(now - 40 * DAY))
    assert explog.prune(now + 4 * DAY) == 1 and not gone.folder.exists()


def test_runs_edits_and_evals_are_logged_with_source_and_output(tmp_path):
    async def test(app, pilot, tools):
        ran = await tools.call("cells_run", {"cells": "1"}, CLAUDE)
        assert "accuracy = 0.5" in text_of(ran)
        await tools.call("cell_edit", {"cell": 1, "old": "rate = 1", "new": "rate = 4"}, CLAUDE)
        await tools.call("python_eval", {"code": "rate * 100"}, {"client": "codex"})
        await tools.call("cells_read", {})
        await tools.call("variables", {})
        failed = await tools.call("cell_insert", {"source": "1 / 0", "run": True})
        assert "ZeroDivisionError" in text_of(failed)
        await tools.call("cell_delete", {"cell": 4})
        await tools.call("cells_run", {"cells": "nine"})
        run, edit, evaluated, added, removed, wrong = stored(app)
        assert [entry["id"] for entry in stored(app)] == [1, 2, 3, 4, 5, 6]
        assert (run["who"], run["tool"], run["args"], run["status"]) == ("claude-code", "cells_run", {"cells": "1"}, "ok")
        cell = run["cells"][0]
        assert (cell["cell"], cell["id"], cell["status"]) == ("c1", app.pane.states[0].cid, "ok")
        assert cell["source"] == CELLS[0].source and cell["output"] == "accuracy = 0.5" and cell["seconds"] >= 0 and run["session"] == explog.SESSION
        assert "answer" not in run and abs(run["time"] - time.time()) < 60
        assert edit["tool"] == "cell_edit" and edit["cells"] == [{"cell": "c1", "id": cell["id"], "kind": "code", "source": "rate = 4\nprint('accuracy =', rate / 2)", "before": CELLS[0].source}]
        assert (evaluated["who"], evaluated["code"], evaluated["answer"], evaluated["cells"]) == ("codex", "rate * 100", "100", [])
        assert "code" not in evaluated["args"]
        assert added["who"] == "agent" and added["status"] == "error" and added["cells"][0]["added"] and added["cells"][0]["status"] == "error"
        assert "ZeroDivisionError" in added["cells"][0]["output"] and added["cells"][0]["cell"] == "c4"
        assert removed["cells"] == [{"cell": "c4", "id": added["cells"][0]["id"], "kind": "code", "source": "1 / 0", "removed": True}]
        assert wrong["status"] == "error" and "cell numbers" in wrong["answer"] and wrong["cells"] == []

    ui(tmp_path, test, cells=CELLS)


def test_five_runs_of_one_cell_are_five_entries_and_the_tool_lists_them(tmp_path):
    async def test(app, pilot, tools):
        for rate in range(1, 6):
            await tools.call("cell_edit", {"cell": 1, "old": f"rate = {rate}", "new": f"rate = {rate + 1}"}, CLAUDE)
            await tools.call("cells_run", {"cells": "1"}, CLAUDE)
        await tools.call("cells_run", {"cells": "2"}, CLAUDE)
        runs = [entry for entry in stored(app) if entry["tool"] == "cells_run" and entry["cells"][0]["cell"] == "c1"]
        assert [entry["cells"][0]["output"] for entry in runs] == [f"accuracy = {rate / 2}" for rate in range(2, 7)]
        assert [entry["cells"][0]["source"].splitlines()[0] for entry in runs] == [f"rate = {rate}" for rate in range(2, 7)]
        listing = text_of(await tools.call("experiments", {"action": "list"}, CLAUDE))
        assert listing.startswith("11 of 11 entries") and "claude-code  ran c1  ✓" in listing and "accuracy = 3.0" in listing and "#11 " in listing
        of_c2 = text_of(await tools.call("experiments", {"action": "list", "cell": "2"}))
        assert of_c2.startswith("1 of 1 entries of c2") and "ran c2" in of_c2 and "ran c1" not in of_c2
        last_two = text_of(await tools.call("experiments", {"action": "list", "cell": "c1", "limit": 2})).splitlines()
        assert last_two[0].startswith("2 of 10 entries of c1") and len(last_two) == 3 and "accuracy = 3.0" in last_two[2]
        shown = text_of(await tools.call("experiments", {"action": "show", "id": 3}))
        assert shown.startswith("#3 ") and "-rate = 2" in shown and "+rate = 3" in shown
        second_run = text_of(await tools.call("experiments", {"action": "show", "id": 4}))
        assert "== c1 [code] ran: ok" in second_run and "rate = 3" in second_run and "-- output\naccuracy = 1.5" in second_run
        assert (await tools.call("experiments", {"action": "show", "id": 99}))["isError"]
        assert (await tools.call("experiments", {"action": "list", "cell": "9"}))["isError"]
        noted = await tools.call("experiments", {"action": "note", "text": "rate 6 is the best: accuracy 3.0\nkept it"}, CLAUDE)
        assert "#12" in text_of(noted)
        note = stored(app)[-1]
        assert (note["tool"], note["who"], note["status"], note["text"]) == ("note", "claude-code", "note", "rate 6 is the best: accuracy 3.0\nkept it")
        assert "note  ✎  rate 6 is the best: accuracy 3.0" in text_of(await tools.call("experiments", {"action": "list"}))
        assert (await tools.call("experiments", {"action": "note"}))["isError"] and len(stored(app)) == 12
        cleared = text_of(await tools.call("experiments", {"action": "clear"}, CLAUDE))
        assert "12 entries removed" in cleared
        left = stored(app)
        assert [(entry["id"], entry["tool"], entry["args"]) for entry in left] == [(1, "experiments", {"action": "clear"})]
        assert "cleared the experiment log" in explog.row_text(left[0])

    ui(tmp_path, test, cells=CELLS)


def test_a_picture_is_saved_beside_the_log_and_comes_back_with_show(tmp_path):
    plot = CellSpec(f"import base64\nfrom IPython.display import Image, display\ndisplay(Image(data=base64.b64decode('{PNG}'), format='png'))\nprint('drawn')")

    async def test(app, pilot, tools):
        await tools.call("cells_run", {"cells": "1"}, CLAUDE)
        entry = stored(app)[0]
        assert entry["cells"][0]["images"] == ["1-1.png"] and "drawn" in entry["cells"][0]["output"]
        assert (explog.folder_of(app.pane.path) / "1-1.png").read_bytes() == base64.b64decode(PNG)
        shown = await tools.call("experiments", {"action": "show", "id": 1})
        assert "-- pictures: 1-1.png" in text_of(shown)
        assert [block["data"] for block in shown["content"] if block["type"] == "image"] == [PNG]

    ui(tmp_path, test, cells=[plot])


def test_experiments_opens_a_timeline_and_restores_a_version(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cells_run", {"cells": "1"}, CLAUDE)
        await tools.call("cell_edit", {"cell": 1, "old": "rate = 1", "new": "rate = 8"}, CLAUDE)
        await tools.call("cells_run", {"cells": "1,2"}, CLAUDE)
        await tools.call("experiments", {"action": "note", "text": "eight is better"}, CLAUDE)
        await pilot.press(":", *"exp", "enter")
        await pilot.pause(0.2)
        view = app.screen
        assert isinstance(view, ExperimentsView)
        options = view.query_one(OptionList)
        assert options.option_count == 4 and options.highlighted == 3
        rows = [str(options.get_option_at_index(n).prompt) for n in range(4)]
        assert "ran c1  ✓" in rows[0] and rows[0].endswith("accuracy = 0.5") and "edited c1" in rows[1] and "ran c1, c2" in rows[2]
        assert rows[3].endswith("note  ✎  eight is better") and "bold" in str(options.get_option_at_index(3).prompt.style)
        await pilot.press("k", "enter")
        await pilot.pause(0.2)
        assert isinstance(app.screen, TextView) and "accuracy = 4.0" in str(app.screen.body) and "== c2 [code] ran: ok" in str(app.screen.body)
        await pilot.press("q")
        await pilot.pause()
        await pilot.press("f")
        await pilot.pause()
        assert options.option_count == 3 and "Experiments of c1" in str(view.query_one("#experiments-title").render())
        await pilot.press("f", "g")
        await pilot.pause()
        assert options.option_count == 4 and options.highlighted == 0
        await pilot.press("r")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, ExperimentsView) and pane.states[0].source == CELLS[0].source
        await pane.undo()
        await pilot.pause()
        assert pane.states[0].source.startswith("rate = 8")
        await app._ex_experiments("c2")
        await pilot.pause(0.2)
        assert app.screen.query_one(OptionList).option_count == 1
        await pilot.press("escape")
        await app._ex_experiments("1")
        await pilot.pause(0.2)
        await pilot.press("k", "R")
        await pilot.pause(0.2)
        assert pane.states[0].source == CELLS[0].source and len(stored(app)) == 4
        await app._ex_experiments("clear")
        assert stored(app) == []
        await app._ex_experiments("")
        await pilot.pause()
        assert not isinstance(app.screen, ExperimentsView)

    ui(tmp_path, test, cells=CELLS)


def test_the_agents_name_travels_from_initialize_to_the_log(tmp_path, monkeypatch):
    async def test(app, pilot, tools):
        link = await app.agent_link()
        monkeypatch.setenv("GPYTHON_AGENT_LINK", link.address)
        out = io.StringIO()
        server = mcpserver.Server(out)
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "claude-code", "version": "2"}}})
        answer = await asyncio.to_thread(server.link.call, "cell_edit", {"cell": 1, "source": "rate = 3"})
        assert not answer["isError"]
        entry = stored(app)[0]
        assert entry["who"] == "claude-code" and entry["cells"][0]["before"] == CELLS[0].source
        assert "leave a short summary with experiments" in json.loads(out.getvalue())["result"]["instructions"]

    ui(tmp_path, test, cells=CELLS, kernel=False)


def test_an_untitled_notebook_logs_in_memory_and_the_log_can_be_turned_off(tmp_path):
    async def main():
        app = GPython(None)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.loaded.wait()
            await pilot.pause()
            tools = notebooktools.NotebookTools(app)
            await tools.call("cell_insert", {"source": "a = 1"}, CLAUDE)
            log = explog.log_of(app.pane)
            assert log.folder is None and [entry["tool"] for entry in log.entries()] == ["cell_insert"]
            assert not explog.root().exists()
            assert "added" in text_of(await tools.call("experiments", {"action": "list"}))
            app.pane.path = tmp_path / "named.py"
            await tools.call("cell_insert", {"source": "b = 2"}, CLAUDE)
            kept = explog.read(explog.folder_of(tmp_path / "named.py"))
            assert [(entry["id"], entry["cells"][0]["source"]) for entry in kept] == [(1, "a = 1"), (2, "b = 2")]
            config.save({"agent.log": "off"})
            await tools.call("cell_insert", {"source": "c = 3"}, CLAUDE)
            assert "was not kept" in text_of(await tools.call("experiments", {"action": "note", "text": "done"}))
            assert len(explog.read(explog.folder_of(tmp_path / "named.py"))) == 2

    asyncio.run(asyncio.wait_for(main(), 60))


def test_a_log_that_cannot_be_written_does_not_fail_the_tool(tmp_path, monkeypatch):
    async def test(app, pilot, tools):
        blocked = tmp_path / "blocked"
        blocked.write_text("a file where the folder should be")
        monkeypatch.setenv("GPYTHON_HOME", str(blocked))
        answer = await tools.call("cell_edit", {"cell": 1, "source": "rate = 2"}, CLAUDE)
        assert not answer["isError"] and app.pane.states[0].source == "rate = 2"
        assert not os.path.isdir(blocked)

    ui(tmp_path, test, cells=CELLS, kernel=False)
