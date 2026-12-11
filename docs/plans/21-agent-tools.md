# 21 – Agent tools over what exists (branch `agent-tools`, 2026-12-10)

Step 2 of 20-agent-notebook.md. Six tools in `notebooktools.py`; the text they answer with is
built in `agenttools.py` (pure, imported on first use). No change to pane.py, app.py, cell.py.

## Tools

- `graph {cells?}`: per cell `defines | uses name (owner) | mutates`, `depends on`, `used by`,
  each with "through them" for the indirect ones. `pane.graph()`, nothing runs or repaints.
- `input_reply {text, timeout?}`: dismisses the pane's `InputPrompt` with the text (the same
  path as the user's enter), waits for the end, the next prompt or the timeout.
- Waiting: `cells_run` polls every 50 ms for `pane._input_screen` and answers at once: state
  `waiting for input`, the prompt, "answer with input_reply". `cells_read` shows the same.
- `undo {steps?}`, `redo {steps?}`: `pane.undo()` / `redo()` per step; the answer is the diff of
  the notebook before and after each step. Shared timeline: may take back a user's change.
- `changes {reset?}`: mark = snapshot (id, kind, source per cell) per notebook, taken at the
  first tool call after the notebook opened (any tool), or on `reset`. One `NotebookTools` per
  app, so every agent on the link shares the mark. A cell removed and put back gets a new id:
  paired by kind + text.
- `cell_output {cell, start_line?, end_line?, search?, image?}`: numbered lines, 12000
  characters a page, a line cut at 2000; search ignores case, 1 line of context, 40 matches;
  `image` is 1-based. A clipped output and unsent pictures name this tool.

## Not done

- An agent's edit to a cell off screen is not a text step on the timeline (plan 18): `undo`
  cannot take it back; `changes` still shows it.
- `changes` does not say who made a change (agent or user).
- No offset by characters: one output line longer than 2000 characters is cut.
- A prompt hidden under another dialog is refused, not answered.

## Unresolved questions

- Mark per agent session (reset on `:agent new`) instead of per app?
- Should `input_reply` refuse a password prompt, so a secret never comes from an agent?
- `undo`: refuse when the newest change is the user's, or keep "say what was taken back"?
- `cells_run` while the debugger is paused: answer at once too?
