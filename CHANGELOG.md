# Changelog

All notable changes to gpython (published on PyPI as `gpynb`). The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Each `vX.Y.Z` tag publishes to PyPI and
creates a GitHub release with the wheel and sdist attached and the matching section of
this file as its notes.

## [Unreleased]

### Added
- `:set noinfo` hides the "defines … · uses …" names in the cell headers (`cell_info = false`
  in the config; `:set info` shows them again).

## [0.3.0] - 2026-12-15

### Added
- You and an agent on the same notebook. A cell that an agent wrote or changed says so in its
  header with the agent's name (`✎ claude-code`); the mark goes when you edit the cell
  yourself, and `:agent marks clear` removes them all. `:note make this faster` leaves a note
  on the cell for the agent (`✉ note` in the header; `:note` shows it, `:note clear` removes
  it): the agent sees it when it reads the cell, and its `notes` tool lists the notes and
  marks one done with a reply. Marks and notes are kept in `~/.gpython`, not in the notebook
  file, and come back when the notebook opens again. The agent has a `user_changes` tool: what
  you changed by hand since it last read the cells. When you changed cells it has not read
  again, its next edit or run starts with `The user changed c2, c5 since you last read them`,
  and a `cell_edit` that would replace the whole text of such a cell is refused until the
  agent reads it. `:agent review on` (off by default; `[agent] review = true` in the config)
  makes an agent's edits wait for you: `cell_edit`, `cells_edit`, `cell_insert` and
  `cell_delete` change nothing and become proposals (`± proposal claude-code` in the cell's
  header). `:proposals` lists them with the diff of each: `a` accepts, `x` rejects, `A` and
  `X` all of them; `:accept` and `:reject` do it for the current cell (`:accept 3`,
  `:accept all`). An accepted change is one undo step; both decisions are in the experiment
  log, and the agent is told in its next tool answer and by its `proposals` tool. A proposal
  whose cell you changed since is marked stale. Proposals are not kept when gpython closes,
  and `gpython serve` and `gpython mcp FILE` never use review mode.
- Forks: try different code from the same state, side by side. `:fork quicksort` on a cell
  makes a fork there: a notebook file next to the original (`sort.ipynb` →
  `sort.fork-quicksort.ipynb`) in a new tab, with its own kernel in the state of that cell, so
  the slow cells above do not run again. The cells up to the fork point are shared with the
  original and locked in the fork (`🔒` in the header; you change them in the original and
  `:fork sync` takes them again), the cells below are the fork's own, and one that differs from
  the original says `changed`. The title line says what is what: `⑂ quicksort ← sort.ipynb @ c4`
  in a fork, `● original · 2 forks` in the original. `:forks` lists the original and its forks
  with how their last run went; enter goes to one. `:fork compare -- accuracy len(result)` shows
  run times and the values of expressions in each kernel side by side, `:fork diff` what a fork
  changed, `:fork pull quicksort c6` copies a fork's cell into the original, `:fork promote`
  makes the fork the original, `:fork drop` deletes it and `:fork restart` goes back to the
  state the fork starts from. Each fork has a kernel and a copy of the data of its own; at most
  4 are open at once (`max_kernels` in the `[fork]` table of the config). A value that cannot
  be pickled does not cross into a fork: its cell runs again there. Agents have the same as the
  `fork` tool and work in a fork by passing its file name as `notebook`.
- The whole notebook in one answer for an agent: `notebook_overview` gives per cell the number,
  kind, state, run time, source (all of it, or the first 3 lines), one line of the output, the
  names it defines and uses and a checkpoint mark, as text or JSON.
- Long runs for agents. `cells_run` with `background` answers at once with a run id;
  `run_status` says which cells are done, failed, running and queued and shows the last lines
  the running cell printed; `run_wait` waits for the end, or with `until: "output"` for new
  output, and answers with only what is new since the last call. A run that waits for input
  or pauses in the debugger says so. A `cells_run` that passes its timeout names its run id.
- Agents open and close notebooks: `notebook_open` opens a file with a kernel of its own, or
  makes a new one with `create`; `notebook_close` stops its kernel, and refuses unsaved
  changes unless `save` or `discard` is given. `cell_move` moves a cell like `J` and `K` do,
  on the undo timeline. `cells_edit` applies several edits in one call, or none when one of
  them does not fit.
