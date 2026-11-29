# 19 – Agent panel input (branch `agent-input`, 2026-11-28)

One small PR on plan 18's panel: a real input box, copy and paste that work, and the agent's own
slash commands. Only `agent.py` changes (and its tests); `app.py` gets one ex subcommand.

## Now (main, cc6b61e)

- The input is a one-line `Input`. Its paste keeps only the first line: pasted code loses the rest.
- Mouse selection in the transcript works, but ctrl+c in the input is "stop agent" with priority,
  so the screen's copy never runs.
- `/foo` already goes to the agent as text (only `/model` is gpython's), but the panel ignores
  `available_commands_update`, so nothing lists or completes the agent's commands.

## Change

1. **Input**: `AgentInput` becomes a plain `TextArea` (not `VimTextArea`), 1 to 8 rows, grows
   with its text. enter sends; ctrl+j, alt+enter and shift+enter (where the terminal tells it
   apart) add a line. Paste keeps every line. A number or esc still answers a permission when
   the input is empty.
2. **Copy**: ctrl+c copies the mouse selection when there is one, else stops the agent.
   super+c copies. `:agent copy` copies the last reply, `:agent copy code` its last code block
   (OSC 52, `app.copy_to_clipboard`, as yanks do).
3. **Selection**: check that a drag across several transcript entries is highlighted and
   copies as plain text (tool lines included as shown); fix what does not.
4. **Slash commands**: keep the agent's `available_commands_update` list. Typing `/` at the
   start shows a popup of gpython's (`/model`) and the agent's commands with their
   descriptions; tab or enter picks, the text goes to the agent as `/name args`.

## Later (own PRs)

- Sessions: keep the chosen model, `session/load` to resume.
- Send selected cells: needs a multi-cell selection in cell mode (`pane.py`, so the bench).
- Vim keys in the input.

## Done (2026-11-28)

- Entries are drawn as Text at the panel width (`EntryView`, `flat_text`): Markdown answers,
  tool lines and plans can be selected; main selected nothing in an answer.
- Box: `TextArea`, enter sends, ctrl+j / alt+enter / shift+enter new line, grows to 8 rows.
- ctrl+c copies a selection (transcript or box), else stops; super+c copies. `:agent copy [code]`.
- `/` lists gpython's and the agent's commands (`available_commands_update`); tab or enter fills in.
- ctrl+o shows / hides folded steps of every turn (kept hidden, not removed); the fold line says "thought" too.
- Tests: `tests/test_agent_panel.py` (paste, drag + ctrl+c, `:agent copy`, slash list). Bench unchanged.

## Found, not fixed

- After a mouse click in the panel the mode chip shows NORMAL until the next key (main too).

## Unresolved questions

- Newline key: ctrl+j and alt+enter enough, or should enter add a line and ctrl+enter send?
- `:agent copy` only, or also a key in the panel (input empty: `y`)?
