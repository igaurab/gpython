"""What the `dataframe` and `memory` tools compute, inside the kernel.

This file is not imported by the kernel: datatools.py sends its text with each request and
the kernel runs it in a namespace of its own, so nothing is added to kernel start-up and no
name is left among the user's variables. It uses the standard library only. pandas, polars
and numpy are never imported here: a value's library is found from its type and taken from
`sys.modules`, where it already is when such a value exists.

`answer` is the one entry: a request as JSON in, one line of JSON out.
"""

from __future__ import annotations

import json
import sys

DEFAULT_ROWS = 10
ROW_LIMIT = 100
COLUMN_LIMIT = 50
CELL_WIDTH = 60
SCHEMA_COLUMNS = 200
EXAMPLES = 3
EXAMPLE_WIDTH = 30
EXAMPLE_ROWS = 1000
COUNT_ROWS = 20
WALK_LIMIT = 100000
VARIABLE_LIMIT = 40
ACTIONS = ("schema", "head", "tail", "describe", "sample", "filter", "value_counts")
CONTAINERS = (list, tuple, set, frozenset, dict)


class Refusal(Exception):
    """The request cannot be done; the message says what to do instead."""


def family(value):
    """("pandas" | "polars", "DataFrame" | "Series") for such a value or a subclass of one, else None."""
    for kind in type(value).__mro__:
        root = (getattr(kind, "__module__", "") or "").split(".")[0]
        if root in ("pandas", "polars") and kind.__name__ in ("DataFrame", "Series"):
            return root, kind.__name__
    return None


def described(value) -> str:
    """A value that is not a frame, in a few words: "a list of length 3"."""
    kind = type(value).__name__
    shape = getattr(value, "shape", None)
    if isinstance(shape, tuple):
        return f"a {kind} of shape {shape}"
    try:
        return f"a {kind} of length {len(value)}"
    except Exception:
        return f"a {kind}"


def size_text(size: int) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return ""


def short(value, width: int = EXAMPLE_WIDTH) -> str:
    """A value's repr, cut to `width`; a numpy number shows as the plain number it holds."""
    try:
        plain = value.item() if hasattr(value, "item") and not hasattr(value, "__len__") else value
        text = repr(plain)
    except Exception:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= width else f"{text[:width]}…"


class Pandas:
    """The few pandas calls the tool needs."""

    @staticmethod
    def as_frame(value, kind: str):
        if kind == "DataFrame":
            return value
        return value.to_frame(name=value.name if value.name is not None else "value")

    @staticmethod
    def columns(frame) -> list:
        return list(frame.columns)

    @staticmethod
    def memory(frame) -> int:
        return int(frame.memory_usage(deep=True).sum())

    @staticmethod
    def column(frame, name):
        found = frame[name]
        return found.iloc[:, 0] if hasattr(found, "columns") else found

    @staticmethod
    def column_facts(series) -> tuple[str, int, int, list]:
        """dtype, non-null count, bytes and a few example values of one column."""
        filled = series.dropna().head(EXAMPLE_ROWS)
        try:
            examples = list(filled.unique()[:EXAMPLES])
        except Exception:
            examples = list(filled.head(EXAMPLES))
        return str(series.dtype), int(series.count()), int(series.memory_usage(index=False, deep=True)), examples

    @staticmethod
    def select(frame, names: list):
        return frame[names]

    @staticmethod
    def table(frame, rows: int) -> str:
        return frame.to_string(max_rows=rows, max_cols=COLUMN_LIMIT, max_colwidth=CELL_WIDTH, show_dimensions=False)

    @staticmethod
    def head(frame, rows: int):
        return frame.head(rows)

    @staticmethod
    def tail(frame, rows: int):
        return frame.tail(rows)

    @staticmethod
    def sample(frame, rows: int):
        return frame.sample(min(rows, len(frame)))

    @staticmethod
    def describe(frame):
        return frame.describe(include="all")

    @staticmethod
    def where(frame, query: str):
        return frame.query(query)

    @staticmethod
    def counts(series, rows: int) -> tuple[int, list]:
        """How many distinct values there are, and the most frequent ones with their counts."""
        found = series.value_counts(dropna=False)
        return len(found), [(value, int(count)) for value, count in found.head(rows).items()]