- Agents install packages and switch environments: `package_install` installs into the
  kernel's environment (`uv pip install`, or `uv sync` when the project declares the package)
  and says if the kernel must restart; `environment` lists the environments gpython found and
  runs the kernel in another one.
- Data tools for agents, computed inside the kernel. `dataframe` shows a pandas or polars
  DataFrame without printing it: `schema`, `head`, `tail`, `sample`, `describe`, `filter` with a
  query, `value_counts`. `memory` lists the variables by size with the cell that defines each,
  the kernel process's memory and the cells by run time.
- The experiment log keeps what agents did to a notebook. Each run, edit and `python_eval` an
  agent makes is one entry: the time, the agent's name, the cell's source and output at that
  moment, its pictures, and for an edit the text before and after. So when an agent runs one
  cell five times with five ideas, all five are still there. `:experiments` (`:exp`) shows the
  log, newest last; enter shows an entry in full, `f` shows only that cell's entries, `r` gives
  the cell the source of that entry again (`u` takes it back). `:experiments 3` shows the tries
  of c3, `:experiments clear` empties the log. Agents read it with the new `experiments` tool
  and leave a note there when they finish. The log is in `~/.gpython/experiments`; entries
  older than 30 days are removed. `[agent] log = "off"` in the config turns it off.
- Permissions for agents. `:agent permission edit` lets agents read and change cells but run
  nothing; `:agent permission read` lets them only read; `full` is the default. `:agent
  destructive off` refuses the tools that lose something: delete a cell, restart the kernel,
  delete a checkpoint, clear the experiment log. A refused call tells the agent which mode is on
  and is written to the experiment log. For a notebook without a window:
  `gpython serve --permission read FILE` and `gpython mcp --permission edit FILE`
  (`--no-destructive` too). In the config: `[agent] permission` and `[agent] destructive`.
- More tools for agents. `graph` says what each cell defines, uses and changes, which cells it
  depends on and which cells use it, so an agent sees what goes out of date before it edits a
  cell. `input_reply` answers a cell that waits on `input()`; a run now answers at once when a
  cell asks for input, with the prompt, and no longer waits out its timeout. `undo` and `redo`
  take back an agent's changes and say what changed. `changes` shows what changed in the
  notebook since the agent's first call: cells added, removed, moved and a diff of each edited
  cell. `cell_output` reads one cell's long output by line numbers, finds a text in it, or
  returns one of its pictures; a clipped output says so. `debug` with `postmortem` answers with
  the frames where a cell failed and the local variables of each; `start` pauses a cell on its
  first line, and `next`, `step`, `out`, `continue` (with `until`, a condition), `locals` and
  `stop` drive it. A run that reaches `breakpoint()` answers at once and says so.
- gpython without a window, for agents. `gpython mcp FILE` gives a coding agent the notebook
  tools on a notebook that nobody has open: gpython opens it without a window, runs its kernel
  and ends when the agent does (`claude mcp add notebook -- gpython mcp analysis.ipynb`). The
  agent saves with its `notebook_save` tool. `gpython serve FILE ...` does the same from a
  terminal and stays until ctrl+c; `gpython mcp` in that folder reaches it.
- Checkpoints: `:checkpoint` (`:ck`) keeps the program's state up to the current cell on disk:
  the variables of the cells up to it and what those cells show. The cell's header gets a `⚑`.
  `:restore` goes back to the nearest checkpoint (`:restore 4`: the one at c4): a fresh kernel
  with those variables, the cells up to it shown as run, the cells below out of date, so you run
  on from there without doing the slow cells again. A notebook has many checkpoints, one per
  cell; they are still there after gpython was closed. `:checkpoints` lists them and
  `:checkpoint delete [N | all]` removes them. A value that cannot be written to disk (an open
  file, a generator) is left out and its cell runs again on restore. Agents have the same as the
  `checkpoint` tool.
