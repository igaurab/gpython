"""Cell mode, run keys, jumps, undo/clipboard, dirty tracking and help (plan 03)."""

import asyncio
import time

import pytest
from textual.widgets import Input, Static

from gpython import config
from gpython.app import GPython, Prompt
from gpython.cell import Cell, format_duration
from gpython.explorer import Explorer
from gpython.help import HelpScreen
from gpython.keymap import KEYMAP
from gpython.vim import VimTextArea

SOURCES = ["a = 1", "b = 2", "print('c')"]


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    VimTextArea.enabled = True
    yield
    VimTextArea.enabled = True
    VimTextArea.line_numbers = True


def notebook(tmp_path, sources=SOURCES):
    path = tmp_path / "nb.py"
    path.write_text("".join(f"# %%\n{s}\n\n" for s in sources))
    return path


def ui(tmp_path, test, sources=SOURCES, kernel=False):
    async def main():
        app = GPython(notebook(tmp_path, sources))
        async with app.run_test(size=(120, 40)) as pilot:
            await app.loaded.wait()
            if kernel:
                await asyncio.wait_for(app.kernel.ready.wait(), 60)
            await pilot.pause()
            await test(app, pilot)

    asyncio.run(main())


def sources(app):
    return [c.source for c in app.cells()]


def selected(app):
    return [c for c in app.cells() if c.has_class("-selected")]


def labels(app):
    return [c.label for c in app.cells()]


def test_escape_chain_and_cell_navigation(tmp_path):
    async def test(app, pilot):
        first, second, third = app.cells()
        assert not app.dirty
        await pilot.press("i")
        assert app.ui_mode == "insert"
        await pilot.press("escape")
        assert app.ui_mode == "normal" and app.focused is first.editor
        await pilot.press("escape")
        assert app.focused is first and app.ui_mode == "cell"
        assert selected(app) == [first]
        assert "CELL" in str(app.query_one("#mode-chip").render())
        await pilot.press("escape")
        assert app.focused is first

        await pilot.press("j")
        assert app.focused is second and selected(app) == [second]
        await pilot.press("k")
        assert app.focused is first
        await pilot.press("G")
        assert app.focused is third
        await pilot.press("g", "g")
        assert app.focused is first
        await pilot.press("2", "j")
        assert app.focused is third
        await pilot.press("2", "G")
        assert app.focused is second
        await pilot.press("q", "w")
        assert sources(app) == SOURCES and app.focused is second

        await pilot.press("enter")
        assert app.focused is second.editor and app.ui_mode == "normal"
        await pilot.press("escape", "i")
        assert app.focused is second.editor and app.ui_mode == "normal"
        await pilot.press("i")
        assert app.focused is second.editor and app.ui_mode == "insert"

        await pilot.press("ctrl+end")
        assert app.focused is third.editor
        await pilot.press("ctrl+home")
        assert app.focused is first.editor
        await pilot.press("escape", "escape", "ctrl+end")
        assert app.focused is third

    ui(tmp_path, test)


def test_insert_above_below(tmp_path):
    async def test(app, pilot):
        first, second, _ = app.cells()
        second.focus()
        await pilot.press("a")
        cells = app.cells()
        assert len(cells) == 4 and app.focused is cells[1].editor and app.ui_mode == "insert"
        assert labels(app) == ["c1", "c2", "c3", "c4"]
        await pilot.press("escape", "escape", "b")
        cells = app.cells()
        assert len(cells) == 5 and app.focused is cells[2].editor and app.ui_mode == "insert"
        await pilot.press("ctrl+shift+n")
        cells = app.cells()
        assert len(cells) == 6 and app.focused is cells[2].editor
        assert sources(app) == ["a = 1", "", "", "", "b = 2", "print('c')"]
        assert app.dirty

    ui(tmp_path, test)


def test_vim_o_opens_cell_below_and_above(tmp_path):
    async def test(app, pilot):
        first, second, third = app.cells()
        second.focus()
        await pilot.press("o")
        cells = app.cells()
        assert len(cells) == 4 and app.focused is cells[2].editor and app.ui_mode == "insert"
        await pilot.press("escape", "escape", "O")
        cells = app.cells()
        assert len(cells) == 5 and app.focused is cells[2].editor and app.ui_mode == "insert"
        assert sources(app) == ["a = 1", "b = 2", "", "", "print('c')"]

    ui(tmp_path, test)


