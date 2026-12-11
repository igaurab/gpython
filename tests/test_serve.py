"""gpython with no window (serve.py): `gpython serve FILE`, and `gpython mcp FILE` which starts it."""

import json
import os
import subprocess
import sys
import time

import pytest

from gpython import agentlink

RUN = "import sys; sys.argv = ['gpython', *sys.argv[1:]]; from gpython import main; main()"


def call(server, number: int, name: str, arguments: dict) -> dict:
    request = {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    server.stdin.write(json.dumps(request) + "\n")
    server.stdin.flush()
    return json.loads(server.stdout.readline())["result"]


def text_of(answer: dict) -> str:
    return "\n".join(block["text"] for block in answer["content"] if block["type"] == "text")


def gone(pid: int) -> bool:
    import psutil

    return not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


def test_mcp_with_a_file_opens_the_notebook_without_a_window_and_ends_it(tmp_path):
    file = tmp_path / "work.py"
    file.write_text("x = 21\nprint('hello', x * 2)\n", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-c", RUN, "mcp", str(file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=tmp_path)
    try:
        assert "work.py: 1 cells" in text_of(call(server, 1, "notebooks", {}))
        ran = call(server, 2, "cells_run", {"cells": "all"})
        assert not ran["isError"] and "hello 42" in text_of(ran)
        added = call(server, 3, "cell_insert", {"source": "y = x + 1\ny", "run": True})
        assert "22" in text_of(added)
        assert "Saved" in text_of(call(server, 4, "notebook_save", {}))
        assert "y = x + 1" in file.read_text(encoding="utf-8")
        links = agentlink.live_links()
        assert len(links) == 1 and links[0]["files"] == [str(file.resolve())]
        assert agentlink.find_address(tmp_path, file) == links[0]["address"]
        assert agentlink.find_address(tmp_path, tmp_path / "other.py") is None
        notebook_pid = links[0]["pid"]
    finally:
        server.stdin.close()
        server.wait(20)
    for _ in range(100):
        if gone(notebook_pid):
            break
        time.sleep(0.1)
    assert gone(notebook_pid)


@pytest.mark.skipif(os.name == "nt", reason="no SIGTERM handler on Windows")
def test_serve_opens_the_link_and_ends_on_a_signal(tmp_path):
    import signal

    file = tmp_path / "served.py"
    file.write_text("n = 1\n", encoding="utf-8")
    served = subprocess.Popen([sys.executable, "-c", RUN, "serve", str(file)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=tmp_path)
    try:
        said = served.stderr.readline()
        assert "serving" in said and "served.py" in said and "no window" in said
        links = agentlink.live_links()
        assert [entry["pid"] for entry in links] == [served.pid]
        assert links[0]["address"] not in said
    finally:
        served.send_signal(signal.SIGTERM)
        served.wait(20)
    assert agentlink.live_links() == []


def test_serve_needs_a_file(tmp_path):
    done = subprocess.run([sys.executable, "-c", RUN, "serve"], capture_output=True, text=True, timeout=30)
    assert done.returncode == 2 and "needs a notebook file" in done.stderr
    done = subprocess.run([sys.executable, "-c", RUN, "serve", str(tmp_path)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 2 and "is a folder" in done.stderr