class Polars:
    """The same calls for polars."""

    @staticmethod
    def as_frame(value, kind: str):
        if kind == "DataFrame":
            return value
        return value.to_frame() if value.name else value.alias("value").to_frame()

    @staticmethod
    def columns(frame) -> list:
        return list(frame.columns)

    @staticmethod
    def memory(frame) -> int:
        return int(frame.estimated_size())

    @staticmethod
    def column(frame, name):
        return frame[name]

    @staticmethod
    def column_facts(series) -> tuple[str, int, int, list]:
        filled = series.drop_nulls().head(EXAMPLE_ROWS)
        try:
            examples = filled.unique(maintain_order=True).head(EXAMPLES).to_list()
        except Exception:
            examples = filled.head(EXAMPLES).to_list()
        return str(series.dtype), len(series) - int(series.null_count()), int(series.estimated_size()), examples

    @staticmethod
    def select(frame, names: list):
        return frame.select(names)

    @staticmethod
    def table(frame, rows: int) -> str:
        polars = sys.modules["polars"]
        with polars.Config(
            tbl_rows=rows, tbl_cols=COLUMN_LIMIT, fmt_str_lengths=CELL_WIDTH, tbl_formatting="NOTHING",
            tbl_hide_dataframe_shape=True, tbl_hide_column_data_types=True, tbl_width_chars=COLUMN_LIMIT * CELL_WIDTH,
        ):
            return "\n".join(line.rstrip() for line in str(frame).splitlines())

    @staticmethod
    def head(frame, rows: int):
        return frame.head(rows)

    @staticmethod
    def tail(frame, rows: int):
        return frame.tail(rows)

    @staticmethod
    def sample(frame, rows: int):
        return frame.sample(n=min(rows, len(frame)))

    @staticmethod
    def describe(frame):
        return frame.describe()

    @staticmethod
    def where(frame, query: str):
        if not hasattr(frame, "sql"):
            raise Refusal("This polars has no DataFrame.sql. Filter with python_eval instead")
        return frame.sql(f"select * from self where {query}")

    @staticmethod
    def counts(series, rows: int) -> tuple[int, list]:
        found = series.value_counts(sort=True)
        return len(found), [(value, int(count)) for value, count in found.head(rows).iter_rows()]


LIBRARIES = {"pandas": Pandas, "polars": Polars}


def _rows_wanted(options: dict, default: int = DEFAULT_ROWS) -> int:
    wanted = options.get("n")
    if wanted is None:
        return default
    if not isinstance(wanted, int) or isinstance(wanted, bool) or wanted < 1:
        raise Refusal(f"`n` must be a number of rows from 1 to {ROW_LIMIT}")
    return min(wanted, ROW_LIMIT)


def _chosen(library, frame, options: dict):
    """The frame with only the asked `columns` (a list of names, or names with commas between)."""
    wanted = options.get("columns")
    if not wanted:
        return frame
    names = [part.strip() for part in wanted.split(",")] if isinstance(wanted, str) else list(wanted)
    have = library.columns(frame)
    by_text = {str(column): column for column in have}
    missing = [name for name in names if name not in have and str(name) not in by_text]
    if missing:
        raise Refusal(f"No column {', '.join(map(str, missing))}. The columns are: {', '.join(map(str, have[:SCHEMA_COLUMNS]))}")
    return library.select(frame, [name if name in have else by_text[str(name)] for name in names])


