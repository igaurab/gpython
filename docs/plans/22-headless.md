# 22 – Headless: gpython with no window (branch `headless`, 2026-12-10)

Step 1 of 20-agent-notebook.md. An agent works on a notebook with no human and no terminal.

## Decided (user, 2026-12-10)

- One process per notebook (per `serve`), not one server for many.
- New on main; `agent-experiments` is not used.

## Shape

- `gpython serve FILE ...` (`serve.py`): the whole app in Textual's headless mode, so panes,
  kernel, undo, checkpoints and every notebook tool are the same code as in a window. The agent
  link opens when the notebook is loaded. Ends on SIGINT / SIGTERM. Saves nothing on exit.
- `gpython mcp FILE` (`mcpserver.py`): uses a live gpython that has FILE open (link file now
  lists `files`), else starts `gpython serve --child FILE` on the first tool call. `--child`
  prints the address as one JSON line and ends when its stdin closes (the MCP server is gone).
- `gpython mcp` with no file: unchanged.

## Limits

- uv flags (`--with`, `--extra`) reach `serve`, not `mcp FILE`.
- `files` in the link file are those open when the link opened, not ones opened later.
- Windows: `serve` has no signal handler; it ends when its console does.
- Notifications (hints, install offers) are seen by nobody; tools answer with their own text.

## Unresolved

- Save on exit, or autosave, for `mcp FILE`? Now the agent must call `notebook_save`.
- `gpython mcp FILE` attach: should a human opening FILE later see the agent's live kernel?
- A tool to open another notebook in the same process (plan step 4)?
- Idle timeout for a `serve` nobody talks to?
