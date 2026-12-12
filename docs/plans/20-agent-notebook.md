# 20 – A notebook for AI agents (roadmap, 2026-12-10)

Goal: gpython as the notebook agents work in ("AI native"), not only one they can borrow.
The user asked for all of it; all twelve steps are merged (2026-12-12). 35 MCP tools.

## Steps

| # | Step | Plan | State |
|---|------|------|-------|
| 1 | Headless: `gpython serve FILE`, `gpython mcp FILE` | 22 | merged, PR #32 |
| 2 | Tools over what exists: graph, input_reply, undo, redo, changes, cell_output, debug | 21 | merged, PR #33 |
| 3 | Checkpoints: `:checkpoint`, `:restore`, tool `checkpoint` | 19 | merged, PR #31 |
| 4 | Lifecycle tools: open / close notebook, move cell, many edits, install package, environment | 26 | merged, PR #35 |
| 5 | Long runs: background run, status, wait for output | 26 | merged, PR #35 |
| 6 | Human + agent: agent marks, notes, user_changes, proposals (review mode) | 27 | merged, PR #39 |
| 7 | Permissions (read / edit / full, destructive switch) + audit in the experiment log | 24 | merged, PR #34 |
| 8 | Many agents: a kernel per fork, `notebook` on every tool | 25 | merged, PR #36 |
| 9 | Data helpers: dataframe, memory | 26 | merged, PR #35 |
| 10 | Compact export: `notebook_overview` | 26 | merged, PR #35 |
| 11 | Forks: `:fork NAME`, own kernel from a checkpoint, compare, promote | 25 | merged, PR #36 |
| 12 | Experiment log: every agent action kept, `:experiments` timeline | 23 | merged, PR #34 |

Fixes found on the way: the cell selected after a run stays on screen (#37, #38, #41); the
debugger knows cells that ran at the same time (#40).

## Decided (user, 2026-12-10)

- Headless: one process per notebook; new on main (`agent-experiments` not used).
- Fork: a notebook from a cell down, own kernel from the checkpoint there; file next to the
  original; shared cells locked in the fork.
- Checkpoints: on disk, one per cell, unsavable values skipped and their cell re-run.

## Rules

- Tool logic in new modules, imported where first used; thin `tool_` methods in `notebooktools.py`.
- No new widget per cell; marks go into the existing header.
- Bench before and after any change to app.py, pane.py, cell.py (CLAUDE.md).

## Unresolved

- Review mode: on by default when a window is open? An inline diff under the cell?
- Is the shared kernel between user and agent the point, or should an agent get its own by default?
- Experiment log: also the user's own runs (`log = "all"`)?
- Headless: save on exit or autosave for `gpython mcp FILE`? An idle timeout for `serve`?
- Checkpoints and logs are never pruned by size across notebooks; forks hold N copies of the data.
- Release: one version for all of it, or several?
- Each plan (19, 21–27) ends with its own open questions.
