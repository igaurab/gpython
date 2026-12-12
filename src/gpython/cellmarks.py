"""What an agent and the user leave on a cell when both work on one notebook: who wrote it,
a proposal that waits, a note for the agent.

A cell's header shows up to three short marks after the checkpoint and fork marks:

    ✎ claude-code            an agent wrote or changed this cell (the agent's name)
    ± proposal claude-code   an agent's change waits for accept or reject (review.py)
    ✉ note                   the user left a note for the agent (`:note TEXT`)

All three are one value on the cell, `CellState.marks` (a `CellMarks`, or None for the cells
that have none), and one term in the header key: no widget, no CSS class.

The agent mark is set where every tool call ends (userchanges.tool_call), for the cells the
call changed or added. It goes when the user changes the text by hand: `CellState.edited_by_hand`
is called where an editor begins an undo step, where it undoes or redoes one and where an ex
command replaces the text, and reads one attribute for a cell that has no mark.
`:agent marks clear` removes them all.

Agent marks and notes are kept in ~/.gpython/marks/<hash of the notebook's path>.json
(GPYTHON_HOME moves ~/.gpython), never in the notebook file: each record has the cell's
position and text. They are written when the notebook is saved and when a note changes, and
attached after the first frame to the cell with that text nearest to that position. An agent
mark whose text is gone is dropped; a note falls back to the position. Proposals are not kept.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

AGENT_SIGN = "✎"
PROPOSAL_SIGN = "±"
NOTE_SIGN = "✉"
NAME_WIDTH = 20
NOTE_LIMIT = 2000
FOLDER = "marks"

_attached = None


class CellMarks(NamedTuple):
    """`agent`: the name of the agent that wrote the cell. `proposal`: the words for what waits
    on it ("proposal claude-code", "2 proposals"). `note`: the user's note for the agent."""

    agent: str = ""
    proposal: str = ""
    note: str = ""

    @property
    def header(self) -> str:
        parts = []
        if self.agent:
            parts.append(f" {AGENT_SIGN} {self.agent[:NAME_WIDTH]}")
        if self.proposal:
            parts.append(f" {PROPOSAL_SIGN} {self.proposal}")
        if self.note:
            parts.append(f" {NOTE_SIGN} note")
        return "".join(parts)

    def without_agent(self) -> CellMarks | None:
        left = self._replace(agent="")
        return left if any(left) else None


def change(state, **fields) -> None:
    """Set some of a cell's marks; a cell with none left has `marks` None again."""
    marks = (state.marks or CellMarks())._replace(**fields)
    state.set_marks(marks if any(marks) else None)


def note_of(state) -> str:
    return state.marks.note if state.marks is not None else ""


def agent_of(state) -> str:
    return state.marks.agent if state.marks is not None else ""


def set_agent(states, who: str) -> None:
    for state in states:
        change(state, agent=who)


def clear_agents(buffer) -> int:
    """`:agent marks clear`: no cell says an agent wrote it. Returns how many did."""
    marked = [state for state in buffer.states if agent_of(state)]
    set_agent(marked, "")
    save(buffer)
    return len(marked)


def file_of(path: Path) -> Path:
    from . import sidecar

    return sidecar.home() / FOLDER / f"{sidecar._path_name(path)}.json"


def read(path: Path) -> list[dict]:
    """The records stored for the notebook at `path`. Never raises."""
    import json

    try:
        data = json.loads(file_of(path).read_text(encoding="utf-8"))
        cells = data["cells"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [cell for cell in cells if isinstance(cell, dict) and isinstance(cell.get("source"), str)] if isinstance(cells, list) else []


def save(buffer) -> None:
    """Write the agent marks and notes of a notebook that has a file; with none, the stored file goes. Never raises."""
    if buffer.path is None:
        return
    records = [
        {"at": index, "source": state.source, "agent": state.marks.agent, "note": state.marks.note}
        for index, state in enumerate(buffer.states)
        if state.marks is not None and (state.marks.agent or state.marks.note)
    ]
    target = file_of(buffer.path)
    try:
        if not records:
            target.unlink(missing_ok=True)
            return
        import json
        import os

        from .config import write_atomically

        write_atomically(target, json.dumps({"cells": records}, ensure_ascii=False))
        os.chmod(target, 0o600)
    except OSError:
        pass


def place_of(record: dict, sources: list[str], taken: set[int]) -> int | None:
    """The cell a stored record belongs to: the free cell with its text nearest to where it
    was; a note whose text is gone stays at its position."""
    was = record.get("at") if isinstance(record.get("at"), int) else 0
    same = [index for index, source in enumerate(sources) if source == record["source"] and index not in taken]
    if same:
        return min(same, key=lambda index: abs(index - was))
    if record.get("note") and 0 <= was < len(sources) and was not in taken:
        return was
    return None


def attach_stored(buffer) -> None:
    """Give the cells of a notebook that was just opened the marks stored for its file."""
    global _attached
    if _attached is None:
        import weakref

        _attached = weakref.WeakSet()
    if buffer in _attached or buffer.path is None:
        return
    _attached.add(buffer)
    records = read(buffer.path)
    if not records:
        return
    sources = [state.source for state in buffer.states]
    taken: set[int] = set()
    for record in records:
        place = place_of(record, sources, taken)
        if place is None:
            continue
        taken.add(place)
        same_text = sources[place] == record["source"]
        change(buffer.states[place], agent=str(record.get("agent") or "") if same_text else "", note=str(record.get("note") or "")[:NOTE_LIMIT])


def note_command(buffer, state, arg: str) -> str:
    """`:note TEXT` on a cell, `:note` (show it), `:note clear`. Returns what to tell the user."""
    text = arg.strip()
    had = note_of(state)
    if not text:
        return f"Note on {state.label} for the agent: {had}" if had else f"{state.label} has no note. :note TEXT leaves one for the agent"
    if text == "clear":
        if not had:
            return f"{state.label} has no note"
        change(state, note="")
        save(buffer)
        return f"The note on {state.label} is removed"
    change(state, note=text[:NOTE_LIMIT])
    save(buffer)
    return f"Note on {state.label} for the agent: the agent sees it when it reads the cell. :note clear removes it"


def notes_text(states) -> str:
    """The agents' `notes` tool, action list."""
    found = [(state.label, note_of(state)) for state in states if note_of(state)]
    if not found:
        return "The user left no notes on the cells"
    head = f"{len(found)} note{'s' if len(found) > 1 else ''} from the user. Each is a request about its cell:"
    tail = "When you did what a note asks, call notes with action done and `cell` (and `reply`: one line for the user); that removes the note"
    return "\n".join([head, *[f"{label}: {note}" for label, note in found], tail])


def note_done(pane, state, who: str, reply: str) -> str:
    """The agents' `notes` tool, action done: the note goes and the user is told."""
    note = note_of(state)
    change(state, note="")
    save(pane.buffer)
    said = f": {reply}" if reply else ""
    try:
        pane.notify(f"{who} handled your note on {state.label} ({note}){said}", title="Note", timeout=8)
    except Exception:
        pass
    return f"The note on {state.label} is done and removed. It said: {note}" + (f"\nYour reply to the user: {reply}" if reply else "")