- The agent panel: a coding agent beside the notebook. `:agent` (or `space a`) opens it and starts the agent;
  type what you want and press enter. The agent reads the cells, changes them, runs them on
  your kernel and looks at the variables, and you see each change at once (`u` takes a change
  back). `:agent claude`, `:agent codex`, `:agent opencode`, `:agent gemini` and `:agent pi`
  choose the agent; each must be installed and logged in already (Claude Code, Codex and pi
  also need `npx`). `:agent default codex` sets the agent that `:agent` starts (`[agent]
  default = "codex"` in the config), and `[agents] mine = "command"` adds any program that
  speaks the Agent Client Protocol. `ctrl+c` stops the agent, a number answers its question
  about permission, `escape` goes back to the notebook. Drag the panel's left edge with the
  mouse to make it wider or narrower; gpython keeps the width.
- The agent's tool calls and thoughts show while it works and leave when it is done; one line
  says how many tool calls there were. `:agent tools keep` keeps them in the conversation,
  `:agent tools hide` never shows them, and `:agent thoughts ...` does the same for thoughts
  (`[agent] tools = "fold"` and `thoughts = "fold"` in the config). A long shell command is
  one line, cut at the edge of the panel.
- The agent panel shows the model in use at the right of its title. `/model` in the panel (or
  `:agent model`) lists the agent's models: `j` / `k` move, `enter` chooses. `/model NAME`
  chooses one by name. The choice is for this conversation.
- The agent panel's box takes several lines: `ctrl+j` or `alt+enter` adds a line, `enter`
  sends, and a paste keeps all its lines. Text selected with the mouse anywhere in the
  conversation, answers and code blocks included, is copied with `ctrl+c` (with nothing
  selected, `ctrl+c` still stops the agent). `:agent copy` copies the agent's last answer and
  `:agent copy code` its last code block. Typing `/` lists the commands, gpython's and the
  agent's own, with what each does; `tab` fills one in.
- `ctrl+o` in the agent panel shows the tool calls and thoughts that folded away when each
  turn ended, and hides them again. The line left in their place now also says when the
  agent thought.
- `gpython mcp`: the open notebook as tools for an agent in another terminal (Model Context
  Protocol). Type `:agent link` in gpython, then `claude mcp add gpython -- gpython mcp`.
- `ctrl+shift+enter` splits a cell: the lines below the cursor line move to a new cell under
  it, and the cursor stays where it is. Blank lines at the cut go. `:splitcell` does the same.
  `u` takes the new cell back, a second `u` the text.

### Changed
- `ctrl+shift+enter` no longer runs the cell; `ctrl+enter` does.

### Fixed
- Top-level `await`, `async for` and `async with` run on Python 3.14; gpython no longer calls
  them a syntax error, and an error in such a cell keeps its real line number.
- The debugger and the agents' `debug` postmortem show the frames of cells that ran in a
  concurrent group.
- After `shift+enter` the cell that gets the focus stays on screen while the output and the
  new cell are painted, also on a slow machine.

## [0.2.3] - 2026-11-19

### Added
- The `hiberbee` theme, from NvChad's theme of the same name: a near-black warm background,
  yellow strings, orange `def` and `return`, red `if`, cyan function names and green numbers,
  as Neovim shows a Python file, and calls such as `hello()` in green. `:theme hiberbee` or
  `gpy --theme hiberbee`.
- `hiberbee-light`, a light theme to go with it. NvChad has no light hiberbee, so this one is
  gpython's own: each word keeps its colour, made darker for a warm off-white page.
- The file tree shows folders as nvim-tree does: an arrow, a closed or an open folder
  picture, and the folder name in the theme's second colour. The pictures come from a Nerd
  Font. If your terminal font has none and you see empty boxes, `:set noicons` goes back to
  the text arrows (`icons = false` in the config); `:set icons` shows the pictures again.

## [0.2.2] - 2026-11-18

### Added
- `:clean` saves a `.py` file without its `# %%` lines. The file becomes an ordinary script:
  code as you wrote it, markdown cells as text in triple quotes. gpython keeps where the cells
  are in `~/.gpython`, as it does for a new file, and the outputs stay.
- `:set nomarkers` does this for each `.py` file that you save (`markers = false` in the
  config). `:set markers` goes back: a file that has `# %%` lines keeps them.

### Changed
- A `.py` notebook that another program changed (an editor, git, an agent) keeps its cells and
  its outputs. Before, one changed character made gpython split the file again and drop all
  outputs. Now gpython compares the file with what it last saved: a cell with a changed line
  stays one cell, new code between cells becomes new cells, and a deleted cell goes. A cell
  with the same code keeps its output. A cell with changed code shows its old output and is
  marked stale, and so are the cells that use its names; run them (`f4`) to get new outputs.
  This is also for files with `# %%` lines and marimo notebooks (their outputs).
