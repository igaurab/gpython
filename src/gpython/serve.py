"""`gpython serve FILE ...`: gpython with no window, for agents.

The whole app runs as it does in a terminal (the same panes, kernel, undo timeline and
notebook tools), only nothing is drawn and no key is read: Textual's headless mode. The agent
link (agentlink.py) is opened as soon as the notebook is loaded, so `gpython mcp` finds it
the way it finds a window with `:agent link`. One process serves the files it was started
with; an agent that wants another notebook starts another one.

Nothing is saved when it ends: an agent saves with its notebook_save tool. It ends on ctrl+c
or SIGTERM. `--child` is for `gpython mcp FILE`, which starts this program: the link's
address (with its secret) is printed as one JSON line, and the program ends when its
standard input closes, which is when the program that started it is gone.

No human sees a notification here, so what the agents did is in the experiment log
(explog.py). `--permission read|edit|full` and `--no-destructive` limit them (permissions.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading

USAGE = "usage: gpython serve [--permission read|edit|full] [--no-destructive] [--theme NAME] [uv flags] FILE ..."


def _say(line: str, stream) -> None:
    try:
        stream.write(line + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass


def _end_with_parent(app) -> None:
    """End the app when standard input closes: the program that started this one is gone."""

    def wait() -> None:
        try:
            while sys.__stdin__.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        try:
            app.call_from_thread(app.exit)
        except Exception:
            os._exit(0)

    threading.Thread(target=wait, daemon=True).start()


async def _open(app, child: bool) -> None:
    """Once the notebook is loaded: open the link, say where it is, and end on a signal."""
    import signal

    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM"):
        try:
            loop.add_signal_handler(getattr(signal, name), app.exit)
        except (NotImplementedError, AttributeError, ValueError, RuntimeError):
            pass
    await app.loaded.wait()
    link = await app.agent_link()
    if child:
        _say(json.dumps({"address": link.address, "pid": os.getpid()}), sys.__stdout__)
        _end_with_parent(app)
        return
    names = ", ".join(str(pane.path) for pane in app.workspace.notebooks() if pane.path is not None)
    _say(f"gpython: serving {names} with no window (port {link.port}). ctrl+c ends it; nothing is saved on the way out", sys.__stderr__)
    _say("gpython: an agent started in this folder reaches it with:  claude mcp add gpython -- gpython mcp", sys.__stderr__)


def main(arguments: list[str]) -> int:
    from . import parse_args

    from . import permissions, review

    review.no_window = True
    child = "--child" in arguments
    try:
        arguments, limits = permissions.flags(arguments)
    except ValueError as error:
        print(f"gpython: {error}\n{USAGE}", file=sys.stderr)
        return 2
    permissions.launch_mode = limits.get("permission")
    permissions.launch_destructive = limits.get("destructive")
    opts = parse_args([argument for argument in arguments if argument != "--child"])
    if not opts["paths"]:
        print(f"gpython: serve needs a notebook file\n{USAGE}", file=sys.stderr)
        return 2
    for path in opts["paths"]:
        if path.is_dir():
            print(f"gpython: serve takes notebook files, and {path} is a folder", file=sys.stderr)
            return 2
    from . import envs, prespawn

    envs.launch_args = tuple(opts["uv"])
    prespawn.start(opts["path"])
    from .app import GPython

    app = GPython(opts["path"], paths=opts["paths"][1:] or None)
    app.after_first_frame(lambda: app.run_worker(_open(app, child), group="serve", exit_on_error=False))
    app.run(headless=True)
    return 0
