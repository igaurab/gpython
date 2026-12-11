"""The list `:forks` shows: the original and its forks, one line each. Enter goes to one, escape closes."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList
from textual.widgets.option_list import Option


class ForkList(ModalScreen[str | None]):
    DEFAULT_CSS = """
    ForkList {
        align: center middle;
    }
    ForkList > Vertical {
        width: 80%;
        height: auto;
        max-height: 60%;
        border: round $accent;
        background: $surface;
        padding: 0 1;
    }
    ForkList Label {
        text-style: bold;
        width: 100%;
    }
    ForkList OptionList, ForkList OptionList:focus {
        border: none;
        height: auto;
        background: transparent;
    }
    """

    BINDINGS = [
        Binding("escape,q", "dismiss(None)", show=False),
        Binding("j", "move(1)", show=False),
        Binding("k", "move(-1)", show=False),
    ]

    def __init__(self, title: str, rows: list[tuple[str, str]], current: int = 0) -> None:
        super().__init__()
        self.title_text = title
        self.rows = rows
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text + "   (enter opens · q closes)")
            yield OptionList(*(Option(line, id=path) for path, line in self.rows))

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self.current
        options.focus()

    def action_move(self, step: int) -> None:
        options = self.query_one(OptionList)
        options.action_cursor_down() if step > 0 else options.action_cursor_up()

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id)