- An output that came from older code stays marked stale when you open the file again: a cell
  that you edited and saved without a run, and a cell whose inputs changed after its run.

### Fixed
- A `.py` notebook with `# %%` lines, and a marimo notebook, keep their outputs when you quit.
  Before, only a `.py` file without `# %%` lines did: you had to run the cells again each time
  you opened the file. The outputs, the run numbers and the run times go to `~/.gpython` after
  each run, as for other `.py` files; the file itself is not changed.

## [0.2.1] - 2026-11-18

### Added
- An update command. `gpython --update` gets the newest release from PyPI with the tool that
  installed gpython (uv, pipx or pip), and says which version you have after it.
  `gpython --update dev` gets the newest code from the main branch on GitHub;
  `gpython --update stable` goes back to the newest release. In gpython, `:update`,
  `:update dev` and `:update stable` do the same; start gpython again to use the new version.
  A gpython that runs from a source folder is not changed: the command says to use `git pull`.
- Two windows can show the same notebook. When a window shows `sc.py` and you ask for it again
  in another window (`:e sc.py` after a split, `:sp sc.py`, `:vs sc.py`, `:split v sc.py`), that
  window shows the same notebook, where before the cursor went back to the first window. The
  cells, the kernel and the undo steps are the same in the two windows: text that you type, a
  cell that you add, move or delete, and each output show in both. Each window has its own
  scroll position and cursor. `:q` closes one window and the notebook stays in the other. From
  the file explorer or the file finder, a notebook that is open gets the focus, as before.
- The mouse changes the size of the windows. Hold the line between two windows that are side by
  side, or the status line of the upper of two stacked windows, and move it.
- A scratchpad folder for new notebooks. `gpython --scratchpad DIR` remembers DIR for every
  later launch (`gpy --scratchpad .` is the folder you are in; a missing folder is made). After
  that, a new untitled notebook saved under a plain name, as in `:w save.py` or `ctrl+s`, goes
  to that folder, and the save prompt shows the folder. A name that says where it goes
  (`./save.py`, `../save.py`, `~/save.py`, `/tmp/save.py`) is used as typed. With no scratchpad
  folder the file goes to the folder gpython was started in, as before. `gpython --scratchpad ""`
  forgets the folder. The setting is `scratchpad` in `~/.config/gpython/config.toml`.
- Tab completion in the shell for `gpython` and `gpy`: `gpy --scra` + tab gives `--scratchpad`,
  `gpy --theme ` + tab lists the themes, and a file argument lists folders and notebooks.
  `gpython --install-completions` sets it up for your shell (bash, zsh, fish or PowerShell): it
  writes the script under `~/.config` and adds one line to the shell's start-up file. Run it
  again after an upgrade. `gpython --completions SHELL` prints the script to place by hand.
- The `:` prompt shows suggestions. `:s` lists each command that starts with `s`, with one line
  that says what it does. After a command and a space, the list shows what the command takes:
  the options of `:set` (and the values after `=`, as in `:set cursor=`), the themes for `:theme`,
  folders and notebooks for `:e` `:sp` `:vs` `:tabnew` `:w`, the open notebooks for `:b` and `:bd`,
  and the words of `:img` `:copy` `:uv` `:pip` `:tabmove` `:foldclose`. `tab` / `shift+tab`
  (or `down` / `up`, `ctrl+n` / `ctrl+p`) go through the rows and put the row in the prompt;
  `enter` runs the line. A click on a row does the same as `tab`. After a range (`:'<,'>`) the
  list shows the line commands (`s` `d` `j` `m` `t` `normal` ...).
- `:split v [file]` splits the window into left and right, and `:split h [file]` into top and
  bottom. The direction comes before the file name; `:sp` and `:vs` take it too.

### Fixed
- A file opened in an empty split no longer makes the other window scroll.
- A new cell at the end of a long notebook (more than 100 cells), added immediately after a
  jump with `G`, no longer stops gpython with an error.
