"""What the user changed in a notebook since an agent last read it.

Each agent (by the name its connection gave) has for each notebook a `Seen`: the cells as
that agent last saw them. It starts at the agent's first tool call on the notebook. A tool
answer that shows sources (cells_read, notebook_overview, cells_run, user_changes) moves the
cells it showed to what they are now; a change the agent made itself through a tool is folded
in where the call ends. What still differs is what somebody else did: the user by hand, or
another agent.

`tool_call` is the one place every tool call of NotebookTools goes through. Around the tool it

- folds the call's own changes into the caller's `Seen` and sets the agent mark on the cells
  it changed or added (cellmarks.py);
- adds one line at the top of the answer of a tool that changes or runs cells when the user
  changed cells the agent has not read since: `The user changed c2, c5 since you last read
  them: user_changes shows what`. A cell is named once;
- adds the news of the agent's proposals (review.py) the same way.

`refuse_unread` is asked before a whole-text edit: `cell_edit` with `source` would put the
agent's text over an edit of the user that the agent never saw. With `old` and `new` the tool
fails by itself when the text is not there.
"""

from __future__ import annotations

from .agenttools import CellText, changes_text, snapshot
from .notebooktools import VALUE_LIMIT, ToolError, clipped, text_block

FOLDED = ("cell_edit", "cells_edit", "cell_insert", "cell_delete", "cell_move", "undo", "redo", "fork")
ADDED_ONLY = ("cell_insert",)
WARNED = ("cell_edit", "cells_edit", "cell_insert", "cell_delete", "cells_run")

_seen = None


class Seen:
    """One notebook as one agent last saw it. `warned` is the text of each cell the agent was told about."""

    def __init__(self, cells: list[CellText]) -> None:
        self.cells = list(cells)
        self.warned: dict[str, str] = {}

    def take(self, now: list[CellText], cids, removed=()) -> None:
        """The cells `cids` are seen as they are in `now`; the cells `removed` are known to be gone."""
        cells = [cell for cell in self.cells if cell.cid not in removed]
        place = {cell.cid: index for index, cell in enumerate(cells)}
        wanted = set(cids)
        before: str | None = None
        for cell in now:
            if cell.cid in wanted:
                self.warned.pop(cell.cid, None)
                if cell.cid in place:
                    cells[place[cell.cid]] = cell
                else:
                    cells.insert(place[before] + 1 if before is not None else 0, cell)
                    place = {cell.cid: index for index, cell in enumerate(cells)}
            if cell.cid in place:
                before = cell.cid
        self.cells = cells

    def follow_order(self, now: list[CellText]) -> None:
        """The agent moved cells: the cells both have are in the order of `now`; the others stay where they were."""
        rank = {cell.cid: index for index, cell in enumerate(now)}
        shared = iter(sorted((cell for cell in self.cells if cell.cid in rank), key=lambda cell: rank[cell.cid]))
        self.cells = [next(shared) if cell.cid in rank else cell for cell in self.cells]

    def own(self, before: list[CellText], after: list[CellText], added_only: bool = False) -> list[str]:
        """Fold what one tool call did (`before` to `after`) into what the agent saw.
        Returns the ids of the cells the call changed or added."""
        old, new = {cell.cid: cell for cell in before}, {cell.cid: cell for cell in after}
        touched = [cell.cid for cell in after if cell.cid not in old or (not added_only and cell != old[cell.cid])]
        removed = [cid for cid in old if cid not in new]
        if touched or removed:
            self.take(after, touched, removed)
        if [cell.cid for cell in before if cell.cid in new] != [cell.cid for cell in after if cell.cid in old]:
            self.follow_order(after)
        return touched

    def unread(self, now: list[CellText]) -> list[str]:
        """The labels of the cells that differ from what the agent saw and that it was not told about yet."""
        old = {cell.cid: cell.source for cell in self.cells}
        return [f"c{number}" for number, cell in enumerate(now, 1) if old.get(cell.cid) != cell.source and self.warned.get(cell.cid) != cell.source]

    def told(self, now: list[CellText]) -> None:
        old = {cell.cid: cell.source for cell in self.cells}
        self.warned = {cell.cid: cell.source for cell in now if old.get(cell.cid) != cell.source}

    def differs(self, state) -> bool:
        return next((cell.source for cell in self.cells if cell.cid == state.cid), None) != state.source


