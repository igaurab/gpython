<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/gpython-logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/images/gpython-logo-light.svg">
    <img alt="gpython" src="docs/images/gpython-logo-light.svg" width="320" height="62">
  </picture>
</h1>

A Python notebook in the terminal, inspired by [marimo](https://github.com/marimo-team/marimo):
cells know which variables they define and use, and runs follow that graph.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshot-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/screenshot-light.png">
  <img alt="gpython running a notebook in two panes, with plots drawn in the terminal" src="https://raw.githubusercontent.com/igaurab/gpython/main/docs/images/screenshot-light.png">
</picture>

## Performance

![Launch to last cell, divided by the same cells back to back with no tool](docs/benchmarks/nbbench/slowdown_s.png)

Measured with [nbbench](https://github.com/NISH1001/nbbench), a tool-neutral benchmark: 21 workloads (numpy, pandas, scikit-learn, disk, network, text, images, plots), each run as a notebook of 10 and 100 cells in every tool, 3 runs, on a MacBook (Apple M3 Max). Means over the 100-cell notebooks:

| | gpy | marimo | JupyterLab |
|---|---|---|---|
| ready | 0.29 s | 0.46 s | 1.05 s |
| tool cost per cell | 0.34 ms | 0.79 ms | 2.1 ms |
| launch → last cell | 2.24 s | 2.38 s | 2.95 s |
| memory | 272 MB | 264 MB | 261 MB |

gpy's concurrent mode overlaps independent cells: 100 numpy matmul cells finish in 1.43 s, against 1.90 s run one after another. JupyterLab and marimo are driven without their browser, so their real numbers are higher. Every number, figure and condition is in [nbbench's results](https://github.com/NISH1001/nbbench/tree/main/results/2026-11-28-dev-gpy-main), and [its README](https://github.com/NISH1001/nbbench#readme) shows how to rerun it. How gpython got here is in [`docs/optimizations.md`](docs/optimizations.md).

## Install

The package on PyPI is called `gpynb`; the command it installs is `gpython`,
with `gpy` as a short alias.
Needs Python 3.13 or newer.

```sh
uv tool install gpynb        # installs the `gpython` command globally
gpython --update             # later, to get the newest release (--update dev: the newest code on GitHub)
uvx --from gpynb gpython     # or run it once without installing anything
pipx install gpynb           # if you use pipx instead of uv
```

Then turn on tab completion in your shell (bash, zsh, fish or PowerShell), once:

```sh
gpy --install-completions    # gpy --th + tab gives --theme; run it again after an upgrade
```

It writes one script under `~/.config` and adds one line to your shell's start-up
file (`~/.zshrc`, `~/.bashrc` or the PowerShell profile; fish needs no line). Open a
new terminal to use it. `gpy --completions zsh` prints the script if you want to
place it yourself.

From a checkout, `./gpython` runs the working copy (it creates the venv on
first use); `uv run gpython` does the same. To use the working copy from any
directory without root, `uv tool install --editable .` puts `gpython` and `gpy`
in `~/.local/bin` (`uv tool update-shell` adds it to `PATH`); `gpy` alone opens
an untitled scratch notebook.

## Usage

```sh
gpython                    # empty untitled notebook
gpython script.py          # a plain script is split into cells automatically
gpython a.py b.py          # several files: one tab each (gt / gT switch)
gpython notebooks/         # a directory: opens the file explorer there
gpy script.py              # gpy is a short alias for gpython; every form above works with it
```

More options are on the [Command line](https://github.com/igaurab/gpython/wiki/Command-line) page.

## Agents

`:agent` (or `space a`) opens a panel with a coding agent beside the notebook. The agent reads, changes and
runs the cells on your kernel, and sees the same variables you do.

```
:agent              show or hide the panel (the first time starts the agent)
:agent codex        claude · codex · opencode · gemini · pi, or a name from the config
:agent new          a new conversation
:agent model        choose the agent's model from a list (/model in the panel)
:agent default codex    the agent that :agent starts from now on
:agent tools keep       keep the agent's tool calls in the conversation (fold · hide)
:agent link         let an agent in another terminal use the notebook
```

The agent must be installed and logged in already; gpython only starts it. Claude Code, Codex
and pi are reached through a small adapter that `npx` gets on first use. Any program that
speaks the [Agent Client Protocol](https://agentclientprotocol.com) can be added in
`~/.config/gpython/config.toml`:

```toml
[agent]
default = "codex"     # the agent that :agent starts
tools = "fold"        # tool calls: keep, fold (shown while it works, then one line) or hide
thoughts = "fold"     # the same for the agent's thoughts

[agents]
mine = "my-agent --acp"
```

An agent in its own terminal gets the same notebook tools from `gpython mcp`
(`claude mcp add gpython -- gpython mcp`, after `:agent link` in gpython).

## Documentation

The full documentation is in the [wiki](https://github.com/igaurab/gpython/wiki):

- [Command line](https://github.com/igaurab/gpython/wiki/Command-line): every option, such as `--no-vim` and `--theme`
- [Running cells](https://github.com/igaurab/gpython/wiki/Running-cells): run modes, the `r …` run keys, concurrent cells, the rules
- [Keys](https://github.com/igaurab/gpython/wiki/Keys) and [Vim](https://github.com/igaurab/gpython/wiki/Vim): every key and ex command
- [Variables and the debugger](https://github.com/igaurab/gpython/wiki/Variables-and-the-debugger)
- [Markdown cells](https://github.com/igaurab/gpython/wiki/Markdown-cells)
- [Files, windows and tabs](https://github.com/igaurab/gpython/wiki/Files-windows-and-tabs): explorer, outline, splits, buffers
- [Python environments](https://github.com/igaurab/gpython/wiki/Python-environments): venvs, uv, installing packages
- [Images](https://github.com/igaurab/gpython/wiki/Images): figures in the terminal
- [Themes and status bar](https://github.com/igaurab/gpython/wiki/Themes-and-status-bar)
- [Configuration](https://github.com/igaurab/gpython/wiki/Configuration): every setting, such as concurrent cells and the run mode
- [File formats](https://github.com/igaurab/gpython/wiki/File-formats): scripts, `# %%`, marimo, `.ipynb`
- [Development](https://github.com/igaurab/gpython/wiki/Development): source layout, tests, releases
