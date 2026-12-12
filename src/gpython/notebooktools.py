"""The notebook as tools for a coding agent: read cells, change them, run them, look at values.

`SPECS` is what an agent sees (name, description, JSON schema), in the shape the Model Context
Protocol uses for `tools/list`. `NotebookTools` does the work inside the running app, on the
app's own event loop, through the same pane methods the keys use, so a change made by an
agent is on the undo timeline, marks cells out of date and shows on screen like a change made
by hand. The MCP server (mcpserver.py) imports only `SPECS`; nothing here imports textual.

A tool answers with MCP content blocks: text, and PNG pictures for cells that drew a plot.
A cell is named by the number in its header (c3 is 3); the numbers change when a cell is
added or removed, and every answer that changes them says so.
"""

from __future__ import annotations

import asyncio
import base64
import re
from pathlib import Path

OUTPUT_LIMIT = 6000
VALUE_LIMIT = 12000
IMAGES_PER_ANSWER = 4
RUN_TIMEOUT = 120
POLL = 0.05
UNDO_STEPS = 50
PAUSE_TIMEOUT = 30
POSTMORTEM_FRAMES = 4
DEBUG_COMMANDS = {"step": "s", "next": "n", "out": "r", "continue": "c", "stop": "q"}

NOTEBOOK = {"type": "string", "description": "Path or file name of an open notebook. Leave out for the notebook in the active window."}
CELL = {"type": "integer", "description": "Cell number as in its header: 3 is c3."}
CELLS = {"type": "string", "description": 'Cell numbers: "3", "1,4-6", or "all". Leave out for all cells.'}

INSTRUCTIONS = (
    "These tools work on the notebook the user has open in gpython, a terminal notebook, and on its live "
    "Python kernel. The user sees every change at once. Read cells with cells_read before you change them. "
    "Change the open notebook only with these tools: a change written to its file on disk does not reach "
    "the open window. Cell numbers change after cell_insert and cell_delete. Variables stay in the kernel "
    "between runs, so run only the cells you need. Use python_eval to look at values without adding a cell. "
    "Before a risky experiment, checkpoint with action save keeps the state; action restore goes back to it. "
    "Before you change a cell that others build on, graph shows which cells use what it defines. "
    "A cell that calls input() waits: answer it with input_reply. "
    "When a cell fails and the traceback is not enough, debug with action postmortem shows the variables where it failed. "
    "When the user asks what you changed, changes shows it; undo takes a change back. "
    "For a notebook you do not know, start with notebook_overview. "
    "Run long cells with cells_run and background true, then follow them with run_wait. "
    "Look at a DataFrame with the dataframe tool, not by printing it. "
    "To try several approaches from the same state, fork with action create makes a notebook with its own kernel for each: pass its file name as `notebook`. "
    "When you finish a piece of work, leave a short summary with experiments, action note: the user reads the log of what you ran. "
    "The user works in the same notebook: read the notes the user left on cells (the notes tool, `-- note from the user` in cells_read) and treat them as requests."
)


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {
        "name": name, "description": description,
        "inputSchema": {"type": "object", "properties": {**properties, "notebook": NOTEBOOK}, "required": list(required)},
    }


