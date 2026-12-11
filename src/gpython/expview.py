""":experiments: the experiment log (explog.py) as a timeline over the notebook, newest last.

One row per entry: `14:03  claude-code  ran c3  ✓ 0.5s  accuracy = 0.86`. enter shows the whole
entry (textview.py), f keeps only the rows of the row's cell (f again shows all), r gives the
cell the source it had in that entry and R the source it had before that entry's edit, both
through the path an agent's edit takes, so u takes it back. j / k move, g / G jump, q or
escape closes. `:experiments c3` opens it on one cell, `:experiments clear` empties the log.

One screen with one OptionList, built when the command is typed: no widget per cell, nothing
at start-up.
"""

from __future__ import annotations

import asyncio

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList
from textual.widgets.option_list import Option

from . import explog

ROWS_SHOWN = 2000
KEYS = "enter show · f this cell / all · r restore source · R source before the edit · q close"


class ExperimentsView(ModalScreen[None]):
    DEFAULT_CSS = """
    ExperimentsView {
        align: center middle;
    }
    ExperimentsView > Vertical {
        width: 94%;
        height: 80%;
        border: round $accent;
        background: $surface;
        padding: 0 1;
    }
    ExperimentsView Label {
        width: 100%;
    }
    ExperimentsView #experiments-title {
        text-style: bold;
    }
    ExperimentsView #experiments-keys {
        color: $text-muted;
    }
    ExperimentsView OptionList {
        border: none;
        height: 1fr;
        background: transparent;
        padding: 0;
    }
    """

    BINDINGS = [
        Binding("escape,q", "dismiss(None)", show=False),
        Binding("j", "move(1)", show=False),
        Binding("k", "move(-1)", show=False),
        Binding("g", "edge(False)", show=False),
        Binding("G,shift+g", "edge(True)", show=False),
        Binding("f", "filter", show=False),
        Binding("r", "restore(False)", show=False),
        Binding("R,shift+r", "restore(True)", show=False),
    ]
    APP_ACTIONS_OFF = {"add_cell", "interrupt", "command_palette", "delete_cell", "run_cell", "window_prefix"}

    def __init__(self, pane, log: explog.Log, entries: list[dict], cell: tuple[str | None, str] | None = None) -> None:
        super().__init__()
        self.pane = pane
        self.log_file = log
        self.entries = entries
        self.cell = cell
        self._rows: list[dict] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(id="experiments-title")
            yield OptionList()
            yield Label(KEYS, id="experiments-keys")

    def on_mount(self) -> None:
        self._fill()
        self.query_one(OptionList).focus()

    def _note_style(self) -> str:
        try:
            return f"bold {self.app.current_theme.accent}"
        except Exception:
            return "bold"

    def _row(self, entry: dict, note_style: str) -> Text:
        cid, label = self.cell or (None, None)
        line = explog.row_text(entry, cid, label)
        status = entry.get("status")
        return Text(line, style=note_style if status == "note" else "dim" if status == "refused" else "", no_wrap=True, overflow="ellipsis")

    def _fill(self) -> None:
        found = self.entries if self.cell is None else [entry for entry in self.entries if explog.about(entry, *self.cell)]
        self._rows = found[-ROWS_SHOWN:]
        of = f" of {self.cell[1]}" if self.cell is not None else ""
        left_out = f", the newest {len(self._rows)} shown" if len(found) > len(self._rows) else ""
        self.query_one("#experiments-title", Label).update(f"Experiments{of} · {self.pane.name} · {len(found)} entries{left_out}")
        style = self._note_style()
        options = self.query_one(OptionList)
        options.set_options([Option(self._row(entry, style)) for entry in self._rows])
        if self._rows:
            options.highlighted = len(self._rows) - 1
            options.scroll_to_highlight()

    def current(self) -> dict | None:
        index = self.query_one(OptionList).highlighted
        return None if index is None or index >= len(self._rows) else self._rows[index]

    def action_move(self, delta: int) -> None:
        options = self.query_one(OptionList)
        options.action_cursor_down() if delta > 0 else options.action_cursor_up()

    def action_edge(self, end: bool) -> None:
        options = self.query_one(OptionList)
        options.action_last() if end else options.action_first()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        entry = self._rows[event.option_index]
        from .textview import TextView

        self.app.push_screen(TextView(f"Experiment #{entry.get('id')}", explog.entry_text(entry)))

    def _record(self, entry: dict) -> dict | None:
        """The cell of the entry that f and r mean: the filtered cell, else the entry's first one."""
        return explog.cell_in(entry, *self.cell) if self.cell is not None else explog.cell_in(entry)

    def _state(self, entry: dict, record: dict):
        """The cell of the notebook a record is about, or None when it is gone."""
        mine = entry.get("session") == explog.SESSION
        return next((state for state in self.pane.states if (state.cid == record.get("id") if mine else state.label == record.get("cell"))), None)

    def action_filter(self) -> None:
        if self.cell is not None:
            self.cell = None
            self._fill()
            return
        entry = self.current()
        record = self._record(entry) if entry is not None else None
        if record is None:
            self.app.notify("This entry has no cell", severity="warning")
            return
        state = self._state(entry, record)
        mine = entry.get("session") == explog.SESSION
        self.cell = (state.cid, state.label) if state is not None else (record.get("id") if mine else None, str(record.get("cell")))
        self._fill()

    async def action_restore(self, before: bool) -> None:
        entry = self.current()
        record = self._record(entry) if entry is not None else None
        text = record.get("before" if before else "source") if record is not None else None
        if not isinstance(text, str):
            self.app.notify("This entry has no source before an edit" if before and record is not None else "This entry has no cell source to restore", severity="warning")
            return
        state = self._state(entry, record)
        if state is None:
            self.app.notify(f"{record.get('cell')} of this entry is not in the notebook any more. enter shows its source", severity="warning")
            return
        if state.source == text:
            self.app.notify(f"{state.label} already has this text")
            return
        from .notebooktools import NotebookTools

        await NotebookTools(self.app)._set_source(self.pane, state, text)
        self.dismiss(None)
        self.app.notify(f"{state.label} has the source of experiment #{entry.get('id')}{' before its edit' if before else ''} again. u takes this back")


def _cell_named(pane, word: str) -> tuple[str | None, str] | None:
    number = word.lower().removeprefix("c")
    if not number.isdigit() or not 1 <= int(number) <= len(pane.states):
        return None
    state = pane.states[int(number) - 1]
    return state.cid, state.label


async def open_experiments(app, pane, arg: str = "") -> None:
    """`:experiments`, `:experiments c3`, `:experiments clear`."""
    word = arg.strip()
    log = explog.log_of(pane)
    if word == "clear":
        count = await asyncio.to_thread(log.clear)
        app.notify(f"The experiment log is empty now ({count} entries removed)")
        return
    cell = _cell_named(pane, word) if word else None
    if word and cell is None:
        app.notify(f":experiments takes a cell (c1 to c{len(pane.states)}) or clear, not {word}", severity="warning")
        return
    entries = await asyncio.to_thread(log.entries)
    if not entries:
        app.notify("The experiment log is empty: it fills when an agent runs or changes cells (:agent)")
        return
    app.push_screen(ExperimentsView(pane, log, entries, cell))