- `asyncio.run(...)` works inside a cell, and so does a library that calls it for you. It used to
  fail with "asyncio.run() cannot be called from a running event loop". `loop.run_until_complete`,
  `asyncio.Runner` and `anyio.run` work too. Nothing to import or turn on, and cells that use
  `await` run as fast as before.
- Interrupt stops a cell that is waiting in `await`, such as `await asyncio.sleep(30)`. It used
  to keep running until something else happened in the kernel.

### Changed
- Undo is one timeline for the whole notebook. `u` undoes the newest change, in any cell (it goes
  there): text you typed, or a cell delete, move, add or markdown/code switch. `ctrl+r` does the
  change again, in the editor and in cell mode; `:undo` and `:redo` do the same. A deleted cell
  that comes back keeps its text history. The timeline holds 500 steps (was 50 cell actions).
- `ctrl+b` shows or hides the file explorer in every mode, also in vim normal mode (where it was
  page up). There is no FILES mode badge: in the explorer the badge says NORMAL, as in vim.
  `ctrl+h` and backspace go to the explorer only when it is shown; they do not open it.
- `i` on a selected cell opens its editor in normal mode, the same as `enter`; press `i` again to type.

## [0.2.0] - 2026-11-09

### Changed
- Running all cells is much faster: a run sends its cells to the kernel as one request and
  repaints a few times a second while results stream. 500 cells from launch to the last
  cell: 25.8 s before, 1.5 s now. A run of 1000 cells fed by one setup cell is ordered in
  milliseconds (was 1.3 s).
- The kernel starts a few milliseconds after launch, before the UI, so the first cell is
  ready about 0.2 s sooner.
- A notebook over 100 cells mounts only the cells around the viewport. Keys, cell moves and
  loading stay fast at 500 and 1000 cells; `:%s`, `:g` and other ex ranges still reach every
  cell.
- Text outputs of a cell share one widget: about 30 % less memory per printing cell.
- The bottom bar is a tmux-style status line: the mode badge (NORMAL, INSERT, CELL, …)
  on the left and modules on the right: clock, host, cpu, ram, gpu (README, "Bottom
  bar"). cpu and gpu are btop-style sparklines of the last samples, ram a block meter,
  coloured by load; `status.style = "tmux"` draws one level glyph instead. All on by
  default; `status.cpu = false` drops one, `status.layout` orders them,
  `status.clock_format` sets the clock. The kernel state, theme name and key hints are
  gone from it. `:set nostatusbar` hides it (`status_bar = false` in the config; `:set
  statusbar` brings it back). psutil is a new dependency. The kernel chip in the header
  carries the kernel dot (green ready, yellow starting or installing, red failed) and,
  while the kernel is not ready, the state text; `r 6`, `g 6` and `r t` prompts show in
  the header subtitle.
- Cell mode is sky blue (`#38bdf8`) with dark text: the badge, the cell bar and the block cursor.
- User-facing text (notifications, the `:` command list, the help screen, the environment
  picker, the install prompt, the debugger and variables panels) is rewritten in plain,
  short sentences in the style of ASD-STE100 Simplified Technical English.
- `ctrl+w h/j/k/l` chooses, among equally near windows, the one that lies most fully beside
  the current one as a share of its own size, so two windows from one split tie and the
  first wins; a one-row rounding difference no longer decides.
- The editor follows vim where app shortcuts collided; the old actions stay in cell mode
  (README, "What changed for vim"): `r` is vim's replace (`r 6` runs a cell in cell mode,
  `space r 6` in the editor), `J` joins lines, `gJ` joins without spaces, `K` no longer
  moves to the previous cell; in normal and visual mode `ctrl+d ctrl+e ctrl+n ctrl+p ctrl+o
  ctrl+v ctrl+b` are vim keys (scroll, jump list, visual block), in insert mode `ctrl+w
  ctrl+t ctrl+d ctrl+e ctrl+n ctrl+p ctrl+v` are.
- The cursor is a block in every mode, coloured like the mode's badge (yellow normal, green
  insert, magenta visual, red replace); a cell selected in cell mode has a blue bar and a blue
  block cursor on its current line; the cell being edited has a bar in the vim mode's colour, a stale cell a salmon one, the cell the debugger is paused in red like the DEBUG badge (was the theme's
  accent, often orange like the normal-mode cursor); and the
  CELL badge is blue. `:set cursor=bar|underline` brings back the terminal cursor, coloured
  per mode.