SPECS = [
    _tool("notebooks", "List the notebooks open in gpython: path, number of cells, which one is active and the cell the cursor is in.", {}),
    _tool(
        "cells_read",
        "Read cells: number, kind (code or markdown), run state, source and the output of the last run. "
        "A cell that failed shows its traceback. Plots come back as pictures.",
        {"cells": CELLS, "outputs": {"type": "boolean", "description": "Include outputs (default true)."}},
    ),
    _tool(
        "cell_edit",
        "Change the source of one cell. Give `source` for the whole new text, or `old` and `new` to replace one "
        "exact piece of text that occurs once in the cell. The cell becomes out of date until it runs again.",
        {"cell": CELL, "source": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
        ("cell",),
    ),
    _tool(
        "cell_insert",
        "Add a new cell after cell number `after` (0 puts it first; leave out to add it at the end). "
        "Answers with the new cell's number. Set `run` to run it at once.",
        {
            "source": {"type": "string"}, "after": {"type": "integer"},
            "kind": {"type": "string", "enum": ["code", "markdown"]}, "run": {"type": "boolean"},
        },
        ("source",),
    ),
    _tool("cell_delete", "Remove one cell. Its variables leave the kernel and the cells that used them become out of date.", {"cell": CELL}, ("cell",)),
    _tool(
        "cells_run",
        'Run cells and wait for them: "3", "1,4-6", "all", or "stale" for the cells that are out of date. '
        "Cells they depend on that are out of date run first. Answers with each cell's state and output. "
        "Answers at once when a cell asks for input (input(), getpass): reply with input_reply.",
        {
            "cells": {"type": "string", "description": 'Cell numbers, "all" or "stale".'},
            "timeout": {"type": "number", "description": f"Seconds to wait (default {RUN_TIMEOUT}). The run goes on after that; read the cells later."},
            "background": {"type": "boolean", "description": "Do not wait: answer at once with a run id for run_status and run_wait. For cells that run long."},
        },
        ("cells",),
    ),
    _tool(
        "variables",
        "The variables the cells defined, as they are in the kernel now: name, type, shape or length, a short value and the cell that set it.",
        {"filter": {"type": "string", "description": "Only names or types that contain this text."}},
    ),
    _tool("variable_value", "The full value of one variable: text, or a table for a DataFrame or 2-D array (size limited).", {"name": {"type": "string"}}, ("name",)),
    _tool(
        "python_eval",
        "Run Python code in the notebook's kernel without making a cell, and return what it prints and its last "
        "value. Use it to inspect state while debugging. It runs in the same namespace as the cells, so an "
        "assignment here changes the notebook's variables.",
        {"code": {"type": "string"}, "timeout": {"type": "number"}},
        ("code",),
    ),
    _tool("kernel", "Interrupt the running cell, or restart the kernel (all variables are lost).", {"action": {"type": "string", "enum": ["interrupt", "restart"]}}, ("action",)),
    _tool("notebook_save", "Save the notebook to its file.", {}),
    _tool(
        "checkpoint",
        "A save point for the program's state. `save` keeps on disk the variables of the cells up to `cell` and what "
        "those cells show; the cells up to it must be up to date. `restore` goes back to it: a fresh kernel with those "
        "variables, the cells up to it shown as run, the cells below out of date (leave `cell` out for the nearest "
        "checkpoint at or above the cursor). Use it before an experiment that changes or loses values that take long "
        "to compute. `list` shows the checkpoints, `delete` removes one (`cell` \"all\": every one). A value that "
        "cannot be written to disk is left out; its cell runs again on restore.",
        {"action": {"type": "string", "enum": ["save", "restore", "list", "delete"]}, "cell": {"type": "string", "description": 'Cell number as in its header: "3" is c3. Leave out for the cell the cursor is in.'}},
        ("action",),
    ),
    _tool(
        "graph",
        "How the cells depend on each other: for each cell the names it defines, uses and changes in place (mutates), "
        "the cells it depends on and the cells that use what it defines. `used by` answers what goes out of date "
        "when you change the cell. Worked out from the source; nothing runs.",
        {"cells": CELLS},
    ),
    _tool(
        "input_reply",
        "Answer the cell that waits for input (input(), getpass). Sends `text` as the line the user would type, then "
        "waits for the cell and answers with its state and output, or with the next prompt when it asks again.",
        {"text": {"type": "string"}, "timeout": {"type": "number", "description": f"Seconds to wait for the cell after the answer (default {RUN_TIMEOUT})."}},
        ("text",),
    ),
    _tool(
        "undo",
        "Take back the newest change of the notebook: a text edit, or a cell added, removed, moved or made markdown. "
        "The timeline is shared with the user, so the newest change may be theirs; the answer says what was taken back.",
        {"steps": {"type": "integer", "description": f"How many changes (default 1, at most {UNDO_STEPS})."}},
    ),
    _tool("redo", "Do again the change that undo took back. A new change to the notebook empties what can be redone.", {"steps": {"type": "integer", "description": "How many changes (default 1)."}}),
    _tool(
        "changes",
        "What changed in the notebook since the mark: cells added, removed and moved, and a diff of each edited cell. "
        "The mark is set at your first tool call on the notebook; `reset` sets it to now. Changes by the user count too.",
        {"reset": {"type": "boolean", "description": "Set the mark to now."}},
    ),
    _tool(
        "cell_output",
        "The output of one cell beyond what cells_read shows. With nothing else: the first page, lines numbered. "
        "`start_line` and `end_line` choose the lines. `search` returns the lines that contain a text, with their "
        "numbers and the lines around them. `image` returns one picture of the cell (1 is the first).",
        {
            "cell": CELL, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
            "search": {"type": "string"}, "image": {"type": "integer"},
        },
        ("cell",),
    ),
    _tool(
        "debug",
        "The debugger. `postmortem` with a `cell` that failed: the frames where the error was raised and the local "
        "variables of each, then the debugger closes. `start` with a `cell`: run it and pause on its first line; a "
        "cell that calls breakpoint() pauses there in any run. While paused: `next` runs the line, `step` goes into "
        "a call, `out` runs to the end of the function, `continue` runs on (with `until`, a Python expression: to "
        "the first line where it is true), `locals` shows the pause again, `stop` ends the debugger and the cell. "
        "Each answers with the line it paused on and the local variables. The kernel is busy while paused: no cell "
        "runs and python_eval is refused until `continue` or `stop`.",
        {
            "action": {"type": "string", "enum": ["postmortem", "start", "next", "step", "out", "continue", "locals", "stop"]},
            "cell": {"type": "integer", "description": "For postmortem and start: the cell number as in its header."},
            "until": {"type": "string", "description": "With continue: pause on the first line where this expression is true."},
            "timeout": {"type": "number", "description": f"Seconds to wait for the next pause (default {RUN_TIMEOUT})."},
        },
        ("action",),
    ),
    _tool(
        "experiments",
        "The experiment log: every run, edit and python_eval an agent made on this notebook, with the cell's source and "
        "output at that moment, so an earlier try is not lost when a cell runs again. `list` shows the newest entries, "
        "one line each (`cell`: only the entries of that cell, to compare its tries; `limit`: how many). `show` with "
        "`id` gives one entry in full: source, the diff of an edit, the whole output, pictures. `note` with `text` "
        "writes a summary into the log for the user: leave one when you finish a piece of work. `clear` empties the log.",
        {
            "action": {"type": "string", "enum": ["list", "show", "note", "clear"]},
            "cell": {"type": "string", "description": 'For list: a cell number as in its header, "3" is c3.'},
            "limit": {"type": "integer", "description": "For list: how many entries (default 20, at most 200)."},
            "id": {"type": "integer", "description": "For show: the entry's number, as list shows it (#7 is 7)."},
            "text": {"type": "string", "description": "For note: the note."},
        },
        ("action",),
    ),
    _tool(
        "notebook_overview",
        "The whole notebook in one short answer: per cell its number, kind, state (ok, error, out of date, not run), "
        "run time, source, one line of its output, the names it defines and uses, and a checkpoint mark. The first "
        "call to make on a notebook you do not know; cells_read gives one cell's full output.",
        {
            "cells": CELLS,
            "sources": {"type": "string", "enum": ["full", "head"], "description": "full (default), or head: the first 3 lines of each cell and how many more it has."},
            "outputs": {"type": "string", "enum": ["none", "short", "full"], "description": "short (default): the first line (for an error the last), `+N lines`, `picture`. full: the text, long ones clipped."},
            "format": {"type": "string", "enum": ["text", "json"], "description": "text (default) or json."},
        },
    ),
    _tool(
        "run_status",
        "Where a run started by cells_run is: which cells are done, failed, running, queued, the time so far, and "
        "the last lines the running cell printed. Says when a cell waits for input or the debugger paused the run.",
        {"run": {"type": "string", "description": 'Run id as cells_run gave it, "r3". Leave out for the newest run of the notebook.'}},
    ),
    _tool(
        "run_wait",
        "Wait for a run, then answer like run_status with only the output that is new since the last run_wait. "
        "`until` \"end\" (default) waits for the run to end; \"output\" answers as soon as a cell printed something "
        "new, which follows a training loop without reading everything again. Answers at once when a cell asks for "
        "input or the debugger pauses.",
        {
            "run": {"type": "string", "description": 'Run id, "r3". Leave out for the newest run of the notebook.'},
            "until": {"type": "string", "enum": ["end", "output"]},
            "timeout": {"type": "number", "description": f"Seconds to wait at most (default {RUN_TIMEOUT}). The run goes on after that."},
        },
    ),
    _tool(
        "notebook_open",
        "Open a notebook file (.py or .ipynb) in the running gpython, with a kernel of its own, or with `create` "
        "make a new empty one at `path` (refused when the file exists). Answers with the name to pass as `notebook` "
        "to the other tools. The active notebook stays the same.",
        {"path": {"type": "string", "description": "The file. A relative path starts at the folder gpython runs in."}, "create": {"type": "boolean"}},
        ("path",),
    ),
    _tool(
        "notebook_close",
        "Close an open notebook and stop its kernel. Refused when it has unsaved changes, unless `save` (save them "
        "first) or `discard` (lose them) is true. With no window, the last open notebook stays.",
        {"save": {"type": "boolean"}, "discard": {"type": "boolean"}},
        ("notebook",),
    ),
    _tool(
        "cell_move",
        "Move one cell to after cell number `after` (0 puts it first); both numbers are those before the move. "
        "The same as a move by hand: the cells between get new numbers, run states are kept, undo takes it back.",
        {"cell": CELL, "after": {"type": "integer"}},
        ("cell", "after"),
    ),
    _tool(
        "cells_edit",
        "Change several cells in one call. Each edit is like cell_edit: `cell` with `source` (the whole new text), "
        "or with `old` and `new` (one exact piece that occurs once). All edits are checked first; if one does "
        "not fit, nothing changes and the answer says which one.",
        {
            "edits": {
                "type": "array", "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {"cell": CELL, "source": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
                    "required": ["cell"],
                },
            },
        },
        ("edits",),
    ),
    _tool(
        "package_install",
        "Install packages into the environment the notebook's kernel runs in (uv pip install, or uv sync when the "
        "kernel's uv project declares them), and wait. Answers with the installer's last lines and whether the "
        "kernel must restart to see them.",
        {"packages": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": 'Names as pip takes them: "pandas", "scikit-learn>=1.5".'}},
        ("packages",),
    ),
    _tool(
        "environment",
        "The Python environments gpython found for the notebook (`list`), or run the kernel in another one "
        "(`switch` with `name`). A switch starts a fresh kernel: all variables are lost.",
        {
            "action": {"type": "string", "enum": ["list", "switch"]},
            "name": {"type": "string", "description": "For switch: a name from the list, or the path of a python or of an environment's folder."},
        },
        ("action",),
    ),
    _tool(
        "dataframe",
        "Look at a pandas or polars DataFrame (or Series) in the kernel without printing it. `schema`: each column "
        "with dtype, non-null count, memory and example values. `head`, `tail`, `sample`: `n` rows as a text table. "
        "`describe`: the statistics. `filter`: the rows where `query` holds (pandas: DataFrame.query syntax; polars: "
        "a SQL condition) and how many match. `value_counts`: the most frequent values of one `column`.",
        {
            "name": {"type": "string", "description": "The variable's name."},
            "action": {"type": "string", "enum": ["schema", "head", "tail", "describe", "sample", "filter", "value_counts"]},
            "n": {"type": "integer", "description": "Rows to show (default 10, at most 100; value_counts: 20)."},
            "columns": {"type": "array", "items": {"type": "string"}, "description": "Only these columns."},
            "query": {"type": "string", "description": "For filter, for example: price > 100 and city == 'Oslo'."},
            "column": {"type": "string", "description": "For value_counts."},
        },
        ("name", "action"),
    ),
    _tool(
        "memory",
        "Which variables are large and which cells are slow: the kernel process's memory, the variables by size "
        "(DataFrames and arrays by their own byte count, lists and dicts with what they hold) with the cell that "
        "defines each, and the cells by the time of their last run.",
        {},
    ),
    _tool(
        "fork",
        "Forks: try different code from the same state, each in its own notebook with its own kernel, and compare. "
        "`create` with `name` and `cell` makes a fork of the notebook at that cell (the cells up to it must be up to "
        "date): a file next to it, open, with a kernel in the state of that cell, so the cells up to it do not run "
        "again. It answers with the fork's file name: pass it as `notebook` to the other tools to work in the fork. "
        "In a fork the cells up to the fork point are locked; change the cells below. `list` shows the original and "
        "its forks with the state of their last run. `compare` answers with a table, one column per notebook: run "
        "state, run time of each cell below the fork point, and the value of each of `expressions` in each kernel "
        "(`names` chooses the forks). `diff` shows what the fork `name` changed. `pull` copies cell `cell` of the "
        "fork `name` into the notebook. `promote` makes the fork the original file. `drop` closes the fork and "
        "deletes its file. `sync` takes the original's shared cells again, `restart` goes back to the state the "
        "fork starts from. A value that cannot be pickled does not cross into a fork: its cell runs again there.",
        {
            "action": {"type": "string", "enum": ["create", "list", "compare", "diff", "promote", "drop", "pull", "sync", "restart"]},
            "name": {"type": "string", "description": "The fork's name: letters, digits, - and _."},
            "cell": {"type": "string", "description": 'Cell number as in its header: "3" is c3. For create: the fork point (leave out for the cell the cursor is in).'},
            "names": {"type": "array", "items": {"type": "string"}, "description": "For compare: the forks to show. Leave out for all."},
            "expressions": {"type": "array", "items": {"type": "string"}, "description": "For compare: Python expressions to evaluate in each notebook's kernel."},
        },
        ("action",),
    ),
    _tool(
        "user_changes",
        "What the user changed by hand since you last read the cells (cells_read, notebook_overview, or any answer that "
        "showed their source): cells added, removed and moved, and a diff of each edited cell. Your own edits do not "
        "show; another agent's do. The answer counts as a read; `reset` only sets the mark to now.",
        {"reset": {"type": "boolean", "description": "Set the mark to now and show nothing."}},
    ),
    _tool(
        "notes",
        "Notes the user left on cells for you (`:note TEXT` in gpython): each is a request about its cell. `list` "
        "shows them. `done` with `cell` removes the note of that cell when you did what it asks; `reply` is one line "
        "the user sees.",
        {
            "action": {"type": "string", "enum": ["list", "done"]},
            "cell": {"type": "integer", "description": "For done: the cell number as in its header."},
            "reply": {"type": "string", "description": "For done: one line for the user about what you did."},
        },
        ("action",),
    ),
    _tool(
        "proposals",
        "Review mode (the user turns it on with `:agent review on`): your cell_edit, cells_edit, cell_insert and "
        "cell_delete do not change the notebook, each becomes a proposal the user accepts or rejects. `list` shows "
        "the proposals that wait and how your recent ones ended. A cell with a proposal waiting runs its current text.",
        {"action": {"type": "string", "enum": ["list"]}},
        ("action",),
    ),
]

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


class ToolError(Exception):
    """The request cannot be done as asked; the message goes to the agent."""


def plain(text: str) -> str:
    return _ANSI.sub("", text)


def clipped(text: str, limit: int = OUTPUT_LIMIT) -> str:
    """`text`, with its middle left out when it is longer than `limit`: errors are at the end, headers at the start."""
    if len(text) <= limit:
        return text
    head, tail = limit // 3, limit - limit // 3
    return f"{text[:head]}\n… {len(text) - limit} characters left out …\n{text[-tail:]}"


def parse_cells(text, count: int) -> list[int]:
    """Zero-based positions for "3", "1,4-6" or "all" in a notebook of `count` cells."""
    if text is None or str(text).strip().lower() in ("", "all", "%"):
        return list(range(count))
    found: list[int] = []
    for part in str(text).replace("c", "").replace(" ", "").split(","):
        first, dash, last = part.partition("-")
        if not first.isdigit() or (dash and not last.isdigit()):
            raise ToolError(f'Cannot read "{text}" as cell numbers. Examples: "3", "1,4-6", "all"')
        low, high = int(first), int(last) if dash else int(first)
        if not 1 <= low <= high <= count:
            raise ToolError(f"No cell c{high if high > count or low <= high else low}: the notebook has cells c1 to c{count}")
        found.extend(n - 1 for n in range(low, high + 1) if n - 1 not in found)
    return found


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def image_block(png: bytes) -> dict:
    return {"type": "image", "data": base64.b64encode(png).decode(), "mimeType": "image/png"}


class NotebookTools:
    def __init__(self, app) -> None:
        import weakref

        self.app = app
        self._marks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self._debug_runs: set[asyncio.Future] = set()

    async def call(self, name: str, arguments: dict, client: dict | None = None) -> dict:
        """One tool call from an agent: checked against the permission mode (permissions.py) and
        written to the experiment log (explog.py). `client` is what the agent's connection said
        about itself: its name and the limits it asked for."""
        from . import explog

        return await explog.guarded(self, name, dict(arguments or {}), client or {})

    async def _call_tool(self, name: str, arguments: dict) -> dict:
        """Run one tool. Always answers in MCP's shape; a refusal is an answer with isError."""
        handler = getattr(self, f"tool_{name}", None) if name in {spec["name"] for spec in SPECS} else None
        if handler is None:
            return {"content": [text_block(f"Unknown tool: {name}")], "isError": True}
        try:
            self._mark_new_notebooks()
            from . import userchanges

            content = await userchanges.tool_call(self, name, handler, dict(arguments or {}))
        except ToolError as error:
            return {"content": [text_block(str(error))], "isError": True}
        except Exception as error:
            return {"content": [text_block(f"gpython could not do this: {type(error).__name__}: {error}")], "isError": True}
        return {"content": content if isinstance(content, list) else [text_block(content)], "isError": False}

    def _panes(self) -> list:
        return self.app.workspace.notebooks()

    def _pane(self, arguments: dict):
        wanted = arguments.get("notebook")
        if not wanted:
            return self.app.pane
        target = Path(str(wanted)).expanduser()
        for pane in self._panes():
            if pane.path is not None and (pane.path.resolve() == target.resolve() or pane.path.name == target.name):
                return pane
        names = ", ".join(pane.name for pane in self._panes())
        raise ToolError(f"No open notebook named {wanted}. Open notebooks: {names}")

    def _state(self, pane, arguments: dict, key: str = "cell"):
        number = arguments.get(key)
        if isinstance(number, str) and number.lstrip("c").isdigit():
            number = int(number.lstrip("c"))
        if not isinstance(number, int) or isinstance(number, bool):
            raise ToolError(f"`{key}` must be a cell number, for example 3 for c3")
        if not 1 <= number <= len(pane.states):
            raise ToolError(f"No cell c{number}: the notebook has cells c1 to c{len(pane.states)}")
        return pane.states[number - 1]

    def _mark_new_notebooks(self) -> None:
        """The mark `changes` compares with: each notebook as it was at the first tool call after it opened."""
        for pane in self._panes():
            if pane.buffer not in self._marks:
                self._set_mark(pane)

    def _set_mark(self, pane) -> None:
        import time

        from .agenttools import snapshot

        self._marks[pane.buffer] = (snapshot(pane.states), time.strftime("%H:%M:%S"))

    def _asking(self, pane):
        """The input() prompt this notebook has on screen, or None (variables.InputPrompt)."""
        for view in pane.buffer.views:
            if view._input_screen is not None:
                return view._input_screen
        return None

    def _paused(self, pane):
        """The window of this notebook whose debugger is stopped on a line, or None."""
        for view in pane.buffer.views:
            if view.debug is not None and not view.debug.running:
                return view
        return None

    def _must_be_free(self, pane) -> None:
        """Refuse a run while the kernel waits for an answer: the run would queue behind it."""
        if self._paused(pane) is not None:
            raise ToolError("The debugger is paused on a line: use debug with action continue or stop first (action locals shows where)")
        asking = self._asking(pane)
        if asking is not None:
            raise ToolError(f"{asking.where} waits for input: answer with input_reply, or stop it with the kernel tool (interrupt)")

    def _report(self, state, outputs: bool = True, asking=None) -> str:
        from .pane import needs_run

        status = "out of date" if state.kind == "code" and state.status in ("idle", "ok", "stale") and needs_run(state) and state.exec_count else state.status
        if state.kind == "code" and not state.exec_count and status == "idle":
            status = "not run"
        took = f" {state.duration:.2f}s" if state.kind == "code" and state.duration is not None and status in ("ok", "error") else ""
        head = f"== {state.label} [{state.kind}] {status}{took}" if state.kind == "code" else f"== {state.label} [markdown]"
        waits = asking is not None and state.status == "running" and asking.where == state.label
        if waits:
            head = head.replace("] running", "] waiting for input", 1)
        parts = [head, state.source]
        if state.marks is not None and state.marks.note:
            parts.append(f"-- note from the user: {state.marks.note}")
        output = plain(state.output_text).rstrip() if outputs and state.kind == "code" else ""
        if output:
            parts += ["-- output", clipped(output)]
        if len(output) > OUTPUT_LIMIT:
            number = state.label.lstrip("c")
            parts.append(
                f"-- the whole output is {len(output.splitlines())} lines, {len(output)} characters: cell_output with cell {number} "
                "reads it by `start_line` and `end_line`, or finds a text in it with `search`"
            )
        if waits:
            parts.append(f"-- waits for {'a password' if asking.password else 'input'}, the prompt is {asking.prompt!r}: answer with input_reply")
        return "\n".join(parts)

    def _answer(self, pane, states: list, outputs: bool = True, lead: str = "") -> list[dict]:
        asking = self._asking(pane)
        self._read_by_agent(pane, states)
        text = "\n\n".join(self._report(state, outputs, asking) for state in states)
        blocks = [text_block(f"{lead}\n\n{text}".strip() if lead else text)]
        if outputs:
            pictures = [(state, png) for state in states if state.kind == "code" for png in state.images]
            for state, png in pictures[:IMAGES_PER_ANSWER]:
                blocks += [text_block(f"picture from {state.label}:"), image_block(png)]
            if len(pictures) > IMAGES_PER_ANSWER:
                cells = ", ".join(dict.fromkeys(state.label for state, _ in pictures[IMAGES_PER_ANSWER:]))
                blocks.append(text_block(
                    f"{len(pictures) - IMAGES_PER_ANSWER} more pictures not sent (in {cells}): "
                    "cell_output with `cell` and `image` returns one, 1 is the cell's first picture"
                ))
        return blocks

    async def tool_notebooks(self, arguments: dict) -> str:
        active = self.app.pane
        lines = []
        for pane in self._panes():
            here = pane.buffer is active.buffer
            current = pane.current_cell() if here else None
            cursor = f", cursor in {current.state.label}" if current is not None else ""
            unsaved = ", not saved" if pane.dirty else ""
            lines.append(f"{'* ' if here else '  '}{pane.path or '(untitled)'}: {len(pane.states)} cells{cursor}{unsaved}")
        return "\n".join(lines) + "\n(* is the active notebook)"

    async def tool_cells_read(self, arguments: dict) -> list[dict]:
        pane = self._pane(arguments)
        states = [pane.states[i] for i in parse_cells(arguments.get("cells"), len(pane.states))]
        lead = f"{pane.path or '(untitled notebook)'}: {len(pane.states)} cells"
        return self._answer(pane, states, arguments.get("outputs", True) is not False, lead)

    async def tool_cell_edit(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        state = self._state(pane, arguments)
        source = arguments.get("source")
        if source is None:
            old, new = arguments.get("old"), arguments.get("new")
            if not isinstance(old, str) or not isinstance(new, str) or not old:
                raise ToolError("Give `source` (the whole new text), or `old` and `new`")
            found = state.source.count(old)
            if found != 1:
                raise ToolError(f"`old` must occur one time in {state.label}; it occurs {found} times. Read the cell again or give `source`")
            source = state.source.replace(old, new)
        else:
            old = new = None
            self._unread_refused(pane, state)
        if source == state.source:
            return f"{state.label} already has this text"
        self._unlocked(pane, [state], "change")
        if (review := self._review()) is not None:
            return review.propose_edits(pane, [(state, str(source), old, new)])
        await self._set_source(pane, state, str(source))
        return f"{state.label} changed ({len(str(source).splitlines())} lines). It has not run yet"

    async def _set_source(self, pane, state, text: str) -> None:
        """New text for a cell as one undo step when its editor is on screen; a cell off screen
        takes the text as an ex command would (exlines.py)."""
        widget = pane.widget_of(state)
        editor = widget._editor if widget is not None else None
        if editor is None:
            state.replace_source(text)
            pane.source_changed()
            return
        editor.history.checkpoint()
        editor.replace(text, (0, 0), editor.document.end, maintain_selection_offset=False)
        editor.history.checkpoint()
        if state.rendered:
            await widget.show_rendered()

    async def tool_cell_insert(self, arguments: dict) -> list[dict] | str:
        from .cell import CellSnapshot

        pane = self._pane(arguments)
        if arguments.get("run"):
            self._must_be_free(pane)
        states = pane.states
        after = arguments.get("after")
        if after is None:
            after = len(states)
        if not isinstance(after, int) or not 0 <= after <= len(states):
            raise ToolError(f"`after` must be from 0 to {len(states)}")
        kind = arguments.get("kind") or "code"
        if kind not in ("code", "markdown"):
            raise ToolError("`kind` must be code or markdown")
        self._unlocked(pane, [], "add a cell", after)
        if (review := self._review()) is not None:
            return review.propose_insert(pane, after, str(arguments.get("source") or ""), kind, bool(arguments.get("run")))
        snapshot = CellSnapshot(after, str(arguments.get("source") or ""), kind, False, [])
        anchor = states[after - 1] if after else (states[0] if states else None)
        with self._focus_kept():
            widget = await pane._insert(anchor, above=after == 0 and bool(states), snapshot=snapshot)
        state = widget.state
        if arguments.get("run") and kind == "code":
            return await self._run(pane, [state], RUN_TIMEOUT, f"Added {state.label}.")
        return f"Added {state.label}. The notebook has {len(pane.states)} cells now"

    async def tool_cell_delete(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        state = self._state(pane, arguments)
        label = state.label
        self._unlocked(pane, [state], "delete")
        if (review := self._review()) is not None:
            return review.propose_delete(pane, state)
        with self._focus_kept():
            await pane._remove_cells([state])
        return f"Removed {label}. The notebook has {len(pane.states)} cells now; the cells after it moved up one number"

    def _focus_kept(self):
        return _FocusKept(self.app)

    async def tool_cells_run(self, arguments: dict) -> list[dict]:
        from .pane import needs_run

        pane = self._pane(arguments)
        wanted = str(arguments.get("cells") or "").strip().lower()
        if wanted == "stale":
            states = [s for s in pane.states if s.kind == "code" and needs_run(s)]
            if not states:
                return [text_block("No cell is out of date")]
        else:
            states = [pane.states[i] for i in parse_cells(wanted, len(pane.states))]
        states = [s for s in states if s.kind == "code" and s.source.strip()]
        if not states:
            raise ToolError("These cells have no code to run")
        self._must_be_free(pane)
        from . import bgruns

        followed = self._run_book().start(pane, states)
        if arguments.get("background") is True:
            return [text_block(bgruns.started_text(followed))]
        answer = await self._run(pane, states, _seconds(arguments.get("timeout"), RUN_TIMEOUT), started=followed.future)
        if not followed.done:
            answer.append(text_block(f"This is run {followed.id}: run_wait waits for it and answers with its new output, run_status says where it is"))
        return answer

    async def _run(self, pane, states: list, timeout: float, lead: str = "", started: asyncio.Future | None = None) -> list[dict]:
        self._must_be_free(pane)
        before = {s.cid: s.exec_count for s in pane.states}
        run = started or asyncio.ensure_future(pane.run_cells([s.cid for s in states]))
        ended = await self._settled(pane, timeout, run)
        if ended == "done" and run.exception() is not None:
            raise run.exception()
        ran = [s for s in pane.states if s in states or s.exec_count != before.get(s.cid)]
        return self._answer(pane, ran, True, self._run_lead(pane, ran, ended, timeout, lead))

    async def _settled(self, pane, timeout: float, run: asyncio.Future | None = None, answered=None) -> str:
        """Wait for a run: "done" when it is over, "asks" when a cell waits for input (a prompt
        other than `answered`, the one just replied to), "paused" when the debugger stopped on a
        line, "running" when `timeout` passed first.
        Without `run` the run is one started earlier: it is over when the notebook's run lock is free."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if run is not None:
                await asyncio.wait({run}, timeout=POLL)
            else:
                await asyncio.sleep(POLL)
            if run.done() if run is not None else not pane._run_lock.locked():
                return "done"
            if self._asking(pane) not in (None, answered):
                return "asks"
            if self._paused(pane) is not None:
                return "paused"
            if loop.time() >= deadline:
                return "running"

    def _run_lead(self, pane, ran: list, ended: str, timeout: float, lead: str = "") -> str:
        if ended == "asks":
            lead = f"{lead} {self._asking(pane).where} waits for input and the run waits with it: answer with input_reply, or stop it with the kernel tool (interrupt).".strip()
        elif ended == "paused":
            lead = f"{lead} The debugger paused the run (a breakpoint): use debug with action locals, next, continue or stop.".strip()
        elif ended == "running":
            lead = f"{lead} Still running after {timeout:g} s; the run goes on. Read the cells later, or use the kernel tool to interrupt.".strip()
        failed = [s.label for s in ran if s.status == "error"]
        if failed:
            lead = f"{lead} Failed: {', '.join(failed)}.".strip()
        return lead

    async def tool_input_reply(self, arguments: dict) -> list[dict]:
        pane = self._pane(arguments)
        text = arguments.get("text")
        if not isinstance(text, str):
            raise ToolError("`text` must be the line to send; an empty text sends an empty line")
        screen = self._asking(pane)
        if screen is None:
            raise ToolError("No cell waits for input")
        if self.app.screen is not screen:
            raise ToolError(f"{screen.where} waits for input, but another dialog is open over its prompt in gpython. Ask the user to close it")
        waiting = [s for s in pane.states if s.label == screen.where]
        await screen.dismiss(text)
        timeout = _seconds(arguments.get("timeout"), RUN_TIMEOUT)
        ended = await self._settled(pane, timeout, answered=screen)
        return self._answer(pane, waiting, True, self._run_lead(pane, waiting, ended, timeout, f"Sent the answer to {screen.where}."))

    async def tool_graph(self, arguments: dict) -> str:
        from .agenttools import graph_text

        pane = self._pane(arguments)
        states = [pane.states[i] for i in parse_cells(arguments.get("cells"), len(pane.states))]
        if not states:
            return "The notebook has no cells"
        return graph_text(pane.graph(), {s.cid: s.label for s in pane.states}, [s.cid for s in states])

    async def tool_undo(self, arguments: dict) -> str:
        return await self._history(arguments, redo=False)

    async def tool_redo(self, arguments: dict) -> str:
        return await self._history(arguments, redo=True)

    async def _history(self, arguments: dict, redo: bool) -> str:
        """Undo or redo `steps` entries of the notebook's timeline (pane.undo, the `u` key) and say what each one changed."""
        from .agenttools import changes_text, snapshot

        pane = self._pane(arguments)
        steps = arguments.get("steps", 1)
        if not _whole(steps) or not 1 <= steps <= UNDO_STEPS:
            raise ToolError(f"`steps` must be a number from 1 to {UNDO_STEPS}")
        word = "redo" if redo else "undo"
        done: list[str] = []
        with self._focus_kept():
            while len(done) < steps and (pane._redo if redo else pane._undo):
                before = snapshot(pane.states)
                await (pane.redo() if redo else pane.undo())
                changed = changes_text(before, snapshot(pane.states))
                if changed:
                    done.append(changed)
        if not done:
            raise ToolError(f"Nothing to {word}")
        head = f"{'Did again' if redo else 'Took back'} {len(done)} change{'s' if len(done) > 1 else ''}, the newest first. Each one as it changed the notebook:"
        tail = f"\n\nNothing more to {word}" if len(done) < steps else ""
        return clipped(f"{head}\n\n" + "\n\n".join(done), VALUE_LIMIT) + tail

    async def tool_changes(self, arguments: dict) -> str:
        from .agenttools import changes_text, snapshot

        pane = self._pane(arguments)
        if arguments.get("reset") is True:
            self._set_mark(pane)
            return "The mark is set: changes count from now"
        before, since = self._marks[pane.buffer]
        changed = changes_text(before, snapshot(pane.states))
        if not changed:
            return f"Nothing changed in the cells since the mark ({since})"
        return clipped(f"Changes since the mark ({since}), cell numbers as they are now:\n\n{changed}", VALUE_LIMIT)

    def _picture(self, state, image) -> list[dict]:
        pictures = state.images
        if not _whole(image) or not 1 <= image <= len(pictures):
            raise ToolError(f"{state.label} has {len(pictures)} pictures" + (f": `image` must be from 1 to {len(pictures)}" if pictures else ""))
        return [text_block(f"picture {image} of {len(pictures)} from {state.label}:"), image_block(pictures[image - 1])]

    async def tool_cell_output(self, arguments: dict) -> list[dict] | str:
        from .agenttools import output_page, output_search

        pane = self._pane(arguments)
        state = self._state(pane, arguments)
        if state.kind != "code":
            raise ToolError(f"{state.label} is a markdown cell: it has no output")
        if arguments.get("image") is not None:
            return self._picture(state, arguments["image"])
        output = plain(state.output_text).rstrip()
        pictures = len(state.images)
        if not output:
            return f"{state.label} has no text output" + (f"; it has {pictures} pictures (`image`)" if pictures else "")
        search = arguments.get("search")
        if search:
            return f"{state.label} output: " + output_search(output, str(search))
        count = len(output.splitlines())
        start, end = arguments.get("start_line", 1), arguments.get("end_line")
        if not _whole(start) or not 1 <= start <= count or (end is not None and (not _whole(end) or end < start)):
            raise ToolError(f"The output of {state.label} has lines 1 to {count}: `start_line` must be one of them and `end_line` not before it")
        return f"{state.label} output: " + output_page(output, start, end)

    async def tool_variables(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        wanted = str(arguments.get("filter") or "").lower()
        rows = [row for row in pane._variable_rows() if not wanted or wanted in row[0].lower() or wanted in row[1].lower()]
        if not rows:
            return "No variables yet: run a cell first" if not wanted else f"No variable matches {wanted}"
        lines = [f"{name}: {kind}{f' [{info}]' if info else ''} = {clipped(str(shown), 200)}{f'  (from {cell})' if cell else ''}" for name, kind, shown, info, _, cell in rows]
        return "\n".join(lines)

    async def tool_variable_value(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        name = str(arguments.get("name") or "")
        if not name.isidentifier():
            raise ToolError("`name` must be the name of one variable; use python_eval for an expression")
        value = await pane.kernel.full_value(name)
        if value.get("kind") == "table":
            import json

            return clipped(json.dumps({key: value[key] for key in value if key != "kind"}, default=str), VALUE_LIMIT)
        return clipped(str(value.get("text", "")), VALUE_LIMIT) or f"{name} has no value in the kernel"

    async def tool_python_eval(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        code = str(arguments.get("code") or "")
        if not code.strip():
            raise ToolError("`code` is empty")
        parts: list[str] = []

        def collect(kind: str, content: dict) -> None:
            if kind == "stream":
                parts.append(content.get("text", ""))
            elif kind == "error":
                parts.append("\n".join(content.get("traceback", [])))
            elif kind in ("execute_result", "display_data"):
                text = content.get("data", {}).get("text/plain", "")
                parts.append((text if isinstance(text, str) else "".join(text)) + "\n")

        timeout = _seconds(arguments.get("timeout"), RUN_TIMEOUT)
        self._must_be_free(pane)
        async with pane._run_lock:
            run = asyncio.ensure_future(pane.kernel.execute(code, collect, store_history=False))
            done, _ = await asyncio.wait({run}, timeout=timeout)
            if not done:
                await pane.kernel.interrupt()
                await asyncio.wait({run}, timeout=5)
                return clipped(plain("".join(parts))) + f"\nStopped: no answer after {timeout:g} s"
        return clipped(plain("".join(parts)).rstrip()) or "(no output)"

    async def tool_kernel(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        action = arguments.get("action")
        if action == "interrupt":
            await pane.interrupt()
            return "Sent an interrupt to the kernel"
        if action == "restart":
            await pane.restart_kernel()
            return "The kernel restarted. All variables are gone; run the cells again"
        raise ToolError("`action` must be interrupt or restart")

    async def tool_checkpoint(self, arguments: dict) -> str:
        from . import checkpoints

        pane = self._pane(arguments)
        cell = arguments.get("cell")
        try:
            return await checkpoints.act(pane, str(arguments.get("action") or ""), "" if cell is None else str(cell))
        except checkpoints.CheckpointError as error:
            raise ToolError(str(error)) from error

    async def tool_fork(self, arguments: dict) -> str:
        from . import forks

        pane = self._pane(arguments)
        cell, names, expressions = arguments.get("cell"), arguments.get("names"), arguments.get("expressions")
        try:
            return await forks.act(
                self.app, pane, str(arguments.get("action") or ""), str(arguments.get("name") or ""), "" if cell is None else str(cell),
                [str(name) for name in names] if isinstance(names, list) else None, [str(expression) for expression in expressions] if isinstance(expressions, list) else None,
            )
        except forks.ForkError as error:
            raise ToolError(str(error)) from error

    def _unlocked(self, pane, states: list, what: str, at: int | None = None) -> None:
        """Refuse a change to a cell that a fork shares with its original (forks.py)."""
        if pane.buffer.fork is not None:
            from . import forks

            reason = forks.refusal(pane, states, what, at)
            if reason is not None:
                raise ToolError(reason.replace(", then :fork sync here", ", then use fork with action sync"))

    def _review(self):
        """review.py while the user wants to accept each edit first (`:agent review on`), else None."""
        from . import review

        return review if review.is_on() else None

    def _read_by_agent(self, pane, states: list) -> None:
        """The answer shows these cells' sources to the calling agent (userchanges.py)."""
        from . import userchanges

        userchanges.read(pane, states)

    def _unread_refused(self, pane, state) -> None:
        """Refuse a whole new text for a cell the user changed since the calling agent last read it."""
        from . import userchanges

        userchanges.refuse_unread(pane, state)

    def _stop_text(self, pane, view) -> str:
        from .agenttools import stop_text

        return stop_text(view.debug.payload, {s.cid: s.label for s in pane.states}, {s.cid: s.source for s in pane.states})

    def _debug_run(self, work) -> asyncio.Future:
        """Start a run that the debugger will pause; it is kept until it ends, whoever waits for it."""
        run = asyncio.ensure_future(work)
        self._debug_runs.add(run)
        run.add_done_callback(self._debug_runs.discard)
        return run

    async def tool_debug(self, arguments: dict) -> list[dict] | str:
        pane = self._pane(arguments)
        action = arguments.get("action")
        timeout = _seconds(arguments.get("timeout"), RUN_TIMEOUT)
        if action == "postmortem":
            return await self._postmortem(pane, self._code_state(pane, arguments))
        if action == "start":
            state = self._code_state(pane, arguments)
            self._must_be_free(pane)
            run = self._debug_run(pane.run_cells([state.cid], debug=state.cid))
            return self._debug_answer(pane, await self._settled(pane, timeout, run), timeout, [state])
        if action != "locals" and action not in DEBUG_COMMANDS:
            raise ToolError("`action` must be postmortem, start, next, step, out, continue, locals or stop")
        view = self._paused(pane)
        if view is None:
            raise ToolError("The debugger is not paused. Start it with action start or postmortem and a `cell`")
        if action == "locals":
            return self._stop_text(pane, view)
        cells = {frame.get("cell") for frame in view.debug.payload.get("stack") or []}
        until = str(arguments.get("until") or "").strip()
        view.debug_command(f"_gp_until {until}" if action == "continue" and until else DEBUG_COMMANDS[action])
        ended = await self._settled(pane, timeout)
        return self._debug_answer(pane, ended, timeout, [s for s in pane.states if s.cid in cells])

    def _code_state(self, pane, arguments: dict):
        state = self._state(pane, arguments)
        if state.kind != "code" or not state.source.strip():
            raise ToolError(f"{state.label} has no code to debug")
        return state

    def _debug_answer(self, pane, ended: str, timeout: float, states: list) -> list[dict] | str:
        view = self._paused(pane)
        if ended == "paused" and view is not None:
            return self._stop_text(pane, view)
        lead = "The debugger is over." if ended == "done" else ""
        return self._answer(pane, states, True, self._run_lead(pane, states, ended, timeout, lead))

    async def _postmortem(self, pane, state) -> str:
        """The frames and locals where the cell's last run raised, read from the paused kernel
        (pane.postmortem, the `r d` key); the debugger is closed again before the answer."""
        from .agenttools import frame_text

        if not (state.run_status == "error" and state.last_error is not None and state.ran_source == state.source):
            raise ToolError(f"{state.label} did not fail in its last run, or changed since. Run it first; action start pauses a cell on its first line")
        self._must_be_free(pane)
        labels, sources = {s.cid: s.label for s in pane.states}, {s.cid: s.source for s in pane.states}
        with self._focus_kept():
            run = self._debug_run(pane.postmortem(state))
            if await self._settled(pane, PAUSE_TIMEOUT, run) != "paused":
                raise ToolError("The kernel has no error to look at any more. Run the cell again")
            view = self._paused(pane)
            first = view.debug.payload
            stack = first.get("stack") or []
            ours = any(frame.get("cell") == state.cid for frame in stack)
            parts = [f"{state.label} failed: {first.get('exception', '')}", "Frames from where it was raised outwards, with their local variables:"] if ours else []
            wanted = [n for n in reversed(range(len(stack))) if stack[n].get("cell")][:POSTMORTEM_FRAMES] if ours else []
            for n in wanted:
                payload = first if n == first.get("frame") else await self._frame(view, n)
                if payload is not None:
                    parts.append(frame_text(payload, labels, sources))
            if view.debug is not None:
                view.debug_command("q")
            await self._settled(pane, PAUSE_TIMEOUT, run)
        if not ours:
            raise ToolError(f"The newest error in the kernel is not the one of {state.label}: {first.get('exception', '')}. Run {state.label} again, then ask again")
        return "\n\n".join(parts)

    async def _frame(self, view, index: int) -> dict | None:
        """The paused debugger's answer after it selected frame `index` of the frames it shows."""
        session = view.debug
        before = session.payload
        view.debug_command(f"_gp_frame {index}", keep_view=True)
        for _ in range(int(PAUSE_TIMEOUT / POLL)):
            await asyncio.sleep(POLL)
            if view.debug is not session:
                return None
            if session.payload is not before:
                return session.payload
        return None

    async def tool_experiments(self, arguments: dict) -> list[dict] | str:
        from . import explog

        return await explog.tool(self._pane(arguments), arguments)

    async def tool_notebook_save(self, arguments: dict) -> str:
        pane = self._pane(arguments)
        if pane.path is None:
            raise ToolError("This notebook has no file name yet. Ask the user to save it with :w NAME")
        pane.write_file()
        return f"Saved {pane.path}"

    _runs = None

    def _run_book(self):
        """The runs agents follow (bgruns.py), made at the first run."""
        if self._runs is None:
            from .bgruns import RunBook

            self._runs = RunBook()
        return self._runs

    def forget_runs(self, buffer) -> None:
        if self._runs is not None:
            self._runs.forget(buffer)

    def _followed_run(self, arguments: dict):
        """(pane, run) for run_status and run_wait: the run named by `run`, else the newest of the notebook."""
        wanted = arguments.get("run")
        pane = self._pane(arguments)
        run = self._run_book().find(wanted, pane.buffer)
        if run is None and wanted:
            raise ToolError(f"No run {wanted}. Known runs: {self._run_book().known()}. Leave `run` out for the newest one")
        if run is None:
            raise ToolError(f"No run was started in {pane.name} yet. Start one with cells_run (with background true it answers at once)")
        return run.pane, run

    async def tool_run_status(self, arguments: dict) -> str:
        from . import bgruns

        pane, run = self._followed_run(arguments)
        return bgruns.status_text(run, self._asking(pane), self._paused(pane) is not None, plain)

    async def tool_run_wait(self, arguments: dict) -> str:
        from . import bgruns

        pane, run = self._followed_run(arguments)
        until = arguments.get("until") or "end"
        if until not in ("end", "output"):
            raise ToolError('`until` must be "end" or "output"')
        timeout = _seconds(arguments.get("timeout"), RUN_TIMEOUT)
        in_time = await bgruns.wait(run, timeout, until, lambda: self._asking(pane), lambda: self._paused(pane), plain)
        waited = "" if in_time else f"Waited {timeout:g} s; the run goes on. Call run_wait again, or stop it with the kernel tool (interrupt)"
        return bgruns.news_text(run, self._asking(pane), self._paused(pane) is not None, plain, waited)

    async def tool_notebook_overview(self, arguments: dict) -> str:
        from .agenttools import CellView, overview, state_word
        from .pane import needs_run

        pane = self._pane(arguments)
        sources, outputs, form = arguments.get("sources") or "full", arguments.get("outputs") or "short", arguments.get("format") or "text"
        if sources not in ("full", "head") or outputs not in ("none", "short", "full") or form not in ("text", "json"):
            raise ToolError('`sources` must be "full" or "head", `outputs` "none", "short" or "full", `format` "text" or "json"')
        graph = pane.graph()
        labels = {state.cid: state.label for state in pane.states}
        asking = self._asking(pane)
        views = []
        for index in parse_cells(arguments.get("cells"), len(pane.states)):
            state = pane.states[index]
            code = state.kind == "code"
            word = state_word(state.kind, state.status, bool(state.exec_count), needs_run(state))
            if asking is not None and state.status == "running" and asking.where == state.label:
                word = "waiting for input"
            uses = [(name, labels.get(graph.owner.get(name, ""), "")) for name in sorted(graph.refs.get(state.cid, ()))]
            views.append(CellView(
                index + 1, state.kind, word, state.duration if code else None, state.source,
                plain(state.output_text) if code and outputs != "none" else "", len(state.images) if code and outputs != "none" else 0,
                sorted(graph.defs.get(state.cid, ())), uses, state.checkpoint is not None,
                state.marks.note if state.marks is not None else "",
            ))
        self._read_by_agent(pane, [pane.states[view.number - 1] for view in views])
        return overview(pane.name, len(pane.states), views, sources, outputs, form)

    async def tool_notebook_open(self, arguments: dict) -> str:
        from . import lifecycle

        return await lifecycle.open_notebook(self, arguments)

    async def tool_notebook_close(self, arguments: dict) -> str:
        from . import lifecycle

        if not arguments.get("notebook"):
            raise ToolError("`notebook` is needed: the path or file name of the notebook to close (the notebooks tool lists them)")
        return await lifecycle.close_notebook(self, self._pane(arguments), arguments)

    async def tool_cell_move(self, arguments: dict) -> str:
        from . import lifecycle

        pane = self._pane(arguments)
        return lifecycle.move_cell(pane, self._state(pane, arguments), arguments.get("after"))

    async def tool_cells_edit(self, arguments: dict) -> str:
        from . import lifecycle

        return await lifecycle.edit_cells(self, self._pane(arguments), arguments.get("edits"))

    async def tool_package_install(self, arguments: dict) -> str:
        from . import lifecycle

        return await lifecycle.install_packages(self, self._pane(arguments), arguments.get("packages"))

    async def tool_environment(self, arguments: dict) -> str:
        from . import lifecycle

        pane = self._pane(arguments)
        action = arguments.get("action")
        if action == "list":
            return await lifecycle.list_environments(pane)
        if action == "switch":
            self._must_be_free(pane)
            return await lifecycle.switch_environment(self, pane, arguments.get("name"))
        raise ToolError("`action` must be list or switch")

    async def tool_dataframe(self, arguments: dict) -> str:
        from . import datatools

        pane = self._pane(arguments)
        name = str(arguments.get("name") or "")
        if not name.isidentifier():
            raise ToolError("`name` must be the name of one variable; use python_eval for an expression")
        self._must_be_free(pane)
        options = {key: arguments[key] for key in ("n", "columns", "query", "column") if arguments.get(key) is not None}
        try:
            return clipped(await datatools.dataframe(pane, name, str(arguments.get("action") or ""), options), VALUE_LIMIT)
        except datatools.DataError as error:
            raise ToolError(str(error)) from error

    async def tool_memory(self, arguments: dict) -> str:
        from . import datatools

        pane = self._pane(arguments)
        self._must_be_free(pane)
        try:
            return await datatools.memory(pane)
        except datatools.DataError as error:
            raise ToolError(str(error)) from error

    async def tool_user_changes(self, arguments: dict) -> str:
        from . import userchanges

        return userchanges.changes(self._pane(arguments), arguments)

    async def tool_notes(self, arguments: dict) -> str:
        from . import cellmarks, explog

        pane = self._pane(arguments)
        action = arguments.get("action") or "list"
        if action == "list":
            return cellmarks.notes_text(pane.states)
        if action != "done":
            raise ToolError("`action` must be list or done")
        state = self._state(pane, arguments)
        if not cellmarks.note_of(state):
            raise ToolError(f"{state.label} has no note. notes with action list shows the cells that have one")
        return cellmarks.note_done(pane, state, explog.who_calls.get(), str(arguments.get("reply") or "").strip())

    async def tool_proposals(self, arguments: dict) -> str:
        from . import review

        return review.tool(self._pane(arguments), arguments)


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _seconds(value, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else default


class _FocusKept:
    """Adding or removing a cell selects a cell; the focus goes back to where the user had it."""

    def __init__(self, app) -> None:
        self.app = app

    def __enter__(self) -> None:
        self.focused = self.app.focused

    def __exit__(self, *exc) -> None:
        focused = self.focused
        if focused is None:
            return

        def restore() -> None:
            if focused.is_attached and self.app.focused is not focused:
                focused.focus(scroll_visible=False)

        restore()
        self.app.call_after_refresh(restore)
