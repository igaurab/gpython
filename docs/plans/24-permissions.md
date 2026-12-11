# 24 – Agent permissions (branch `experiment-log`, 2026-12-10)

Step 7 of 20-agent-notebook.md. The link's token no longer means full power. Code:
`permissions.py`; checked in `explog.guarded`, the one hook around `NotebookTools.call`.

## Shape

- Modes: `full` (default) > `edit` > `read`. Every tool, and every `action` of a tool that has
  one, has a class in `permissions.TOOLS`: read, edit or run. A mode allows its class and the
  ones before it.

  | class | tools |
  |-------|-------|
  | read  | notebooks, cells_read, variables, variable_value, graph, changes, cell_output, checkpoint list, debug locals, experiments list / show / note |
  | edit  | cell_edit, cell_insert, cell_delete, undo, redo, notebook_save, checkpoint delete, experiments clear |
  | run   | cells_run, python_eval, cell_insert with `run`, input_reply, kernel interrupt / restart, checkpoint save / restore, debug postmortem / start / next / step / out / continue / stop |

- `edit` = nothing that touches the kernel. `read` = nothing that changes the notebook, its
  file, or the kernel.
- Destructive switch, apart from the mode: `[agent] destructive = false` refuses cell_delete,
  kernel restart, checkpoint delete, experiments clear in every mode. Kept apart because
  "may run code" and "may lose things" are two questions.
- An action the table does not know counts as the tool's strictest class. A tool not in the
  table counts as run. `test_every_tool_and_every_action_has_a_class` fails for a new tool
  without a row.
- Refusal: a normal answer with isError: the mode, what the call would do, how the user changes
  it. Written to the experiment log (`status: refused`, `who`, `mode`).
- Set: `:agent permission read|edit|full`, `:agent destructive on|off` (saved in the config, in
  force at once; no value shows what is set). Config: `[agent] permission`, `[agent] destructive`.
- Headless: `gpython serve --permission MODE [--no-destructive] FILE` (for that process, until
  `:agent permission` is typed). `gpython mcp --permission MODE [--no-destructive] [FILE]` sends
  them in the link's hello and to the gpython it starts; a connection gets the stricter of the
  app's rule and its own.

## Limits

- `gpython mcp --permission` is a promise of the MCP config, not a wall: an agent that can read
  the link file can connect without it. The wall is the app's own mode (config, `:agent
  permission`, `serve --permission`).
- `variable_value` and `variables` are read, though a value's `repr` runs in the kernel.
- `checkpoint save` is run (it pickles in the kernel), so `edit` cannot make one.
- `kernel interrupt` is run: an agent in `edit` cannot stop the user's cell.
- One rule for all agents of a gpython; the agent panel's own agent included.

## Unresolved

- Per-agent rules (the panel's agent full, a linked one read)?
- Ask the user instead of refusing (a prompt in the window, as the panel does for ACP)?
- Should `edit` allow `kernel interrupt` and `debug postmortem`?
- Show the mode in the status bar or the `notebooks` answer, so an agent knows before it tries?
- A `--permission` for the plain window launch (`gpython --permission read FILE`)?