### Added
- Concurrent cells (`:set concurrent`, off by default): cells of a run that share no state
  run at the same time, on threads in the one kernel. A cell joins a group only if no other
  cell in it writes what it reads or writes; magics, top-level `await`, `input()` and
  `breakpoint()` run alone. `:set concurrency=N` caps a group, `:groups` (and
  `gpy --groups nb.py`) shows the groups and what each cell waits for. After a group,
  a shared name that changed marks its readers stale and the run falls back to one cell at
  a time. `threadpoolctl` is a new dependency.
- Outline panel (`ctrl+o` in cell mode, `:outline`): one node per cell with its imports, variables,
  functions and classes, the kernel's types once the cell ran, the cell's dependency edges,
  and enter to jump. It replaces the `f2` variables table.
- Variables panel (`ctrl+v`) and a `breakpoint()` debugger: loop views with iteration k of
  n, pointer strips over sequences, locals with their history, watches, the stack, time
  travel over recorded steps (`h` / `l`), a timeline (`T`) and post-mortem where a cell
  failed (`r d`, `:debug`). `debug_detail` (`auto`, `full`, `balanced`, `lean`) caps what is
  recorded. `input()` asks at the bottom of the screen.
- Plain `.py` notebooks: new files and scripts are saved without `# %%` lines; where cells
  start and end is kept in `~/.gpython/cells` (`GPYTHON_HOME` moves it). Files that already
  have `# %%` markers keep them. `:copy all` copies the whole notebook.
- `r r` reruns the cell run last; `r c` runs the current cell.
- `gpy --version` (or `-v`) and `:version` (`:ver`) show the installed version, read from the package metadata (the `version` in pyproject.toml).
- Vim: `r`, `J`, `U`, `gi gI gp gP g_ gm g0 g$ ga gd gD g; g, g* g# g& g?`, `gq` / `gw`,
  `( )`, `is as`, `[( [{ ]) ]} [[ ]] [] ][ [m ]m`, the jump list (`ctrl+o`, `tab`, `''`),
  scrolling (`ctrl+d ctrl+u ctrl+f ctrl+b ctrl+e ctrl+y zz zt zb z. z<enter> z-`), `ZZ ZQ @: &`,
  `ctrl+g`, `?` backward search (`n` follows its direction), registers `"0 "1-"9 "- ". "+`,
  blockwise visual mode (`ctrl+v`: `I A c d y p r ~ u U O $`), visual `ctrl+a ctrl+x g ctrl+a :`,
  insert-mode `ctrl+w ctrl+u ctrl+t ctrl+d ctrl+r ctrl+a ctrl+e ctrl+y ctrl+n ctrl+p ctrl+v ctrl+j`.
- `:s` with ranges, vim patterns and replacements, flags `g i I n &`, and `:&` / `:&&`. The
  notebook is one file as in vim: `:%s` changes every cell, `$` is the notebook's last line.
- `:Q!`, `:WQ!`, `:Wq`, `:W`, `:X`, `:QA!` (any case of a save / quit command) work like the
  lower-case ones.
- `:g` / `:g!` / `:v` with `d s j > < m t normal` (no command: list the lines), and the line
  commands `:d :j :> :< :m :t :co :normal`.
- `K` shows the kernel's help for the name under the cursor; insert-mode `ctrl+k` types a
  digraph (`:digraphs`); folds are cells: `zc za zM zR`, `:foldclose`, `:foldopen`, `H` in
  cell mode. Interrupting from insert mode moves to `space r i` / other modes' `ctrl+k`.
- `gpy`, a short alias for the `gpython` command.
- Window management: `ctrl+w z` zooms a window to fill its tab (again restores the splits),
  `ctrl+w x` swaps, `ctrl+w r` / `R` rotate, `ctrl+w H J K L` move a window to an edge,
  `ctrl+w M` / `:tabmerge` undoes `ctrl+w T`, `:tabmove N` reorders tabs.
- Window manager (`ctrl+w space`, `:windows`): a floating list of tabs, windows and hidden
  buffers with a map of the selected tab's layout; go, split, move to a tab, zoom, close,
  delete, reorder tabs and filter by name from one popup.

