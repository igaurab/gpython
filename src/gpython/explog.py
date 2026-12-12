"""The experiment log: what agents did to a notebook, kept so the user can look at it afterwards.

A cell keeps only the output of its last run. An agent that runs one cell five times with five
ideas leaves one result, a python_eval leaves nothing, and nothing says who did what. This
module writes one entry for each tool call that runs or changes something: the time, the
agent's name, the tool and its arguments, and for each cell the call touched its label and id,
its source at that moment, and for a run the status, the run time, the output text and the
pictures. An edit keeps the source before and after. A call the permission mode refused
(permissions.py) is an entry too, so the log is also the audit log.

`guarded` is the one place every tool call goes through (NotebookTools.call): it asks
permissions.py, looks at the cells before and after the tool ran, and appends the entry in a
thread. Nothing here may make a tool call fail.

The entries are JSON lines in ~/.gpython/experiments/<notebook path>/log.jsonl (GPYTHON_HOME
moves ~/.gpython), readable by the user only; pictures are PNG files beside it, named
<entry id>-<n>.png. An untitled notebook keeps its entries in memory, without pictures, and
they are written out when the notebook gets a name. An entry is at most ENTRY_CAP bytes; a
notebook's folder at most TOTAL_CAP; entries and pictures older than KEEP_DAYS are removed,
at most once a day, at the first entry a gpython writes. Cell ids are new in every gpython, so
an entry also holds a `session`: a cell's history is found by id within a session and by its
label across sessions.

`:experiments` (expview.py) shows the log; the `experiments` tool lets an agent read it and
leave a note. `[agent] log = "off"` in the config turns the log off.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import NamedTuple

from .notebooktools import IMAGES_PER_ANSWER, ToolError, clipped, image_block, plain, text_block

LOG = "log.jsonl"
OUTPUT_CAP = 20_000
SOURCE_CAP = 20_000
ERROR_ANSWER_CAP = 2000
ARGUMENT_CAP = 200
ENTRY_CAP = 200_000
SHRINK_STEPS = (4000, 1000, 200)
IMAGES_PER_ENTRY = 8
IMAGE_CAP = 2 * 1024 * 1024
TOTAL_CAP = 50 * 1024 * 1024
TRIM_TO = 0.8
KEEP_DAYS = 30
PRUNE_EVERY_SECONDS = 24 * 3600
LIST_DEFAULT = 20
LIST_LIMIT = 200
NAME_LIMIT = 40
UNKNOWN = "agent"
RUN_TOOLS = ("cells_run", "cell_insert", "input_reply", "debug")
QUIET = {("debug", action) for action in ("postmortem", "next", "step", "out", "continue", "stop")}
MARKS = {"ok": "✓", "error": "✗", "refused": "⊘", "running": "…", "note": "✎"}
SESSION = secrets.token_hex(4)

who_calls: contextvars.ContextVar[str] = contextvars.ContextVar("gpython_agent_name", default=UNKNOWN)
_files = threading.Lock()
_logs = None


class Seen(NamedTuple):
    """One cell as it was before the tool ran."""

    label: str
    kind: str
    source: str
    count: int
    status: str


def root() -> Path:
    from . import sidecar

    return sidecar.home() / "experiments"


def folder_of(path: Path) -> Path:
    from . import sidecar

    return root() / sidecar._path_name(path)


def read(folder: Path) -> list[dict]:
    """The entries stored in `folder`, oldest first. A line that is not an entry is skipped. Never raises."""
    found = []
    try:
        with open(folder / LOG, encoding="utf-8") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("id"), int):
                    found.append(entry)
    except OSError:
        pass
    return found


def _private(target: Path, flags: int) -> int:
    return os.open(target, flags, 0o600)


def _folder_size(folder: Path) -> int:
    total = 0
    for file in _entries(folder):
        try:
            total += file.stat().st_size
        except OSError:
            pass
    return total


def _entries(folder: Path) -> list[Path]:
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def _rewrite(folder: Path, entries: list[dict]) -> None:
    from .config import write_atomically

    target = folder / LOG
    write_atomically(target, "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries))
    os.chmod(target, 0o600)


def trim(folder: Path, now: float | None = None, cap: int = TOTAL_CAP) -> int:
    """Drop the entries older than KEEP_DAYS, then the oldest ones until the folder is under
    `cap`, and the pictures no kept entry names. Returns how many entries went. Never raises."""
    now = time.time() if now is None else now
    cutoff = now - KEEP_DAYS * 24 * 3600
    entries = read(folder)
    kept = [entry for entry in entries if float(entry.get("time") or 0) >= cutoff]
    try:
        sizes = {file.name: file.stat().st_size for file in _entries(folder) if file.suffix == ".png"}
        weight = [len(json.dumps(entry, ensure_ascii=False).encode()) + sum(sizes.get(name, 0) for name in pictures_of(entry)) for entry in kept]
        total, first = sum(weight), 0
        if total > cap:
            while first < len(kept) and total > cap * TRIM_TO:
                total -= weight[first]
                first += 1
        kept = kept[first:]
        named = {name for entry in kept for name in pictures_of(entry)}
        for name in sizes:
            if name not in named:
                (folder / name).unlink(missing_ok=True)
        if len(kept) != len(entries):
            if kept:
                _rewrite(folder, kept)
            else:
                (folder / LOG).unlink(missing_ok=True)
    except OSError:
        pass
    return len(entries) - len(kept)


def prune(now: float | None = None) -> int:
    """Trim every notebook's log; at most once a day (as sidecar.prune does). Returns how many
    entries went. Never raises."""
    base = root()
    stamp = base / ".pruned"
    now = time.time() if now is None else now
    try:
        if stamp.exists() and now - stamp.stat().st_mtime < PRUNE_EVERY_SECONDS:
            return 0
        base.mkdir(parents=True, exist_ok=True)
        stamp.touch()
        os.utime(stamp, (now, now))
    except OSError:
        return 0
    removed = 0
    for folder in [entry for entry in _entries(base) if entry.is_dir()]:
        removed += trim(folder, now)
        try:
            folder.rmdir()
        except OSError:
            pass
    return removed


def pictures_of(entry: dict) -> list[str]:
    return [name for cell in entry.get("cells") or [] for name in cell.get("images") or []]


class Log:
    """The log of one notebook: a folder on disk, or a list in memory while it has no name."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.folder = folder_of(path) if path is not None else None
        self.memory: list[dict] = []
        self._last: int | None = None
        self._size: int | None = None

    def entries(self) -> list[dict]:
        return read(self.folder) if self.folder is not None else list(self.memory)

    def find(self, number) -> dict | None:
        return next((entry for entry in self.entries() if entry["id"] == number), None)

    def picture(self, name: str) -> bytes | None:
        if self.folder is None or Path(name).name != name:
            return None
        try:
            return (self.folder / name).read_bytes()
        except OSError:
            return None

    def append(self, entry: dict, pictures: list[tuple[int, bytes]] | None = None) -> dict:
        """Give the entry its id and keep it; `pictures` are (index of the cell in the entry, PNG).
        Blocking: call it in a thread."""
        with _files:
            if self.folder is None:
                return self._remember(entry, pictures or [])
            prune()
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self._last is None:
                self._last = max((old["id"] for old in read(self.folder)), default=0)
                self._size = _folder_size(self.folder)
            self._last += 1
            entry["id"] = self._last
            written = self._write_pictures(entry, pictures or [])
            line = (json.dumps(fitted(entry), ensure_ascii=False) + "\n").encode("utf-8", "replace")
            with open(self.folder / LOG, "ab", opener=_private) as out:
                out.write(line)
            self._size += written + len(line)
            if self._size > TOTAL_CAP:
                trim(self.folder)
                self._size = _folder_size(self.folder)
            return entry

    def _remember(self, entry: dict, pictures: list[tuple[int, bytes]]) -> dict:
        entry["id"] = len(self.memory) + 1
        if pictures:
            entry["pictures_not_kept"] = len(pictures)
        self.memory.append(fitted(entry))
        return entry

    def _write_pictures(self, entry: dict, pictures: list[tuple[int, bytes]]) -> int:
        written = 0
        for number, (cell, png) in enumerate(pictures, 1):
            name = f"{entry['id']}-{number}.png"
            try:
                with open(self.folder / name, "wb", opener=_private) as out:
                    out.write(png)
            except OSError:
                continue
            entry["cells"][cell].setdefault("images", []).append(name)
            written += len(png)
        return written

    def clear(self) -> int:
        """Remove every entry and picture. Returns how many entries went."""
        with _files:
            count = len(self.entries())
            self.memory.clear()
            self._last, self._size = 0, 0
            if self.folder is not None:
                for file in _entries(self.folder):
                    if file.name == LOG or file.suffix == ".png":
                        try:
                            file.unlink()
                        except OSError:
                            pass
            return count

    def moved_to(self, path: Path) -> Log:
        """The log of the same notebook under its new name; what was in memory is written there."""
        other = Log(path)
        for entry in self.memory:
            other.append(entry)
        return other


