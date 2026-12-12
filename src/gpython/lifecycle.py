"""The agent tools that change what is open and where it runs: notebook_open, notebook_close,
cell_move, cells_edit, package_install, environment.

Each goes through what the user's own commands use: `app.open_file` and `app.delete_buffer`
(`:e`, `:bd`), the pane's move path and undo timeline (`J` / `K`), `envs.install` and
`envs.sync` (`:pip`, `:sync`), `pane.switch_env` (the environment picker). None opens a
dialog, so they work with no window. notebooktools.py imports this module at the first call
of one of them.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from . import envs
from .notebooktools import ToolError

INSTALL_LINES = 15
REQUIREMENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*")

PROBE = """
def _gp_probe(names):
    import importlib.metadata as metadata, json, sys
    def normal(name):
        return name.lower().replace("_", "-").replace(".", "-")
    try:
        modules = metadata.packages_distributions()
    except Exception:
        modules = {}
    found = {}
    for name in names:
        try:
            version = metadata.version(name)
        except Exception:
            version = None
        loaded = sorted(module for module, owners in modules.items() if module in sys.modules and any(normal(owner) == normal(name) for owner in owners))
        found[name] = [version, loaded]
    print(json.dumps(found))
try:
    _gp_probe(%r)
finally:
    del _gp_probe
"""


def _tell_link(app) -> None:
    """The link file names the open notebooks, so `gpython mcp FILE` finds this gpython for a file opened later."""
    link = getattr(app, "_agent_link", None)
    if link is not None:
        link.files = [str(pane.path.resolve()) for pane in app.workspace.notebooks() if pane.path is not None]
        link._write_file()


def _name_for(app, pane) -> str:
    """What to pass as `notebook`: the file name when no other open notebook has it, else the path."""
    same = [other for other in app.workspace.notebooks() if other.path is not None and other.path.name == pane.path.name]
    return pane.path.name if len(same) == 1 else str(pane.path)


async def open_notebook(tools, arguments: dict) -> str:
    app = tools.app
    given = arguments.get("path")
    if not isinstance(given, str) or not given.strip():
        raise ToolError("`path` must be the notebook's file, for example analysis.py or data/explore.ipynb")
    path = Path(given.strip()).expanduser()
    path = path if path.is_absolute() else Path.cwd() / path
    create = arguments.get("create") is True
    if path.is_dir():
        raise ToolError(f"{path} is a folder. Give the path of a notebook file (.py or .ipynb)")
    existing = app.find_open(path)
    if existing is not None:
        return f"{existing.path} is already open: {len(existing.states)} cells. Pass notebook \"{_name_for(app, existing)}\" to the other tools"
    if path.exists() and create:
        raise ToolError(f"{path} exists. Call notebook_open without `create` to open it, or choose another name for a new notebook")
    if not path.exists() and not create:
        raise ToolError(f"No file {path} (looked in {Path.cwd()}). Pass create true to make a new notebook there")
    if path.suffix not in (".py", ".ipynb"):
        raise ToolError(f"A notebook's name must end in .py or .ipynb: {path}")
    before = app.workspace.active
    with tools._focus_kept():
        pane = await app.open_file(path, "tab")
        if pane is None:
            raise ToolError(f"gpython could not open {path}")
        await pane.loaded.wait()
        if before is not None and before is not pane and before in app.workspace.panes():
            app.workspace.set_active(before)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        pane.write_file()
    _tell_link(app)
    problem = f" {pane.load_error}." if pane.load_error else ""
    active = " It is the active notebook now." if app.pane is pane else " The active notebook did not change."
    made = "Made and opened" if create else "Opened"
    return f"{made} {pane.path}: {len(pane.states)} cells, its own kernel.{problem}{active} Pass notebook \"{_name_for(app, pane)}\" to the other tools to work on it"


async def close_notebook(tools, pane, arguments: dict) -> str:
    app = tools.app
    name = str(pane.path or pane.name)
    if app.is_headless and len(app.workspace.notebooks()) < 2:
        raise ToolError(f"{name} is the only open notebook and gpython runs with no window, so it stays. Open another with notebook_open first; gpython ends when the program that started it ends")
    if pane._run_lock.locked():
        raise ToolError(f"{name} has cells running. Stop them with the kernel tool (interrupt) or wait with run_wait, then close it")
    saved = ""
    if pane.dirty:
        if arguments.get("save") is True:
            if pane.path is None:
                raise ToolError("This notebook has no file name, so it cannot be saved. Pass discard true to close it without its changes")
            pane.write_file()
            saved = " after saving it"
        elif arguments.get("discard") is not True:
            raise ToolError(f"{name} has unsaved changes. Pass save true to save them first, or discard true to lose them")
        else:
            saved = " without saving its changes"
    buffer = pane.buffer
    with tools._focus_kept():
        await app.delete_buffer(str(app.workspace.number(pane)), force=True)
    tools.forget_runs(buffer)
    _tell_link(app)
    left = ", ".join(str(other.path or "(untitled)") for other in app.workspace.notebooks())
    return f"Closed {name}{saved}; its kernel is stopped. Still open: {left}"


def move_cell(pane, state, after) -> str:
    """Put `state` after cell number `after` (0: first) as `J` and `K` do: one step on the undo timeline."""
    states = pane.states
    if not isinstance(after, int) or isinstance(after, bool) or not 0 <= after <= len(states):
        raise ToolError(f"`after` must be a cell number from 0 (first) to {len(states)}: the cell moves to after that cell")
    start = states.index(state)
    target = after if after <= start else after - 1
    was = state.label
    if target == start:
        return f"{was} is already there. Nothing moved"
    pane._move_to(state, target)
    pane._push_undo(("move", state.cid, start, target))
    low, high = min(start, target) + 1, max(start, target) + 1
    return f"Moved {was}: it is {state.label} now. The cells from c{low} to c{high} have new numbers. Run states are kept, as in a move by hand; undo takes it back"


def edited_text(text: str, edit: dict, label: str) -> str:
    """The cell's text after one edit: `source` replaces it, `old` and `new` replace one piece that occurs once."""
    source = edit.get("source")
    if source is not None:
        if not isinstance(source, str):
            raise ToolError("`source` must be text")
        return source
    old, new = edit.get("old"), edit.get("new")
    if not isinstance(old, str) or not isinstance(new, str) or not old:
        raise ToolError("give `source` (the whole new text), or `old` and `new`")
    found = text.count(old)
    if found != 1:
        raise ToolError(f"`old` must occur one time in {label}; it occurs {found} times. Read the cell again or give `source`")
    return text.replace(old, new)


