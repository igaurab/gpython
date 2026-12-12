""":proposals: the changes agents proposed (review.py), with the diff of the one under the cursor.

One row per proposal that waits: `#3  claude-code  edit c2`. Under the list, what accepting
it would do: a unified diff against the cell's text of now, a new cell's text, or the text of
the cell to delete. a accepts, x rejects, A accepts all, X rejects all, enter goes to the
cell, j / k move, q or escape closes. The list closes when nothing waits any more.

One screen, built when the command is typed: no widget per cell, nothing at start-up.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList, Static
from textual.widgets.option_list import Option

from . import review

KEYS = "a accept · x reject · A accept all · X reject all · enter go to the cell · q close"


def diff_shown(text: str) -> Text:
    """The diff with added lines green and removed lines red."""
    shown = Text()
    for number, line in enumerate(text.split("\n")):
        style = "dim" if number == 0 or line.startswith(("@@", "+++", "---")) else "green" if line.startswith("+") else "red" if line.startswith("-") else ""
        shown.append(line + "\n", style=style)
    return shown


class ProposalsView(ModalScreen[None]):
    DEFAULT_CSS = """
    ProposalsView {
        align: center middle;
    }
    ProposalsView > Vertical {
        width: 94%;
        height: 86%;
        border: round $accent;
        background: $surface;
        padding: 0 1;
    }
    ProposalsView Label {
        width: 100%;
    }
    ProposalsView #proposals-title {
        text-style: bold;
    }
    ProposalsView #proposals-keys {
        color: $text-muted;
    }
    ProposalsView OptionList {
        border: none;
        height: auto;
        max-height: 30%;
        background: transparent;
        padding: 0;
    }
    ProposalsView VerticalScroll {
        height: 1fr;
        border-top: solid $panel;
    }
    """

    BINDINGS = [
        Binding("escape,q", "dismiss(None)", show=False),
        Binding("j", "move(1)", show=False),
        Binding("k", "move(-1)", show=False),
        Binding("a", "decide(True)", show=False),
        Binding("x", "decide(False)", show=False),
        Binding("A,shift+a", "decide_all(True)", show=False),
        Binding("X,shift+x", "decide_all(False)", show=False),
        Binding("ctrl+d", "page(1)", show=False),
        Binding("ctrl+u", "page(-1)", show=False),
    ]
    APP_ACTIONS_OFF = {"add_cell", "interrupt", "command_palette", "delete_cell", "run_cell", "window_prefix"}

    def __init__(self, pane, first: int | None = None) -> None:
        super().__init__()
        self.pane = pane
        self.first = first
        self._rows: list[review.Proposal] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(id="proposals-title")
            yield OptionList()
            with VerticalScroll():
                yield Static(id="proposals-diff")
            yield Label(KEYS, id="proposals-keys")

    def on_mount(self) -> None:
        self._fill(self.first)
        self.query_one(OptionList).focus()

    def _fill(self, wanted: int | None = None) -> None:
        """Show the proposals that wait, the cursor on proposal `wanted` or where it was; close with none."""
        options = self.query_one(OptionList)
        at = options.highlighted or 0
        buffer = self.pane.buffer
        self._rows = review.waiting(buffer)
        if not self._rows:
            self.dismiss(None)
            return
        self.query_one("#proposals-title", Label).update(f"Proposals · {self.pane.name} · {len(self._rows)} waiting")
        options.set_options([Option(Text(review.row_text(buffer, proposal), no_wrap=True, overflow="ellipsis")) for proposal in self._rows])
        numbers = [proposal.id for proposal in self._rows]
        options.highlighted = numbers.index(wanted) if wanted in numbers else min(at, len(self._rows) - 1)
        self._show_diff()

    def current(self) -> review.Proposal | None:
        index = self.query_one(OptionList).highlighted
        return None if index is None or index >= len(self._rows) else self._rows[index]

    def _show_diff(self) -> None:
        proposal = self.current()
        self.query_one("#proposals-diff", Static).update(diff_shown(review.diff_text(self.pane.buffer, proposal)) if proposal is not None else "")

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        event.stop()
        self._show_diff()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        proposal = self._rows[event.option_index]
        state = review._marked_state(self.pane.buffer, proposal)
        self.dismiss(None)
        if state is not None:
            self.pane.select_state(state, "auto")

    def action_move(self, delta: int) -> None:
        options = self.query_one(OptionList)
        options.action_cursor_down() if delta > 0 else options.action_cursor_up()

    def action_page(self, direction: int) -> None:
        box = self.query_one(VerticalScroll)
        box.scroll_relative(y=direction * max(1, box.size.height // 2), animate=False)

    async def action_decide(self, accepted: bool) -> None:
        proposal = self.current()
        if proposal is None:
            return
        try:
            said = await (review.accept(self.app, self.pane, proposal) if accepted else review.reject(self.pane, proposal))
            self.app.notify(said, title="Proposals")
        except review.ReviewError as error:
            self.app.notify(str(error), title="Proposals", severity="warning", timeout=8)
        self._fill()

    async def action_decide_all(self, accepted: bool) -> None:
        self.app.notify(await review.decide_all(self.app, self.pane, accepted), title="Proposals", timeout=8)
        self._fill()


def open_proposals(app, pane) -> None:
    """`:proposals`: the list, the cursor on the current cell's proposal when it has one."""
    if not review.waiting(pane.buffer):
        app.notify(f"No proposal is waiting. {review.describe_mode()}", timeout=8)
        return
    cell = pane.current_cell()
    here = review._for_cell(pane.buffer, cell.state) if cell is not None else []
    app.push_screen(ProposalsView(pane, here[0].id if here else None))
