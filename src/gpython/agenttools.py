"""The text of the agent tools that only read: the dependency graph in words, what changed in
the notebook between two moments, one cell's output by lines, and a debugger stop.

notebooktools.py imports this where a tool first needs it. Nothing here touches the app:
every function takes plain values (a Graph, snapshots, text, a payload) and returns text.
"""

from __future__ import annotations

from typing import NamedTuple

PAGE_LIMIT = 12000
LINE_LIMIT = 2000
MATCH_LIMIT = 40
CONTEXT_LINES = 1
SOURCE_LINES = 12
FRAME_LIMIT = 12
LOCALS_LIMIT = 40
REPR_LIMIT = 200


class CellText(NamedTuple):
    cid: str
    kind: str
    source: str


def snapshot(states) -> list[CellText]:
    """The notebook as it is now, to compare with a later one."""
    return [CellText(state.cid, state.kind, state.source) for state in states]


def _names(found) -> str:
    return ", ".join(sorted(found)) or "-"


def _cells(cids, labels: dict[str, str], order: list[str]) -> str:
    return ", ".join(labels[cid] for cid in order if cid in cids) or "-"


def graph_text(graph, labels: dict[str, str], wanted: list[str]) -> str:
    """For each wanted cell: the names it defines, uses and changes in place, the cells it needs
    and the cells that need it. `labels` maps a cell id to its header label (c3)."""
    lines = []
    for cid in wanted:
        if cid not in graph.defs:
            lines.append(f"{labels[cid]}: markdown, no code")
            continue
        uses = ", ".join(f"{name} ({labels[graph.owner[name]]})" if name in graph.owner else f"{name} (no cell defines it)" for name in sorted(graph.refs[cid])) or "-"
        parents, children = graph.parents[cid], graph.children[cid]
        above = graph.ancestors([cid]) - {cid} - parents
        below = graph.descendants([cid]) - {cid} - children
        lines.append(f"{labels[cid]}: defines {_names(graph.defs[cid])} | uses {uses} | mutates {_names(graph.mutates[cid])}")
        lines.append(f"  depends on: {_cells(parents, labels, graph.order)}" + (f"; through them: {_cells(above, labels, graph.order)}" if above else ""))
        lines.append(f"  used by: {_cells(children, labels, graph.order)}" + (f"; through them: {_cells(below, labels, graph.order)}" if below else ""))
        if cid in graph.errors:
            lines.append(f"  problem: {graph.errors[cid]}")
    return "\n".join(lines)


def _paired(removed: list[CellText], added: list[CellText]) -> tuple[list[CellText], list[CellText], dict[str, str]]:
    """A cell that was removed and put back (undo, then redo) has a new id: pair it with the
    removed cell of the same kind and text. Returns what is left, and old id -> new id."""
    same: dict[str, str] = {}
    left = list(added)
    for old in removed:
        twin = next((new for new in left if (new.kind, new.source) == (old.kind, old.source)), None)
        if twin is not None:
            left.remove(twin)
            same[old.cid] = twin.cid
    return [old for old in removed if old.cid not in same], left, same


def _moved(before: list[str], after: list[str], labels_before: dict[str, str], labels_after: dict[str, str]) -> str:
    """One line when the cells both moments have are in another order: the cell that moved furthest."""
    if before == after:
        return ""
    rank = {cid: n for n, cid in enumerate(before)}
    furthest = max(after, key=lambda cid: abs(rank[cid] - after.index(cid)))
    return f"moved: {labels_after[furthest]} (was {labels_before[furthest]})"


def _indented(source: str, limit: int = SOURCE_LINES) -> str:
    lines = source.splitlines() or [""]
    more = [f"    … {len(lines) - limit} more lines"] if len(lines) > limit else []
    return "\n".join([f"    {line}" for line in lines[:limit]] + more)


def _edits(old: CellText, now: CellText, label: str) -> list[str]:
    """What one cell that both moments have changed: its kind, and a unified diff of its text."""
    import difflib

    parts = []
    if now.kind != old.kind:
        parts.append(f"{label} is {now.kind} now (it was {old.kind})")
    if now.source != old.source:
        diff = difflib.unified_diff(old.source.splitlines(), now.source.splitlines(), f"{label} before", f"{label} now", lineterm="", n=2)
        parts.append(f"edited {label}:\n" + "\n".join(diff))
    return parts