def log_of(pane) -> Log:
    """The log of the pane's notebook; a new one when the notebook was saved under another name."""
    global _logs
    if _logs is None:
        import weakref

        _logs = weakref.WeakKeyDictionary()
    log = _logs.get(pane.buffer)
    if log is None:
        log = _logs[pane.buffer] = Log(pane.path)
    elif log.path != pane.path:
        log = _logs[pane.buffer] = log.moved_to(pane.path) if log.folder is None else Log(pane.path)
    return log


def _shrunk(entry: dict, limit: int) -> dict:
    small = dict(entry)
    for key in ("answer", "code", "text"):
        if isinstance(small.get(key), str):
            small[key] = clipped(small[key], limit)
    small["cells"] = [
        {key: clipped(value, limit) if key in ("source", "before", "output") and isinstance(value, str) else value for key, value in cell.items()}
        for cell in entry.get("cells") or []
    ]
    return small


def _bytes(entry: dict) -> int:
    return len(json.dumps(entry, ensure_ascii=False).encode("utf-8", "replace"))


def fitted(entry: dict) -> dict:
    """The entry as it is kept: under ENTRY_CAP bytes. Long texts lose their middle first, then
    the last cells are left out and counted."""
    if _bytes(entry) <= ENTRY_CAP:
        return entry
    small = entry
    for limit in SHRINK_STEPS:
        small = _shrunk(entry, limit)
        if _bytes(small) <= ENTRY_CAP:
            return small
    cells = small.get("cells") or []
    while cells and _bytes(small) > ENTRY_CAP:
        cells = cells[: len(cells) // 2]
        small = {**small, "cells": cells, "cells_left_out": len(entry["cells"]) - len(cells)}
    return small


def _short(text: str, limit: int) -> str:
    """`text` without colour codes and clipped; a very long text is cut before the codes are taken out."""
    if len(text) > limit * 4:
        text = clipped(text, limit * 4)
    return clipped(plain(text).rstrip(), limit)


def logged(name: str, arguments: dict) -> bool:
    """Whether a call is written down: the ones that run or change something, not the reads."""
    from . import permissions

    return permissions.needed(name, arguments) != "read" and (name, permissions.variant(name, arguments)) not in QUIET


def _arguments(name: str, arguments: dict, secret: bool) -> dict:
    kept = {}
    for key, value in arguments.items():
        if name == "python_eval" and key == "code":
            continue
        if name == "input_reply" and key == "text" and secret:
            value = "(a password, not kept)"
        kept[str(key)] = clipped(value, ARGUMENT_CAP) if isinstance(value, str) else value if isinstance(value, (int, float, bool)) or value is None else clipped(str(value), ARGUMENT_CAP)
    return kept


def _look(tools, arguments: dict):
    """The pane a call is for and its cells as they are now, or None when the call names no notebook that is open."""
    try:
        pane = tools._pane(arguments)
        asking = tools._asking(pane)
    except Exception:
        return None
    seen = {state.cid: Seen(state.label, state.kind, state.source, state.exec_count, state.status) for state in pane.states}
    return pane, seen, bool(asking is not None and asking.password)


def _ran(name: str, state, old: Seen | None) -> bool:
    if name not in RUN_TOOLS or state.kind != "code":
        return False
    if state.exec_count != (old.count if old is not None else 0):
        return True
    return old is not None and old.status == "running" and state.status != "running"


def _cell_records(name: str, pane, seen: dict[str, Seen]) -> tuple[list[dict], list[tuple[int, bytes]]]:
    """What the call did to each cell it touched, and the pictures of the cells that ran."""
    records: list[dict] = []
    pictures: list[tuple[int, bytes]] = []
    here = set()
    for state in pane.states:
        here.add(state.cid)
        old = seen.get(state.cid)
        ran = _ran(name, state, old)
        source = state.source
        if not ran and old is not None and old.source == source:
            continue
        record = {"cell": state.label, "id": state.cid, "kind": state.kind, "source": clipped(source, SOURCE_CAP)}
        if old is None:
            record["added"] = True
        elif old.source != source:
            record["before"] = clipped(old.source, SOURCE_CAP)
        if ran:
            running = state.status in ("running", "queued")
            record["status"] = "running" if running else state.run_status
            if not running and state.duration is not None:
                record["seconds"] = round(state.duration, 3)
            record["output"] = _short(state.output_text, OUTPUT_CAP)
            for png in state.images:
                if len(pictures) < IMAGES_PER_ENTRY and len(png) <= IMAGE_CAP:
                    pictures.append((len(records), png))
                else:
                    record["pictures_not_kept"] = record.get("pictures_not_kept", 0) + 1
        records.append(record)
    for cid, old in seen.items():
        if cid not in here:
            records.append({"cell": old.label, "id": cid, "kind": old.kind, "source": clipped(old.source, SOURCE_CAP), "removed": True})
    return records, pictures


def _answer_text(result: dict) -> str:
    return "\n".join(block.get("text", "") for block in result.get("content") or [] if block.get("type") == "text")


def _entry(who: str, name: str, arguments: dict, secret: bool = False) -> dict:
    return {"id": 0, "time": round(time.time(), 3), "session": SESSION, "who": who, "tool": name, "args": _arguments(name, arguments, secret)}


def _finished(entry: dict, name: str, arguments: dict, result: dict, records: list[dict], seconds: float) -> dict:
    failed = bool(result.get("isError")) or any(record.get("status") == "error" for record in records)
    waiting = any(record.get("status") == "running" for record in records)
    entry.update(status="error" if failed else "running" if waiting else "ok", seconds=round(seconds, 3), cells=records)
    if name == "python_eval":
        entry["code"] = clipped(str(arguments.get("code") or ""), SOURCE_CAP)
    answer = _answer_text(result)
    if not any("output" in record for record in records):
        entry["answer"] = _short(answer, OUTPUT_CAP)
    elif result.get("isError"):
        entry["answer"] = _short(answer, ERROR_ANSWER_CAP)
    return entry


async def _keep(log: Log, entry: dict, pictures: list[tuple[int, bytes]] | None = None) -> dict:
    return await asyncio.to_thread(log.append, entry, pictures)


def _is_on(settings: dict) -> bool:
    return settings.get("agent.log", "agents") != "off"


async def guarded(tools, name: str, arguments: dict, client: dict) -> dict:
    """One tool call from an agent. `client` is what its connection said about itself:
    {"client": name, "permission": mode, "destructive": bool}, any of them left out."""
    if not hasattr(tools, f"tool_{name}"):
        return await tools._call_tool(name, arguments)
    from . import config, permissions

    settings = config.load()
    who = str(client.get("client") or UNKNOWN)[:NAME_LIMIT]
    rule = permissions.narrowed(permissions.current(settings), client)
    reason = permissions.refusal(rule, name, arguments)
    on = _is_on(settings)
    if reason is not None:
        if on:
            await _never_fails(_refused(tools, who, name, arguments, rule, reason))
        return {"content": [text_block(reason)], "isError": True}
    token = who_calls.set(who)
    try:
        if not on or not logged(name, arguments):
            return await tools._call_tool(name, arguments)
        try:
            looked = _look(tools, arguments)
        except Exception:
            looked = None
        entry = _entry(who, name, arguments, bool(looked and looked[2]))
        clock = time.perf_counter()
        result = await tools._call_tool(name, arguments)
        await _never_fails(_written(tools, entry, name, arguments, result, looked, time.perf_counter() - clock))
        return result
    finally:
        who_calls.reset(token)


async def _never_fails(work) -> None:
    try:
        await work
    except Exception:
        pass


async def _refused(tools, who: str, name: str, arguments: dict, rule, reason: str) -> None:
    looked = _look(tools, arguments)
    pane = looked[0] if looked is not None else tools.app.pane
    entry = _entry(who, name, arguments, bool(looked and looked[2]))
    entry.update(status="refused", mode=rule.mode, destructive=rule.destructive, cells=[], answer=reason)
    await _keep(log_of(pane), entry)


async def _written(tools, entry: dict, name: str, arguments: dict, result: dict, looked, seconds: float) -> None:
    if looked is None:
        pane, records, pictures = tools.app.pane, [], []
    else:
        pane = looked[0]
        records, pictures = _cell_records(name, pane, looked[1])
    await _keep(log_of(pane), _finished(entry, name, arguments, result, records, seconds), pictures)


def about(entry: dict, cid: str, label: str) -> bool:
    """Whether the entry touched this cell: by id within this gpython, by label in an older one."""
    mine = entry.get("session") == SESSION
    return any((cell.get("id") == cid) if mine else (cell.get("cell") == label) for cell in entry.get("cells") or [])


def cell_in(entry: dict, cid: str | None = None, label: str | None = None) -> dict | None:
    """The entry's record of one cell (see `about`); with no cell named, its first record."""
    cells = entry.get("cells") or []
    if cid is None and label is None:
        return cells[0] if cells else None
    mine = entry.get("session") == SESSION
    return next((cell for cell in cells if ((cell.get("id") == cid) if mine else (cell.get("cell") == label))), None)


def _first_line(text: str, last: bool = False) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return (lines[-1] if last else lines[0]) if lines else ""


def _labels(cells: list[dict], limit: int = 4) -> str:
    names = [str(cell.get("cell")) for cell in cells]
    return ", ".join(names[:limit]) + (f" +{len(names) - limit}" if len(names) > limit else "")


def what(entry: dict) -> str:
    """The entry in a few words: `ran c3`, `edited c2`, `eval len(df)`."""
    tool, args, cells = entry.get("tool", ""), entry.get("args") or {}, entry.get("cells") or []
    action = str(args.get("action") or "")
    if entry.get("status") == "refused":
        return f"refused {tool}{f' {action}' if action else ''} (permission {entry.get('mode')}{'' if entry.get('destructive', True) else ', destructive off'})"
    ran = [cell for cell in cells if "status" in cell]
    if tool == "note":
        return "note"
    if tool == "cells_run":
        return f"ran {_labels(ran) or args.get('cells', '')}"
    if tool == "cell_insert":
        return f"added {'and ran ' if ran else ''}{_labels(cells) or 'a cell'}"
    if tool == "cell_edit":
        return f"edited {_labels(cells) or 'c' + str(args.get('cell', '?'))}"
    if tool == "cell_delete":
        return f"removed {_labels(cells) or 'c' + str(args.get('cell', '?'))}"
    if tool == "python_eval":
        return f"eval {_first_line(str(entry.get('code') or ''))}"
    if tool in ("undo", "redo"):
        return f"{tool} {_labels(cells)}".strip()
    if tool == "input_reply":
        return f"answered input {_labels(ran)}".strip()
    if tool == "notebook_save":
        return "saved the notebook"
    if tool == "experiments":
        return "cleared the experiment log"
    cell = args.get("cell")
    return f"{tool} {action}{f' c{cell}' if cell not in (None, '') else ''}".strip()


def seconds_text(seconds: float) -> str:
    return f"{seconds:.1f}s" if seconds >= 0.1 else f"{seconds * 1000:.0f}ms"


def _took(entry: dict) -> str:
    ran = [cell for cell in entry.get("cells") or [] if "status" in cell]
    if len(ran) == 1 and ran[0].get("seconds") is not None:
        return f" {seconds_text(ran[0]['seconds'])}"
    if (ran or entry.get("tool") == "python_eval") and entry.get("seconds") is not None:
        return f" {seconds_text(entry['seconds'])}"
    return ""


def gist(entry: dict, cid: str | None = None, label: str | None = None) -> str:
    """One line of what came out: the first line of the output, the error's last line, a note's text."""
    if entry.get("tool") == "note":
        return _first_line(str(entry.get("text") or ""))
    if entry.get("status") == "refused":
        return ""
    ran = [cell for cell in entry.get("cells") or [] if "status" in cell]
    chosen = cell_in(entry, cid, label) if cid or label else None
    if chosen is None or "status" not in chosen:
        chosen = next((cell for cell in ran if cell.get("status") == "error"), ran[0] if ran else None)
    if chosen is not None:
        return _first_line(str(chosen.get("output") or ""), last=chosen.get("status") == "error")
    if entry.get("tool") in ("cell_edit", "cell_insert", "cell_delete", "undo", "redo") and entry.get("status") == "ok" and entry.get("cells"):
        return ""
    return _first_line(str(entry.get("answer") or ""), last=entry.get("status") == "error")


def clock(entry: dict, now: float | None = None) -> str:
    stamp = time.localtime(float(entry.get("time") or 0))
    today = time.localtime(time.time() if now is None else now)
    same_day = (stamp.tm_year, stamp.tm_yday) == (today.tm_year, today.tm_yday)
    return time.strftime("%H:%M" if same_day else "%m-%d %H:%M", stamp)


def row_text(entry: dict, cid: str | None = None, label: str | None = None, width: int = 160) -> str:
    """The entry as one line of the timeline: `14:03  claude-code  ran c3  ✓ 0.5s  accuracy = 0.86`."""
    mark = MARKS.get(str(entry.get("status")), "?")
    line = f"{clock(entry)}  {entry.get('who', UNKNOWN)}  {what(entry)}  {mark}{_took(entry)}"
    tail = gist(entry, cid, label)
    line = f"{line}  {tail}" if tail else line
    return line if len(line) <= width else line[: width - 1] + "…"


def _diff(before: str, after: str) -> str:
    import difflib

    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm="")
    return "\n".join(lines)