def test_delete_undo_copy_cut_paste(tmp_path):
    async def test(app, pilot):
        first, second, third = app.cells()
        second.focus()
        await pilot.press("d", "d")
        assert sources(app) == ["a = 1", "print('c')"] and app.focused is app.cells()[1]
        await pilot.press("z")
        assert sources(app) == SOURCES and app.focused is app.cells()[1]

        await pilot.press("y", "y", "p")
        assert app.clipboard == "b = 2"
        assert sources(app) == ["a = 1", "b = 2", "b = 2", "print('c')"]
        assert app.focused is app.cells()[2]
        await pilot.press("d", "d")
        assert sources(app) == SOURCES

        app.cells()[0].focus()
        await pilot.press("x")
        assert sources(app) == ["b = 2", "print('c')"]
        await pilot.press("j", "p")
        assert sources(app) == ["b = 2", "print('c')", "a = 1"]
        await pilot.press("g", "g", "P")
        assert sources(app)[0] == "a = 1"
        assert labels(app) == ["c1", "c2", "c3", "c4"]

    ui(tmp_path, test)


def test_vim_dd_deletes_a_line_cell_mode_dd_deletes_the_cell(tmp_path):
    async def test(app, pilot):
        second = app.cells()[1]
        second.editor.text = "b = 2\nb2 = 3"
        second.editor.focus()
        await pilot.press("d", "d")
        await app.workers.wait_for_complete()
        assert len(app.cells()) == 3 and second.editor.text == "b2 = 3"
        assert app.focused is second.editor and app.ui_mode == "normal"
        chip = lambda: str(app.query_one("#mode-chip").render())
        assert chip().split() == ["EDIT", "NORMAL"]
        await pilot.press("u")
        assert second.editor.text == "b = 2\nb2 = 3"
        await pilot.press("i")
        await pilot.pause()
        assert chip().split() == ["EDIT", "INSERT"]
        await pilot.press("escape", "v")
        await pilot.pause()
        assert chip().split() == ["EDIT", "VISUAL"]
        await pilot.press("escape")
        await pilot.press("escape")
        await pilot.pause()
        assert chip().strip() == "CELL"
        await pilot.press("d", "d")
        await app.workers.wait_for_complete()
        assert sources(app) == ["a = 1", "print('c')"]
        await pilot.press("u")
        assert sources(app) == ["a = 1", "b = 2\nb2 = 3", "print('c')"]
        app.cells()[0].focus()
        await pilot.press("2", "d", "d")
        assert sources(app) == ["print('c')"]

    ui(tmp_path, test)


def test_move_cells(tmp_path):
    async def test(app, pilot):
        app.cells()[0].focus()
        await pilot.press("J")
        assert sources(app) == ["b = 2", "a = 1", "print('c')"]
        assert app.focused is app.cells()[1]
        await pilot.press("shift+k")
        assert sources(app) == SOURCES
        app.cells()[2].editor.focus()
        await pilot.press("alt+shift+up")
        assert sources(app) == ["a = 1", "print('c')", "b = 2"]
        assert app.focused is app.cells()[1].editor
        await pilot.press("alt+shift+down")
        assert sources(app) == SOURCES
        assert labels(app) == ["c1", "c2", "c3"]

    ui(tmp_path, test)


def test_output_collapse_and_clear(tmp_path):
    async def test(app, pilot):
        cell = app.cells()[0]
        cell.add_output("stream", {"name": "stdout", "text": "".join(f"{i}\n" for i in range(10))})
        await pilot.pause()
        cell.focus()
        await pilot.press("c")
        assert cell.has_class("-collapsed")
        assert "7 more lines" in str(cell.query_one(".collapsed-note").render())
        await pilot.press("c")
        assert not cell.has_class("-collapsed") and not cell.query(".collapsed-note")
        await pilot.press("C")
        assert cell.output_text == "" and not cell.output_box.has_output

    ui(tmp_path, test)


