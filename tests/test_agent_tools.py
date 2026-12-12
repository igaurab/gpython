"""The agent tools over what gpython already has: graph, input_reply, undo, redo, changes, cell_output."""

import asyncio

import pytest

from gpython import agenttools, graph
from gpython.agenttools import CellText
from gpython.notebook import CellSpec
from test_notebooktools import CELLS, text_of, ui

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def test_the_graph_in_words_names_owners_and_what_follows():
    cells = {"a": "nums = [1, 2]", "b": "total = sum(nums)", "m": "nums.append(total)\nmissing", "d": "print(total * 2)"}
    found = graph.build({cid: source for cid, source in cells.items()})
    labels = {"a": "c1", "b": "c2", "note": "c3", "m": "c4", "d": "c5"}
    text = agenttools.graph_text(found, labels, ["a", "note", "m"])
    assert "c1: defines nums | uses - | mutates -" in text
    assert "  used by: c2, c4; through them: c5" in text
    assert "c3: markdown, no code" in text
    assert "c4: defines - | uses missing (no cell defines it), nums (c1), total (c2) | mutates nums" in text
    assert "  depends on: c1, c2" in text


def test_changes_between_two_snapshots():
    before = [CellText("a", "code", "x = 1\ny = 2"), CellText("b", "code", "gone = 1"), CellText("c", "code", "z = 3"), CellText("d", "markdown", "words")]
    assert agenttools.changes_text(before, list(before)) == ""
    after = [CellText("c", "code", "z = 3"), CellText("a", "code", "x = 1\ny = 5"), CellText("n", "code", "new = 1"), CellText("d", "code", "words")]
    text = agenttools.changes_text(before, after)
    assert "added c3 [code]:\n    new = 1" in text
    assert "removed a code cell (it was c2):\n    gone = 1" in text
    assert "edited c2:" in text and "-y = 2" in text and "+y = 5" in text
    assert "c4 is code now (it was markdown)" in text
    assert "moved:" in text
    put_back = [CellText("a2", "code", "x = 1\ny = 2"), *before[1:]]
    assert agenttools.changes_text(before, put_back) == ""


def test_output_by_lines_and_by_search():
    text = "\n".join(f"row {n}" for n in range(1, 201))
    page = agenttools.output_page(text, 5, 7)
    assert page == "lines 5-7 of 200\n5: row 5\n6: row 6\n7: row 7"
    long = "\n".join("x" * 100 for _ in range(400))
    first = agenttools.output_page(long, 1, None).splitlines()
    assert "the next page starts at start_line" in first[0] and len(first) < 200
    found = agenttools.output_search(text, "ROW 15")
    assert found.startswith("11 of 200 lines contain 'ROW 15'") and "15: row 15" in found and "14: row 14" in found and "--" in found
    assert "No line" in agenttools.output_search(text, "nothing")
    assert "more characters in this line" in agenttools.output_page("y" * 5000, 1, None)


def test_the_graph_tool_uses_cell_labels(tmp_path):
    async def test(app, pilot, tools):
        text = text_of(await tools.call("graph", {}))
        assert "c1: defines nums" in text and "used by: c2, c4" in text
        assert "c2: defines total | uses nums (c1)" in text and "c3: markdown" in text
        one = text_of(await tools.call("graph", {"cells": "2"}))
        assert one.startswith("c2:") and "c4" not in one
        refused = await tools.call("graph", {"cells": "9"})
        assert refused["isError"] and "c1 to c4" in text_of(refused)

    ui(tmp_path, test, kernel=False)


