"""Checkpoints: the program's state up to one cell, kept on disk, to go back to and run on from.

`:checkpoint` on a cell writes the variables that the cells up to it define to a file (pickled
inside the kernel, with cloudpickle so that functions and classes written in cells are kept),
and beside it what those cells showed: source, outputs, run number, run time. `:restore`
starts a fresh kernel, loads the variables and shows those cells as run again, so the next cell
runs from there without the work above it being done twice. The cells after the checkpoint
are out of date until they run.

A notebook has many checkpoints, at most one per cell; the cell's header shows a mark. They
are files in ~/.gpython/checkpoints/<notebook path>/ (GPYTHON_HOME moves ~/.gpython):
<key>.pkl holds the variables and <key>.json the rest, so a checkpoint is still there after
gpython was closed. The .json files are read after the first frame; a .pkl only on restore.

A value that cannot be written (an open file, a generator, a database connection) is left
out and named; on restore the cell that defines it runs again. What is not a variable is not
kept: the working folder, sys.path, a random seed, a setting made inside a library.

The kernel may run in an environment without cloudpickle. It is then loaded from gpython's own
copy by its path; without that too, plain pickle is used and what was defined in a cell
(a function, a class, a value of such a class) counts as a value that cannot be written.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

MARK = "⚑"

KERNEL_CODE = r'''
def _gp_checkpoint_engine(folder):
    import sys
    try:
        import cloudpickle
        return cloudpickle
    except ImportError:
        pass
    try:
        import importlib.util, os
        spec = importlib.util.spec_from_file_location("cloudpickle", os.path.join(folder, "__init__.py"), submodule_search_locations=[folder])
        module = importlib.util.module_from_spec(spec)
        sys.modules["cloudpickle"] = module
        spec.loader.exec_module(module)
        return module
    except Exception:
        sys.modules.pop("cloudpickle", None)
        return None

def _gp_checkpoint_dump(engine, values, handle):
    import pickle, types
    if engine is not None:
        engine.dump(values, handle, protocol=pickle.HIGHEST_PROTOCOL)
        return
    class Strict(pickle.Pickler):
        def reducer_override(self, obj):
            if isinstance(obj, (type, types.FunctionType)) and getattr(obj, "__module__", None) == "__main__":
                raise pickle.PicklingError("it is defined in a cell, and this environment has no cloudpickle")
            return NotImplemented
    Strict(handle, protocol=pickle.HIGHEST_PROTOCOL).dump(values)

def _gp_checkpoint_save(target, names, folder):
    import json, os, tempfile
    try:
        engine = _gp_checkpoint_engine(folder)
        g = globals()
        values = {name: g[name] for name in names if name in g}
        skipped = {}
        os.makedirs(os.path.dirname(target), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), suffix=".tmp")
        try:
            try:
                with os.fdopen(fd, "wb") as handle:
                    _gp_checkpoint_dump(engine, values, handle)
            except Exception:
                with open(os.devnull, "wb") as nowhere:
                    for name in list(values):
                        try:
                            _gp_checkpoint_dump(engine, {name: values[name]}, nowhere)
                        except Exception as error:
                            skipped[name] = f"{type(error).__name__}: {error}"[:160]
                            del values[name]
                with open(tmp, "wb") as handle:
                    _gp_checkpoint_dump(engine, values, handle)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        answer = {"saved": sorted(values), "skipped": skipped, "size": os.path.getsize(target), "engine": "cloudpickle" if engine is not None else "pickle"}
    except Exception as error:
        answer = {"error": f"{type(error).__name__}: {error}"[:300]}
    print("\n" + json.dumps(answer))

def _gp_checkpoint_load(source, folder):
    import json, pickle
    try:
        _gp_checkpoint_engine(folder)
        with open(source, "rb") as handle:
            values = pickle.load(handle)
        globals().update(values)
        answer = {"loaded": sorted(values)}
    except Exception as error:
        answer = {"error": f"{type(error).__name__}: {error}"[:300]}
    print("\n" + json.dumps(answer))
'''


class CheckpointError(Exception):
    """The checkpoint cannot be made or used as asked; the message is for the user."""


@dataclass
class Checkpoint:
    key: str
    created: float
    size: int
    saved: list[str]
    skipped: dict[str, str]
    cells: list[dict]
    engine: str = "cloudpickle"
    folder: str = field(default="", compare=False)

    @property
    def data_file(self) -> Path:
        return Path(self.folder) / f"{self.key}.pkl"

    @property
    def record_file(self) -> Path:
        return Path(self.folder) / f"{self.key}.json"

    def remove(self) -> None:
        for file in (self.data_file, self.record_file):
            try:
                file.unlink(missing_ok=True)
            except OSError:
                pass

    def summary(self) -> str:
        made = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.created))
        text = f"{made}, {size_text(self.size)}, {counted(len(self.saved), 'variable')} saved"
        if self.skipped:
            text += f", not saved: {', '.join(sorted(self.skipped))}"
        return text


def counted(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def size_text(size: int) -> str:
    amount = float(size)
    for unit in ("B", "KB", "MB"):
        if amount < 1024:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} GB"


def folder_of(path: Path) -> Path:
    from . import sidecar

    return sidecar.home() / "checkpoints" / sidecar._path_name(path)


def engine_folder() -> str:
    """Where gpython's own cloudpickle is, for a kernel whose environment has none."""
    from importlib.util import find_spec

    spec = find_spec("cloudpickle")
    return str(Path(spec.origin).parent) if spec is not None and spec.origin else ""