### Fixed
- `ctrl+w + - < >` resized the layout only after the next unrelated change.
- A removed cell's editor stayed in memory while its completion request waited for the kernel.
- A `breakpoint()` stop or `input()` prompt that reached gpython before the cell's begin
  marker was dropped, and the cell waited forever; the two travel on separate sockets.

## [0.1.2] - 2026-10-30

### Added
- Matplotlib figures and other PNG outputs draw as direct kitty graphics placements
  (kitty, Ghostty, Rex, WezTerm, Konsole); textual_image's Sixel widget where the terminal
  has Sixel, and a card with View and Download buttons where it has no graphics at all.
- `v` in cell mode (and `:img [N]`) views a cell's image full screen: zoom, pan, `s` saves
  it as PNG next to the notebook, `o` opens it in the browser; `:img save [N|all] [file]`
  and `:img open [N|all]`.
- Markdown cells draw `![alt](url-or-path)` pictures in place, and `[text](x.png)` links to
  pictures too: http(s) and data URLs, or paths relative to the notebook, fetched in the
  background and cached under `~/.cache/gpython/images`. Animated GIFs play. The cell's
  pictures are part of `v` / `:img`.
- Vim: `.` repeat, counted inserts, `~` `g~` `gu` `gU`, `R`, `>` `<` `=` with motions and
  text objects, marks, registers, macros, `ctrl+a` / `ctrl+x`, more motions.
- Running a cell that imports a missing module offers to install it (pip or uv, like marimo).
- `t` in cell mode shows each cell's run time in its header (saved as `timing` in the config);
  `r t [n]` times a cell over n runs and prints mean, median, std, variance, p50/p90/p99,
  min and max.
- `ctrl+h` / `ctrl+l` move between the explorer and the notebook.
- `:wq!`, `:x!`, `:w!`, `:wqa!`, `:xa!` and `:exit` are accepted as their unforced forms.
- `GPYTHON_TTY_LOG=file` records every byte sent to the terminal, so a session can be
  replayed with `cat`; `scripts/kitty_probe.py` checks a terminal's graphics support.
- CI runs the tests on every push to main and on pull requests.

### Fixed
- A notebook whose folder does not exist still gets a kernel: it starts in the current folder.
- Only the focused editor paints a cursor.

## [0.1.1] - 2026-10-30

### Fixed
- `r` is the run prefix in vim normal mode too: `r r`, `r C`, `r 6`, `r k` work from the
  editor (a fresh launch starts in the editor, where `r` was unbound). `space r` stays a
  synonym.

## [0.1.0] - 2026-10-30

First release on PyPI as `gpynb`: `uv tool install gpynb` gives the `gpython` command.

### Added
- A terminal notebook built on Textual: cells with a vim-like editor (normal, insert and
  visual modes, operators, text objects, search with `/` `n` `N` `*` `#`), a global cell /
  edit mode, cell mode keys to move, add, delete, yank and paste cells, and `:` commands
  (`:w`, `:q`, `:run`, `:theme`, `:find`, `:ls` / `:b` buffers).
- Jupyter kernel execution with marimo's staleness model: lazy runs bring stale ancestors
  up to date first; `r r` / `r c` / `r a` / `r A` / `r s` run this cell, to here, after,
  all, or the stale ones; `r k` / `r R` / `r i` manage the kernel; `g 6` and `r 6` select
  or run a cell by number.
- Markdown cells rendered with Rich in the theme's colours, big h1–h3 headings where the
  terminal has kitty graphics, marimo display cells (`mo.md`, `mo.Html`) rendered without
  running them, `h` folds a markdown cell.
- Python environment switching (venvs, uv, conda) with an env picker; themes with a
  picker and a "terminal" theme that keeps the terminal's own colours; a fuzzy file finder;
  files open in their own tab with vim-style buffers; yanks also go to the system clipboard.
- Performance work so a keystroke paints in under 10 ms and the first frame is on screen
  within about 0.3 s of launch, with `scripts/bench.py` to keep it that way.

[Unreleased]: https://github.com/igaurab/gpython/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/igaurab/gpython/compare/v0.2.3...v0.3.0
[0.2.3]: https://github.com/igaurab/gpython/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/igaurab/gpython/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/igaurab/gpython/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/igaurab/gpython/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/igaurab/gpython/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/igaurab/gpython/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/igaurab/gpython/releases/tag/v0.1.0