def test_undo_and_redo_say_what_they_changed(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        nothing = await tools.call("undo", {})
        assert nothing["isError"] and "Nothing to undo" in text_of(nothing)
        assert (await tools.call("redo", {}))["isError"]
        assert (await tools.call("undo", {"steps": 0}))["isError"]
        await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"})
        await tools.call("cell_insert", {"after": 4, "source": "extra = 1"})
        await pilot.pause()
        focused = app.focused
        one = text_of(await tools.call("undo", {}))
        await pilot.pause()
        assert "Took back 1 change" in one and "removed a code cell (it was c5)" in one and len(pane.states) == 4
        two = text_of(await tools.call("undo", {"steps": 5}))
        await pilot.pause()
        assert "edited c2" in two and "+total = sum(nums)" in two and "Nothing more to undo" in two
        assert pane.states[1].source == CELLS[1].source
        again = text_of(await tools.call("redo", {"steps": 2}))
        await pilot.pause()
        assert "Did again 2 changes" in again and "+total = max(nums)" in again and "added c5" in again
        assert pane.states[1].source == "total = max(nums)\ntotal" and pane.states[4].source == "extra = 1"
        assert app.focused is focused

    ui(tmp_path, test, kernel=False)


def test_changes_since_the_first_call_and_since_a_reset(tmp_path):
    async def test(app, pilot, tools):
        assert "Nothing changed" in text_of(await tools.call("changes", {}))
        await tools.call("cell_edit", {"cell": 1, "source": "nums = [2, 4]"})
        await tools.call("cell_insert", {"after": 0, "source": "import math"})
        await tools.call("cell_delete", {"cell": 4})
        await pilot.pause()
        text = text_of(await tools.call("changes", {}))
        assert "Changes since the mark" in text and "added c1 [code]:\n    import math" in text
        assert "removed a markdown cell (it was c3)" in text
        assert "edited c2:" in text and "-nums = [1, 3, 5]" in text and "+nums = [2, 4]" in text
        assert "mark is set" in text_of(await tools.call("changes", {"reset": True}))
        assert "Nothing changed" in text_of(await tools.call("changes", {}))
        await tools.call("undo", {})
        await pilot.pause()
        assert "added c4 [markdown]" in text_of(await tools.call("changes", {}))

    ui(tmp_path, test, kernel=False)


def test_a_cell_that_asks_for_input_answers_at_once_and_takes_a_reply(tmp_path):
    cells = [CellSpec("name = input('Who? ')\nage = input('Age? ')\nprint('hello', name, age)"), CellSpec("x = 1")]

    async def test(app, pilot, tools):
        none = await tools.call("input_reply", {"text": "x"})
        assert none["isError"] and "No cell waits for input" in text_of(none)
        asked = text_of(await asyncio.wait_for(tools.call("cells_run", {"cells": "1"}), 30))
        assert "c1 waits for input" in asked and "== c1 [code] waiting for input" in asked
        assert "the prompt is 'Who? '" in asked and "input_reply" in asked
        read = text_of(await tools.call("cells_read", {"cells": "1"}))
        assert "waiting for input" in read and "'Who? '" in read
        assert (await tools.call("input_reply", {}))["isError"]
        second = text_of(await asyncio.wait_for(tools.call("input_reply", {"text": "Ada"}), 30))
        assert "Sent the answer to c1" in second and "the prompt is 'Age? '" in second
        done = text_of(await asyncio.wait_for(tools.call("input_reply", {"text": "36"}), 30))
        assert "== c1 [code] ok" in done and "hello Ada 36" in done and "waits" not in done
        assert app.pane._input_screen is None

    ui(tmp_path, test, cells=cells)


def test_one_cells_output_by_lines_search_and_picture(tmp_path):
    code = (
        "from IPython.display import Image, display\nimport base64\n"
        "for n in range(1, 1501):\n    print('row', n)\n"
        f"for _ in range(6):\n    display(Image(data=base64.b64decode('{PNG}'), format='png'))"
    )

    async def test(app, pilot, tools):
        answer = await tools.call("cells_run", {"cells": "1"})
        text = text_of(answer)
        assert "characters left out" in text and "the whole output is 1501 lines" in text and "cell_output with cell 1" in text
        assert len([b for b in answer["content"] if b["type"] == "image"]) == 4
        assert "2 more pictures not sent (in c1): cell_output" in text
        page = text_of(await tools.call("cell_output", {"cell": 1, "start_line": 700, "end_line": 702}))
        assert page == "c1 output: lines 700-702 of 1501\n700: row 700\n701: row 701\n702: row 702"
        first = text_of(await tools.call("cell_output", {"cell": 1}))
        assert first.startswith("c1 output: lines 1-") and "the next page starts at start_line" in first
        found = text_of(await tools.call("cell_output", {"cell": 1, "search": "row 1499"}))
        assert "1 of 1501 lines contain" in found and "1499: row 1499" in found and "1500: row 1500" in found
        picture = await tools.call("cell_output", {"cell": 1, "image": 6})
        assert picture["content"][1]["type"] == "image" and picture["content"][1]["data"] == PNG
        assert "6 pictures" in text_of(await tools.call("cell_output", {"cell": 1, "image": 7}))
        assert (await tools.call("cell_output", {"cell": 1, "image": 7}))["isError"]
        assert (await tools.call("cell_output", {"cell": 1, "start_line": 9000}))["isError"]
        assert (await tools.call("cell_output", {"cell": 5}))["isError"]
        assert "markdown" in text_of(await tools.call("cell_output", {"cell": 2}))
        assert "no text output" in text_of(await tools.call("cell_output", {"cell": 3}))

    ui(tmp_path, test, cells=[CellSpec(code), CellSpec("words", kind="markdown"), CellSpec("quiet = 1")])


def test_a_debugger_stop_in_words():
    payload = {
        "event": "line", "postmortem": False, "exception": "", "frame": 1, "output": "",
        "stack": [{"file": "<a>", "line": 3, "func": "<module>", "cell": "a"}, {"file": "/x/lib.py", "line": 9, "func": "helper", "cell": None}],
        "locals": [["n", "int", "4", "", "number"], ["xs", "list", "[1, 2]", "len 2", "sequence"]],
        "reply": {"kind": "error", "text": "no loop here"},
    }
    text = agenttools.stop_text(payload, {"a": "c2"}, {"a": "one\ntwo\ncall()"})
    assert text.startswith("Paused on line") and "    c2 line 3 in <module>" in text and "  * lib.py:9 in helper" in text
    assert "  n: int = 4" in text and "  xs: list [len 2] = [1, 2]" in text and "debugger: no loop here" in text
    outer = agenttools.frame_text(dict(payload, frame=0, locals=[]), {"a": "c2"}, {"a": "one\ntwo\ncall()"})
    assert outer == "c2 line 3 in <module>\n  > call()\n  no local variables"


DEBUG_CELLS = [
    CellSpec("nums = [1, 3, 5]\ndef pick(items, at):\n    found = items[at]\n    return found"),
    CellSpec("where = 7\nbest = pick(nums, where)"),
    CellSpec("total = 0\nfor n in nums:\n    total += n\nprint('total', total)"),
    CellSpec("ready = 1\nbreakpoint()\nafter = 2"),
]


def test_postmortem_answers_with_the_frames_and_their_locals_and_frees_the_kernel(tmp_path):
    async def test(app, pilot, tools):
        early = await tools.call("debug", {"action": "postmortem", "cell": 2})
        assert early["isError"] and "did not fail" in text_of(early)
        assert "Failed: c2" in text_of(await tools.call("cells_run", {"cells": "1-2"}))
        focused = app.focused
        answer = await asyncio.wait_for(tools.call("debug", {"action": "postmortem", "cell": 2}), 60)
        text = text_of(answer)
        assert not answer["isError"], text
        assert text.startswith("c2 failed: IndexError: list index out of range")
        assert "c1 line 3 in pick\n  > found = items[at]" in text and "  at: int = 7" in text and "  items: list" in text
        assert "c2 line 2 in <module>\n  > best = pick(nums, where)" in text and "  where: int = 7" in text
        assert text.index("c1 line 3") < text.index("c2 line 2")
        await pilot.pause()
        assert app.pane.debug is None and not app.pane._run_lock.locked() and app.focused is focused
        assert text_of(await tools.call("python_eval", {"code": "where"})) == "7"
        assert "did not fail" in text_of(await tools.call("debug", {"action": "postmortem", "cell": 1}))
        assert (await tools.call("debug", {"action": "postmortem", "cell": 9}))["isError"]

    ui(tmp_path, test, cells=DEBUG_CELLS)


def test_postmortem_knows_the_cells_that_ran_at_the_same_time(tmp_path):
    cells = [
        CellSpec("nums = [1, 3, 5]\n\ndef pick(items, at):\n    return items[at]"),
        CellSpec("best = pick(nums, 7)"),
        CellSpec("other = [n for n in range(3)]"),
    ]

    async def test(app, pilot, tools):
        app.concurrent = True
        assert "Failed: c2" in text_of(await tools.call("cells_run", {"cells": "all"}))
        text = text_of(await asyncio.wait_for(tools.call("debug", {"action": "postmortem", "cell": 2}), 60))
        assert "c1 line 4 in pick\n  > return items[at]" in text and "  at: int = 7" in text
        assert text.index("c1 line 4") < text.index("c2 line 1")

    ui(tmp_path, test, cells=cells)


def test_the_debugger_starts_steps_runs_until_and_stops(tmp_path):
    async def test(app, pilot, tools):
        idle = await tools.call("debug", {"action": "next"})
        assert idle["isError"] and "not paused" in text_of(idle)
        assert (await tools.call("debug", {"action": "dance"}))["isError"]
        await tools.call("cells_run", {"cells": "1"})
        first = text_of(await asyncio.wait_for(tools.call("debug", {"action": "start", "cell": 3}), 60))
        assert first.startswith("Paused on") and "c3 line 1 in <module>\n  > total = 0" in first
        step = text_of(await asyncio.wait_for(tools.call("debug", {"action": "next"}), 30))
        assert "c3 line 2" in step and "  total: int = 0" in step
        busy = await tools.call("cells_run", {"cells": "1"})
        assert busy["isError"] and "debugger is paused" in text_of(busy)
        assert (await tools.call("python_eval", {"code": "1"}))["isError"]
        until = text_of(await asyncio.wait_for(tools.call("debug", {"action": "continue", "until": "total == 4"}), 30))
        assert "  total: int = 4" in until and "  n: int = 3" in until
        assert "  total: int = 4" in text_of(await tools.call("debug", {"action": "locals"}))
        done = text_of(await asyncio.wait_for(tools.call("debug", {"action": "continue"}), 30))
        assert "The debugger is over." in done and "== c3 [code] ok" in done and "total 9" in done
        assert app.pane.debug is None

        at_break = text_of(await asyncio.wait_for(tools.call("cells_run", {"cells": "4"}), 60))
        assert "The debugger paused the run" in at_break and "== c4 [code] running" in at_break
        shown = text_of(await tools.call("debug", {"action": "locals"}))
        assert "c4 line" in shown and "  ready: int = 1" in shown
        stopped = text_of(await asyncio.wait_for(tools.call("debug", {"action": "stop"}), 30))
        assert "The debugger is over." in stopped and "== c4" in stopped
        assert app.pane.debug is None and not app.pane._run_lock.locked()

    ui(tmp_path, test, cells=DEBUG_CELLS)
