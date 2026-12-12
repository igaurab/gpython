"""Runs an agent follows: cells_run with `background`, run_status, run_wait.

A `Run` is one call of the pane's own `run_cells`, with what is needed to say later how far
it is: the cells it will run (worked out as `run_cells` does: the asked cells, the out-of-date
cells they depend on, and the cells below in reactive mode), each cell's run number at the
start, and how much of each cell's output an earlier run_wait already answered with.
`RunBook` keeps the newest runs of each notebook; notebooktools.py holds one per app and
imports this module at the first run. Nothing here is known to the pane.
"""

from __future__ import annotations

import asyncio
import time

RUNS_PER_NOTEBOOK = 12
TAIL_LINES = 10
POLL = 0.05
NEW_OUTPUT_LIMIT = 8000


class Run:
    def __init__(self, number: int, pane, states: list, future: asyncio.Future) -> None:
        self.id = f"r{number}"
        self.pane = pane
        self.states = states
        self.before = {state.cid: state.exec_count for state in states}
        self.future = future
        self.started = time.monotonic()
        self.ended: float | None = None
        self.problem = ""
        self.seen: dict[str, int] = {}
        self.versions: dict[str, int] = {}
        future.add_done_callback(self._over)

    def _over(self, future: asyncio.Future) -> None:
        self.ended = time.monotonic()
        if future.cancelled():
            self.problem = "the run was cancelled"
        elif future.exception() is not None:
            error = future.exception()
            self.problem = f"{type(error).__name__}: {error}"

    @property
    def done(self) -> bool:
        return self.future.done()

    @property
    def elapsed(self) -> float:
        return (self.ended if self.ended is not None else time.monotonic()) - self.started

    def cells(self) -> list:
        """The run's cells that are still in the notebook, in the notebook's order."""
        mine = {state.cid for state in self.states}
        return [state for state in self.pane.states if state.cid in mine]

    def began(self, state) -> bool:
        return state.exec_count != self.before.get(state.cid)

    def phase(self, state) -> str:
        """queued, running, ok or failed; "not run" for a cell the run ended without reaching."""
        if not self.began(state):
            return "not run" if self.done else "queued"
        if state.status == "running":
            return "running"
        return "failed" if state.status == "error" else "ok"

    def has_news(self, plain) -> bool:
        """Did a cell of the run print something since the last `new_output`? The text is looked
        at only when the cell's outputs changed, so waiting on a quiet cell costs nothing."""
        for state in self.cells():
            if not self.began(state) or state.outputs_version == self.versions.get(state.cid):
                continue
            text = plain(state.output_text)
            seen = self.seen.get(state.cid, 0)
            if (text[seen:] if len(text) >= seen else text).strip():
                return True
            self.versions[state.cid] = state.outputs_version
        return False

    def new_output(self, plain) -> list[tuple[str, str]]:
        """(cell label, text) for the output that came since the last call; it counts as read after this."""
        found = []
        for state in self.cells():
            if not self.began(state):
                continue
            self.versions[state.cid] = state.outputs_version
            text = plain(state.output_text)
            seen = self.seen.get(state.cid, 0)
            fresh = text[seen:] if len(text) >= seen else text
            self.seen[state.cid] = len(text)
            if fresh.strip():
                found.append((state.label, fresh.strip("\n")))
        return found


def planned(pane, states: list) -> list:
    """The cells `pane.run_cells` will run for these roots, by the rules it uses itself."""
    graph = pane.graph()
    by_id = {state.cid: state for state in pane.states if state.kind == "code"}
    roots = [state.cid for state in states if state.cid in by_id]
    roots = graph.expand_roots(roots + pane._stale_ancestors(graph, by_id, roots))
    order = graph.sort(set(roots)) if pane.app.lazy else graph.run_order(roots)
    return [by_id[cid] for cid in order if cid in by_id]


class RunBook:
    """The runs agents started, the newest last; at most RUNS_PER_NOTEBOOK for one notebook."""

    def __init__(self) -> None:
        self.runs: list[Run] = []
        self._count = 0

    def start(self, pane, states: list) -> Run:
        cells = planned(pane, states)
        self._count += 1
        run = Run(self._count, pane, cells, asyncio.ensure_future(pane.run_cells([state.cid for state in states])))
        self.runs.append(run)
        self._trim(pane.buffer)
        return run

    def _trim(self, buffer) -> None:
        """Drop the oldest ended runs of this notebook over the cap, and the runs of notebooks no window shows any more."""
        mine = [run for run in self.runs if run.pane.buffer is buffer]
        old = [run for run in mine[:-RUNS_PER_NOTEBOOK] if run.done]
        closed = [run for run in self.runs if run.done and not run.pane.buffer.views]
        self.runs = [run for run in self.runs if run not in old and run not in closed]

    def forget(self, buffer) -> None:
        """The notebook closed: its runs go with it."""
        self.runs = [run for run in self.runs if run.pane.buffer is not buffer]

    def find(self, wanted, buffer) -> Run | None:
        """The run with this id ("r3" or 3) in any notebook, or the newest run of `buffer`."""
        if wanted is None or wanted == "":
            return next((run for run in reversed(self.runs) if run.pane.buffer is buffer), None)
        name = str(wanted).strip().lower()
        name = name if name.startswith("r") else f"r{name}"
        return next((run for run in self.runs if run.id == name), None)

    def known(self) -> str:
        return ", ".join(run.id for run in self.runs) or "none"