def read_all(path: Path) -> list[Checkpoint]:
    """The checkpoints stored for the notebook at `path`, oldest first. Never raises."""
    folder = folder_of(path)
    found = []
    try:
        files = sorted(folder.glob("*.json"))
    except OSError:
        return []
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            record = Checkpoint(
                key=str(data["key"]), created=float(data["created"]), size=int(data["size"]), saved=list(data["saved"]),
                skipped=dict(data["skipped"]), cells=list(data["cells"]), engine=str(data.get("engine", "cloudpickle")), folder=str(folder),
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if record.cells and record.data_file.is_file():
            found.append(record)
    return sorted(found, key=lambda record: record.created)


def place_of(record: Checkpoint, sources: list[str]) -> int | None:
    """The position of the cell a stored checkpoint belongs to: the cell with the text of the
    checkpoint's last cell that is nearest to where it was, else the cell where it was."""
    was = len(record.cells) - 1
    last = record.cells[-1].get("source")
    same = [index for index, source in enumerate(sources) if source == last]
    if same:
        return min(same, key=lambda index: abs(index - was))
    return was if was < len(sources) else None


def attach_stored(buffer) -> None:
    """Give the cells of a notebook that was just opened the checkpoints stored for its file."""
    if buffer.checkpoints_attached or buffer.path is None:
        return
    buffer.checkpoints_attached = True
    sources = [state.source for state in buffer.states]
    for record in read_all(buffer.path):
        place = place_of(record, sources)
        if place is not None:
            buffer.states[place].set_checkpoint(record)


def _cell_record(state, graph) -> dict:
    from .cell import outputs_to_ipynb

    code = state.kind == "code"
    return {
        "source": state.source, "kind": state.kind,
        "outputs": outputs_to_ipynb(state.outputs_snapshot(), state.exec_count or None) if code else [],
        "execution_count": state.exec_count if code else 0, "duration": state.duration if code else None,
        "status": state.run_status if code else "idle", "defs": sorted(graph.defs.get(state.cid, ())) if code else [],
    }


async def _ask(kernel, call: str) -> dict:
    """Run one of the kernel's checkpoint functions and read the JSON line it prints."""
    printed: list[str] = []

    def collect(kind: str, content: dict) -> None:
        if kind == "stream" and content.get("name") == "stdout":
            printed.append(content.get("text", ""))

    await kernel.execute(f"{KERNEL_CODE}\n{call}", collect, store_history=False)
    for line in reversed("".join(printed).splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                break
    return {"error": "the kernel did not answer"}


def _not_while_running(pane) -> None:
    if pane._run_lock.locked():
        raise CheckpointError("Cells are running. Try again when the run is over")


async def write(pane, state, folder: Path) -> Checkpoint:
    """Write the checkpoint of `state` to `folder` and return its record; the cell's own checkpoint
    is not touched. `save` keeps the record at the cell; a fork (forks.py) keeps it as the state it starts from."""
    from .pane import needs_run

    if pane.path is None:
        raise CheckpointError("This notebook has no file yet. Save it first (:w NAME); checkpoints are kept by file")
    _not_while_running(pane)
    states = pane.states
    index = states.index(state)
    above = [s for s in states[: index + 1] if s.kind == "code" and s.source.strip()]
    late = [s.label for s in above if needs_run(s)]
    if late:
        raise CheckpointError(f"Run {', '.join(late)} first: a checkpoint keeps the state of cells that are up to date")
    if not above:
        raise CheckpointError(f"No code has run up to {state.label}, so there is nothing to keep")
    graph = pane.refresh_info()
    names = sorted(set().union(*(graph.defs.get(s.cid, ()) for s in above)))
    record = Checkpoint(secrets.token_hex(6), time.time(), 0, [], {}, [_cell_record(s, graph) for s in states[: index + 1]], folder=str(folder))
    async with pane._run_lock:
        answer = await _ask(pane.kernel, f"_gp_checkpoint_save({str(record.data_file)!r}, {names!r}, {engine_folder()!r})")
    if "error" in answer:
        raise CheckpointError(f"The checkpoint was not made: {answer['error']}")
    record.saved, record.skipped, record.size, record.engine = answer["saved"], answer["skipped"], answer["size"], answer["engine"]
    from .config import write_atomically

    try:
        write_atomically(record.record_file, json.dumps({key: value for key, value in asdict(record).items() if key != "folder"}))
    except OSError as error:
        record.remove()
        raise CheckpointError(f"The checkpoint was not made: {error}") from error
    return record


async def save(pane, state) -> str:
    """Make the checkpoint of `state`: the variables of the cells up to it, and what they show."""
    record = await write(pane, state, folder_of(pane.path) if pane.path is not None else Path())
    states = pane.states
    index = states.index(state)
    above = [s for s in states[: index + 1] if s.kind == "code" and s.source.strip()]
    graph = pane.graph()
    names = record.saved + sorted(record.skipped)
    if state.checkpoint is not None:
        state.checkpoint.remove()
    state.set_checkpoint(record)
    message = f"Checkpoint at {state.label}: {record.summary()}"
    if record.skipped:
        owners = [s.label for s in above if record.skipped.keys() & graph.defs.get(s.cid, set())]
        message += f". :restore runs {', '.join(owners)} again to make {'it' if len(record.skipped) == 1 else 'them'}"
    changed_later = [
        s.label for s in states[index + 1 :]
        if s.kind == "code" and s.ran_source is not None and graph.mutates.get(s.cid, set()) & set(names)
    ]
    if changed_later:
        message += f". {', '.join(changed_later)} changed values of the cells above; the checkpoint holds them as they are now"
    return message


def _matched(states: list, cells: list[dict]) -> dict[str, dict]:
    """Each code cell that still has the text one of the checkpoint's cells had, with that cell's record."""
    waiting: dict[str, list[dict]] = {}
    for cell in cells:
        if cell.get("kind") == "code":
            waiting.setdefault(cell.get("source", ""), []).append(cell)
    found = {}
    for state in states:
        if state.kind == "code" and waiting.get(state.source):
            found[state.cid] = waiting[state.source].pop(0)
    return found


def _fresh(state, saved: dict) -> None:
    state.inputs_stale = False
    state.outdated = False
    state.run_status = saved.get("status") or "ok"
    state.set_status(state.run_status)
    for widget in state.widgets:
        widget._render_header()


def _show_as_run(state, saved: dict, graph) -> None:
    """The cell as it was when the checkpoint was made: its outputs, run number and run time, up to date."""
    from .cell import outputs_from_ipynb, outputs_to_ipynb

    outputs = saved.get("outputs") or []
    count = saved.get("execution_count") or 0
    if outputs_to_ipynb(state.outputs_snapshot(), count or None) != outputs:
        state.clear_output()
        state.replay(outputs_from_ipynb(outputs))
    state.exec_count = count
    state.duration = saved.get("duration")
    state.ran_source = state.source
    state.last_defs = set(graph.defs.get(state.cid, ()))
    _fresh(state, saved)


async def restore(pane, state) -> str:
    """Go back to the checkpoint of `state`: a fresh kernel with its variables, its cells shown as run."""
    record = state.checkpoint
    if record is None:
        raise CheckpointError(f"{state.label} has no checkpoint. :checkpoint makes one")
    _not_while_running(pane)
    if not record.data_file.is_file():
        record.remove()
        state.set_checkpoint(None)
        raise CheckpointError(f"The file of the checkpoint at {state.label} is gone; the checkpoint was removed")
    if pane.exec_counter or any(s.ran_source is not None for s in pane.states):
        await pane.restart_kernel()
    async with pane._run_lock:
        answer = await _ask(pane.kernel, f"_gp_checkpoint_load({str(record.data_file)!r}, {engine_folder()!r})")
    if "error" in answer:
        raise CheckpointError(f"The checkpoint could not be read ({answer['error']}). The kernel is fresh; run the cells again")
    graph = pane.refresh_info()
    above = [s for s in pane.states[: pane.states.index(state) + 1] if s.kind == "code" and s.source.strip()]
    matched = _matched(above, record.cells)
    again = [s for s in above if s.cid in matched and record.skipped.keys() & set(matched[s.cid].get("defs", ()))]
    for s in above:
        if s.cid in matched:
            _show_as_run(s, matched[s.cid], graph)
    pane.exec_counter = max([pane.exec_counter, *(s.exec_count for s in above)])
    pane.outputs_changed()
    if again:
        await pane.run_cells([s.cid for s in again], downstream=False)
        for s in above:
            if s.cid in matched and s not in again and s.inputs_stale:
                _fresh(s, matched[s.cid])
    else:
        await pane.refresh_vars(graph)
    message = f"Restored the checkpoint at {state.label}: {counted(len(answer['loaded']), 'variable')}"
    if again:
        message += f". Ran {', '.join(s.label for s in again)} again for {', '.join(sorted(record.skipped))}"
    edited = [s.label for s in above if s.cid not in matched]
    if edited:
        message += f". {', '.join(edited)} changed since the checkpoint and {'is' if len(edited) == 1 else 'are'} out of date"
    return message + ". The cells below are out of date until they run"


def remove(state) -> str:
    record = state.checkpoint
    if record is None:
        raise CheckpointError(f"{state.label} has no checkpoint")
    record.remove()
    state.set_checkpoint(None)
    return f"Removed the checkpoint at {state.label}"


def remove_all(pane) -> str:
    if pane.path is None:
        raise CheckpointError("This notebook has no checkpoints")
    records = read_all(pane.path)
    for record in records:
        record.remove()
    for state in pane.states:
        if state.checkpoint is not None:
            state.set_checkpoint(None)
    return f"Removed {counted(len(records), 'checkpoint')}"


def listing(pane) -> str:
    lines = [f"{state.label}  {state.checkpoint.summary()}" for state in pane.states if state.checkpoint is not None]
    return "\n".join(lines) if lines else "No checkpoints. :checkpoint makes one at the current cell"


def cell_named(pane, text: str):
    """The cell `text` names ("3" or "c3"), or the current cell for no text."""
    word = text.strip().lower().removeprefix("c")
    if not word:
        current = pane.current_cell()
        if current is None:
            raise CheckpointError("The notebook has no cells")
        return current.state
    if not word.isdigit() or not 1 <= int(word) <= len(pane.states):
        raise CheckpointError(f"No cell {text.strip()}: the notebook has cells c1 to c{len(pane.states)}")
    return pane.states[int(word) - 1]


def nearest(pane, state):
    """The nearest cell at or above `state` that has a checkpoint, else the nearest one below it."""
    index = pane.states.index(state)
    for candidate in [*reversed(pane.states[: index + 1]), *pane.states[index + 1 :]]:
        if candidate.checkpoint is not None:
            return candidate
    raise CheckpointError("This notebook has no checkpoint. :checkpoint makes one at the current cell")


async def act(pane, action: str, cell: str = "") -> str:
    """One checkpoint action by name, for the ex commands and the agents' tool alike."""
    attach_stored(pane.buffer)
    if action == "save":
        return await save(pane, cell_named(pane, cell))
    if action == "restore":
        return await restore(pane, cell_named(pane, cell) if cell.strip() else nearest(pane, cell_named(pane, "")))
    if action == "list":
        return listing(pane)
    if action == "delete":
        return remove_all(pane) if cell.strip().lower() == "all" else remove(cell_named(pane, cell))
    raise CheckpointError("The action must be save, restore, list or delete")