def test_run_keys(tmp_path):
    async def test(app, pilot):
        first, second, third = app.cells()
        first.editor.focus()
        await pilot.press("ctrl+enter")
        await app.workers.wait_for_complete()
        assert first.status == "ok" and app.focused is first.editor
        assert first.exec_count == 1

        await pilot.press("shift+enter")
        await app.workers.wait_for_complete()
        assert len(app.cells()) == 3 and app.focused is second.editor
        third.editor.focus()
        await pilot.press("shift+enter")
        await app.workers.wait_for_complete()
        assert third.output_text == "c\n"
        cells = app.cells()
        assert len(cells) == 4 and app.focused is cells[3].editor and app.ui_mode == "insert"

        cells[0].editor.focus()
        await pilot.press("alt+enter")
        await app.workers.wait_for_complete()
        cells = app.cells()
        assert len(cells) == 5 and app.focused is cells[1].editor and app.ui_mode == "insert"

        await pilot.press("escape", "escape", "shift+enter")
        await app.workers.wait_for_complete()
        assert app.focused is cells[2]

        for cell in app.cells():
            cell.clear_output()
        app.cells()[3].editor.text = "print('d')"
        app.cells()[3].focus()
        await pilot.press(":", *"runbelow", "enter")
        await app.workers.wait_for_complete()
        assert app.cells()[3].output_text == "d\n"
        assert app.cells()[2].output_text == ""

    ui(tmp_path, test, kernel=True)


def test_dirty_and_quit(tmp_path):
    async def test(app, pilot):
        assert not app.dirty
        await pilot.press("i", "x")
        assert app.dirty and app.sub_title.endswith("•")
        await pilot.press("ctrl+s")
        assert not app.dirty and not app.sub_title.endswith("•")
        await pilot.press("x", "escape", ":", "q", "enter")
        await pilot.pause()
        assert isinstance(app.screen, Prompt)
        await pilot.press("n", "enter")
        await pilot.pause()
        assert app.is_running and not isinstance(app.screen, Prompt)
        await pilot.press(":", "q", "!", "enter")
        await pilot.pause()
        assert app.return_code == 0

    ui(tmp_path, test)


def test_jumps_labels_and_vars_panel(tmp_path):
    async def test(app, pilot):
        assert not app.pane.outline_visible
        await pilot.press("ctrl+o")
        await pilot.pause()
        assert not app.pane.outline_visible and app.ui_mode == "normal"
        await pilot.press("escape", "ctrl+o")
        await pilot.pause()
        assert app.pane.outline_visible
        await pilot.press("ctrl+o")
        await pilot.pause()
        assert not app.pane.outline_visible
        app.cells()[0].editor.focus()
        await pilot.pause()

        first, second, third = app.cells()
        await pilot.press("/", "3", "enter")
        await pilot.pause()
        assert app.focused is third.editor and app.ui_mode == "normal"
        await pilot.press(":", "1", "enter")
        await pilot.pause()
        assert app.focused is first.editor

        await pilot.press("escape", "ctrl+n")
        assert labels(app) == ["c1", "c2", "c3", "c4"]
        assert app.cells()[1].label == "c2" and second.label == "c3"
        await pilot.press("escape", "escape", "d", "d")
        assert labels(app) == ["c1", "c2", "c3"]

        second.focus()
        await pilot.press("d", "d")
        assert third.label == "c2"
        first.editor.focus()
        await pilot.press("/", "2", "enter")
        await pilot.pause()
        assert app.focused is third.editor

        first.focus()
        await pilot.press("/", *"print", "enter")
        await pilot.pause()
        assert app.focused is third and app.ui_mode == "cell"
        await pilot.press("/", *"nothing here", "enter")
        await pilot.pause()
        assert app.focused is third

        first.editor.focus()
        await pilot.press("j")
        assert app.focused is third.editor
        await pilot.press("k")
        assert app.focused is first.editor

    ui(tmp_path, test)


def test_help_and_keymap(tmp_path):
    keys = {key for _, key, _ in KEYMAP}
    for binding in GPython.BINDINGS:
        for key in binding.key.split(","):
            assert key in keys, key

    async def test(app, pilot):
        await pilot.press("f1")
        assert isinstance(app.screen, HelpScreen)
        await pilot.press("escape")
        assert not isinstance(app.screen, HelpScreen)
        app.cells()[0].focus()
        await pilot.press("?")
        assert isinstance(app.screen, HelpScreen)
        await pilot.press("q")
        assert not isinstance(app.screen, HelpScreen)

    ui(tmp_path, test)


