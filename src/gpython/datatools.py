"""The `dataframe` and `memory` tools: ask the kernel, and put its answer in words.

The work is done inside the kernel by datakernel.py, whose text travels with each request
(as checkpoints.py sends its helper), so a kernel in an environment without gpython answers
too and nothing runs at kernel start-up. This module is imported by notebooktools.py at the
first call of one of the two tools.
"""

from __future__ import annotations

import json
from pathlib import Path

LARGE = 100_000
CELL_VARIABLES = 3
CELL_LIMIT = 15

RUNNER = (
    "_gp_data = {{}}\n"
    "exec(compile({source!r}, '<gpython data tools>', 'exec'), _gp_data)\n"
    "try:\n"
    "    print(_gp_data['answer'](globals(), {request!r}))\n"
    "finally:\n"
    "    del _gp_data\n"
)


class DataError(Exception):
    """The kernel could not answer, or refused; the message says what to do instead."""


def kernel_source() -> str:
    return Path(__file__).with_name("datakernel.py").read_text(encoding="utf-8")


async def ask(pane, request: dict) -> dict:
    """Run one request in the notebook's kernel and read the line of JSON it prints."""
    if pane._run_lock.locked():
        raise DataError("Cells are running, so the kernel cannot answer now. Wait for the run (run_wait) or interrupt it with the kernel tool, then ask again")
    printed: list[str] = []

    def collect(kind: str, content: dict) -> None:
        if kind == "stream" and content.get("name") == "stdout":
            printed.append(content.get("text", ""))
        elif kind == "error":
            printed.append(json.dumps({"error": f"{content.get('ename')}: {content.get('evalue')}"}) + "\n")

    code = RUNNER.format(source=kernel_source(), request=json.dumps(request))
    async with pane._run_lock:
        await pane.kernel.execute(code, collect, store_history=False)
    for line in reversed("".join(printed).splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                break
    raise DataError("The kernel did not answer. Check it with the kernel tool, or restart it")


async def dataframe(pane, name: str, action: str, options: dict) -> str:
    answer = await ask(pane, {"tool": "dataframe", "name": name, "action": action, "options": options})
    if "error" in answer:
        raise DataError(answer["error"])
    return answer["text"]


def size_text(size: int) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return ""


def _variable_line(row: list, owner: str) -> str:
    name, kind, shape, size, whole = row
    floor = "" if whole else " or more"
    return f"  {name}: {kind}{f' [{shape}]' if shape else ''} {size_text(size)}{floor}{f'  ({owner})' if owner else ''}"


def memory_text(answer: dict, owners: dict[str, str], cells: list[tuple[str, float | None, list[str]]]) -> str:
    """The kernel's answer in words. `owners` maps a variable to its cell's label; `cells` are
    (label, seconds of the last run, names it defines) for the code cells."""
    rows = answer.get("variables") or []
    sizes = {row[0]: row[3] for row in rows}
    lines = []
    if answer.get("rss") is not None:
        when = "now" if answer.get("rss_kind") == "now" else "at its peak"
        lines.append(f"kernel process: {size_text(answer['rss'])} in memory {when} (pid {answer.get('pid')})")
    if not rows:
        lines.append("No variables yet: run a cell first")
    else:
        lines.append(f"variables: {answer.get('count', len(rows))}, {size_text(answer.get('total', 0))} together; the largest first:")
        lines += [_variable_line(row, owners.get(row[0], "")) for row in rows]
        if answer.get("count", 0) > len(rows):
            lines.append(f"  … {answer['count'] - len(rows)} smaller ones not shown")
    timed = sorted((cell for cell in cells if cell[1] is not None), key=lambda cell: -cell[1])
    if timed:
        lines.append("cells by the time of their last run, the slowest first:")
        for label, seconds, names in timed[:CELL_LIMIT]:
            large = sorted((name for name in names if sizes.get(name, 0) >= LARGE), key=lambda name: -sizes[name])[:CELL_VARIABLES]
            holds = f"  defines {', '.join(f'{name} {size_text(sizes[name])}' for name in large)}" if large else ""
            lines.append(f"  {label}: {seconds:.2f}s{holds}")
        if len(timed) > CELL_LIMIT:
            lines.append(f"  … {len(timed) - CELL_LIMIT} faster cells not shown")
    return "\n".join(lines)


async def memory(pane) -> str:
    """Which variables are large and which cell is slow, for the notebook of `pane`."""
    graph = pane.graph()
    labels = {state.cid: state.label for state in pane.states}
    names = sorted(set(pane._var_rows) | set(graph.owner))
    answer = await ask(pane, {"tool": "memory", "names": names})
    if "error" in answer:
        raise DataError(f"The kernel could not measure its memory: {answer['error']}")
    owners = {name: labels[cid] for name, cid in graph.owner.items() if cid in labels}
    cells = [(state.label, state.duration, sorted(graph.defs.get(state.cid, ()))) for state in pane.states if state.kind == "code"]
    return memory_text(answer, owners, cells)
