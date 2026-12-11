# 23 – Experiment log (branch `experiment-log`, 2026-12-10)

What agents ran and changed, kept per notebook, to look at afterwards. Code: `explog.py`
(no textual), `expview.py` (the screen).

## Shape

- Hook: `NotebookTools.call` → `explog.guarded` → `_call_tool` (the old `call`). One place:
  permission check (24-permissions.md), cells before, the tool, cells after, entry appended in a
  thread. Any error in logging is swallowed.
- Logged: every call whose permission class is not `read`, minus the debugger's stepping
  (`debug start` is logged). So: cells_run, cell_insert, cell_edit, cell_delete, python_eval,
  kernel, checkpoint save / restore / delete, undo, redo, input_reply, debug start,
  notebook_save, experiments clear. Refused calls too. Reads never.
- Entry (one JSON line): `id` (1, 2, … per log), `time`, `session` (random per gpython), `who`,
  `tool`, `args` (strings cut at 200), `status` ok | error | running | refused | note,
  `seconds`, `cells`, and `code` (python_eval), `answer` (the tool's text, when no cell ran or it
  failed), `text` (note), `mode` (refused).
- Cell record: `cell` (label), `id`, `kind`, `source`; `before` when the text changed; `added` /
  `removed`; for a run `status`, `seconds`, `output` (colour codes out), `images` (file names).
  Found by comparing every cell's text and run number before and after: no tool is touched.
- Who: MCP `initialize` → `clientInfo.name` → the link's hello `{"token", "client"}` →
  `call(..., client)`. Unknown: `agent`.
- Files: `~/.gpython/experiments/<hash of path>/log.jsonl`, pictures `<id>-<n>.png` beside it,
  mode 600, folder 700. Same path hash as checkpoints.
- Caps: output and source 20 000 characters each (middle left out), 8 pictures an entry, 2 MB a
  picture, 200 KB an entry (texts shrink, then cells are left out and counted), 50 MB a
  notebook (oldest entries go, down to 80 %).
- Prune: entries and pictures older than 30 days, once a day (`experiments/.pruned`), at the
  first entry a gpython writes. Nothing at start-up.
- Untitled notebook: entries in memory, no pictures; written out when it gets a name.
- A password typed through `input_reply` (getpass) is not kept.
- `[agent] log = "agents" | "off"`. The user's own runs are not logged.

## For the user

- `:experiments` (`:exp`): one screen, one OptionList, newest last, the last row selected:
  `14:03  claude-code  ran c3  ✓ 0.5s  accuracy = 0.86` (first output line; an error's last line).
  Notes bold in the accent colour, refusals dim. The newest 2000 rows.
- Keys: enter the whole entry (TextView: diff, source, output), `f` only this row's cell / all,
  `r` the cell gets the entry's source, `R` the source before the entry's edit (same path as an
  agent's edit: `u` takes it back), j k g G, q / escape.
- `:experiments c3`: only c3. `:experiments clear`.

## For agents

- Tool `experiments {action, cell?, limit?, id?, text?}`: `list` (20, at most 200), `show`
  (full entry, 4 pictures), `note` (a summary row), `clear`.
- INSTRUCTIONS asks for a `note` at the end of a piece of work.

## Limits

- Cell ids are new in every gpython: a cell's history is by id inside a session and by label
  (c3) across sessions, so after cells were added above it an old entry may be about another cell.
- Two gpythons writing one log can give the same id twice.
- A run still going at the tool's timeout is logged as `running`, with the output so far.
- Pictures are not shown in `:experiments`, only named; an agent gets them with `show`.
- A renamed file starts a new log.

## Unresolved

- `log = "all"`: the user's own runs too? Needs a hook in `pane.run_cells`.
- Stable cell ids across sessions (a content hash, or an id kept in the file)?
- Show pictures in the entry view (imageview.py)?
- `:experiments` live: refresh while an agent works? Now it shows the log as it was when opened.
- Diff two entries of one cell side by side?
- Log the debugger's steps and `postmortem`?