def _schema(library, frame, label: str) -> str:
    columns = library.columns(frame)
    lines = [f"{label}: {len(frame)} rows x {len(columns)} columns, {size_text(library.memory(frame))}", "column | dtype | non-null | memory | examples"]
    for column in columns[:SCHEMA_COLUMNS]:
        dtype, filled, size, examples = library.column_facts(library.column(frame, column))
        lines.append(f"{column} | {dtype} | {filled} | {size_text(size)} | {', '.join(short(value) for value in examples) or '-'}")
    if len(columns) > SCHEMA_COLUMNS:
        lines.append(f"… {len(columns) - SCHEMA_COLUMNS} more columns: name the ones you want in `columns`")
    return "\n".join(lines)


def _too_wide(library, frame) -> str:
    count = len(library.columns(frame))
    return f"\n({count} columns, not all are shown: name the ones you want in `columns`)" if count > COLUMN_LIMIT else ""


def _rows(library, frame, label: str, action: str, options: dict) -> str:
    rows = _rows_wanted(options)
    part = getattr(library, action)(frame, rows)
    word = {"head": "the first", "tail": "the last", "sample": "a random"}[action]
    return f"{label}: {word} {len(part)} of {len(frame)} rows\n{library.table(part, ROW_LIMIT)}{_too_wide(library, part)}"


def _filter(library, frame, label: str, options: dict) -> str:
    query = options.get("query")
    if not isinstance(query, str) or not query.strip():
        raise Refusal('`query` is needed for filter, for example "price > 100 and city == \'Oslo\'"')
    rows = _rows_wanted(options)
    try:
        found = library.where(frame, query)
    except Refusal:
        raise
    except Exception as error:
        columns = ", ".join(map(str, library.columns(frame)[:SCHEMA_COLUMNS]))
        raise Refusal(f"The query failed: {type(error).__name__}: {error}. The columns are: {columns}") from None
    part = library.head(found, rows)
    head = f"{label}: {len(found)} of {len(frame)} rows match {query!r}"
    if not len(found):
        return head
    return f"{head}; the first {len(part)}:\n{library.table(part, ROW_LIMIT)}{_too_wide(library, part)}"


def _value_counts(library, frame, label: str, options: dict) -> str:
    columns = library.columns(frame)
    wanted = options.get("column")
    if wanted is None and len(columns) == 1:
        wanted = columns[0]
    by_text = {str(column): column for column in columns}
    if wanted not in columns and str(wanted) not in by_text:
        raise Refusal(f"`column` must name one column for value_counts. The columns are: {', '.join(map(str, columns[:SCHEMA_COLUMNS]))}")
    column = wanted if wanted in columns else by_text[str(wanted)]
    distinct, top = library.counts(library.column(frame, column), _rows_wanted(options, COUNT_ROWS))
    total = len(frame) or 1
    lines = [f"{label}[{column!r}]: {distinct} distinct values in {len(frame)} rows; the {len(top)} most frequent:", "value | count | share"]
    lines += [f"{short(value, CELL_WIDTH)} | {count} | {100 * count / total:.1f}%" for value, count in top]
    return "\n".join(lines)


def frame_answer(namespace: dict, name: str, action: str, options: dict) -> dict:
    """The `dataframe` tool: {"text": ...}, or {"error": ...} with what to do instead."""
    if action not in ACTIONS:
        return {"error": f"`action` must be one of: {', '.join(ACTIONS)}"}
    if name not in namespace:
        return {"error": f"No variable {name} in the kernel. The variables tool lists them; run the cell that defines it first"}
    value = namespace[name]
    found = family(value)
    if found is None:
        return {"error": f"{name} is {described(value)}, not a DataFrame. variable_value shows it; python_eval works on it"}
    root, kind = found
    library = LIBRARIES[root]
    label = f"{name} ({root} {kind})"
    try:
        if kind == "Series" and action == "filter":
            raise Refusal(f"{name} is a Series: filter works on a DataFrame. Use value_counts, or python_eval for a condition")
        frame = library.as_frame(value, kind)
        if action == "value_counts":
            return {"text": _value_counts(library, frame, label, options)}
        frame = _chosen(library, frame, options)
        if action == "schema":
            return {"text": _schema(library, frame, label)}
        if action == "describe":
            return {"text": f"{label}: {len(frame)} rows\n{library.table(library.describe(frame), ROW_LIMIT)}{_too_wide(library, frame)}"}
        if action == "filter":
            return {"text": _filter(library, frame, label, options)}
        return {"text": _rows(library, frame, label, action, options)}
    except Refusal as refusal:
        return {"error": str(refusal)}
    except Exception as error:
        return {"error": f"{action} failed on {name}: {type(error).__name__}: {error}. python_eval works on the value directly"}


