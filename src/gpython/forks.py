"""Forks: try different code from the same starting state, side by side, and compare.

`:fork NAME` on a cell makes that cell the fork point. The fork is a real notebook file next
to the original (`sort.ipynb` → `sort.fork-NAME.ipynb`) with all the cells of the original:
the cells up to the fork point are shared with the original and locked in the fork, the cells
below are the fork's own copy. The fork has its own kernel, which starts from a checkpoint
(checkpoints.py) made at the fork point, so the shared cells show as run and do not run again.

What makes the file a fork is kept outside it, in ~/.gpython/forks/<fork path>.json (the
parent file, the fork's name, the number of shared cells, their text and the text of the
original's cells below at fork time), so the file stays a normal notebook. The checkpoint it
starts from is in the fork's own checkpoint folder: `:restore` and `:fork restart` use it, and
the checkpoints of the original are not touched.

Each fork is a notebook with a kernel of its own: a value that cannot be pickled does not
cross into a fork (its cell runs again there), and three forks of big data are three copies
of it in memory. `max_kernels` in the `[fork]` table of the config caps the forks open at once.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

SIGN = "⑂"
LOCK_MARK = "  🔒"
POINT_MARK = "  🔒 fork point"
CHANGED_MARK = "  changed"
DEFAULT_MAX_KERNELS = 4
ACTIONS = ("create", "list", "compare", "diff", "promote", "drop", "pull", "sync", "restart")
RESERVED = {*ACTIONS, "ls", "original"}
EVAL_TIMEOUT = 15
START_TIMEOUT = 180
SAY_AGAIN_AFTER = 1.5
MARK_DELAY = 0.5

VALUES_CODE = r'''
def _gp_fork_values(expressions):
    import json
    found = []
    for expression in expressions:
        try:
            found.append(repr(eval(expression, globals()))[:300])
        except Exception as error:
            found.append(f"{type(error).__name__}: {error}"[:300])
    print("\n" + json.dumps(found))
'''

_quiet: set[str] = set()
_said_at = 0.0


class ForkError(Exception):
    """The fork cannot be made or used as asked; the message is for the user."""


@dataclass
class Fork:
    name: str
    file: str
    parent: str
    point: int
    shared: list[dict]
    base: list[dict]
    checkpoint: str = ""
    created: float = 0.0
    out_of_sync: bool = field(default=False, compare=False)
    _timer: object = field(default=None, compare=False, repr=False)

    @property
    def path(self) -> Path:
        return Path(self.file)

    @property
    def parent_path(self) -> Path:
        return Path(self.parent)

    @property
    def point_label(self) -> str:
        return f"c{self.point}"

    def edited(self, pane) -> None:
        """The fork's text changed: its `changed` marks are worked out again, once the typing pauses."""
        if self._timer is not None:
            self._timer.stop()
        self._timer = pane.set_timer(MARK_DELAY, lambda: mark_cells(pane))


def folder() -> Path:
    from . import sidecar

    return sidecar.home() / "forks"


def record_file(path: Path) -> Path:
    from . import sidecar

    return folder() / f"{sidecar._path_name(path)}.json"


def fork_path(parent: Path, name: str) -> Path:
    return parent.with_name(f"{parent.stem}.fork-{name}{parent.suffix}")


def _cells_of(specs) -> list[dict]:
    return [{"source": spec.source, "kind": spec.kind} for spec in specs]


def write_record(fork: Fork) -> None:
    from .config import write_atomically

    data = {"name": fork.name, "file": fork.file, "parent": fork.parent, "point": fork.point, "shared": fork.shared, "base": fork.base, "checkpoint": fork.checkpoint, "created": fork.created}
    write_atomically(record_file(fork.path), json.dumps(data))


def remove_record(fork: Fork) -> None:
    try:
        record_file(fork.path).unlink(missing_ok=True)
    except OSError:
        pass


