"""The text of the agent tools that only read: the dependency graph in words, what changed in
the notebook between two moments, and one cell's output by lines.

notebooktools.py imports this where a tool first needs it. Nothing here touches the app:
every function takes plain values (a Graph, snapshots, text) and returns text.
"""

from __future__ import annotations

from typing import NamedTuple

PAGE_LIMIT = 12000
LINE_LIMIT = 2000
MATCH_LIMIT = 40
CONTEXT_LINES = 1
SOURCE_LINES = 12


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
