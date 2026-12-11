# 25 – Forks (branch `forks`, 2026-12-10)

Try different code from the same state, side by side; always see which notebook is the
original. Code: `forks.py`, list: `forklist.py`. Built on checkpoints (19-checkpoints.md).

## Decided (user, 2026-12-10)

- A fork is a notebook from a cell down. `:fork NAME` on a cell: that cell is the fork point.
  Cells up to it are shared, cells below are the fork's own. Own kernel, started from a
  checkpoint at the fork point; shared cells do not run again.
- A real file next to the original: `sort.ipynb` → `sort.fork-NAME.ipynb` (`.py` → `.fork-NAME.py`).
  The relation is in `~/.gpython`, not in the file.
- Shared cells are locked in the fork; edit them in the original. The fork says when the
  original's shared part changed and offers `:fork sync`.
- Forks run when asked, not all at once.

## Shape

- Record: `~/.gpython/forks/<hash of fork path>.json`: name, fork file, parent file, point
  (number of shared cells), text of the shared cells, text of the original's cells below at
  fork time (for diff and the `changed` mark), key of the starting checkpoint. Read after the
  first frame, only when `~/.gpython/forks` exists. A record whose fork file is gone is ignored.
- Create: `checkpoints.write(pane, cell, folder)` (new; `save` uses it) writes a fresh checkpoint
  of the original into the fork's own checkpoint folder. The original's checkpoints are not
  touched. Fork file = all cells, no outputs. Opened in a tab like any file; then
  `checkpoints.restore` on the fork-point cell: shared cells show as run with their outputs.
  The fork uses the original's remembered environment.
- State: `Buffer.fork` (the record, None in a normal notebook), `Buffer.fork_title` (text added
  to `pane.title`, so the header line and the window status line show it),
  `CellState.locked`, `CellState.fork_mark` (painted in the header; one more term in the header key).
  No widget, no CSS.
- Title: `⑂ quick ← sort.ipynb @ c4` in a fork (plus `· the original changed (:fork sync)`),
  `● original · 2 forks` in an original.
- Marks: `🔒` on shared cells, `🔒 fork point` on the last one, `changed` on an own cell that is
  not a cell the original had at fork time (difflib over the cell texts; 0.5 s after typing stops).
- Locking: text → `VimTextArea.edit` asks `Cell.edit_refused` (one attribute read per edit);
  `CellState.replace_source` returns; add, paste, delete, move, split, kind → `pane.fork_refuses`
  at the start of each; tools → `NotebookTools._unlocked`. Running a locked cell is allowed.
- Out of sync: original's cells up to the point ≠ recorded shared text. Checked when the fork
  opens, when a notebook of the family is saved, and in `:forks`.
- `:fork sync [cN]`: fork file = original's cells up to the point (cN, else the cell with the
  fork point's text, else the old place) + the fork's own cells; fresh checkpoint of the
  original when it is open and up to date; the fork is closed and opened again (new kernel).
- `:fork restart`: `checkpoints.restore` of the starting checkpoint.
- `:forks` / `:fork list`: modal list, original + forks, state of the own cells
  (`✓ 0.4s`, `⟳ running`, `✗ error in c6`, `○ not run`, `◌ 1 of 2 run`, `not open`). Enter goes
  to one; a fork that was not open opens in its starting state.
- `:fork compare [NAMES] [-- EXPR ...]`: text table (TextView), column per notebook: file,
  state, run time of each own cell, `repr` of each expression (one request per kernel, 15 s).
- `:fork diff [NAME]`: unified diff per own cell against the original's cells at fork time.
- `:fork pull [NAME] cN`: copy of the fork's cell below the current cell (one undo step).
- `:fork promote`: asks; the fork's buffer becomes the original (path renamed, kernel, outputs
  and undo kept), the original's buffer closes, the fork's file and record go, checkpoints move.
  The replaced file is copied to `~/.gpython/forks/replaced/`.
- `:fork drop [NAME]`: asks; closes the buffer, deletes file, record, checkpoints.
- Cap: `max_kernels` in `[fork]` of the config (default 4) open forks; create and `:forks` refuse above it.
- Agents: tool `fork` (create, list, compare, diff, promote, drop, pull, sync, restart).
  `create` answers with the file name to pass as `notebook`; the user's active window stays.
  Headless (`gpython serve`, `gpython mcp FILE`): a fork is one more open notebook.

## Limits

- A value that cannot be pickled does not cross: its cell runs again in the fork.
- N forks of big data = N copies in memory (one kernel each) and N pickles on disk.
- Not kept across the fork: what checkpoints do not keep (working folder, seeds, sockets).
- An untitled notebook cannot be forked. A fork cannot be forked.
- A fork file opened by `:e` or at launch starts with an empty kernel (`:fork restart` loads
  the state) and does not count against the cap until it is open.
- A change of the original's shared cells shows in the fork after the original is saved.
- `:fork sync` and `:fork promote` are not on the undo timeline. Sync drops the fork's undo steps.
- Renaming or moving a fork or its original by hand loses the relation.
- `:checkpoint` on the fork-point cell in the fork replaces the state the fork starts from.
- Compare rows pair own cells by position.

## Unresolved

- Run all forks at once (`:fork run all`)?
- Auto-restore the starting state when a fork file is opened?
- Reuse one pickle for several forks made at the same cell (hard link)?
- Notice a changed original without a save (on focus)?
- Key binding / a place in the window manager for the family?
- Prune `~/.gpython/forks/replaced/`?