def _own_size(value) -> int:
    """The bytes of one value by its library's own count, else sys.getsizeof."""
    if type(value).__module__ == "builtins":
        return sys.getsizeof(value, 0)
    found = family(value)
    if found == ("pandas", "DataFrame"):
        return int(value.memory_usage(deep=True).sum())
    if found == ("pandas", "Series"):
        return int(value.memory_usage(deep=True))
    if found is not None:
        return int(value.estimated_size())
    counted = getattr(value, "nbytes", None)
    if isinstance(counted, int) and not isinstance(counted, bool):
        return max(counted, sys.getsizeof(value, 0))
    return sys.getsizeof(value, 0)


def deep_size(value) -> tuple[int, bool]:
    """(bytes, whole): a list, tuple, set or dict is counted with what it holds, up to
    WALK_LIMIT values; `whole` is False when the walk stopped there and the size is a floor."""
    if not isinstance(value, CONTAINERS):
        return _own_size(value), True
    total = 0
    seen = {id(value)}
    stack = [value]
    visited = 0
    while stack:
        item = stack.pop()
        visited += 1
        if visited > WALK_LIMIT:
            return total, False
        total += _own_size(item)
        if not isinstance(item, CONTAINERS):
            continue
        children = [*item.keys(), *item.values()] if isinstance(item, dict) else item
        for child in children:
            if id(child) not in seen:
                seen.add(id(child))
                stack.append(child)
    return total, True


def _process_memory() -> tuple[int | None, str]:
    """The kernel process's memory: (bytes, "now") from psutil, which ipykernel brings, else the
    peak from the resource module, else (None, "")."""
    try:
        import psutil

        return int(psutil.Process().memory_info().rss), "now"
    except Exception:
        pass
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024), "peak"
    except Exception:
        return None, ""


def _shape(value) -> str:
    helper = sys.modules.get("_gpython_debug")
    try:
        return str(helper.shape_info(value)) if helper is not None else ""
    except Exception:
        return ""


def memory_answer(namespace: dict, names: list) -> dict:
    """The `memory` tool's kernel half: the process's memory and the named variables, the largest first."""
    import os

    rows = []
    for name in names:
        if name not in namespace:
            continue
        value = namespace[name]
        try:
            size, whole = deep_size(value)
        except Exception:
            size, whole = sys.getsizeof(value, 0), False
        rows.append([name, type(value).__name__, _shape(value), size, whole])
    rows.sort(key=lambda row: -row[3])
    rss, kind = _process_memory()
    return {"pid": os.getpid(), "rss": rss, "rss_kind": kind, "count": len(rows), "total": sum(row[3] for row in rows), "variables": rows[:VARIABLE_LIMIT]}


def answer(namespace: dict, request: str) -> str:
    """One request, {"tool": "dataframe" | "memory", ...}, to one line of JSON."""
    asked = json.loads(request)
    try:
        if asked.get("tool") == "memory":
            found = memory_answer(namespace, asked.get("names") or [])
        else:
            found = frame_answer(namespace, str(asked.get("name")), str(asked.get("action")), asked.get("options") or {})
    except Exception as error:
        found = {"error": f"{type(error).__name__}: {error}"}
    return json.dumps(found, default=str)
