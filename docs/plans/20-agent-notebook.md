# 20 – A notebook for AI agents (roadmap, 2026-12-10)

Goal: gpython as the notebook agents work in ("AI native"), not only one they can borrow.
The user asked for all of it. One worktree, branch and PR per step; green CI, then squash-merge.

## Steps

| # | Step | Plan | State |
|---|------|------|-------|
| 1 | Headless: `gpython serve FILE`, `gpython mcp FILE` | 22 | merged, PR #32 |
| 2 | Tools over what exists: graph, input_reply, undo, redo, changes, cell_output, debug | 21 | merged, PR #33 |
| 3 | Checkpoints: `:checkpoint`, `:restore`, tool `checkpoint` | 19 | merged, PR #31 |
| 4 | Lifecycle tools: open / close notebook, move cell, many edits, install package, environment | 26 | branch `agent-lifecycle` |
| 5 | Long runs: background run, status, wait for output | 26 | branch `agent-lifecycle` |
| 6 | Human + agent: proposed edits, user changes, mark on agent cells, notes for the agent | – | not started |
| 7 | Permissions (read / edit / full) + audit | 24 | branch `experiment-log` |
| 8 | Many agents: a kernel per fork | 25 | branch `forks` |
| 9 | Data helpers: dataframe, memory | 26 | branch `agent-lifecycle` |
| 10 | Compact export: `notebook_overview` | 26 | branch `agent-lifecycle` |
| 11 | Forks: `:fork NAME`, own kernel from a checkpoint, compare, promote | 25 | branch `forks` |
| 12 | Experiment log: every agent action kept, `:experiments` timeline | 23 | branch `experiment-log` |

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

- Step 6: proposed edits for every agent, or a mode (`:agent review on`)?
- Is the shared kernel between user and agent the point, or should an agent get its own by default?
- Release: one version for all of it, or one per step?