def changes_text(before: list[CellText], after: list[CellText]) -> str:
    """What differs between two snapshots: cells added, removed, moved, of another kind, and a
    unified diff of each cell whose text changed. "" when nothing differs."""
    labels_before = {cell.cid: f"c{n}" for n, cell in enumerate(before, 1)}
    labels_after = {cell.cid: f"c{n}" for n, cell in enumerate(after, 1)}
    old, new = {cell.cid: cell for cell in before}, {cell.cid: cell for cell in after}
    removed, added, same = _paired([c for c in before if c.cid not in new], [c for c in after if c.cid not in old])
    same.update({cid: cid for cid in old if cid in new})
    parts = [f"added {labels_after[cell.cid]} [{cell.kind}]:\n{_indented(cell.source)}" for cell in added]
    parts += [f"removed a {cell.kind} cell (it was {labels_before[cell.cid]}):\n{_indented(cell.source)}" for cell in removed]
    kept = [cell for cell in before if cell.cid in same]
    for cell in kept:
        parts += _edits(cell, new[same[cell.cid]], labels_after[same[cell.cid]])
    kept_before = [same[cell.cid] for cell in kept]
    kept_after = [cell.cid for cell in after if cell.cid in set(kept_before)]
    was = {same[cell.cid]: labels_before[cell.cid] for cell in kept}
    if moved := _moved(kept_before, kept_after, was, labels_after):
        parts.append(moved)
    return "\n\n".join(parts)


def _cut(line: str) -> str:
    return line if len(line) <= LINE_LIMIT else f"{line[:LINE_LIMIT]} … {len(line) - LINE_LIMIT} more characters in this line"


def _numbered(lines: list[str], first: int) -> list[str]:
    return [f"{first + n}: {_cut(line)}" for n, line in enumerate(lines)]


def output_page(text: str, start: int, end: int | None) -> str:
    """Lines `start` to `end` (1-based, both included) of a cell's output with their numbers, as
    many as fit in PAGE_LIMIT characters, and how to get the next ones."""
    lines = text.splitlines()
    last = min(end if end is not None else len(lines), len(lines))
    shown: list[str] = []
    size = 0
    for line in _numbered(lines[start - 1 : last], start):
        if shown and size + len(line) > PAGE_LIMIT:
            break
        shown.append(line)
        size += len(line) + 1
    upto = start + len(shown) - 1
    head = f"lines {start}-{upto} of {len(lines)}"
    if upto < last:
        head += f" (the next page starts at start_line {upto + 1})"
    return "\n".join([head, *shown])


def output_search(text: str, wanted: str) -> str:
    """The output lines that contain `wanted` (case ignored), each with its number and the lines around it."""
    lines = text.splitlines()
    hits = [n for n, line in enumerate(lines) if wanted.lower() in line.lower()]
    if not hits:
        return f"No line of the {len(lines)} output lines contains {wanted!r}"
    parts = []
    shown_to = -1
    for n in hits[:MATCH_LIMIT]:
        low, high = max(n - CONTEXT_LINES, shown_to + 1), min(n + CONTEXT_LINES, len(lines) - 1)
        if low > shown_to + 1 and parts:
            parts.append("--")
        parts += _numbered(lines[low : high + 1], low + 1)
        shown_to = max(shown_to, high)
    head = f"{len(hits)} of {len(lines)} lines contain {wanted!r}"
    if len(hits) > MATCH_LIMIT:
        head += f"; the first {MATCH_LIMIT} are shown"
    return "\n".join([head, *parts])


def _short(value) -> str:
    text = str(value)
    return text if len(text) <= REPR_LIMIT else f"{text[:REPR_LIMIT]}…"


def _place(frame: dict, labels: dict[str, str]) -> str:
    cell = labels.get(frame.get("cell") or "")
    where = f"{cell} line {frame.get('line')}" if cell else f"{str(frame.get('file', '?')).rsplit('/', 1)[-1]}:{frame.get('line')}"
    return f"{where} in {frame.get('func') or '<module>'}"


def _line_of(frame: dict, sources: dict[str, str]) -> str:
    lines = sources.get(frame.get("cell") or "", "").splitlines()
    number = frame.get("line") or 0
    return lines[number - 1].strip() if 1 <= number <= len(lines) else ""


