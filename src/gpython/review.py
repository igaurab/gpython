"""Review mode: an agent's change of a cell waits until the user accepts or rejects it.

Off by default. `:agent review on` (config: `[agent] review = true`) turns it on for a gpython
with a window; `gpython serve` and `gpython mcp FILE` have no user to ask, so there edits
always apply (`no_window`).

With review on, cell_edit, cells_edit, cell_insert and cell_delete change nothing. Each makes
a `Proposal` in the notebook's `Book` and answers at once (`Proposed to the user (#3): waiting
for accept or reject`); the agent goes on. The cell's header says ` ± proposal claude-code`
(cellmarks.py; a proposed new cell marks the cell it would follow). `:proposals` lists them
with the diff of each (proposalview.py); `:accept [N | all]` and `:reject [N | all]` decide
without the list.

Accept makes the change the way the tool would have: through the cell's editor (one undo
step), `pane._insert` or `pane._remove_cells`, and the cell gets the agent's mark. A proposal
is stale when its cell's text is not the text it was made on. A stale `old` / `new` proposal
replaces `old` in the text the cell has now when it occurs once there, else accept refuses; a
stale whole text replaces the cell's text (the list shows the diff against the text of now).
Both decisions are written to the experiment log (explog.py) with who proposed.

The agent learns the outcome from the first line of its next tool answer (`The user accepted
#3 and rejected #4`) and from the `proposals` tool. Proposals live in memory: they are gone
when gpython closes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .notebooktools import ToolError

RECENT = 20
KEPT = 200
WORDS = {"accepted": "accepted", "rejected": "rejected", "gone": "dropped (its cell is gone)"}

no_window = False
_books = None


class ReviewError(Exception):
    """The decision cannot be made as asked; the message goes to the user."""


@dataclass
class Proposal:
    """One change that waits. `kind` is edit, insert or delete. `cid` is the cell (for insert:
    the cell it follows, None for the first place), `base` the cell's text when it was made,
    `text` the proposed text, `old` and `new` the piece an edit replaces when it was given so."""

    id: int
    who: str
    kind: str
    cid: str | None
    base: str = ""
    text: str = ""
    old: str | None = None
    new: str | None = None
    cell_kind: str = "code"
    after: int = 0
    outcome: str = "waiting"
    told: bool = False


class Book:
    """The proposals of one notebook, oldest first."""

    def __init__(self) -> None:
        self.proposals: list[Proposal] = []
        self.last = 0

    def add(self, who: str, kind: str, cid: str | None, **fields) -> Proposal:
        self.last += 1
        proposal = Proposal(self.last, who, kind, cid, **fields)
        self.proposals.append(proposal)
        decided = [old for old in self.proposals if old.outcome != "waiting"]
        for old in decided[: max(0, len(decided) - KEPT)]:
            self.proposals.remove(old)
        return proposal

    def waiting(self) -> list[Proposal]:
        return [proposal for proposal in self.proposals if proposal.outcome == "waiting"]


def is_on(settings: dict | None = None) -> bool:
    if no_window:
        return False
    if settings is None:
        from . import config

        settings = config.load()
    return settings.get("agent.review") is True


def set_on(on: bool) -> None:
    from . import config

    config.save({"agent.review": on})


def describe_mode() -> str:
    if no_window:
        return "agent review = off: gpython runs with no window, so agents' edits always apply"
    return "agent review = on: an agent's edits wait for :accept or :reject (:proposals lists them)" if is_on() else "agent review = off: an agent's edits apply at once. :agent review on makes them wait for you"


def book_of(buffer, make: bool = True) -> Book | None:
    global _books
    if _books is None:
        import weakref

        _books = weakref.WeakKeyDictionary()
    book = _books.get(buffer)
    if book is None and make:
        book = _books[buffer] = Book()
    return book


def waiting(buffer) -> list[Proposal]:
    book = book_of(buffer, make=False)
    return book.waiting() if book is not None else []


def _who() -> str:
    from . import explog

    return explog.who_calls.get()


def _state_of(buffer, proposal: Proposal):
    return next((state for state in buffer.states if state.cid == proposal.cid), None)


def _marked_state(buffer, proposal: Proposal):
    """The cell whose header shows the proposal: its cell; for a new cell the one it would follow."""
    state = _state_of(buffer, proposal)
    if state is None and proposal.kind == "insert" and buffer.states:
        return buffer.states[0]
    return state


def remark(buffer) -> None:
    """Paint the proposal marks again: one per cell that has proposals waiting."""
    from . import cellmarks

    words: dict[str, list[Proposal]] = {}
    for proposal in waiting(buffer):
        state = _marked_state(buffer, proposal)
        if state is not None:
            words.setdefault(state.cid, []).append(proposal)
    for state in buffer.states:
        found = words.get(state.cid)
        if found is None:
            if state.marks is not None and state.marks.proposal:
                cellmarks.change(state, proposal="")
            continue
        cellmarks.change(state, proposal=f"proposal {found[0].who[:cellmarks.NAME_WIDTH]}" if len(found) == 1 else f"{len(found)} proposals")


def stale(buffer, proposal: Proposal) -> bool:
    """The cell's text is not the text the proposal was made on."""
    state = _state_of(buffer, proposal)
    return proposal.kind != "insert" and state is not None and state.source != proposal.base