async def edit_cells(tools, pane, edits) -> str:
    """Several edits as one: every one is checked against the cells as they are (two edits of
    one cell apply in the order given), and nothing changes unless all of them fit."""
    if not isinstance(edits, list) or not edits:
        raise ToolError("`edits` must be a list like [{\"cell\": 2, \"old\": \"a\", \"new\": \"b\"}, {\"cell\": 5, \"source\": \"...\"}]")
    texts: dict[str, str] = {}
    pieces: dict[str, list] = {}
    touched: dict[str, object] = {}
    for number, edit in enumerate(edits, 1):
        try:
            if not isinstance(edit, dict):
                raise ToolError("it must be an object with `cell` and `source`, or `cell`, `old` and `new`")
            state = tools._state(pane, edit)
            if edit.get("source") is not None:
                tools._unread_refused(pane, state)
            pieces.setdefault(state.cid, []).append((edit.get("old"), edit.get("new")) if edit.get("source") is None else None)
            texts[state.cid] = edited_text(texts.get(state.cid, state.source), edit, state.label)
            touched[state.cid] = state
        except ToolError as error:
            raise ToolError(f"Edit {number} of {len(edits)} cannot be done: {error}. Nothing was changed") from None
    changed = [state for cid, state in touched.items() if texts[cid] != state.source]
    tools._unlocked(pane, changed, "change")
    if changed and (review := tools._review()) is not None:
        one_piece = {cid: found[0] for cid, found in pieces.items() if len(found) == 1 and found[0] is not None}
        return review.propose_edits(pane, [(state, texts[state.cid], *one_piece.get(state.cid, (None, None))) for state in changed])
    for state in changed:
        await tools._set_source(pane, state, texts[state.cid])
    same = [state.label for state in touched.values() if state not in changed]
    parts = []
    if changed:
        parts.append("Changed " + ", ".join(f"{state.label} ({len(texts[state.cid].splitlines())} lines)" for state in changed) + ". They have not run yet")
    if same:
        parts.append(f"{', '.join(same)} already had this text")
    return ". ".join(parts)


