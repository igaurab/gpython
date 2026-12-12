"""The user and an agent on one notebook: agent marks, notes, user_changes, proposals (review mode)."""

import asyncio
import json

from textual.widgets import OptionList, Static

from gpython import cellmarks, config, explog, notebook, notebooktools, permissions, review, userchanges
from gpython.agenttools import CellText
from gpython.app import GPython
from gpython.cellmarks import CellMarks
from gpython.proposalview import ProposalsView
from test_notebooktools import CELLS, text_of, ui

CLAUDE = {"client": "claude-code"}
CODEX = {"client": "codex"}


def sessions(tmp_path, *tests, cells=CELLS):
    """Open the notebook once per test in `tests`, in turn: each is a new gpython on the same file."""
    path = tmp_path / "nb.ipynb"
    notebook.save(path, cells)

    async def session(test):
        app = GPython(path)
        async with app.run_test(size=(140, 45)) as pilot:
            await app.loaded.wait()
            await pilot.pause()
            await test(app, pilot, notebooktools.NotebookTools(app))

    async def main():
        for test in tests:
            await session(test)

    asyncio.run(asyncio.wait_for(main(), 150))
    return path


def header(pane, number: int) -> str:
    return pane.widget_of(pane.states[number - 1]).header_text


def by_hand(pane, number: int, text: str) -> None:
    """Type `text` at the start of a cell through its editor, as a key press does."""
    pane.widget_of(pane.states[number - 1])._editor.insert(text, (0, 0))


async def entries(app) -> list[dict]:
    return await asyncio.to_thread(explog.log_of(app.pane).entries)


def test_the_header_marks_are_short_and_go_one_by_one():
    marks = CellMarks(agent="claude-code", proposal="proposal claude-code", note="faster please")
    assert marks.header == " ✎ claude-code ± proposal claude-code ✉ note"
    assert CellMarks(agent="a" * 60).header == " ✎ " + "a" * cellmarks.NAME_WIDTH
    assert marks.without_agent() == CellMarks(proposal="proposal claude-code", note="faster please")
    assert CellMarks(agent="codex").without_agent() is None


def test_what_an_agent_saw_takes_its_own_changes_and_keeps_the_users():
    start = [CellText("a", "code", "x = 1"), CellText("b", "code", "y = 2"), CellText("c", "code", "z = 3")]
    seen = userchanges.Seen(start)
    by_user = [CellText("a", "code", "x = 10"), CellText("u", "code", "mine = 1"), CellText("b", "code", "y = 2"), CellText("c", "code", "z = 3")]
    assert seen.unread(by_user) == ["c1", "c2"]
    by_tool = [by_user[0], by_user[1], CellText("b", "code", "y = 20"), CellText("n", "code", "new = 1")]
    assert seen.own(by_user, by_tool) == ["b", "n"]
    assert [cell.cid for cell in seen.cells] == ["a", "b", "n"] and seen.cells[1].source == "y = 20"
    assert seen.unread(by_tool) == ["c1", "c2"]
    seen.told(by_tool)
    assert seen.unread(by_tool) == []
    assert seen.unread([CellText("a", "code", "x = 11"), *by_tool[1:]]) == ["c1"]
    seen.take(by_tool, ["a"])
    assert seen.unread(by_tool) == [] and seen.cells[0].source == "x = 10" and seen.differs(type("State", (), {"cid": "u", "source": "mine = 1"}))
    moved = [by_tool[2], by_tool[0], by_tool[1], by_tool[3]]
    seen.own(by_tool, moved)
    assert [cell.cid for cell in seen.cells] == ["b", "a", "n"]