def frame_text(payload: dict, labels: dict[str, str], sources: dict[str, str]) -> str:
    """The frame a debugger stop shows: where it is, the line of the cell, and its local
    variables with their types and short values."""
    stack = payload.get("stack") or []
    frame = stack[payload.get("frame", -1)] if stack else payload.get("now") or {}
    lines = [_place(frame, labels)]
    if text := _line_of(frame, sources):
        lines.append(f"  > {text}")
    rows = payload.get("locals") or []
    for row in rows[:LOCALS_LIMIT]:
        info = f" [{row[3]}]" if len(row) > 3 and row[3] else ""
        lines.append(f"  {row[0]}: {row[1]}{info} = {_short(row[2])}")
    if len(rows) > LOCALS_LIMIT:
        lines.append(f"  … {len(rows) - LOCALS_LIMIT} more names")
    if not rows:
        lines.append("  no local variables")
    return "\n".join(lines)


def stop_text(payload: dict, labels: dict[str, str], sources: dict[str, str]) -> str:
    """A debugger stop in words: why it stopped, the frames from the outermost in, then the
    frame it shows with its locals. `sources` maps a cell id to the cell's text."""
    reason = "after the error" if payload.get("postmortem") else f"on {payload.get('event') or 'line'}"
    lines = [f"Paused {reason}" + (f": {payload['exception']}" if payload.get("exception") else "")]
    stack = payload.get("stack") or []
    if len(stack) > 1:
        shown = payload.get("frame", len(stack) - 1)
        lines.append("frames, the outermost first (* is the one shown):")
        lines += [f"  {'*' if n == shown else ' '} {_place(frame, labels)}" for n, frame in enumerate(stack)][-FRAME_LIMIT:]
    lines.append(frame_text(payload, labels, sources))
    if payload.get("output"):
        lines.append(f"debugger output:\n{_short(payload['output'])}")
    reply = payload.get("reply") or {}
    if reply.get("kind") == "error":
        lines.append(f"debugger: {reply.get('text', '')}")
    return "\n".join(lines)


OVERVIEW_LIMIT = 60000
HEAD_LINES = 3
SUMMARY_WIDTH = 160
FULL_OUTPUT_LIMIT = 4000


class CellView(NamedTuple):
    """One cell as notebook_overview shows it; `uses` pairs a name with the label of the cell that defines it ("" for none)."""

    number: int
    kind: str
    state: str
    seconds: float | None
    source: str
    output: str
    pictures: int
    defines: list[str]
    uses: list[tuple[str, str]]
    checkpoint: bool
    note: str = ""


def state_word(kind: str, status: str, ran: bool, stale: bool) -> str:
    """A cell's run state in the words of cells_read: ok, error, out of date, not run, running, queued."""
    if kind != "code":
        return "markdown"
    if status in ("idle", "ok", "stale") and stale and ran:
        return "out of date"
    if status == "idle" and not ran:
        return "not run"
    return status


def _clip_line(line: str, width: int = SUMMARY_WIDTH) -> str:
    return line if len(line) <= width else f"{line[:width]}…"


def output_summary(output: str, pictures: int, failed: bool) -> str:
    """One line for a cell's output: its first line (the last one for an error, where the
    exception is), how many more lines there are, and its pictures."""
    lines = [line for line in output.splitlines() if line.strip()]
    parts = []
    if lines:
        more = f" (+{len(lines) - 1} lines)" if len(lines) > 1 else ""
        parts.append(_clip_line(lines[-1] if failed else lines[0]) + more)
    if pictures:
        parts.append(_picture_word(pictures))
    return ", ".join(parts)


def _shown_source(source: str, sources: str) -> tuple[str, int]:
    """The source as asked for ("full", or "head": the first lines) and how many lines were left out."""
    lines = source.splitlines()
    if sources != "head" or len(lines) <= HEAD_LINES:
        return source, 0
    return "\n".join(lines[:HEAD_LINES]), len(lines) - HEAD_LINES


def _full_output(output: str) -> str:
    text = output.rstrip()
    if len(text) <= FULL_OUTPUT_LIMIT:
        return text
    head = FULL_OUTPUT_LIMIT // 3
    return f"{text[:head]}\n… {len(text) - FULL_OUTPUT_LIMIT} characters left out (cell_output reads them) …\n{text[-(FULL_OUTPUT_LIMIT - head):]}"


def _output_facts(cell: CellView, outputs: str) -> dict:
    """What a code cell showed, as asked for: nothing, one line, or the text and the number of pictures."""
    if outputs == "short":
        summary = output_summary(cell.output, cell.pictures, cell.state == "error")
        return {"output": summary} if summary else {}
    if outputs != "full":
        return {}
    facts: dict = {"output": _full_output(cell.output)} if cell.output.strip() else {}
    return {**facts, "pictures": cell.pictures} if cell.pictures else facts


