# 27 – User and agent on one notebook (branch `human-agent`, 2026-12-11)

Step 6 of 20-agent-notebook.md. Code: `cellmarks.py` (marks, notes), `userchanges.py` (what
the agent saw), `review.py` (proposals), `proposalview.py` (the list). Small hooks in
`cell.py`, `pane.py`, `app.py`, `notebooktools.py`, `lifecycle.py`.

## Decided / defaults

- Agent mark: on. Review mode: off (`:agent review on`, `[agent] review = true`). The user
  decided nothing about review; off keeps "apply at once + undo".
- No window (`gpython serve`, `gpython mcp FILE`): review never on (`review.no_window`).
- Nothing of this is written into the notebook file.

## Shape

- State: one attribute, `CellState.marks` (None, or `CellMarks(agent, proposal, note)`), one
  term in the header key. No widget, no CSS class. Header, after ⚑ and the fork mark:
  ` ✎ claude-code` · ` ± proposal claude-code` (` ± 2 proposals`) · ` ✉ note`.
- Who: the MCP client name (`explog.who_calls`); `agent` when unknown; 20 characters in the header.
- One place around every tool: `userchanges.tool_call` (from `NotebookTools._call_tool`).
  Snapshot before and after the tool; the difference is the call's own change.
- Agent mark: set there for cells changed or added by cell_edit, cells_edit, cell_insert,
  fork pull, and by an accepted proposal. Goes in `CellState.edited_by_hand`: called where an
  editor begins an undo step, undoes or redoes one, and in `replace_source` (ex commands). One
  attribute read for a cell without a mark; nothing per keystroke. `:agent marks clear`.
- Store: `~/.gpython/marks/<hash of path>.json`, `{cells: [{at, source, agent, note}]}`,
  mode 600. Written on save (`pane.write_file`), on a note change, on `:agent marks clear`.
  Attached after the first frame (after checkpoints and forks): cell with that text nearest
  to `at`; agent mark needs the text; a note falls back to `at`.
- Notes: `:note TEXT` / `:note` / `:note clear` on the current cell. Agents: `-- note from the
  user: TEXT` in cells_read and notebook_overview (`note` in json), tool `notes {action: list |
  done, cell?, reply?}`. done removes the note, notifies the user, and is an entry of the
  experiment log (`notes done c2`). One sentence in INSTRUCTIONS.
- `Seen` per agent and notebook: the cells as the agent last saw them. Starts at its first
  call. Moved by answers that show sources (`_answer`: cells_read, cells_run, cell_insert with
  run; notebook_overview; user_changes) and by the agent's own changes (cell_edit, cells_edit,
  cell_insert, cell_delete, cell_move, undo, redo, fork). What still differs: the user, or
  another agent.
- `user_changes {reset?}`: `changes_text(seen, now)`; the answer is a read. Class read.
- Warning: first line of cell_edit, cells_edit, cell_insert, cell_delete, cells_run:
  `The user changed c2, c5 since you last read them: user_changes shows what`. A cell is
  named once per text; user_changes still shows it.
- Overwrite: cell_edit / cells_edit with `source` on a cell that differs from `Seen` is
  refused; passes after cells_read or user_changes. `old` / `new` is not checked (fails by itself).
- Review on: cell_edit, cells_edit (one proposal per cell), cell_insert (nothing runs),
  cell_delete answer `Proposed to the user (#3): waiting for accept or reject` and change
  nothing. Permission class stays `edit`; fork locks checked first.
- cells_run on a cell with a waiting edit: runs the current text, first line says so.
- `:proposals` / `:props`: modal, OptionList + diff of the row (against the text of now; new
  cell `+`, delete `-`). a accept, x reject, A / X all, enter goes to the cell, q closes.
  `:accept [N | all]`, `:reject [N | all]`: no argument = oldest proposal of the current cell,
  N = proposal #N, all = every one of the notebook.
- Accept: `_set_source` through the editor (cell mounted first, one undo step), `pane._insert`,
  `pane._remove_cells`; agent mark set; folded into the proposer's `Seen`. Reject: dropped.
  Both: experiment log entry by `user` (`accepted proposal #3 from claude-code: edit c2`, with
  the cell before and after).
- Stale = cell text ≠ text at proposal time; the list says so. old/new: applied to the text
  of now when `old` occurs once, else accept refuses. Whole text: replaces (the diff shown is
  against now). Cell gone: accept drops the proposal.
- Outcome to the agent: first line of its next tool answer (`The user accepted #3 and rejected
  #4`), once; `proposals {action: list}`: waiting ones (all agents), its decided ones.

## Limits

- Proposals live in memory: gone when gpython closes. Marks of an untitled notebook too.
- A cell deleted and put back by undo loses its marks. An agent's `undo` / `redo` takes the
  agent mark of the cell away (it goes through the editor's history, like the user's).
- A second proposal for a cell is made on the cell's current text, not on the first proposal.
- An agent's edit while the user types in the same cell: the user's next key starts a new
  undo step and takes the mark.
- A long tool that changes cells (cell_insert with run) counts only the cell it added as its own.
- The agent mark is not stored for text that was never saved.
- Two agents with the same client name share one `Seen` and one set of outcomes.

## Unresolved questions

- Review on by default when a window is open?
- Inline diff under the cell (a hint line or a painted block) instead of only `:proposals`?
- A key in cell mode for accept / reject (which)?
- `:accept all`: the notebook (now) or only the current cell?
- Should a note with a `reply` stay visible on the cell until the user dismisses it?
- Keep proposals across sessions?
- Should an agent's own `undo` restore the mark the cell had before?