def where(buffer, proposal: Proposal) -> str:
    """`edit c2`, `new code cell after c3`, `delete c4`."""
    state = _state_of(buffer, proposal)
    if proposal.kind == "insert":
        place = "first" if proposal.cid is None else f"after {state.label}" if state is not None else f"at place {min(proposal.after, len(buffer.states)) + 1}"
        return f"new {proposal.cell_kind} cell {place}"
    return f"{proposal.kind} {state.label if state is not None else 'a cell that is gone'}"


def row_text(buffer, proposal: Proposal) -> str:
    """One line of the list: `#3  claude-code  edit c2  (stale: the cell changed since)`."""
    line = f"#{proposal.id}  {proposal.who}  {where(buffer, proposal)}"
    if proposal.outcome != "waiting":
        return f"{line}  {WORDS[proposal.outcome]}"
    if proposal.kind != "insert" and _state_of(buffer, proposal) is None:
        return f"{line}  (cannot be accepted)"
    return f"{line}  (stale: the cell changed since)" if stale(buffer, proposal) else line


def _text_now(proposal: Proposal, current: str) -> str | None:
    """The text an accepted edit gives a cell that has `current` now; None when it does not fit any more."""
    if current == proposal.base or proposal.old is None:
        return proposal.text
    return current.replace(proposal.old, proposal.new or "") if current.count(proposal.old) == 1 else None


def _diff(before: str, after: str, label: str) -> str:
    import difflib

    return "\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(), f"{label} now", f"{label} proposed", lineterm="", n=3))


def diff_text(buffer, proposal: Proposal) -> str:
    """What accepting would do, as the user reads it under the list."""
    state = _state_of(buffer, proposal)
    head = f"#{proposal.id} from {proposal.who}: {where(buffer, proposal)}"
    if proposal.kind == "insert":
        return "\n".join([head, "", *[f"+{line}" for line in proposal.text.splitlines() or [""]]])
    if state is None:
        return f"{head}\n\nThe cell is not in the notebook any more: reject this proposal (x)"
    if proposal.kind == "delete":
        note = "\nThe cell changed since the agent asked to delete it" if stale(buffer, proposal) else ""
        return "\n".join([head + note, "", *[f"-{line}" for line in state.source.splitlines() or [""]]])
    text = _text_now(proposal, state.source)
    if text is None:
        return f"{head}\n\nStale: the cell changed since, and the text the agent wanted to replace is not there one time any more. It was:\n\n{proposal.old}\n\nwith:\n\n{proposal.new}"
    note = "\nStale: the cell changed since the proposal. This is the diff against the text it has now" if stale(buffer, proposal) else ""
    return f"{head}{note}\n\n{_diff(state.source, text, state.label)}"


def _proposed(proposal: Proposal, what: str) -> str:
    return f"Proposed to the user (#{proposal.id}): waiting for accept or reject. {what}. The proposals tool shows the outcome; your next tool answer says it too"


def propose_edits(pane, edits: list[tuple]) -> str:
    """cell_edit and cells_edit with review on: one proposal per cell. `edits` holds
    (state, new text, old, new); old and new are None for a whole text."""
    book = book_of(pane.buffer)
    made = [book.add(_who(), "edit", state.cid, base=state.source, text=text, old=old, new=new) for state, text, old, new in edits]
    remark(pane.buffer)
    _tell_user(pane, made)
    labels = ", ".join(state.label for state, *_ in edits)
    if len(made) == 1:
        return _proposed(made[0], f"{labels} keeps its text until then")
    numbers = ", ".join(f"#{proposal.id}" for proposal in made)
    return f"Proposed to the user ({numbers}): waiting for accept or reject. {labels} keep their text until then. The proposals tool shows the outcome; your next tool answer says it too"


def propose_insert(pane, after: int, source: str, kind: str, run: bool) -> str:
    anchor = pane.states[after - 1] if after else None
    proposal = book_of(pane.buffer).add(_who(), "insert", anchor.cid if anchor is not None else None, text=source, cell_kind=kind, after=after)
    remark(pane.buffer)
    _tell_user(pane, [proposal])
    return _proposed(proposal, "The cell is not in the notebook until then, so the cell numbers did not change" + (" and nothing ran" if run else ""))