def _cell_text(cell: dict) -> str:
    did = "removed" if cell.get("removed") else "added" if cell.get("added") else "edited" if "before" in cell else ""
    if "status" in cell:
        took = f" {cell['seconds']:.2f}s" if cell.get("seconds") is not None else ""
        did = f"{did + ', ' if did else ''}ran: {cell['status']}{took}"
    parts = [f"== {cell.get('cell')} [{cell.get('kind', 'code')}] {did}".rstrip()]
    if "before" in cell:
        parts += ["-- change", _diff(str(cell["before"]), str(cell.get("source") or "")), "-- source after the change"]
    else:
        parts.append("-- source")
    parts.append(str(cell.get("source") or ""))
    if cell.get("output"):
        parts += ["-- output", str(cell["output"])]
    if cell.get("images"):
        parts.append(f"-- pictures: {', '.join(cell['images'])}")
    if cell.get("pictures_not_kept"):
        parts.append(f"-- {cell['pictures_not_kept']} more pictures were not kept")
    return "\n".join(parts)


def entry_text(entry: dict) -> str:
    """The whole entry in words: the call, then each cell with its change, source and output."""
    made = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(entry.get("time") or 0)))
    took = f"  {entry['seconds']:.2f}s" if entry.get("seconds") is not None else ""
    parts = [f"#{entry.get('id')}  {made}  {entry.get('who', UNKNOWN)}  {entry.get('tool')}  {entry.get('status')}{took}"]
    if entry.get("args"):
        parts.append("arguments: " + json.dumps(entry["args"], ensure_ascii=False))
    if entry.get("text"):
        parts.append(str(entry["text"]))
    if entry.get("code"):
        parts.append(f"-- code\n{entry['code']}")
    parts += [_cell_text(cell) for cell in entry.get("cells") or []]
    if entry.get("cells_left_out"):
        parts.append(f"{entry['cells_left_out']} more cells were left out: the entry was too large")
    if entry.get("answer"):
        parts.append(f"-- answer\n{entry['answer']}")
    return "\n\n".join(parts)


