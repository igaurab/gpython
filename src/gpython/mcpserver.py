"""`gpython mcp`: the notebook tools as a Model Context Protocol server on stdin and stdout.

A coding agent (Claude Code, Codex, OpenCode, pi, Gemini) starts this program and sees the
tools of notebooktools.py. Each call is passed to the gpython the user has open, over the
local connection of agentlink.py, and the answer is passed back. gpython starts it for the
agent in its own agent panel; an agent in another terminal can use it too:

    claude mcp add gpython -- gpython mcp
    codex mcp add gpython -- gpython mcp

With a file, `gpython mcp FILE`, no window is needed: when no gpython has that notebook open,
this program starts one without a window (`gpython serve`, serve.py) and uses it, so an agent
can work on a notebook with no human at all:

    claude mcp add notebook -- gpython mcp analysis.ipynb

`--permission read|edit|full` and `--no-destructive` limit what this agent may do
(permissions.py): they go with the connection's first line, and to the gpython started here.
The agent's name (`clientInfo.name` of `initialize`) goes there too, for the experiment log.

The program is small on purpose: no textual, no kernel, plain blocking sockets, one thread
per tool call so that a long run does not hold up the next call.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
from pathlib import Path

from . import agentlink
from .notebooktools import INSTRUCTIONS, SPECS

PROTOCOL_VERSION = "2025-06-18"
METHOD_NOT_FOUND = -32601
START_TIMEOUT = 90
NOT_OPEN = (
    "gpython is not open, or its agent link is off. Open the notebook with gpython and type :agent link "
    "(or open the agent panel with :agent), then call the tool again."
)


class Link:
    """The connection to the running gpython. It is opened on the first tool call and again
    after it was lost, so the agent can be started before gpython is."""

    def __init__(self, file: Path | None = None, limits: dict | None = None) -> None:
        self.file = file
        self.limits = dict(limits or {})
        self.client = ""
        self._notebook = None
        self._socket: socket.socket | None = None
        self._reader = None
        self._lock = threading.Lock()
        self._waiting: dict[int, dict] = {}
        self._next_id = 0

    def _connect(self) -> None:
        address = agentlink.find_address(Path.cwd(), self.file)
        if address is None and self.file is not None:
            address = self._start_notebook()
        if address is None:
            raise ConnectionError(NOT_OPEN)
        port, _, token = address.partition(":")
        self._socket = socket.create_connection(("127.0.0.1", int(port)), timeout=5)
        self._socket.settimeout(None)
        hello = {"token": token, **self.limits, **({"client": self.client} if self.client else {})}
        self._socket.sendall(json.dumps(hello).encode() + b"\n")
        self._reader = self._socket.makefile("rb")
        threading.Thread(target=self._read, args=(self._reader, self._socket), daemon=True).start()

    def _start_notebook(self) -> str | None:
        """Start a gpython with no window on the file (serve.py) and wait for its link's address.
        It ends when this program does: its standard input is a pipe that closes with us."""
        import subprocess

        if self._notebook is not None:
            self._notebook.kill()
        code = "import sys; sys.argv = ['gpython', 'serve', '--child', *sys.argv[1:]]; from gpython import main; main()"
        self._notebook = subprocess.Popen(
            [sys.executable, "-c", code, *self._limit_flags(), str(self.file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        found: list[bytes] = []
        waiter = threading.Thread(target=lambda: found.append(self._notebook.stdout.readline()), daemon=True)
        waiter.start()
        waiter.join(START_TIMEOUT)
        try:
            return json.loads(found[0])["address"] if found else None
        except (ValueError, KeyError, TypeError):
            return None

    def _limit_flags(self) -> list[str]:
        """This program's `--permission` and `--no-destructive`, for the gpython it starts."""
        mode = self.limits.get("permission")
        return ([f"--permission={mode}"] if mode else []) + (["--no-destructive"] if self.limits.get("destructive") is False else [])

    def _read(self, reader, connection: socket.socket) -> None:
        try:
            for line in reader:
                answer = json.loads(line)
                slot = self._waiting.pop(answer.get("id"), None)
                if slot is not None:
                    slot["result"] = answer.get("result")
                    slot["done"].set()
        except (OSError, ValueError):
            pass
        with self._lock:
            if self._socket is connection:
                self._socket = None
            waiting, self._waiting = self._waiting, {}
        for slot in waiting.values():
            slot["done"].set()

    def call(self, tool: str, arguments: dict) -> dict:
        slot = {"done": threading.Event(), "result": None}
        try:
            with self._lock:
                if self._socket is None:
                    self._connect()
                self._next_id += 1
                self._waiting[self._next_id] = slot
                self._socket.sendall(json.dumps({"id": self._next_id, "tool": tool, "arguments": arguments}).encode() + b"\n")
        except (OSError, ValueError):
            self._socket = None
            return refusal(NOT_OPEN if self.file is None else f"gpython could not open {self.file} without a window. Run `gpython serve {self.file}` in a terminal to see why")
        slot["done"].wait()
        return slot["result"] or refusal("gpython closed before it answered. " + NOT_OPEN)


def refusal(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


class Server:
    def __init__(self, out=None, file: Path | None = None, limits: dict | None = None) -> None:
        self.link = Link(file, limits)
        self.out = out or sys.stdout
        self._write_lock = threading.Lock()

    def send(self, message: dict) -> None:
        with self._write_lock:
            self.out.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.out.flush()

    def handle(self, message: dict) -> None:
        method, request_id = message.get("method"), message.get("id")
        if method is None or request_id is None:
            return
        params = message.get("params") or {}
        if method == "initialize":
            info = params.get("clientInfo")
            self.link.client = str(info.get("name") or "") if isinstance(info, dict) else ""
            self.reply(request_id, {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "gpython", "title": "gpython notebook", "version": "1"},
                "instructions": INSTRUCTIONS,
            })
        elif method == "ping":
            self.reply(request_id, {})
        elif method == "tools/list":
            self.reply(request_id, {"tools": SPECS})
        elif method == "tools/call":
            threading.Thread(target=self._call, args=(request_id, params), daemon=True).start()
        else:
            self.send({"jsonrpc": "2.0", "id": request_id, "error": {"code": METHOD_NOT_FOUND, "message": f"Method not found: {method}"}})

    def reply(self, request_id, result: dict) -> None:
        self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _call(self, request_id, params: dict) -> None:
        self.reply(request_id, self.link.call(str(params.get("name")), params.get("arguments") or {}))

    def serve(self, lines) -> None:
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict):
                self.handle(message)


def main(arguments: list[str] | None = None) -> None:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    from . import permissions

    try:
        arguments, limits = permissions.flags(list(arguments or []))
    except ValueError as error:
        sys.exit(f"gpython: {error}")
    file = Path(arguments[0]) if arguments else None
    Server(file=file, limits=limits).serve(sys.stdin)