def test_set_line_numbers_persists(tmp_path):
    async def test(app, pilot):
        await pilot.press(":", *"set nonu", "enter")
        await pilot.pause()
        assert not any(c.editor.show_line_numbers for c in app.cells())
        assert config.load()["line_numbers"] is False
        app.cells()[0].focus()
        await pilot.press("l")
        assert all(c.editor.show_line_numbers for c in app.cells())
        assert config.load()["line_numbers"] is True

    ui(tmp_path, test)


def test_shift_enter_keeps_the_viewport(tmp_path):
    many = [f"v{i} = {i}\nprint(v{i})" for i in range(30)]

    async def test(app, pilot):
        box = app.query_one("#cells")
        cells = app.cells()
        box.scroll_to_widget(cells[14], animate=False, immediate=True, top=True)
        await pilot.pause()
        cells[14].editor.focus(scroll_visible=False)
        await pilot.pause()
        before = box.scroll_offset.y
        assert before > 0
        assert cells[15].region.bottom <= box.region.bottom

        await pilot.press("shift+enter")
        await pilot.pause()
        assert app.focused is cells[15].editor
        assert box.scroll_offset.y == before
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert box.scroll_offset.y == before
        assert cells[14].output_text == "14\n"

        cells[15].editor.focus(scroll_visible=False)
        cells[14].editor.text = "pass"
        cells[14].editor.focus(scroll_visible=False)
        await pilot.press("ctrl+enter")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert cells[14].output_text == "" and not cells[14].output_box.has_output

        cells[-1].editor.focus(scroll_visible=False)
        cells[-1].scroll_visible(animate=False, immediate=True)
        await pilot.pause()
        await pilot.press("shift+enter")
        for _ in range(40):
            await pilot.pause(0.05)
            new = app.cells()[-1]
            if len(app.cells()) == 31 and app.focused is new.editor and box.region.contains_region(new.region):
                break
        assert len(app.cells()) == 31 and app.focused is new.editor
        assert box.region.contains_region(new.region)

    ui(tmp_path, test, sources=many, kernel=True)


def test_output_painted_after_the_focus_moved_on_keeps_the_new_cell_on_screen(tmp_path):
    many = [f"v{i} = {i}" for i in range(30)]

    async def test(app, pilot):
        pane = app.pane
        box = app.query_one("#cells")
        last = app.cells()[-1]
        last.editor.focus(scroll_visible=False)
        last.scroll_visible(animate=False, immediate=True)
        await pilot.pause()
        last.state.add_output("stream", {"name": "stdout", "text": "one\ntwo\nthree\nfour\n"})
        pane._keep_focus_visible(last.state)
        pane._ran_at = time.monotonic()
        new = await pane._insert(last)
        pane.select_state(new.state, "insert")
        for _ in range(80):
            await pilot.pause(0.05)
            if app.focused is new.editor and box.region.contains_region(new.region):
                break
        assert app.focused is new.editor
        assert box.region.contains_region(new.region)

    ui(tmp_path, test, sources=many, kernel=False)


@pytest.mark.parametrize("typed", ["Q!", "q!", "QA!"])
def test_quit_without_saving_in_any_case(tmp_path, typed):
    async def test(app, pilot):
        app.cells()[0].editor.focus()
        await pilot.press("i", *"x = 9", "escape", ":", *typed, "enter")
        await pilot.pause()
        assert app.return_code == 0
        assert (tmp_path / "nb.py").read_text().startswith("# %%\na = 1\n")

    ui(tmp_path, test)


@pytest.mark.parametrize("typed", ["WQ!", "Wq", "wQ", "X"])
def test_save_and_quit_in_any_case(tmp_path, typed):
    async def test(app, pilot):
        app.cells()[0].editor.focus()
        await pilot.press("i", *"x = 9", "escape", ":", *typed, "enter")
        await pilot.pause()
        assert app.return_code == 0
        assert (tmp_path / "nb.py").read_text().startswith("# %%\nx = 9a = 1\n")

    ui(tmp_path, test)