def who() -> str:
    from . import explog

    return explog.who_calls.get()


def seen_of(buffer, name: str) -> Seen:
    """What the agent `name` saw of this notebook; at its first call, the notebook as it is."""
    global _seen
    if _seen is None:
        import weakref

        _seen = weakref.WeakKeyDictionary()
    agents = _seen.setdefault(buffer, {})
    if name not in agents:
        agents[name] = Seen(snapshot(buffer.states))
    return agents[name]


def read(pane, states) -> None:
    """A tool answer shows these cells to the calling agent."""
    seen = seen_of(pane.buffer, who())
    now = snapshot(pane.states)
    if len(states) >= len(now):
        seen.cells, seen.warned = now, {}
    else:
        seen.take(now, [state.cid for state in states])


def refuse_unread(pane, state) -> None:
    """Refuse a whole new text for a cell that changed since the calling agent last read it."""
    if seen_of(pane.buffer, who()).differs(state):
        number = state.label.lstrip("c")
        raise ToolError(
            f"{state.label} changed since you last read it (the user edited it, or another agent), and `source` would replace that text unseen. "
            f"Read it again (cells_read with cells \"{number}\", or user_changes), then make the edit on the text it has now"
        )


def changes(pane, arguments: dict) -> str:
    """The agents' `user_changes` tool."""
    seen = seen_of(pane.buffer, who())
    now = snapshot(pane.states)
    changed = "" if arguments.get("reset") is True else changes_text(seen.cells, now)
    seen.cells, seen.warned = now, {}
    if arguments.get("reset") is True:
        return "The mark is set: user changes count from now"
    if not changed:
        return "Nobody else changed the cells since you last read them"
    return clipped(f"Changed by the user (or by another agent) since you last read the cells, cell numbers as they are now:\n\n{changed}", VALUE_LIMIT)


def with_lead(content, lines: list[str]):
    """The tool's answer with `lines` on top."""
    if not lines:
        return content
    lead = "\n".join(lines)
    if isinstance(content, str):
        return f"{lead}\n\n{content}"
    if content and content[0].get("type") == "text":
        return [text_block(f"{lead}\n\n{content[0]['text']}"), *content[1:]]
    return [text_block(lead), *content]


def _marked(name: str, arguments: dict) -> bool:
    return name in ("cell_edit", "cells_edit", "cell_insert") or (name == "fork" and arguments.get("action") == "pull")


def _waiting_note(pane, counts: dict[str, int]) -> list[str]:
    """For cells_run: the cells that ran while a proposal for them waits ran their current text."""
    from . import review

    ran = [state for state in pane.states if state.exec_count != counts.get(state.cid, state.exec_count) or state.status in ("running", "queued")]
    return review.ran_with_current_text(pane.buffer, ran)


async def tool_call(tools, name: str, handler, arguments: dict):
    """Run one tool for the calling agent and keep what it saw, its marks and its news right."""
    try:
        pane = tools._pane(arguments)
    except Exception:
        return await handler(arguments)
    from . import cellmarks, review

    name_of_agent = who()
    buffer = pane.buffer
    seen = seen_of(buffer, name_of_agent)
    before = snapshot(pane.states)
    unread = seen.unread(before) if name in WARNED else []
    counts = {state.cid: state.exec_count for state in pane.states} if name == "cells_run" and review.waiting(buffer) else None
    try:
        content = await handler(arguments)
    finally:
        if name in FOLDED:
            touched = set(seen.own(before, snapshot(pane.states), name in ADDED_ONLY or (name == "fork" and arguments.get("action") == "pull")))
            if touched and _marked(name, arguments):
                cellmarks.set_agent([state for state in pane.states if state.cid in touched], name_of_agent)
    lines = []
    if unread:
        seen.told(before)
        lines.append(f"The user changed {', '.join(unread)} since you last read {'them' if len(unread) > 1 else 'it'}: user_changes shows what")
    if news := review.news(buffer, name_of_agent):
        lines.append(news)
    if counts is not None:
        lines += _waiting_note(pane, counts)
    return with_lead(content, lines)