def _named_cell(pane, value):
    """The state the tool's `cell` names ("3", "c3" or 3), or None for no filter."""
    if value in (None, ""):
        return None
    word = str(value).strip().lower().removeprefix("c")
    if not word.isdigit() or not 1 <= int(word) <= len(pane.states):
        raise ToolError(f"No cell {value}: the notebook has cells c1 to c{len(pane.states)}")
    return pane.states[int(word) - 1]


def filtered(entries: list[dict], state) -> list[dict]:
    return entries if state is None else [entry for entry in entries if about(entry, state.cid, state.label)]


async def tool(pane, arguments: dict) -> list[dict] | str:
    """The agents' `experiments` tool: list, show, note, clear."""
    log = log_of(pane)
    action = arguments.get("action") or "list"
    if action == "list":
        return await _list(pane, log, arguments)
    if action == "show":
        return await _show(log, arguments.get("id"))
    if action == "note":
        return await _note(log, arguments.get("text"))
    if action == "clear":
        count = await asyncio.to_thread(log.clear)
        return f"The experiment log is empty now ({count} entries removed)"
    raise ToolError("`action` must be list, show, note or clear")


async def _list(pane, log: Log, arguments: dict) -> str:
    state = _named_cell(pane, arguments.get("cell"))
    limit = arguments.get("limit")
    limit = min(limit, LIST_LIMIT) if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else LIST_DEFAULT
    found = filtered(await asyncio.to_thread(log.entries), state)
    of = f" of {state.label}" if state is not None else ""
    if not found:
        return f"The experiment log{of} is empty"
    shown = found[-limit:]
    cid, label = (state.cid, state.label) if state is not None else (None, None)
    lines = [f"#{entry['id']}  {row_text(entry, cid, label)}" for entry in shown]
    head = f"{len(shown)} of {len(found)} entries{of}, the newest last. experiments with action show and `id` gives one in full"
    return "\n".join([head, *lines])


async def _show(log: Log, number) -> list[dict]:
    if isinstance(number, str) and number.lstrip("#").isdigit():
        number = int(number.lstrip("#"))
    entry = await asyncio.to_thread(log.find, number) if isinstance(number, int) and not isinstance(number, bool) else None
    if entry is None:
        raise ToolError("`id` must be the number of an entry, as action list shows it (#7 is 7)")
    blocks = [text_block(entry_text(entry))]
    for name in pictures_of(entry)[:IMAGES_PER_ANSWER]:
        png = await asyncio.to_thread(log.picture, name)
        if png is not None:
            blocks += [text_block(f"{name}:"), image_block(png)]
    return blocks


async def _note(log: Log, text) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ToolError("`text` must be the note to keep")
    from . import config

    if not _is_on(config.load()):
        return "The experiment log is off ([agent] log = \"off\"): the note was not kept"
    entry = _entry(who_calls.get(), "note", {})
    entry.update(status="note", text=clipped(text.strip(), SOURCE_CAP), cells=[])
    kept = await _keep(log, entry)
    return f"Noted in the experiment log (#{kept['id']})"