def test_capital_letters_outside_save_and_quit_are_not_folded(tmp_path):
    async def test(app, pilot):
        app.cells()[0].focus()
        await pilot.press(":", "D", "enter")
        await pilot.pause()
        assert len(app.cells()) == 3

    ui(tmp_path, test)


def test_wq_saves_and_quits(tmp_path):
    async def test(app, pilot):
        app.cells()[0].editor.focus()
        await pilot.press("i", *"x = 9", "escape", ":", *"wq!", "enter")
        await pilot.pause()
        assert app.return_code == 0
        assert (tmp_path / "nb.py").read_text().startswith("# %%\nx = 9a = 1\n")

    ui(tmp_path, test)


def test_only_the_focused_editor_paints_a_cursor(tmp_path):
    def paints_cursor(editor):
        strip = editor.render_line(editor.cursor_location[0])
        cursor = editor._theme.cursor_style
        return any(segment.style and segment.style.bgcolor == cursor.bgcolor for segment in strip)

    async def test(app, pilot):
        first, second, third = app.cells()
        assert [c.editor.highlight_cursor_line for c in app.cells()] == [c.editor is app.focused for c in app.cells()]
        first.editor.focus()
        await pilot.press("j")
        await pilot.pause()
        assert app.focused is second.editor
        assert paints_cursor(second.editor) and second.editor.highlight_cursor_line
        assert not paints_cursor(first.editor) and not first.editor.highlight_cursor_line
        await pilot.press("escape", "escape", "j", "i", "i")
        await pilot.pause()
        assert app.focused is third.editor and app.ui_mode == "insert"
        assert not paints_cursor(first.editor) and not paints_cursor(second.editor)

    ui(tmp_path, test)


def test_ctrl_h_and_l_move_between_explorer_and_notebook(tmp_path):
    async def test(app, pilot):
        editor = app.cells()[0].editor
        editor.focus()
        await pilot.press("ctrl+h", "backspace")
        await pilot.pause()
        assert app.explorer is None and app.focused is editor
        await pilot.press("ctrl+b")
        await pilot.pause()
        assert app.explorer_visible and isinstance(app.focused, Explorer)
        await pilot.press("ctrl+l")
        assert app.focused is editor
        await pilot.press("ctrl+h")
        assert isinstance(app.focused, Explorer)
        await pilot.press("ctrl+l", "backspace")
        assert isinstance(app.focused, Explorer)
        await pilot.press("ctrl+b")
        await pilot.pause()
        assert not app.explorer_visible and app.focused is editor
        await pilot.press("backspace")
        await pilot.pause()
        assert not app.explorer_visible and app.focused is editor
        await pilot.press("ctrl+b")
        await pilot.pause()
        await pilot.press("ctrl+l", "i", "x", "backspace")
        await pilot.pause()
        assert app.focused is editor and editor.text == "a = 1" and app.ui_mode == "insert"
        await pilot.press("escape", ":", *"ab", "backspace")
        await pilot.pause()
        assert app.screen.query_one(Input).value == "a"
        await pilot.press("escape")

    ui(tmp_path, test)


def test_status_bar_shows_the_mode_and_set_nostatusbar_hides_it(tmp_path):
    async def test(app, pilot):
        bar = app.query_one("#status", Static)
        assert bar.display and "NORMAL" in str(bar.render())
        app.cells()[0].focus()
        await pilot.press("escape")
        assert "CELL" in str(bar.render())
        await pilot.press(":", *"set nostatusbar", "enter")
        await pilot.pause()
        assert not bar.display and config.load()["status_bar"] is False
        await pilot.press(":", *"set statusbar", "enter")
        await pilot.pause()
        assert bar.display and config.load()["status_bar"] is True

    ui(tmp_path, test)


def test_status_bar_off_in_config_starts_hidden(tmp_path):
    config.save({"status_bar": False})

    async def test(app, pilot):
        assert not app.status_bar and not app.query_one("#status").display

    ui(tmp_path, test)


