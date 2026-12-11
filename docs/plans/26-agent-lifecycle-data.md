# 26 – Agent tools: lifecycle, long runs, data, overview (branch `agent-lifecycle`, 2026-12-10)

Steps 4, 5, 9, 10 of 20-agent-notebook.md. 11 new tools, `cells_run` gets `background`. Thin
`tool_*` in `notebooktools.py`; logic in new modules imported at first use: `lifecycle.py`,
`bgruns.py`, `datatools.py` (+ `datakernel.py`, sent to the kernel), text in `agenttools.py`.
No change to app.py, pane.py, cell.py.

## Overview (step 10)

- `notebook_overview {cells?, sources?: full|head, outputs?: none|short|full, format?: text|json}`.
- Per cell: `cN kind state time checkpoint | defines … | uses name (owner)`, source indented by
  2, output after `>`. short = first line (error: last line) + `(+N lines)` + `picture`.
- head = first 3 lines + `… +N lines`. full output clipped at 4000 characters a cell.
- Answer capped at 60000 characters: cells that do not fit are named with the `cells` to ask for.
- JSON: keys with nothing to say left out.

## Long runs (step 5)

- `cells_run {background: true}` → `Started run r3: c1, c2`. Every `cells_run` is a run; one
  that passes its timeout names its id.
- `RunBook` in `NotebookTools` (made at first run): 12 runs a notebook, runs of closed
  notebooks dropped. A run = the future of `pane.run_cells`, its cells (worked out by the
  rules of `run_cells`: stale ancestors, mutated owners, downstream in reactive mode), each
  cell's run number at the start, characters of output already answered.
- Cell phase: run number unchanged → queued (not run when the run is over); else running, ok, failed.
- `run_status {run?}`: state (running, waiting for input, paused in the debugger, ended,
  failed), time, cells by phase, last 10 output lines of the running cell. Reads nothing as seen.
- `run_wait {run?, until?: end|output, timeout?}`: polls 50 ms; ends on run end, a prompt, a
  debugger pause, new text (until output), timeout (120 s). Answers the head + only the output
  since the last `run_wait` (last 8000 characters when longer).
- No `run`: newest run of the notebook.

## Lifecycle (step 4)

- `notebook_open {path, create?}`: `app.open_file(path, "tab")`, then the active window is
  set back. Missing file needs `create` (writes the file, makes folders); existing file with
  `create` refused. Answer names what to pass as `notebook`. Link file's `files` updated, so
  `gpython mcp FILE` finds a notebook opened later.
- `notebook_close {notebook, save?, discard?}`: `app.delete_buffer(force=True)`. Refused: no
  `notebook`, unsaved changes without save/discard, cells running, last notebook with no window.
- `cell_move {cell, after}`: `pane._move_to` + `("move", …)` on the undo timeline, as `J`/`K`.
  A move marks nothing out of date (by hand neither).
- `cells_edit {edits}`: all checked on the texts as they are (two edits of one cell chain),
  then applied with the same path as `cell_edit`; one refusal names the edit, nothing changes.
- `package_install {packages}`: `envs.sync` when `envpicker.project_sync` says the uv project
  declares them (`:sync`), else `envs.install` (`:pip`). Flags refused. Answer: command, last
  15 installer lines, restart needed or not (a package the kernel had imported whose version
  changed; asked in the kernel before and after).
- `environment {action: list|switch, name?}`: `envs.discover`; switch = `envs.runnable`,
  `envs.ensure_ipykernel`, `pane.switch_env` (the picker's `use` without its dialog).

## Data (step 9)

- `datakernel.py`: standard library only; its text is sent with each request and run in a
  namespace of its own (`exec`), one JSON line back, nothing left in the user's names.
  pandas / polars taken from `sys.modules` by the value's type; never imported.
- `dataframe {name, action, n?, columns?, query?, column?}`: pandas and polars, DataFrame and
  Series. Rows: default 10, max 100; 50 columns, 60 characters a cell; schema 200 columns.
  filter: `DataFrame.query` (pandas), `DataFrame.sql` where-clause (polars).
- `memory {}`: process RSS (psutil in the kernel; peak from `resource` without it); variables
  by size, top 40: `memory_usage(deep=True)`, `estimated_size`, `nbytes`, else `sys.getsizeof`;
  list/tuple/set/dict walked with what they hold, up to 100000 values (`or more` past that).
  Cells by last run time, top 15, with the variables over 100 kB they define.
- Both refused while cells run (the request would queue behind the run).

## Not done

- `environment`: no create (`uv venv`), no `uv add`; a bare interpreter without ipykernel is refused.
- `package_install`: no timeout, no uninstall, no `uv add` to pyproject.toml.
- `notebook_close` cannot name an untitled notebook; `notebook_open` cannot show the notebook to the user.
- `cell_move` of a cell off screen scrolls the user's window to it (the pane's move path does).
- pandas is not a dev dependency: the pandas test skips without it (run: `uv run --with pandas pytest tests/test_data_tools.py`); polars checked by hand only.
- Cells of a run are worked out at its start: a cell edited while it is queued may differ.

## Unresolved questions

- `notebook_open`: keep the user's active window (now), or show the opened notebook?
- Last notebook with a window: `notebook_close` leaves an untitled one, like `:bd`. Refuse instead?
- pandas in the dev group, so the dataframe test always runs?
- `package_install`: offer `uv add` (writes pyproject.toml) behind a flag?
- `memory`: walk containers deeper than 100000 values, or estimate from a sample?
- Should `run_wait` send pictures a cell drew, or keep naming `cell_output`?