def _code_facts(cell: CellView, outputs: str) -> dict:
    """The output, the names and the checkpoint mark of a code cell; a key with nothing to say is left out."""
    facts = _output_facts(cell, outputs)
    if cell.defines:
        facts["defines"] = cell.defines
    if cell.uses:
        facts["uses"] = dict(cell.uses)
    if cell.checkpoint:
        facts["checkpoint"] = True
    return facts


def _overview_entry(cell: CellView, sources: str, outputs: str) -> dict:
    """One cell as a JSON object."""
    source, hidden = _shown_source(cell.source, sources)
    code = cell.kind == "code"
    entry: dict = {"cell": cell.number, "kind": cell.kind}
    if code:
        entry["state"] = cell.state
    if code and cell.seconds is not None and cell.state in ("ok", "error"):
        entry["seconds"] = round(cell.seconds, 3)
    entry["source"] = source
    if hidden:
        entry["more_lines"] = hidden
    if cell.note:
        entry["note"] = cell.note
    return {**entry, **_code_facts(cell, outputs)} if code else entry


def _picture_word(count: int) -> str:
    return "picture" if count == 1 else f"{count} pictures"


def _head_line(cell: CellView, entry: dict) -> str:
    """c3 code ok 0.01s checkpoint | defines a | uses b (c1)"""
    words = [f"c{cell.number}", cell.kind]
    if cell.kind == "code":
        words += [cell.state, *([f"{cell.seconds:.2f}s"] if "seconds" in entry else []), *(["checkpoint"] if cell.checkpoint else [])]
    line = " ".join(words)
    if cell.defines:
        line += " | defines " + ", ".join(cell.defines)
    if cell.uses:
        line += " | uses " + ", ".join(f"{name} ({owner})" if owner else f"{name} (no cell defines it)" for name, owner in cell.uses)
    return line


def _overview_block(cell: CellView, sources: str, outputs: str) -> str:
    """One cell as text: a head line, the source indented by two, the output after `>`."""
    entry = _overview_entry(cell, sources, outputs)
    parts = [_head_line(cell, entry)] + [f"  {text}" for text in entry["source"].splitlines()]
    if "more_lines" in entry:
        parts.append(f"  … +{entry['more_lines']} lines")
    if cell.note:
        parts.append(f"  -- note from the user: {cell.note}")
    shown = entry.get("output", "").splitlines()
    if shown:
        parts += [f"  > {shown[0]}"] + [f"    {text}" for text in shown[1:]]
    if "pictures" in entry:
        parts.append(f"  > {_picture_word(cell.pictures)}")
    return "\n".join(parts)


def _spans(numbers: list[int]) -> str:
    """Cell numbers as cells_read takes them: [4, 5, 6, 9] is "4-6,9"."""
    spans: list[list[int]] = []
    for number in numbers:
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ",".join(str(low) if low == high else f"{low}-{high}" for low, high in spans)


def _counts(cells: list[CellView]) -> str:
    states: dict[str, int] = {}
    for cell in cells:
        states[cell.state] = states.get(cell.state, 0) + 1
    return ", ".join(f"{count} {word}" for word, count in states.items())


def overview(name: str, total: int, cells: list[CellView], sources: str = "full", outputs: str = "short", form: str = "text", limit: int = OVERVIEW_LIMIT) -> str:
    """The notebook in one answer, built to cost few tokens: per cell its number, kind, state,
    run time, source, a one-line output, what it defines and uses, a checkpoint mark. Cells
    that do not fit in `limit` characters are named with how to ask for them."""
    import json

    as_json = form == "json"
    shown: list = []
    size = 0
    left: list[int] = []
    for cell in cells:
        piece = _overview_entry(cell, sources, outputs) if as_json else _overview_block(cell, sources, outputs)
        cost = len(json.dumps(piece, ensure_ascii=False)) if as_json else len(piece) + 1
        if left or (shown and size + cost > limit):
            left.append(cell.number)
            continue
        shown.append(piece)
        size += cost
    more = f'not shown, the answer was full: cells {_spans(left)}. Ask again with `cells` "{_spans(left)}", or with `sources` "head"' if left else ""
    if as_json:
        answer: dict = {"notebook": name, "cells_in_notebook": total, "cells": shown}
        if more:
            answer["more"] = more
        return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
    head = f"{name}: {total} cells" + (f" ({_counts(cells)})" if cells else "")
    return "\n".join([head, *shown, *([more] if more else [])])