def test_a_cell_an_agent_wrote_names_the_agent_until_the_user_edits_it(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        assert all(state.marks is None for state in pane.states)
        await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE)
        await tools.call("cells_edit", {"edits": [{"cell": 4, "old": "7", "new": "0"}]}, CODEX)
        await tools.call("cell_insert", {"after": 4, "source": "extra = 1"})
        await pilot.pause()
        assert "c2 ✎ claude-code" in header(pane, 2) and "c4 ✎ codex" in header(pane, 4) and "c5 ✎ agent" in header(pane, 5)
        assert "✎" not in header(pane, 1) and "✎" not in header(pane, 3)
        await tools.call("cells_read", {}, CLAUDE)
        await tools.call("cell_move", {"cell": 5, "after": 0}, CLAUDE)
        await pilot.pause()
        assert "c1 ✎ agent" in header(pane, 1) and "c3 ✎ claude-code" in header(pane, 3)
        typed = pane.current_cell().state
        cellmarks.set_agent([typed], "claude-code")
        await pilot.pause()
        assert "✎ claude-code" in pane.widget_of(typed).header_text
        before = typed.source
        await pilot.press("escape", "i", "x", "escape")
        await pilot.pause()
        assert typed.source != before and typed.marks is None and "✎" not in pane.widget_of(typed).header_text
        by_hand(pane, 5, "# mine\n")
        await pilot.pause()
        assert "✎" not in header(pane, 5) and pane.states[4].marks is None
        left = [state for state in pane.states if cellmarks.agent_of(state)]
        assert left
        await app._run_ex("agent marks clear")
        await pilot.pause()
        assert all(state.marks is None for state in pane.states) and "✎" not in "".join(cell.header_text for cell in pane.cells())

    ui(tmp_path, test, kernel=False)