def test_cell_timing_toggles_and_persists(tmp_path):
    async def test(app, pilot):
        first = app.cells()[0]
        first.duration = 1.25
        first.refresh_header()
        assert not Cell.show_timing and "1.25s" not in first.header_text
        first.focus()
        await pilot.press("t")
        assert Cell.show_timing and "1.25s" in first.header_text
        assert config.load()["timing"] is True
        await pilot.press(":", *"set notime", "enter")
        await pilot.pause()
        assert "1.25s" not in first.header_text and config.load()["timing"] is False
        await pilot.press(":", *"time", "enter")
        await pilot.pause()
        assert "1.25s" in first.header_text and config.load()["timing"] is True

    ui(tmp_path, test)


def test_cell_info_toggles_and_persists(tmp_path):
    async def test(app, pilot):
        first = app.cells()[0]
        first.state.info = "defines x"
        first.refresh_header()
        assert Cell.show_info and "defines x" in first.header_text
        await pilot.press("escape", ":", *"set noinfo", "enter")
        await pilot.pause()
        assert "defines x" not in first.header_text and config.load()["cell_info"] is False
        await pilot.press(":", *"set info", "enter")
        await pilot.pause()
        assert "defines x" in first.header_text and config.load()["cell_info"] is True

    ui(tmp_path, test)


def test_format_duration():
    assert [format_duration(s) for s in (0.0123, 0.42, 1.5, 65)] == ["12ms", "420ms", "1.50s", "1m 05s"]


def test_undo_and_redo_are_one_timeline_for_text_and_cells(tmp_path):
    async def test(app, pilot):
        def sources():
            return [c.source for c in app.cells()]

        original = sources()
        first = app.cells()[0]
        first.focus()
        await pilot.press("i")
        assert app.focused is first.editor and app.ui_mode == "normal"
        await pilot.press("i", "z", "z", "escape", "escape", "j", "d", "d")
        await pilot.pause()
        edited = sources()
        assert len(edited) == len(original) - 1 and edited[0] == "zz" + original[0]

        await pilot.press("u")
        await pilot.pause()
        assert sources() == ["zz" + original[0], *original[1:]]
        assert app.focused is app.cells()[1] and app.ui_mode == "cell"
        await pilot.press("u")
        await pilot.pause()
        assert sources() == original and app.focused is app.cells()[0]
        await pilot.press("u")
        await pilot.pause()
        assert sources() == original

        await pilot.press("ctrl+r")
        await pilot.pause()
        assert sources() == ["zz" + original[0], *original[1:]]
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert sources() == edited
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert sources() == edited

        await pilot.press("u", "u")
        await pilot.pause()
        assert sources() == original
        await pilot.press("ctrl+r", "J")
        await pilot.pause()
        moved = sources()
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert sources() == moved

    ui(tmp_path, test)


def test_undo_in_the_editor_reaches_other_cells_and_deleted_cells(tmp_path):
    async def test(app, pilot):
        def sources():
            return [c.source for c in app.cells()]

        original = sources()
        first, second, third = app.cells()
        first.focus()
        await pilot.press("i", "i", "q", "escape", "j")
        assert app.focused is second.editor and first.source == "q" + original[0]
        await pilot.press("u")
        await pilot.pause()
        assert sources() == original and app.focused is first.editor and app.ui_mode == "normal"
        await pilot.press("ctrl+r")
        assert first.source == "q" + original[0]

        await pilot.press("escape", "d", "d")
        await pilot.pause()
        assert sources() == original[1:]
        await pilot.press("i", "u")
        await pilot.pause()
        assert sources() == ["q" + original[0], *original[1:]]
        await pilot.press("u")
        await pilot.pause()
        assert sources() == original
        await pilot.press(":", *"redo", "enter")
        await pilot.pause()
        assert sources() == ["q" + original[0], *original[1:]]
        await pilot.press(":", *"undo", "enter")
        await pilot.pause()
        assert sources() == original

    ui(tmp_path, test)


def test_ctrl_z_in_the_editor_is_a_step_of_the_same_timeline(tmp_path):
    async def test(app, pilot):
        original = [c.source for c in app.cells()]
        first = app.cells()[0]
        first.focus()
        await pilot.press("i", "i", "q", "escape", "ctrl+z")
        await pilot.pause()
        assert first.source == original[0]
        await pilot.press("escape", "u")
        await pilot.pause()
        assert [c.source for c in app.cells()] == original
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert first.source == "q" + original[0]

    ui(tmp_path, test)