def state_of(run: Run, asking, paused: bool) -> str:
    """The run in a word: running, waiting for input, paused in the debugger, ended, failed."""
    if run.done:
        return "failed" if run.problem or any(run.phase(state) == "failed" for state in run.cells()) else "ended"
    if paused:
        return "paused in the debugger"
    if asking is not None and any(state.label == asking.where and state.status == "running" for state in run.cells()):
        return "waiting for input"
    return "running"


def head_text(run: Run, asking, paused: bool) -> str:
    """Where the run is: its state, the time it took so far, and its cells by phase."""
    state = state_of(run, asking, paused)
    time_text = f"took {run.elapsed:.1f} s" if run.done else f"{run.elapsed:.1f} s so far"
    lines = [f"run {run.id} in {run.pane.name}: {state}, {time_text}"]
    phases: dict[str, list[str]] = {}
    for cell in run.cells():
        phase = run.phase(cell)
        took = f" {cell.duration:.2f}s" if phase in ("ok", "failed") and cell.duration is not None else ""
        phases.setdefault(phase, []).append(f"{cell.label}{took}")
    lines += [f"{phase}: {', '.join(phases[phase])}" for phase in ("ok", "failed", "running", "queued", "not run") if phase in phases]
    if run.problem:
        lines.append(f"gpython could not finish the run: {run.problem}")
    if state == "waiting for input":
        lines.append(f"{asking.where} waits for {'a password' if asking.password else 'input'}, the prompt is {asking.prompt!r}: answer with input_reply")
    if state == "paused in the debugger":
        lines.append("The debugger paused the run: use debug with action locals, next, continue or stop")
    pictures = [f"{cell.label} ({len(cell.images)})" for cell in run.cells() if run.began(cell) and run.done and cell.images]
    if pictures:
        lines.append(f"pictures: {', '.join(pictures)}; cells_read or cell_output returns them")
    return "\n".join(lines)


def started_text(run: Run) -> str:
    cells = ", ".join(state.label for state in run.cells())
    return f"Started run {run.id}: {cells}. run_wait with `until` \"output\" answers when it prints something new, run_status says where it is"


def status_text(run: Run, asking, paused: bool, plain) -> str:
    """run_status: the head, and the last lines of what the running cell printed (nothing counts as read)."""
    lines = [head_text(run, asking, paused)]
    for cell in run.cells():
        if run.phase(cell) != "running":
            continue
        output = plain(cell.output_text).rstrip().splitlines()
        if output:
            lines.append(f"-- {cell.label} output, the last {min(TAIL_LINES, len(output))} of {len(output)} lines")
            lines += output[-TAIL_LINES:]
        else:
            lines.append(f"-- {cell.label} has no output yet")
    return "\n".join(lines)


def _clipped_tail(text: str, limit: int = NEW_OUTPUT_LIMIT) -> str:
    """The end of `text` when it is longer than `limit`: in a log the newest lines matter."""
    if len(text) <= limit:
        return text
    return f"… {len(text) - limit} characters before this left out (cell_output reads them) …\n{text[-limit:]}"


def news_text(run: Run, asking, paused: bool, plain, waited: str = "") -> str:
    """run_wait: the head, then only the output that came since the last run_wait."""
    lines = [head_text(run, asking, paused)]
    fresh = run.new_output(plain)
    for label, text in fresh:
        lines += [f"-- new output of {label}", _clipped_tail(text)]
    if not fresh:
        lines.append("-- no new output since the last run_wait")
    if waited and not run.done:
        lines.append(waited)
    return "\n".join(lines)


async def wait(run: Run, timeout: float, until: str, asking, paused, plain) -> bool:
    """Wait for the end of the run, for a prompt or a debugger pause (`asking()` and `paused()`
    say so), with `until` "output" for something new in a cell's output, or for `timeout`
    seconds. False when the time ran out first."""
    deadline = time.monotonic() + timeout
    while True:
        if run.done or asking() is not None or paused() is not None:
            return True
        if until == "output" and run.has_news(plain):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.wait({run.future}, timeout=POLL)