def propose_delete(pane, state) -> str:
    proposal = book_of(pane.buffer).add(_who(), "delete", state.cid, base=state.source)
    remark(pane.buffer)
    _tell_user(pane, [proposal])
    return _proposed(proposal, f"{state.label} stays until then")


def _tell_user(pane, made: list[Proposal]) -> None:
    try:
        what = where(pane.buffer, made[0]) if len(made) == 1 else f"{len(made)} changes"
        pane.notify(f"{made[0].who} proposes: {what}. :proposals shows it; :accept or :reject on the cell", title="Proposal", timeout=6)
    except Exception:
        pass


def ran_with_current_text(buffer, ran: list) -> list[str]:
    """One line for each cell that ran while a proposed edit of it waits."""
    lines = []
    for state in ran:
        numbers = [f"#{proposal.id}" for proposal in waiting(buffer) if proposal.kind == "edit" and proposal.cid == state.cid]
        if numbers:
            lines.append(f"{state.label} has a proposal waiting ({', '.join(numbers)}): it ran with its current text, not the proposed one")
    return lines


def _joined(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def news(buffer, who: str) -> str:
    """`The user accepted #3 and rejected #4`: the decisions this agent was not told yet, once."""
    book = book_of(buffer, make=False)
    if book is None:
        return ""
    fresh = [proposal for proposal in book.proposals if proposal.who == who and proposal.outcome != "waiting" and not proposal.told]
    if not fresh:
        return ""
    parts = []
    for outcome in ("accepted", "rejected"):
        numbers = [f"#{proposal.id}" for proposal in fresh if proposal.outcome == outcome]
        if numbers:
            parts.append(f"{outcome} {_joined(numbers)}")
    line = f"The user {_joined(parts)}" if parts else ""
    gone = [f"#{proposal.id}" for proposal in fresh if proposal.outcome == "gone"]
    if gone:
        line = f"{line}. {_joined(gone)} dropped: the cell is gone".lstrip(". ")
    for proposal in fresh:
        proposal.told = True
    return line


def tool(pane, arguments: dict) -> str:
    """The agents' `proposals` tool: what waits, and how this agent's recent ones ended."""
    if (arguments.get("action") or "list") != "list":
        raise ToolError("`action` must be list")
    buffer, who = pane.buffer, _who()
    book = book_of(buffer, make=False)
    lines = ["Review mode is on: your edits wait for the user's accept or reject" if is_on() else "Review mode is off: your edits apply at once"]
    pending = book.waiting() if book is not None else []
    if pending:
        lines.append(f"Waiting ({len(pending)}):")
        lines += [row_text(buffer, proposal) for proposal in pending]
    else:
        lines.append("No proposal is waiting")
    mine = [proposal for proposal in (book.proposals if book is not None else []) if proposal.who == who and proposal.outcome != "waiting"][-RECENT:]
    if mine:
        lines.append("Your decided ones, the newest last:")
        lines += [f"#{proposal.id}  {proposal.kind}  {WORDS[proposal.outcome]}" for proposal in mine]
        for proposal in mine:
            proposal.told = True
    return "\n".join(lines)


async def _log(pane, proposal: Proposal, verb: str, what: str, records: list[dict]) -> None:
    """One entry in the experiment log: the user's decision and who proposed. Never raises."""
    try:
        from . import config, explog

        if not explog._is_on(config.load()):
            return
        entry = explog._entry("user", "note", {})
        entry.update(status="note", text=f"{verb} proposal #{proposal.id} from {proposal.who}: {what}", cells=records)
        await explog._keep(explog.log_of(pane), entry)
    except Exception:
        pass


def _record(state, before: str | None = None, **flags) -> dict:
    record = {"cell": state.label, "id": state.cid, "kind": state.kind, "source": state.source, **flags}
    if before is not None:
        record["before"] = before
    return record


def _refused_in_fork(pane, states: list, what: str, at: int | None = None) -> None:
    if pane.buffer.fork is not None:
        from . import forks

        reason = forks.refusal(pane, states, what, at)
        if reason is not None:
            raise ReviewError(reason)


async def _on_screen(pane, state) -> None:
    """The cell on screen with its editor, so the change is one step of the undo timeline."""
    widget = pane.widget_of(state)
    if widget is None or widget._editor is None:
        widget = pane._reveal(state)
        await widget._mounted_event.wait()


async def _apply(tools, pane, proposal: Proposal) -> dict:
    """Make the proposed change. Returns the cell's record for the log. Raises ReviewError."""
    buffer = pane.buffer
    state = _state_of(buffer, proposal)
    if proposal.kind == "insert":
        from .cell import CellSnapshot

        index = buffer.states.index(state) + 1 if state is not None else 0 if proposal.cid is None else min(proposal.after, len(buffer.states))
        _refused_in_fork(pane, [], "add a cell", index)
        states = pane.states
        anchor = states[index - 1] if index else (states[0] if states else None)
        with tools._focus_kept():
            widget = await pane._insert(anchor, above=index == 0 and bool(states), snapshot=CellSnapshot(index, proposal.text, proposal.cell_kind, False, []))
        return _record(widget.state, added=True)
    if state is None:
        proposal.outcome = "gone"
        raise ReviewError(f"#{proposal.id} is dropped: its cell is not in the notebook any more")
    if proposal.kind == "delete":
        _refused_in_fork(pane, [state], "delete")
        record = _record(state, removed=True)
        with tools._focus_kept():
            await pane._remove_cells([state])
        return record
    before = state.source
    text = _text_now(proposal, before)
    if text is None:
        raise ReviewError(f"#{proposal.id} does not fit any more: {state.label} changed since, and the text the agent wanted to replace is not there one time. Reject it (:reject {proposal.id}) and ask the agent again")
    _refused_in_fork(pane, [state], "change")
    if text != before:
        await _on_screen(pane, state)
        await tools._set_source(pane, state, text)
    return _record(state, before=before)


async def accept(app, pane, proposal: Proposal) -> str:
    """Make the change, mark the cell as the agent's, tell the log. Raises ReviewError when it cannot be made."""
    from . import cellmarks, userchanges
    from .agenttools import snapshot
    from .notebooktools import NotebookTools

    if proposal.outcome != "waiting":
        raise ReviewError(f"#{proposal.id} is already {WORDS[proposal.outcome]}")
    buffer = pane.buffer
    before, what = snapshot(buffer.states), where(buffer, proposal)
    try:
        record = await _apply(NotebookTools(app), pane, proposal)
    except ReviewError:
        remark(buffer)
        raise
    proposal.outcome = "accepted"
    touched = set(userchanges.seen_of(buffer, proposal.who).own(before, snapshot(buffer.states)))
    cellmarks.set_agent([state for state in buffer.states if state.cid in touched], proposal.who)
    remark(buffer)
    await _log(pane, proposal, "accepted", what, [record])
    return f"Accepted #{proposal.id} from {proposal.who}: {record['cell']} {'removed' if record.get('removed') else 'added' if record.get('added') else 'changed'}. u takes it back"


async def reject(pane, proposal: Proposal) -> str:
    if proposal.outcome != "waiting":
        raise ReviewError(f"#{proposal.id} is already {WORDS[proposal.outcome]}")
    what = where(pane.buffer, proposal)
    proposal.outcome = "rejected"
    state = _state_of(pane.buffer, proposal)
    remark(pane.buffer)
    await _log(pane, proposal, "rejected", what, [_record(state)] if state is not None and proposal.kind != "insert" else [])
    return f"Rejected #{proposal.id} from {proposal.who}"


async def decide_all(app, pane, accepted: bool) -> str:
    """Accept or reject every waiting proposal, the oldest first. Returns what to tell the user."""
    done, problems = 0, []
    for proposal in waiting(pane.buffer):
        try:
            await (accept(app, pane, proposal) if accepted else reject(pane, proposal))
            done += 1
        except ReviewError as error:
            problems.append(str(error))
    word = "Accepted" if accepted else "Rejected"
    return ". ".join([f"{word} {done} proposal{'' if done == 1 else 's'}", *problems])


def _for_cell(buffer, state) -> list[Proposal]:
    return [proposal for proposal in waiting(buffer) if (marked := _marked_state(buffer, proposal)) is not None and marked.cid == state.cid]


async def decide_command(app, pane, accepted: bool, arg: str) -> str:
    """`:accept` and `:reject`: with nothing the oldest proposal of the current cell, with N
    proposal #N, with `all` every one of the notebook. Raises ReviewError with a message."""
    word = arg.strip().lstrip("#")
    name = "accept" if accepted else "reject"
    pending = waiting(pane.buffer)
    if not pending:
        raise ReviewError("No proposal is waiting")
    if word == "all":
        return await decide_all(app, pane, accepted)
    if word.isdigit():
        proposal = next((found for found in pending if found.id == int(word)), None)
        if proposal is None:
            raise ReviewError(f"No waiting proposal #{word}. Waiting: {', '.join(f'#{found.id}' for found in pending)}")
    elif word:
        raise ReviewError(f":{name} takes a proposal's number or all, not {word}")
    else:
        cell = pane.current_cell()
        here = _for_cell(pane.buffer, cell.state) if cell is not None else []
        if not here:
            raise ReviewError(f"This cell has no proposal. :proposals lists them; :{name} N takes one by number")
        proposal = here[0]
    return await (accept(app, pane, proposal) if accepted else reject(pane, proposal))