def test_an_agents_undo_takes_the_mark_with_the_text(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cell_edit", {"cell": 2, "source": "total = 0"}, CLAUDE)
        await pilot.pause()
        assert cellmarks.agent_of(pane.states[1]) == "claude-code"
        await tools.call("undo", {}, CLAUDE)
        await pilot.pause()
        assert pane.states[1].source == CELLS[1].source and pane.states[1].marks is None

    ui(tmp_path, test, kernel=False)


def test_agent_marks_and_notes_come_back_when_the_notebook_opens_again(tmp_path):
    async def first(app, pilot, tools):
        pane = app.pane
        await tools.call("cell_edit", {"cell": 2, "source": "total = max(nums)"}, CLAUDE)
        await tools.call("cell_edit", {"cell": 4, "source": "print(nums[0])"}, CLAUDE)
        await pilot.pause()
        await app._run_ex("note use numpy here")
        await tools.call("notebook_save", {}, CLAUDE)
        by_hand(pane, 4, "# by hand, not saved\n")
        await pilot.pause()
        assert pane.states[3].marks is None

    async def second(app, pilot, tools):
        pane = app.pane
        await pilot.pause(0.3)
        assert cellmarks.agent_of(pane.states[1]) == "claude-code" and "✎ claude-code" in header(pane, 2)
        assert cellmarks.agent_of(pane.states[3]) == "claude-code"
        assert cellmarks.note_of(pane.states[0]) == "use numpy here" and "✉ note" in header(pane, 1)
        assert pane.states[2].marks is None
        by_hand(pane, 2, "# the user's now\n")
        await pilot.pause()
        pane.write_file()
        await app._run_ex("note clear")

    async def third(app, pilot, tools):
        pane = app.pane
        await pilot.pause(0.3)
        assert pane.states[1].marks is None and pane.states[0].marks is None
        assert cellmarks.agent_of(pane.states[3]) == "claude-code"

    path = sessions(tmp_path, first, second, third)
    assert "use numpy" not in path.read_text(encoding="utf-8") and "claude-code" not in path.read_text(encoding="utf-8")
    stored = json.loads(cellmarks.file_of(path).read_text(encoding="utf-8"))["cells"]
    assert [record["agent"] for record in stored] == ["claude-code"] and stored[0]["at"] == 3


def test_a_stored_mark_finds_its_cell_by_text_and_a_note_falls_back_to_its_place():
    sources = ["a = 1", "b = 2", "a = 1", "c = 3"]
    assert cellmarks.place_of({"at": 2, "source": "a = 1", "agent": "x"}, sources, set()) == 2
    assert cellmarks.place_of({"at": 2, "source": "a = 1", "agent": "x"}, sources, {2}) == 0
    assert cellmarks.place_of({"at": 1, "source": "gone", "agent": "x"}, sources, set()) is None
    assert cellmarks.place_of({"at": 1, "source": "gone", "note": "do it"}, sources, set()) == 1
    assert cellmarks.place_of({"at": 9, "source": "gone", "note": "do it"}, sources, set()) is None


def test_notes_reach_the_agent_and_done_removes_and_logs_them(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        assert "no notes" in text_of(await tools.call("notes", {"action": "list"}, CLAUDE))
        await app._run_ex("note make this a numpy array")
        await pilot.pause()
        assert cellmarks.note_of(pane.states[0]) == "make this a numpy array" and "c1 ✉ note" in header(pane, 1)
        await app._run_ex("note")
        await pilot.pause()
        assert cellmarks.note_of(pane.states[0]) == "make this a numpy array"
        read = text_of(await tools.call("cells_read", {"cells": "1,2"}, CLAUDE))
        assert read.count("-- note from the user: make this a numpy array") == 1
        overview = text_of(await tools.call("notebook_overview", {}, CLAUDE))
        assert "  -- note from the user: make this a numpy array" in overview
        as_json = json.loads(text_of(await tools.call("notebook_overview", {"format": "json"}, CLAUDE)))
        assert as_json["cells"][0]["note"] == "make this a numpy array" and "note" not in as_json["cells"][1]
        listed = text_of(await tools.call("notes", {"action": "list"}, CLAUDE))
        assert "1 note from the user" in listed and "c1: make this a numpy array" in listed
        wrong = await tools.call("notes", {"action": "done", "cell": 2}, CLAUDE)
        assert wrong["isError"] and "c2 has no note" in text_of(wrong)
        done = text_of(await tools.call("notes", {"action": "done", "cell": 1, "reply": "it is an array now"}, CLAUDE))
        await pilot.pause()
        assert "done and removed" in done and "it is an array now" in done
        assert pane.states[0].marks is None and "✉" not in header(pane, 1)
        logged = [entry for entry in await entries(app) if entry["tool"] == "notes" and entry["status"] == "ok"]
        assert len(logged) == 1 and logged[0]["who"] == "claude-code" and "make this a numpy array" in logged[0]["answer"]
        await app._run_ex("note again")
        await app._run_ex("note clear")
        await pilot.pause()
        assert pane.states[0].marks is None
        refused = await tools.call("notes", {"action": "done", "cell": 1}, {"client": "claude-code", "permission": "read"})
        assert refused["isError"] and "Refused" in text_of(refused)

    ui(tmp_path, test, kernel=False)


def test_user_changes_shows_only_what_was_done_by_hand(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        assert "Nobody else changed" in text_of(await tools.call("user_changes", {}, CLAUDE))
        await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE)
        await tools.call("cell_insert", {"after": 4, "source": "by_agent = 1"}, CLAUDE)
        await pilot.pause()
        assert "Nobody else changed" in text_of(await tools.call("user_changes", {}, CLAUDE))
        by_hand(pane, 1, "# typed by the user\n")
        await pane._insert(pane.states[-1])
        by_hand(pane, 6, "users_cell = 1")
        await pilot.pause()
        text = text_of(await tools.call("user_changes", {}, CLAUDE))
        assert "edited c1:" in text and "+# typed by the user" in text and "added c6 [code]" in text and "users_cell = 1" in text
        assert "c2" not in text and "max(nums)" not in text and "by_agent" not in text
        assert "Nobody else changed" in text_of(await tools.call("user_changes", {}, CLAUDE))
        other = text_of(await tools.call("user_changes", {}, CODEX))
        assert "Nobody else changed" in other
        await tools.call("cell_edit", {"cell": 4, "old": "7", "new": "1"}, CODEX)
        await pilot.pause()
        seen_by_claude = text_of(await tools.call("user_changes", {}, CLAUDE))
        assert "edited c4:" in seen_by_claude and "+print(nums[1])" in seen_by_claude
        assert "Nobody else changed" in text_of(await tools.call("user_changes", {}, CODEX))
        by_hand(pane, 3, "more ")
        await pilot.pause()
        assert "mark is set" in text_of(await tools.call("user_changes", {"reset": True}, CLAUDE))
        assert "Nobody else changed" in text_of(await tools.call("user_changes", {}, CLAUDE))

    ui(tmp_path, test, kernel=False)


def test_the_agent_is_told_once_that_the_user_changed_cells(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cells_read", {}, CLAUDE)
        by_hand(pane, 1, "# one\n")
        by_hand(pane, 4, "# four\n")
        await pilot.pause()
        assert "The user changed" not in text_of(await tools.call("cells_read", {"cells": "3"}, CLAUDE))
        first = text_of(await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE))
        assert first.startswith("The user changed c1, c4 since you last read them: user_changes shows what\n\nc2 changed")
        second = text_of(await tools.call("cell_insert", {"after": 4, "source": "later = 1"}, CLAUDE))
        assert "The user changed" not in second and second.startswith("Added c5")
        shown = text_of(await tools.call("user_changes", {}, CLAUDE))
        assert "edited c1:" in shown and "edited c4:" in shown
        by_hand(pane, 4, "# again\n")
        await pilot.pause()
        third = text_of(await tools.call("cell_delete", {"cell": 5}, CLAUDE))
        assert third.startswith("The user changed c4 since you last read it: user_changes shows what")
        assert "The user changed" not in text_of(await tools.call("cell_edit", {"cell": 3, "old": "some", "new": "more"}, CLAUDE))

    ui(tmp_path, test, kernel=False)


def test_a_whole_text_over_an_unread_edit_of_the_user_is_refused_until_the_agent_reads(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cells_read", {}, CLAUDE)
        assert not (await tools.call("cell_edit", {"cell": 2, "source": "total = 1"}, CLAUDE))["isError"]
        assert not (await tools.call("cell_edit", {"cell": 2, "source": "total = 2"}, CLAUDE))["isError"]
        by_hand(pane, 2, "# keep this line\n")
        await pilot.pause()
        refused = await tools.call("cell_edit", {"cell": 2, "source": "total = 3"}, CLAUDE)
        assert refused["isError"] and "c2 changed since you last read it" in text_of(refused) and 'cells "2"' in text_of(refused)
        assert pane.states[1].source == "# keep this line\ntotal = 2"
        many = await tools.call("cells_edit", {"edits": [{"cell": 1, "old": "5", "new": "6"}, {"cell": 2, "source": "total = 3"}]}, CLAUDE)
        assert many["isError"] and "Edit 2 of 2" in text_of(many) and "Nothing was changed" in text_of(many) and "5]" in pane.states[0].source
        piece = await tools.call("cell_edit", {"cell": 2, "old": "total = 2", "new": "total = 4"}, CLAUDE)
        assert not piece["isError"] and pane.states[1].source == "# keep this line\ntotal = 4"
        by_hand(pane, 2, "# and this\n")
        await pilot.pause()
        assert (await tools.call("cell_edit", {"cell": 2, "source": "total = 5"}, CLAUDE))["isError"]
        await tools.call("cells_read", {"cells": "2"}, CLAUDE)
        passed = await tools.call("cell_edit", {"cell": 2, "source": "total = 5"}, CLAUDE)
        await pilot.pause()
        assert not passed["isError"] and pane.states[1].source == "total = 5"

    ui(tmp_path, test, kernel=False)


def test_review_mode_is_off_by_default_and_never_on_without_a_window(monkeypatch):
    assert not review.is_on() and "off" in review.describe_mode()
    review.set_on(True)
    assert review.is_on() and config.load()["agent.review"] is True and "on" in review.describe_mode()
    monkeypatch.setattr(review, "no_window", True)
    assert not review.is_on() and "no window" in review.describe_mode()


def test_with_review_on_edits_become_proposals_and_the_notebook_stays(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await app._run_ex("agent review")
        await app._run_ex("agent review on")
        assert review.is_on()
        sources = [state.source for state in pane.states]
        edit = text_of(await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE))
        assert edit.startswith("Proposed to the user (#1): waiting for accept or reject") and "c2 keeps its text" in edit
        added = text_of(await tools.call("cell_insert", {"after": 2, "source": "between = 1", "run": True}, CLAUDE))
        assert "Proposed to the user (#2)" in added and "nothing ran" in added
        removed = text_of(await tools.call("cell_delete", {"cell": 4}, CLAUDE))
        assert "Proposed to the user (#3)" in removed and "c4 stays" in removed
        many = text_of(await tools.call("cells_edit", {"edits": [{"cell": 1, "old": "5", "new": "6"}, {"cell": 3, "source": "# Other"}]}, CODEX))
        assert "Proposed to the user (#4, #5)" in many
        await pilot.pause()
        assert [state.source for state in pane.states] == sources and not pane._undo
        assert "c1 ± proposal codex" in header(pane, 1) and "c2 ± 2 proposals" in header(pane, 2)
        assert "± proposal codex" in header(pane, 3) and "c4 ± proposal claude-code" in header(pane, 4)
        assert all(not cellmarks.agent_of(state) for state in pane.states)
        listed = text_of(await tools.call("proposals", {"action": "list"}, CLAUDE))
        assert "Review mode is on" in listed and "Waiting (5):" in listed
        assert "#1  claude-code  edit c2" in listed and "#2  claude-code  new code cell after c2" in listed and "#3  claude-code  delete c4" in listed and "#5  codex  edit c3" in listed
        same = text_of(await tools.call("cell_edit", {"cell": 2, "source": sources[1]}, CLAUDE))
        assert "already has this text" in same
        refused = await tools.call("cell_edit", {"cell": 1, "source": "x"}, {"client": "claude-code", "permission": "read"})
        assert refused["isError"] and "Refused" in text_of(refused) and len(review.waiting(pane.buffer)) == 5
        await app._run_ex("agent review off")
        assert not review.is_on()
        applied = text_of(await tools.call("cell_edit", {"cell": 4, "old": "7", "new": "1"}, CLAUDE))
        assert "c4 changed" in applied and pane.states[3].source == "print(nums[1])"

    ui(tmp_path, test, kernel=False)


def test_accept_makes_the_change_as_one_undo_step_and_reject_drops_it(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        review.set_on(True)
        await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE)
        await tools.call("cell_insert", {"after": 2, "source": "between = 1"}, CLAUDE)
        await tools.call("cell_delete", {"cell": 4}, CLAUDE)
        await tools.call("cell_edit", {"cell": 1, "source": "nums = []"}, CLAUDE)
        await pilot.press("escape", "j")
        await pilot.pause()
        assert pane.current_cell().state is pane.states[1]
        steps = len(pane._undo)
        await app._run_ex("accept")
        await pilot.pause()
        assert pane.states[1].source == "total = max(nums)\ntotal" and len(pane._undo) == steps + 1
        assert "c2 ✎ claude-code ± proposal claude-code" in header(pane, 2)
        await pane.undo()
        await pilot.pause()
        assert pane.states[1].source == CELLS[1].source and pane.states[1].marks == CellMarks(proposal="proposal claude-code")
        await app._run_ex("reject 4")
        await pilot.pause()
        assert pane.states[0].source == CELLS[0].source and pane.states[0].marks is None
        await app._run_ex("accept 2")
        await pilot.pause()
        assert [state.source for state in pane.states][2] == "between = 1" and len(pane.states) == 5
        assert cellmarks.agent_of(pane.states[2]) == "claude-code" and pane.states[1].marks is None
        await app._run_ex("accept all")
        await pilot.pause()
        assert len(pane.states) == 4 and "print(nums[7])" not in [state.source for state in pane.states]
        assert not review.waiting(pane.buffer)
        await pane.undo()
        await pilot.pause()
        assert len(pane.states) == 5 and pane.states[4].source == "print(nums[7])"
        news = text_of(await tools.call("notebooks", {}, CLAUDE))
        assert news.startswith("The user accepted #1, #2 and #3 and rejected #4\n\n")
        assert "The user" not in text_of(await tools.call("notebooks", {}, CLAUDE))
        undone = text_of(await tools.call("user_changes", {}, CLAUDE))
        assert "edited c2:" in undone and "+total = sum(nums)" in undone and "between" not in undone
        outcome = text_of(await tools.call("proposals", {"action": "list"}, CLAUDE))
        assert "No proposal is waiting" in outcome and "#1  edit  accepted" in outcome and "#4  edit  rejected" in outcome
        notes = [entry for entry in await entries(app) if entry["tool"] == "note" and entry["who"] == "user"]
        texts = [entry["text"] for entry in notes]
        assert "accepted proposal #1 from claude-code: edit c2" in texts and "rejected proposal #4 from claude-code: edit c1" in texts
        assert "accepted proposal #2 from claude-code: new code cell after c2" in texts and any("delete" in text for text in texts)
        accepted = next(entry for entry in notes if "#1" in entry["text"])
        assert accepted["cells"][0]["before"] == CELLS[1].source and "max(nums)" in accepted["cells"][0]["source"]
        await app._run_ex("accept")
        await app._run_ex("proposals")
        await pilot.pause()
        assert not isinstance(app.screen, ProposalsView)

    ui(tmp_path, test, kernel=False)


def test_a_stale_proposal_fits_the_new_text_or_is_refused(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        buffer = pane.buffer
        review.set_on(True)
        await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)"}, CLAUDE)
        await tools.call("cell_edit", {"cell": 1, "old": "5]", "new": "5, 7]"}, CLAUDE)
        await tools.call("cell_edit", {"cell": 4, "source": "print(nums[0])"}, CLAUDE)
        first, second, third = review.waiting(buffer)
        assert not review.stale(buffer, first) and "stale" not in review.row_text(buffer, first)
        by_hand(pane, 2, "# the user's line\n")
        by_hand(pane, 4, "# keep\n")
        pane.widget_of(pane.states[0])._editor.replace("nums = [2]", (0, 0), (0, 16))
        await pilot.pause()
        assert review.stale(buffer, first) and "(stale: the cell changed since)" in review.row_text(buffer, first)
        assert "Stale" in review.diff_text(buffer, first) and "+total = max(nums)" in review.diff_text(buffer, first) and "the user's line" in review.diff_text(buffer, first)
        assert "is not there one time any more" in review.diff_text(buffer, second)
        assert "-# keep" in review.diff_text(buffer, third)
        await app._run_ex("accept 1")
        await pilot.pause()
        assert pane.states[1].source == "# the user's line\ntotal = max(nums)\ntotal" and first.outcome == "accepted"
        await app._run_ex("accept 2")
        await pilot.pause()
        assert second.outcome == "waiting" and pane.states[0].source.startswith("nums = [2]")
        try:
            await review.accept(app, pane, second)
            raise AssertionError("a proposal that does not fit was accepted")
        except review.ReviewError as error:
            assert "#2 does not fit any more" in str(error) and ":reject 2" in str(error)
        await app._run_ex("accept 3")
        await pilot.pause()
        assert pane.states[3].source == "print(nums[0])" and third.outcome == "accepted"
        await pane._remove_cells([pane.states[0]])
        await pilot.pause()
        assert "edit a cell that is gone" in review.row_text(buffer, second)
        await app._run_ex("accept 2")
        assert second.outcome == "gone"
        assert "#2 dropped: the cell is gone" in text_of(await tools.call("notebooks", {}, CLAUDE))

    ui(tmp_path, test, kernel=False)


def test_the_proposals_list_shows_the_diff_and_takes_the_keys(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        review.set_on(True)
        await app._run_ex("proposals")
        await pilot.pause()
        assert not isinstance(app.screen, ProposalsView)
        for number in (1, 2, 4):
            await tools.call("cell_edit", {"cell": number, "source": f"changed_{number} = 1"}, CLAUDE)
        await tools.call("cell_insert", {"after": 0, "source": "first = 1", "kind": "markdown"}, CLAUDE)
        await tools.call("cell_delete", {"cell": 3}, CLAUDE)
        await pilot.press("escape", "j")
        await app._run_ex("props")
        await pilot.pause()
        view = app.screen
        assert isinstance(view, ProposalsView)
        options = view.query_one(OptionList)
        assert options.option_count == 5 and view.current().id == 2
        shown = str(view.query_one("#proposals-diff", Static).render())
        assert "#2 from claude-code: edit c2" in shown and "-total = sum(nums)" in shown and "+changed_2 = 1" in shown
        await pilot.press("k")
        await pilot.pause()
        assert view.current().id == 1 and "+changed_1 = 1" in str(view.query_one("#proposals-diff", Static).render())
        await pilot.press("a")
        await pilot.pause()
        assert pane.states[0].source == "changed_1 = 1" and options.option_count == 4 and view.current().id == 2
        await pilot.press("x")
        await pilot.pause()
        assert pane.states[1].source == CELLS[1].source and options.option_count == 3 and view.current().id == 3
        await pilot.press("j")
        await pilot.pause()
        new_cell = str(view.query_one("#proposals-diff", Static).render())
        assert "new markdown cell first" in new_cell and "+first = 1" in new_cell
        await pilot.press("j")
        await pilot.pause()
        assert "delete c3" in str(view.query_one("#proposals-diff", Static).render())
        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(app.screen, ProposalsView) and pane.current_cell().state is pane.states[2]
        await app._run_ex("proposals")
        await pilot.pause()
        assert app.screen.current().id == 5
        await pilot.press("X")
        await pilot.pause()
        assert not isinstance(app.screen, ProposalsView) and not review.waiting(pane.buffer) and len(pane.states) == 4
        assert pane.states[3].source == CELLS[3].source
        told = text_of(await tools.call("cell_edit", {"cell": 4, "source": "last = 1"}, CLAUDE))
        assert told.startswith("The user accepted #1 and rejected #2, #3, #4 and #5\n\nProposed to the user (#6)")
        await tools.call("cell_insert", {"source": "end = 1"}, CLAUDE)
        await app._run_ex("proposals")
        await pilot.pause()
        await pilot.press("A")
        await pilot.pause()
        await pilot.pause()
        assert not isinstance(app.screen, ProposalsView) and [state.source for state in pane.states][3:] == ["last = 1", "end = 1"]
        assert "The user accepted #6 and #7\n" in text_of(await tools.call("notebooks", {}, CLAUDE))

    ui(tmp_path, test, kernel=False)


def test_a_cell_with_a_proposal_runs_its_current_text_and_a_locked_cell_takes_none(tmp_path):
    async def test(app, pilot, tools):
        pane = app.pane
        await tools.call("cells_run", {"cells": "1,2"}, CLAUDE)
        made = await tools.call("fork", {"action": "create", "name": "try", "cell": "2"}, CLAUDE)
        assert not made["isError"], text_of(made)
        review.set_on(True)
        proposed = text_of(await tools.call("cell_edit", {"cell": 2, "old": "sum(nums)", "new": "max(nums)", "notebook": "nb.ipynb"}, CLAUDE))
        assert "Proposed to the user (#1)" in proposed, proposed
        ran = text_of(await tools.call("cells_run", {"cells": "2", "notebook": "nb.ipynb"}, CLAUDE))
        assert ran.startswith("c2 has a proposal waiting (#1): it ran with its current text, not the proposed one") and "total = sum(nums)" in ran
        fork = "nb.fork-try.ipynb"
        for name, arguments in (("cell_edit", {"cell": 1, "source": "nums = []"}), ("cell_delete", {"cell": 2}), ("cell_insert", {"after": 0, "source": "x = 1"}), ("cells_edit", {"edits": [{"cell": 1, "old": "5", "new": "6"}]})):
            locked = await tools.call(name, {**arguments, "notebook": fork}, CLAUDE)
            assert locked["isError"] and "shared with" in text_of(locked), (name, text_of(locked))
        own = await tools.call("cell_edit", {"cell": 4, "old": "7", "new": "0", "notebook": fork}, CLAUDE)
        assert not own["isError"] and "Proposed to the user" in text_of(own)
        fork_pane = tools._pane({"notebook": fork})
        assert len(review.waiting(fork_pane.buffer)) == 1 and len(review.waiting(pane.buffer)) == 1

    ui(tmp_path, test)


def test_the_new_tools_have_their_permission_classes():
    assert permissions.needed("user_changes", {}) == "read" and permissions.needed("proposals", {"action": "list"}) == "read"
    assert permissions.needed("notes", {"action": "list"}) == "read" and permissions.needed("notes", {"action": "done"}) == "edit"
    assert [spec["name"] for spec in notebooktools.SPECS][-3:] == ["user_changes", "notes", "proposals"]
    assert "notes" in notebooktools.INSTRUCTIONS