async def _probe(pane, names: list[str]) -> dict | None:
    """{name: [installed version, its modules the kernel has imported]}; None when the kernel cannot be asked now."""
    if not names or pane._run_lock.locked() or not pane.kernel.ready.is_set():
        return None
    printed: list[str] = []

    def collect(kind: str, content: dict) -> None:
        if kind == "stream" and content.get("name") == "stdout":
            printed.append(content.get("text", ""))

    async with pane._run_lock:
        await pane.kernel.execute(PROBE % (names,), collect, store_history=False)
    try:
        return json.loads("".join(printed).strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def _restart_text(names: list[str], before: dict | None, after: dict | None) -> str:
    if before is None or after is None:
        return "Kernel restart: could not be checked (the kernel was busy or not started). A package the kernel had imported before needs a restart to be seen in its new version"
    stale = [f"{name} (imported as {', '.join(before[name][1])}, was {before[name][0]}, now {after.get(name, [None])[0]})" for name in names if before.get(name, [None, []])[1] and before[name][0] != after.get(name, [None])[0]]
    if stale:
        return f"Kernel restart: needed for {'; '.join(stale)}. The kernel still holds the old version: restart it with the kernel tool, then run the cells again"
    return "Kernel restart: not needed, import works now"


def _base(pane) -> Path:
    return pane.path.resolve().parent if pane.path is not None else Path.cwd()


async def install_packages(tools, pane, packages) -> str:
    """Install into the kernel's environment the way `:pip NAME` does, or with `uv sync` (`:sync`) when
    the kernel runs in its uv project's environment and the project declares every package."""
    from . import envpicker

    if isinstance(packages, str):
        packages = packages.split()
    if not isinstance(packages, list) or not packages or not all(isinstance(name, str) and name.strip() for name in packages):
        raise ToolError("`packages` must be a list of package names, for example [\"pandas\", \"scikit-learn>=1.5\"]")
    packages = [name.strip() for name in packages]
    flags = [name for name in packages if name.startswith("-")]
    if flags:
        raise ToolError(f"Only package names are taken, not installer flags ({', '.join(flags)}). Ask the user to run the command with :pip or :uv")
    env = pane.kernel.env
    names = [match.group(0) for name in packages if (match := REQUIREMENT_NAME.match(name)) and "/" not in name and ":" not in name]
    before = await _probe(pane, names)
    lines: list[str] = []
    declared = envpicker.project_sync(pane, packages)
    command = " ".join(["uv sync", *declared[0]]) if declared is not None else f"{'uv pip' if envs.uv() else 'pip'} install {' '.join(packages)}"
    state = pane.kernel_state
    progress = envpicker._progress(pane, command)

    def on_line(line: str) -> None:
        lines.append(line)
        del lines[:-200]
        progress(line)

    try:
        if declared is not None:
            await envs.sync(env, envs.project_root(_base(pane)), declared[0], on_line)
        else:
            await envs.install(env, packages, on_line)
    except envs.EnvError as error:
        raise ToolError(f"The install into {env.name} failed, nothing changed in the kernel:\n{error}") from None
    finally:
        pane.set_kernel_state(state)
    await envpicker._refresh_imports(pane)
    after = await _probe(pane, names)
    said = "\n".join(lines[-INSTALL_LINES:]) or "(the installer said nothing)"
    return f"Installed into {env.name} ({env.python}) with `{command}`. The installer's last lines:\n{said}\n{_restart_text(names, before, after)}"


def _env_line(env, current) -> str:
    has = env.has_ipykernel
    kernel = "" if has else (", no ipykernel yet (installed on switch)" if has is False else ", ipykernel not checked")
    return f"{'* ' if env.same(current) else '  '}{env.name}: Python {env.version or '?'}, {env.kind}, {env.python}{kernel}"


async def _found_envs(pane) -> list:
    found = await asyncio.to_thread(envs.discover, _base(pane))
    current = pane.kernel.env
    return found if any(env.same(current) for env in found) else [current, *found]


async def list_environments(pane) -> str:
    found = await _found_envs(pane)
    lines = [f"Environments gpython found for {pane.name} (* runs the kernel now):"]
    lines += [_env_line(env, pane.kernel.env) for env in found]
    lines.append("Switch with action switch and `name`: a name from this list, or the path of a python or of an environment's folder")
    return "\n".join(lines)


async def _env_named(pane, name: str):
    path = Path(name).expanduser()
    if path.exists():
        return envs.from_python(path if path.is_absolute() else _base(pane) / path)
    found = await _found_envs(pane)
    exact = [env for env in found if env.name == name]
    close = exact or [env for env in found if name in env.name or name == str(env.python)]
    if not close:
        raise ToolError(f"No environment matches {name!r}. Action list shows the ones gpython found; a path to a python works too")
    if len(close) > 1 and not exact:
        raise ToolError(f"{name!r} matches several environments: {', '.join(env.name for env in close)}. Give the whole name or the path of its python")
    return close[0]


async def switch_environment(tools, pane, name) -> str:
    """Run the kernel in another environment, as the picker (f6) does; ipykernel is installed
    into a virtual environment that lacks it. No dialog: what the picker would ask is refused."""
    if not isinstance(name, str) or not name.strip():
        raise ToolError("`name` is needed for switch: a name from action list, or the path of a python")
    if pane._run_lock.locked():
        raise ToolError("Cells are running. Stop them with the kernel tool (interrupt) or wait with run_wait, then switch")
    env = envs.runnable(await _env_named(pane, name.strip()), _base(pane))
    old = pane.kernel.env
    if env.same(old):
        return f"The kernel already runs in {env.name} ({env.python})"
    try:
        await envs.ensure_ipykernel(env)
    except envs.EnvError as error:
        if env.prefix is None:
            raise ToolError(f"{env.name} ({env.python}) has no ipykernel and is not a virtual environment, so gpython installs nothing into it. Ask the user to make an environment from it (f6, or :uv venv), then switch to that") from None
        raise ToolError(f"ipykernel could not be installed into {env.name}:\n{error}") from None
    await pane.switch_env(env)
    if not pane.kernel.env.same(env):
        raise ToolError(f"A kernel did not start in {env.name} ({env.python}). The kernel runs in {pane.kernel.env.name} again, with no variables: run the cells again")
    return f"The kernel runs in {env.name} now ({pane.kernel_label}, {env.python}); it ran in {old.name}. All variables are gone and the cells are out of date: run them again"