def records() -> list[Fork]:
    """Every fork gpython knows whose file is still there, oldest first. Never raises."""
    found = []
    try:
        files = sorted(folder().glob("*.json"))
    except OSError:
        return []
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            fork = Fork(
                name=str(data["name"]), file=str(data["file"]), parent=str(data["parent"]), point=int(data["point"]),
                shared=list(data["shared"]), base=list(data["base"]), checkpoint=str(data.get("checkpoint", "")), created=float(data.get("created", 0)),
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if fork.path.is_file():
            found.append(fork)
    return sorted(found, key=lambda fork: fork.created)


def record_of(path: Path | None) -> Fork | None:
    if path is None:
        return None
    resolved = str(path.resolve())
    return next((fork for fork in records() if fork.file == resolved), None)


def forks_of(path: Path | None) -> list[Fork]:
    if path is None:
        return []
    resolved = str(path.resolve())
    return [fork for fork in records() if fork.parent == resolved]


def max_kernels() -> int:
    from . import config

    value = config.load().get("fork.max_kernels", DEFAULT_MAX_KERNELS)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else DEFAULT_MAX_KERNELS


def open_forks(app) -> list:
    return [pane for pane in app.workspace.notebooks() if pane.buffer.fork is not None]


def _room_for_a_kernel(app) -> None:
    limit = max_kernels()
    live = open_forks(app)
    if len(live) >= limit:
        names = ", ".join(pane.buffer.fork.name for pane in live)
        raise ForkError(
            f"{limit} forks are open ({names}), each with a kernel of its own, and that is the limit. "
            "Close one (:bd) or drop one (:fork drop NAME); max_kernels in the [fork] table of the config raises the limit"
        )


def _open_pane(app, path: Path):
    target = path.resolve()
    return next((pane for pane in app.workspace.notebooks() if pane.path is not None and pane.path.resolve() == target), None)


def _parent_sources(app, fork: Fork) -> list[str] | None:
    """The text of the original's cells as they are now: in its window when open, else in its file."""
    pane = _open_pane(app, fork.parent_path)
    if pane is not None:
        return [state.source for state in pane.states]
    if not fork.parent_path.is_file():
        return None
    from . import notebook

    try:
        return [spec.source for spec in notebook.load_cells(fork.parent_path)[0]]
    except Exception:
        return None


def _differs(app, fork: Fork) -> bool:
    sources = _parent_sources(app, fork)
    return sources is not None and sources[: fork.point] != [cell["source"] for cell in fork.shared]


def changed_cells(fork: Fork, own_sources: list[str]) -> list[bool]:
    """For each of the fork's own cells: True when it is not a cell the original had at fork time."""
    from difflib import SequenceMatcher

    base = [cell["source"] for cell in fork.base]
    changed = [True] * len(own_sources)
    for tag, _, _, low, high in SequenceMatcher(None, base, own_sources, autojunk=False).get_opcodes():
        if tag == "equal":
            changed[low:high] = [False] * (high - low)
    return changed


def mark_cells(pane) -> None:
    """Paint the fork's marks into the cell headers: locked, fork point, changed."""
    fork = pane.buffer.fork
    states = pane.states
    if fork is None:
        for state in states:
            if state.locked or state.fork_mark:
                state.set_fork_mark("", False)
        return
    point = min(fork.point, len(states))
    changed = changed_cells(fork, [state.source for state in states[point:]])
    for index, state in enumerate(states):
        if index < point:
            state.set_fork_mark(POINT_MARK if index == point - 1 else LOCK_MARK, True)
        else:
            state.set_fork_mark(CHANGED_MARK if changed[index - point] else "", False)


def _title(fork: Fork | None, children: int) -> str:
    if fork is not None:
        late = " · the original changed (:fork sync)" if fork.out_of_sync else ""
        return f"  {SIGN} {fork.name} ← {fork.parent_path.name} @ {fork.point_label}{late}"
    if children:
        return f"  ● original · {children} fork{'s' if children != 1 else ''}"
    return ""


def _attach(pane, known: list[Fork], quiet: bool) -> None:
    buffer = pane.buffer
    if pane.path is None:
        return
    resolved = str(pane.path.resolve())
    mine = next((fork for fork in known if fork.file == resolved), None)
    first = buffer.fork is None
    if mine is not None:
        if buffer.fork is not None:
            mine._timer = buffer.fork._timer
        mine.out_of_sync = _differs(pane.app, mine)
        buffer.fork = mine
    else:
        buffer.fork = None
    if mine is not None or not first:
        mark_cells(pane)
    title = _title(mine, sum(1 for fork in known if fork.parent == resolved))
    if title != buffer.fork_title:
        buffer.fork_title = title
        for view in buffer.views:
            view.render_status()
    if mine is not None and first and not quiet and resolved not in _quiet:
        note = f"This is the fork {mine.name} of {mine.parent_path.name}. Its cells up to {mine.point_label} are the original's and are locked here. :fork restart loads the state it starts from"
        if mine.out_of_sync:
            note += f". {mine.parent_path.name} changed up to there since: :fork sync takes its cells again"
        pane.notify(note, title="Fork", timeout=10)


def attach(pane, quiet: bool = False) -> None:
    """A notebook was opened: when its file is a fork, or has forks, say so in the title line and the cell headers."""
    try:
        if not folder().is_dir():
            return
    except OSError:
        return
    _attach(pane, records(), quiet)
    pane.app.update_status()


def retitle(app) -> None:
    """Forks were made, dropped or saved: every open notebook shows again what it is."""
    known = records()
    for pane in app.workspace.notebooks():
        _attach(pane, known, True)
    app.update_status()


def saved(pane) -> None:
    retitle(pane.app)


def say_locked(holder, states: list, what: str, at: int | None = None) -> bool:
    """True, with a note that says where to make the change instead, when it would touch a
    shared cell of a fork (`states`) or put a cell among them (position `at`)."""
    global _said_at
    pane = holder if hasattr(holder, "buffer") else getattr(holder, "pane", None)
    fork = pane.buffer.fork if pane is not None else None
    locked = [state for state in states if state.locked]
    among = fork is not None and at is not None and at < fork.point
    if not locked and not among:
        return False
    now = time.monotonic()
    if what == "change" and now - _said_at < SAY_AGAIN_AFTER:
        return True
    _said_at = now
    holder.notify(lock_reason(fork, locked, what), title="Fork", severity="warning", timeout=6)
    return True


def lock_reason(fork: Fork | None, locked: list, what: str) -> str:
    parent = fork.parent_path.name if fork is not None else "the original"
    if locked:
        labels = ", ".join(state.label for state in locked)
        return f"{labels} {'is' if len(locked) == 1 else 'are'} shared with {parent} and locked in this fork. To {what} {'it' if len(locked) == 1 else 'them'}, do that in {parent}, then :fork sync here"
    return f"The cells up to {fork.point_label} are shared with {parent} and locked in this fork: nothing is added or moved there. Do that in {parent}, then :fork sync here"


def refusal(pane, states: list, what: str, at: int | None = None) -> str | None:
    """Why the change is refused in this fork, or None: for the agents' tools, which answer with it."""
    fork = pane.buffer.fork
    if fork is None:
        return None
    locked = [state for state in states if state.locked]
    if locked or (at is not None and at < fork.point):
        return lock_reason(fork, locked, what)
    return None


def _valid_name(name: str) -> str:
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ForkError("A fork needs a name of letters, digits, - and _: :fork quicksort")
    if name.lower() in RESERVED:
        raise ForkError(f"{name} is a :fork command, so it cannot be a fork's name")
    return name


async def _ready(pane) -> None:
    import asyncio

    try:
        await asyncio.wait_for(pane.loaded.wait(), START_TIMEOUT)
        await asyncio.wait_for(pane._booted.wait(), START_TIMEOUT)
    except asyncio.TimeoutError as error:
        raise ForkError(f"The kernel of {pane.name} did not start in {START_TIMEOUT} s") from error
    if not pane.kernel.ready.is_set():
        raise ForkError(f"The kernel of {pane.name} did not start. The fork is open; :fork restart tries again")


async def _show(app, path: Path, focus: bool):
    """Open the fork's file in a tab (or go to it when it is open). Without `focus` the window the user is in stays the active one."""
    existing = _open_pane(app, path)
    if existing is None:
        _room_for_a_kernel(app)
    previous = app.workspace.active
    resolved = str(path.resolve())
    _quiet.add(resolved)
    try:
        pane = await app.open_file(path, "tab")
        if pane is None:
            raise ForkError(f"Could not open {path}")
        attach(pane, quiet=True)
    finally:
        _quiet.discard(resolved)
    if not focus:
        await pane.loaded.wait()
        _stay_in(app, previous, pane)
    return pane


def _stay_in(app, window, other) -> None:
    """Make `window` the active one again after `other` was opened or worked on for an agent.
    A pane takes the focus when it has loaded, which can be after it was opened."""
    if window is None or window is other or not window.is_attached:
        return
    if app.workspace.active is not window:
        app.workspace.set_active(window)
    focused = app.focused
    if focused is None or focused is other or other in focused.ancestors:
        window.focus_pane()


async def restart(pane) -> str:
    """A fresh kernel with the state the fork starts from: the checkpoint at its fork point."""
    from . import checkpoints

    fork = pane.buffer.fork
    if fork is None:
        raise ForkError("This notebook is not a fork. :restore goes back to a checkpoint")
    await _ready(pane)
    checkpoints.attach_stored(pane.buffer)
    point = min(fork.point, len(pane.states))
    state = pane.states[point - 1]
    start = next((record for record in checkpoints.read_all(pane.path) if record.key == fork.checkpoint), None)
    if start is not None and (state.checkpoint is None or state.checkpoint.key != start.key):
        for other in pane.states:
            if other.checkpoint is not None and other.checkpoint.key == start.key:
                other.set_checkpoint(None)
        state.set_checkpoint(start)
    if state.checkpoint is None:
        raise ForkError(f"The state this fork starts from is not on disk (any more). Run its cells from the top, or :fork sync to take it from {fork.parent_path.name} again")
    try:
        return await checkpoints.restore(pane, state)
    except checkpoints.CheckpointError as error:
        raise ForkError(str(error)) from error


def _bare(spec):
    import dataclasses

    return dataclasses.replace(spec, outputs=[], execution_count=None, duration=None, outdated=False)


def _same_env(parent: Path, fork: Path) -> None:
    from . import config

    remembered = config.load().get(f"env:{parent.resolve()}")
    if remembered is not None:
        config.save({f"env:{fork.resolve()}": remembered})


async def create(app, pane, name: str, cell: str = "", focus: bool = True):
    """Make the fork `name` of the notebook in `pane` at `cell` (the current cell when empty) and
    open it with its own kernel in the state of the fork point. Returns (fork, its pane, a message)."""
    from . import checkpoints, notebook

    if pane.path is None:
        raise ForkError("This notebook has no file yet. Save it first (:w NAME): a fork is a file next to its original")
    mine = pane.buffer.fork or record_of(pane.path)
    if mine is not None:
        raise ForkError(f"This notebook is a fork itself. Fork the original ({mine.parent_path.name}), or :fork promote this one first")
    name = _valid_name(name)
    parent = pane.path.resolve()
    target = fork_path(parent, name)
    if target.exists():
        known = record_of(target)
        raise ForkError(f"{target.name} is already there" + (f": the fork {known.name}. :forks opens it, :fork drop {known.name} removes it" if known else ". Choose another name"))
    _room_for_a_kernel(app)
    try:
        state = checkpoints.cell_named(pane, cell)
        index = pane.states.index(state)
        specs = pane.all_specs()
        start = await checkpoints.write(pane, state, checkpoints.folder_of(target))
    except checkpoints.CheckpointError as error:
        raise ForkError(str(error).replace("a checkpoint keeps", "a fork starts from").replace("The checkpoint was not made", "The fork was not made")) from error
    point = index + 1
    fork = Fork(name, str(target), str(parent), point, _cells_of(specs[:point]), _cells_of(specs[point:]), start.key, time.time())
    try:
        notebook.save(target, [_bare(spec) for spec in specs], pane.markers)
        write_record(fork)
    except OSError as error:
        start.remove()
        target.unlink(missing_ok=True)
        raise ForkError(f"The fork was not made: {error}") from error
    _same_env(parent, target)
    fork_pane = await _show(app, target, focus)
    retitle(app)
    if focus and point < len(fork_pane.states):
        fork_pane.select_state(fork_pane.states[point], "auto")
    message = f"Fork {name} of {parent.name} at {fork.point_label}: {target.name}, with its own kernel"
    try:
        restored = await restart(fork_pane)
    except ForkError as error:
        return fork, fork_pane, f"{message}. {error}"
    finally:
        if not focus:
            _stay_in(app, pane, fork_pane)
    ran_again = restored.partition(". Ran ")[2].partition(". ")[0]
    again = f" (ran {ran_again}: a value that cannot be pickled does not cross into a fork)" if ran_again else ""
    return fork, fork_pane, f"{message}, in the state of {fork.point_label}{again}. The cells below {fork.point_label} are its own and have not run there"


def family(app, pane) -> tuple[Path, list[Fork]]:
    """The original this notebook belongs to (itself, or its parent when it is a fork) and the original's forks."""
    if pane.path is None:
        raise ForkError("This notebook has no file, so it has no forks. Save it first (:w NAME)")
    mine = pane.buffer.fork or record_of(pane.path)
    original = mine.parent_path if mine is not None else pane.path.resolve()
    return original, forks_of(original)


def resolve(app, pane, name: str = "") -> Fork:
    """The fork `name` of this notebook's family; without a name the fork in `pane`, or the original's only fork."""
    original, forks = family(app, pane)
    name = name.strip()
    if name:
        found = next((fork for fork in forks if fork.name == name), None)
        if found is None:
            raise ForkError(f"No fork named {name}." + (f" {original.name} has: {', '.join(fork.name for fork in forks)}" if forks else f" {original.name} has no forks; :fork NAME makes one"))
        return found
    if pane.buffer.fork is not None:
        return next((fork for fork in forks if fork.file == pane.buffer.fork.file), pane.buffer.fork)
    if len(forks) == 1:
        return forks[0]
    if not forks:
        raise ForkError(f"{original.name} has no forks. :fork NAME makes one at the current cell")
    raise ForkError(f"Which fork? {original.name} has: {', '.join(fork.name for fork in forks)}")


def _own_start(forks: list[Fork]) -> int:
    return min((fork.point for fork in forks), default=0)


def run_state(states: list) -> str:
    """How the last run of these cells went, in a few characters: ✓ and the total run time, ⟳ running, ✗ error in c6."""
    from .cell import format_duration
    from .pane import needs_run

    code = [state for state in states if state.kind == "code" and state.source.strip()]
    if not code:
        return "no code"
    if any(state.status in ("running", "queued") for state in code):
        return "⟳ running"
    failed = next((state for state in code if state.status == "error" and not needs_run(state)), None)
    if failed is not None:
        return f"✗ error in {failed.label}"
    ran = [state for state in code if not needs_run(state)]
    took = format_duration(sum(state.duration or 0 for state in ran))
    if len(ran) == len(code):
        return f"✓ {took}"
    if not ran:
        return "○ not run"
    return f"◌ {len(ran)} of {len(code)} run, {took}"


def _cell_state(state) -> str:
    from .cell import format_duration
    from .pane import needs_run

    if state.kind != "code":
        return "markdown"
    if not state.source.strip():
        return ""
    if state.status in ("running", "queued"):
        return "⟳ running"
    if needs_run(state):
        return "◌ out of date" if state.exec_count else "○ not run"
    if state.status == "error":
        return "✗ error"
    return format_duration(state.duration) if state.duration is not None else "✓"


def members(app, pane, names: list[str] | None = None) -> list[tuple[str, Path, Fork | None, object]]:
    """The original and its forks (only those in `names`, when given), each with its open pane or None."""
    original, forks = family(app, pane)
    wanted = [name for name in (names or []) if name != "original"]
    for name in wanted:
        if not any(fork.name == name for fork in forks):
            raise ForkError(f"No fork named {name}." + (f" {original.name} has: {', '.join(fork.name for fork in forks)}" if forks else ""))
    rows = [("original", original, None, _open_pane(app, original))]
    rows += [(fork.name, fork.path, fork, _open_pane(app, fork.path)) for fork in forks if not wanted or fork.name in wanted]
    return rows


def listing(app, pane) -> list[tuple[str, str]]:
    """One line for the original and one for each fork, with the path to open: what `:forks` shows."""
    retitle(app)
    start = _own_start(family(app, pane)[1])
    lines = []
    for name, path, fork, open_pane in members(app, pane):
        here = "*" if open_pane is not None and open_pane.buffer is pane.buffer else " "
        state = "not open" if open_pane is None else run_state(open_pane.states[fork.point if fork else start :])
        if fork is None:
            lines.append((str(path), f"{here} ● original   {path.name}   {state}"))
        else:
            late = "   the original changed (:fork sync)" if open_pane is not None and open_pane.buffer.fork is not None and open_pane.buffer.fork.out_of_sync else ""
            lines.append((str(path), f"{here} {SIGN} {name}   {path.name}   @ {fork.point_label}   {state}{late}"))
    return lines


def listing_text(app, pane) -> str:
    original, forks = family(app, pane)
    if not forks:
        return f"{original.name} has no forks. :fork NAME makes one at the current cell"
    return "\n".join(line for _, line in listing(app, pane)) + "\n(* is this notebook; the run state is of the cells below the fork point)"


async def _values(pane, expressions: list[str]) -> list[str]:
    """Each expression's value (its repr) in the notebook's kernel, or why there is none."""
    import asyncio

    if pane is None:
        return ["not open"] * len(expressions)
    if not pane.kernel.ready.is_set():
        return ["no kernel"] * len(expressions)
    if pane._run_lock.locked():
        return ["running"] * len(expressions)
    printed: list[str] = []

    def collect(kind: str, content: dict) -> None:
        if kind == "stream" and content.get("name") == "stdout":
            printed.append(content.get("text", ""))

    async with pane._run_lock:
        run = asyncio.ensure_future(pane.kernel.execute(f"{VALUES_CODE}\n_gp_fork_values({expressions!r})\ndel _gp_fork_values", collect, store_history=False))
        done, _ = await asyncio.wait({run}, timeout=EVAL_TIMEOUT)
        if not done:
            await pane.kernel.interrupt()
            await asyncio.wait({run}, timeout=5)
            return [f"no answer in {EVAL_TIMEOUT} s"] * len(expressions)
    for line in reversed("".join(printed).splitlines()):
        if line.startswith("["):
            try:
                found = json.loads(line)
            except json.JSONDecodeError:
                break
            if isinstance(found, list) and len(found) == len(expressions):
                return [str(value) for value in found]
    return ["no answer"] * len(expressions)


def _table(rows: list[list[str]]) -> str:
    from rich.cells import cell_len

    widths = [max(cell_len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "\n".join("   ".join(text + " " * (width - cell_len(text)) for text, width in zip(row, widths)).rstrip() for row in rows)


async def compare(app, pane, names: list[str] | None = None, expressions: list[str] | None = None) -> str:
    """A table with one column per notebook of the family: the run state, the run time of each
    of its own cells, and the value of each expression in its kernel."""
    import asyncio

    expressions = [expression.strip() for expression in (expressions or []) if expression.strip()]
    rows = members(app, pane, names)
    forks = [fork for _, _, fork, _ in rows if fork is not None]
    if not forks:
        raise ForkError(f"{rows[0][1].name} has no forks to compare. :fork NAME makes one at the current cell")
    start = _own_start(forks)
    own = [open_pane.states[fork.point if fork else start :] if open_pane is not None else None for _, _, fork, open_pane in rows]
    table = [["", *(name if fork is None else f"{SIGN} {name}" for name, _, fork, _ in rows)]]
    table.append(["file", *(path.name for _, path, _, _ in rows)])
    table.append(["state", *("not open" if states is None else run_state(states) for states in own)])
    depth = max((len(states) for states in own if states is not None), default=0)
    for offset in range(depth):
        cells = [states[offset] if states is not None and offset < len(states) else None for states in own]
        if all(cell is None or cell.kind != "code" for cell in cells):
            continue
        labels = {cell.label for cell in cells if cell is not None}
        label = labels.pop() if len(labels) == 1 else f"+{offset + 1}"
        table.append([label, *("" if cell is None else _cell_state(cell) for cell in cells)])
    if expressions:
        found = await asyncio.gather(*(_values(open_pane, expressions) for _, _, _, open_pane in rows))
        for number, expression in enumerate(expressions):
            table.append([expression, *(values[number] for values in found)])
    note = "Rows c… are the run time of each notebook's own cells, the cells below the fork point."
    if len({fork.point for fork in forks}) > 1:
        note += " The forks start at different cells; a row +N is the N-th cell below each fork point."
    if not expressions:
        note += " :fork compare -- EXPR ... adds the value of each expression in each kernel."
    return f"{_table(table)}\n\n{note}"


def _own_cells(app, fork: Fork) -> list[dict]:
    """The fork's own cells as they are now: in its window when open, else in its file."""
    pane = _open_pane(app, fork.path)
    if pane is not None:
        return [{"source": state.source, "kind": state.kind} for state in pane.states[fork.point :]]
    from . import notebook

    return _cells_of(notebook.load_cells(fork.path)[0][fork.point :])


def diff(app, pane, name: str = "") -> str:
    """Cell by cell, what the fork's own cells changed in the original's cells of the time it was made."""
    from difflib import SequenceMatcher, unified_diff

    fork = resolve(app, pane, name)
    own = _own_cells(app, fork)
    base = fork.base
    parts = []
    original = fork.parent_path.name
    for tag, low, high, own_low, own_high in SequenceMatcher(None, [cell["source"] for cell in base], [cell["source"] for cell in own], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        paired = min(high - low, own_high - own_low)
        for offset in range(paired):
            before, after = base[low + offset], own[own_low + offset]
            label = f"c{fork.point + own_low + offset + 1}"
            lines = unified_diff(before["source"].splitlines(), after["source"].splitlines(), f"{original} c{fork.point + low + offset + 1}", f"{fork.name} {label}", lineterm="")
            parts.append("\n".join(lines))
        for cell in base[low + paired : high]:
            parts.append(f"--- {original} c{fork.point + base.index(cell) + 1}: not in {fork.name}\n" + "\n".join(f"-{line}" for line in cell["source"].splitlines()))
        for offset in range(paired, own_high - own_low):
            cell = own[own_low + offset]
            parts.append(f"+++ {fork.name} c{fork.point + own_low + offset + 1}: a new cell\n" + "\n".join(f"+{line}" for line in cell["source"].splitlines()))
    if not parts:
        return f"{fork.name} has the cells {original} had below {fork.point_label} when the fork was made: no change"
    return "\n\n".join(parts)


async def _close(app, pane) -> None:
    nxt = await app.workspace.delete(pane)
    if nxt is None:
        await app.new_pane("tab")
    else:
        nxt.focus_pane()


def _forget(fork: Fork) -> None:
    """Remove what gpython keeps for the fork: its record and its checkpoints."""
    import shutil

    from . import checkpoints

    remove_record(fork)
    shutil.rmtree(checkpoints.folder_of(fork.path), ignore_errors=True)


async def drop(app, pane, name: str = "") -> str:
    """Close the fork, stop its kernel, delete its file and what gpython keeps for it."""
    fork = resolve(app, pane, name)
    open_pane = _open_pane(app, fork.path)
    if open_pane is not None:
        await _close(app, open_pane)
    _forget(fork)
    try:
        fork.path.unlink(missing_ok=True)
    except OSError as error:
        raise ForkError(f"The fork {fork.name} is closed, but its file is still there: {error}") from error
    retitle(app)
    return f"Dropped the fork {fork.name}: {fork.path.name} is deleted"


def _keep_copy(path: Path) -> Path | None:
    """A copy of the file a promoted fork replaces, in ~/.gpython/forks/replaced."""
    import shutil

    if not path.is_file():
        return None
    target = folder() / "replaced" / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    except OSError:
        return None
    return target


def _move_checkpoints(pane, target: Path) -> None:
    """The checkpoints at the fork's cells go with the cells to the original's file."""
    import shutil

    from . import checkpoints

    folder_now = checkpoints.folder_of(target)
    for state in pane.states:
        record = state.checkpoint
        if record is None:
            continue
        try:
            folder_now.mkdir(parents=True, exist_ok=True)
            for file in (record.data_file, record.record_file):
                shutil.move(str(file), str(folder_now / file.name))
            record.folder = str(folder_now)
        except OSError:
            state.set_checkpoint(None)


async def promote(app, pane, name: str = "") -> str:
    """The fork becomes the original: its cells, kernel and outputs go on under the original's
    file name, the fork's file and record go, and the file it replaces is kept as a copy."""
    fork = resolve(app, pane, name)
    fork_pane = _open_pane(app, fork.path)
    if fork_pane is None:
        raise ForkError(f"The fork {fork.name} is not open. Open it first (:forks), then :fork promote")
    if fork_pane._run_lock.locked():
        raise ForkError("Cells are running in the fork. Try again when the run is over")
    parent = fork.parent_path
    kept = _keep_copy(parent)
    original_pane = _open_pane(app, parent)
    if original_pane is not None:
        await app.workspace.delete(original_pane)
    old_file = fork.path
    fork_pane.buffer.fork = None
    mark_cells(fork_pane)
    _move_checkpoints(fork_pane, parent)
    _forget(fork)
    await fork_pane.saved_as(str(parent))
    try:
        old_file.unlink(missing_ok=True)
    except OSError:
        pass
    await app.open_file(parent, "tab")
    retitle(app)
    app.workspace_changed()
    others = forks_of(parent)
    message = f"{fork.name} is {parent.name} now: its cells, kernel and outputs. {old_file.name} is deleted"
    if kept is not None:
        message += f". The {parent.name} it replaces is kept as {kept}"
    if others:
        message += f". The other forks ({', '.join(other.name for other in others)}) stay; :fork sync in each takes the new shared cells"
    return message


def _cell_number(text: str, count: int, what: str) -> int:
    word = text.strip().lower().removeprefix("c")
    if not word.isdigit() or not 1 <= int(word) <= count:
        raise ForkError(f"No cell {text.strip() or '?'} in {what}: it has cells c1 to c{count}")
    return int(word)


async def pull(app, pane, name: str, cell: str) -> str:
    """Copy one cell of a fork into this notebook, below the current cell."""
    from .cell import CellSnapshot

    fork = resolve(app, pane, name)
    source_pane = _open_pane(app, fork.path)
    if source_pane is pane or (source_pane is not None and source_pane.buffer is pane.buffer):
        raise ForkError(f"This is the fork {fork.name} itself. :fork pull copies a cell of a fork into the original: run it there")
    if source_pane is not None:
        cells = [{"source": state.source, "kind": state.kind} for state in source_pane.states]
    else:
        from . import notebook

        cells = _cells_of(notebook.load_cells(fork.path)[0])
    number = _cell_number(cell, len(cells), fork.name)
    current = pane.current_cell()
    anchor = current.state if current is not None else (pane.states[-1] if pane.states else None)
    index = pane._place_beside(anchor, False)
    reason = refusal(pane, [], "add a cell", index)
    if reason is not None:
        raise ForkError(reason)
    picked = cells[number - 1]
    widget = await pane._insert(anchor, snapshot=CellSnapshot(index, picked["source"], picked["kind"], False, []))
    return f"Copied c{number} of {fork.name} to {widget.state.label} here. It has not run yet; u takes it back"


def _new_point(fork: Fork, sources: list[str], cell: str) -> int:
    """Where the fork point is in the original now: the cell named, else the cell with the fork
    point's text nearest to where it was, else where it was."""
    if cell.strip():
        return _cell_number(cell, len(sources), fork.parent_path.name)
    last = fork.shared[-1]["source"] if fork.shared else None
    same = [index for index, source in enumerate(sources) if source == last]
    if same:
        return min(same, key=lambda index: abs(index - (fork.point - 1))) + 1
    return max(1, min(fork.point, len(sources)))


async def sync(app, pane, cell: str = "", focus: bool = True) -> str:
    """Take the original's shared cells again: the fork's file gets the original's cells up to the
    fork point and keeps its own below, and starts from a fresh checkpoint of the original when one can be made."""
    from . import checkpoints, notebook

    fork = pane.buffer.fork
    if fork is None:
        fork = resolve(app, pane, "")
        pane = _open_pane(app, fork.path)
        if pane is None:
            raise ForkError(f"The fork {fork.name} is not open. Open it first (:forks), then :fork sync there")
    if pane._run_lock.locked():
        raise ForkError("Cells are running in the fork. Try again when the run is over")
    parent = fork.parent_path
    original = _open_pane(app, parent)
    if original is None and not parent.is_file():
        raise ForkError(f"{parent} is gone, so there is nothing to take. :fork promote makes this fork the original")
    if original is not None:
        specs, markers = original.all_specs(), original.markers
    else:
        specs, markers = notebook.load_cells(parent)
    point = _new_point(fork, [spec.source for spec in specs], cell)
    own = [pane._spec_of(state) for state in pane.states[min(fork.point, len(pane.states)) :]]
    start, why_not = None, f"{parent.name} is not open"
    if original is not None:
        try:
            start = await checkpoints.write(original, original.states[point - 1], checkpoints.folder_of(fork.path))
        except checkpoints.CheckpointError as error:
            why_not = str(error)
    old_start = next((record for record in checkpoints.read_all(fork.path) if record.key == fork.checkpoint and (start is None or record.key != start.key)), None)
    if old_start is not None:
        old_start.remove()
    was_active = app.workspace.active is not None and app.workspace.active.buffer is pane.buffer
    path = fork.path
    fork.point, fork.shared, fork.checkpoint = point, _cells_of(specs[:point]), start.key if start is not None else ""
    await app.workspace.delete(pane)
    notebook.save(path, [_bare(spec) for spec in [*specs[:point], *own]], markers)
    write_record(fork)
    try:
        new_pane = await _show(app, path, focus or was_active or not app.workspace.tabs)
    except ForkError:
        if not app.workspace.tabs:
            await app.new_pane("tab")
        raise
    retitle(app)
    message = f"{fork.name} has the cells of {parent.name} up to {fork.point_label} again. Its own cells below are out of date until they run"
    if start is None:
        return f"{message}. No fresh state could be taken from {parent.name} ({why_not}): run the shared cells here, or run them there and :fork sync again"
    try:
        await restart(new_pane)
    except ForkError as error:
        return f"{message}. {error}"
    return f"{message}. Its kernel is fresh, in the state of {fork.point_label} in {parent.name}"


async def go_to(app, path: Path) -> str:
    """Show the notebook at `path` (the original or a fork); a fork that was not open starts from its fork point."""
    was_open = _open_pane(app, path) is not None
    fork = record_of(path)
    if fork is None or was_open:
        pane = await app.open_file(path, "tab")
        if pane is not None:
            attach(pane, quiet=True)
        return ""
    pane = await _show(app, path, True)
    retitle(app)
    try:
        await restart(pane)
    except ForkError as error:
        return str(error)
    return f"Opened the fork {fork.name} in the state of {fork.point_label}. Its own cells below have not run"


def split_expressions(text: str) -> list[str]:
    """The expressions of `:fork compare -- a len(b) d["k x"]`: split at spaces that are outside brackets and quotes."""
    found, piece, depth, quote = [], "", 0, ""
    for char in text:
        if quote:
            piece += char
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
            piece += char
        elif char in "([{":
            depth += 1
            piece += char
        elif char in ")]}":
            depth = max(0, depth - 1)
            piece += char
        elif char.isspace() and depth == 0:
            if piece:
                found.append(piece)
            piece = ""
        else:
            piece += char
    if piece:
        found.append(piece)
    return found


async def act(app, pane, action: str, name: str = "", cell: str = "", names: list[str] | None = None, expressions: list[str] | None = None, focus: bool = False) -> str:
    """One fork action by name, for the agents' tool. `create` answers with the fork's file name."""
    if action == "create":
        fork, _, message = await create(app, pane, name, cell, focus=focus)
        return f"{message}.\nWork in the fork by passing notebook: {fork.path.name!r} to the tools. Its cells up to {fork.point_label} are locked; change the cells below"
    if action == "list":
        return listing_text(app, pane)
    if action == "compare":
        return await compare(app, pane, names, expressions)
    if action == "diff":
        return diff(app, pane, name)
    if action == "promote":
        return await promote(app, pane, name)
    if action == "drop":
        return await drop(app, pane, name)
    if action == "pull":
        return await pull(app, pane, name, cell)
    if action == "sync":
        return await sync(app, pane, cell, focus=focus)
    if action == "restart":
        return await restart(pane)
    raise ForkError(f"The action must be one of: {', '.join(ACTIONS)}")


async def _say(app, work, show: str = "") -> None:
    """Do one fork command and tell the user how it went: a note, or a page of text for `show` (its title)."""
    try:
        message = await work
    except ForkError as error:
        app.notify(str(error), title="Forks", severity="warning", timeout=10)
        return
    if show and message:
        app._show_text(show, message)
    elif message:
        app.notify(message, title="Forks", timeout=10)


def _start(app, work, show: str = "") -> None:
    app.run_worker(_say(app, work, show), group="fork")


def _ask(app, question: str, work_maker) -> None:
    from .app import Prompt

    app.push_screen(Prompt(f"{question} (y/n) "), lambda answer: app._confirm(answer, lambda: _start(app, work_maker())))


def show_list(app) -> None:
    """`:forks`: the original and its forks in a list; enter goes to one."""
    pane = app.pane
    try:
        original, forks = family(app, pane)
        if not forks:
            raise ForkError(f"{original.name} has no forks. :fork NAME makes one at the current cell")
        rows = listing(app, pane)
    except ForkError as error:
        app.notify(str(error), title="Forks", severity="warning", timeout=8)
        return
    from .forklist import ForkList

    def chosen(path: str | None) -> None:
        if path:
            _start(app, go_to(app, Path(path)))

    current = next((index for index, (_, line) in enumerate(rows) if line.startswith("*")), 0)
    app.push_screen(ForkList(f"Forks of {original.name}", rows, current), chosen)


def ex(app, arg: str) -> None:
    """The `:fork` command: `:fork NAME [cN]` makes a fork; list, compare, diff, promote, drop, pull, sync and restart work on the ones there are."""
    pane = app.pane
    words = arg.split()
    word = words[0] if words else "list"
    rest = words[1:]
    if word in ("list", "ls"):
        show_list(app)
    elif word == "compare":
        before, _, after = arg.partition(" ")[2].partition("--")
        _start(app, compare(app, pane, before.split() or None, split_expressions(after)), show="Forks side by side")
    elif word == "diff":
        try:
            app._show_text("What the fork changed", diff(app, pane, " ".join(rest)))
        except ForkError as error:
            app.notify(str(error), title="Forks", severity="warning", timeout=8)
    elif word == "promote":
        try:
            fork = resolve(app, pane, " ".join(rest))
        except ForkError as error:
            app.notify(str(error), title="Forks", severity="warning", timeout=8)
            return
        _ask(app, f"Make the fork {fork.name} the original {fork.parent_path.name}?", lambda: promote(app, pane, fork.name))
    elif word == "drop":
        try:
            fork = resolve(app, pane, " ".join(rest))
        except ForkError as error:
            app.notify(str(error), title="Forks", severity="warning", timeout=8)
            return
        _ask(app, f"Drop the fork {fork.name} and delete {fork.path.name}?", lambda: drop(app, pane, fork.name))
    elif word == "pull":
        name, cell = (rest[0], rest[1]) if len(rest) > 1 else ("", rest[0] if rest else "")
        _start(app, pull(app, pane, name, cell))
    elif word == "sync":
        _start(app, sync(app, pane, " ".join(rest)))
    elif word == "restart":
        _start(app, restart(pane))
    else:
        _start(app, _create_later(app, pane, word, " ".join(rest)))


async def _create_later(app, pane, name: str, cell: str) -> str:
    return (await create(app, pane, name, cell))[2]
