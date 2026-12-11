"""The data tools: dataframe and memory (datatools.py, and datakernel.py inside the kernel)."""

import asyncio
import json

import pytest

from gpython import datakernel, datatools
from gpython.notebook import CellSpec
from test_notebooktools import text_of, ui


class Series:
    """Just enough of a pandas Series for the kernel helper to read one column."""

    __module__ = "pandas.fake"

    def __init__(self, values, name="value"):
        self.values, self.name, self.dtype = list(values), name, "int64"

    def __len__(self):
        return len(self.values)

    def count(self):
        return len([value for value in self.values if value is not None])

    def memory_usage(self, index=True, deep=False):
        return 8 * len(self.values)

    def dropna(self):
        return Series([value for value in self.values if value is not None], self.name)

    def head(self, rows):
        return Series(self.values[:rows], self.name)

    def unique(self):
        return list(dict.fromkeys(self.values))

    def to_frame(self, name=None):
        return DataFrame({name or self.name: self.values})


class Total(int):
    def sum(self):
        return int(self)


class DataFrame:
    """Just enough of a pandas DataFrame: columns, rows from the top, a text table."""

    __module__ = "pandas.fake"

    def __init__(self, data):
        self.data = {name: list(values) for name, values in data.items()}
        self.columns = list(self.data)

    def __len__(self):
        return len(next(iter(self.data.values()), []))

    def __getitem__(self, name):
        if isinstance(name, list):
            return DataFrame({column: self.data[column] for column in name})
        return Series(self.data[name], name)

    def memory_usage(self, deep=False):
        return Total(8 * len(self) * len(self.columns))

    def head(self, rows):
        return DataFrame({name: values[:rows] for name, values in self.data.items()})

    def to_string(self, **options):
        rows = zip(*self.data.values())
        return "\n".join(["  ".join(self.columns), *("  ".join(map(str, row)) for row in rows)])


def ask(namespace: dict, name: str, action: str, **options) -> dict:
    request = {"tool": "dataframe", "name": name, "action": action, "options": options}
    return json.loads(datakernel.answer(namespace, json.dumps(request)))


def test_the_kernel_helper_reads_a_frame_and_refuses_what_is_not_one():
    names = {"df": DataFrame({"a": [1, 2, 2, None], "b": [5, 6, 7, 8]}), "one": Series([3, 3, 4]), "xs": [1, 2, 3], "n": 5}
    schema = ask(names, "df", "schema")["text"]
    assert schema.startswith("df (pandas DataFrame): 4 rows x 2 columns, 64 B\ncolumn | dtype | non-null | memory | examples")
    assert "a | int64 | 3 | 32 B | 1, 2" in schema and "b | int64 | 4 | 32 B | 5, 6, 7" in schema
    head = ask(names, "df", "head", n=2, columns=["b"])["text"]
    assert head == "df (pandas DataFrame): the first 2 of 4 rows\nb\n5\n6"
    assert "one (pandas Series): 3 rows x 1 columns" in ask(names, "one", "schema")["text"]
    assert "No column zz. The columns are: a, b" in ask(names, "df", "head", columns="zz")["error"]
    assert "`n` must be a number of rows from 1 to 100" in ask(names, "df", "head", n=0)["error"]
    assert "`query` is needed" in ask(names, "df", "filter")["error"]
    assert "`column` must name one column" in ask(names, "df", "value_counts")["error"]
    assert "one is a Series: filter works on a DataFrame" in ask(names, "one", "filter", query="x")["error"]
    not_frame = ask(names, "xs", "head")["error"]
    assert "xs is a list of length 3, not a DataFrame" in not_frame and "variable_value" in not_frame
    assert "n is a int, not a DataFrame" in ask(names, "n", "schema")["error"]
    assert "No variable gone in the kernel" in ask(names, "gone", "head")["error"]
    assert "`action` must be one of: schema, head" in ask(names, "df", "pivot")["error"]
    failed = ask(names, "df", "describe")["error"]
    assert "describe failed on df: AttributeError" in failed and "python_eval" in failed


def test_sizes_count_what_a_container_holds_and_stop_at_a_limit():
    class Array:
        nbytes = 4_000_000

    words = [str(n) * 20 for n in range(1000)]
    size, whole = datakernel.deep_size(words)
    assert whole and size > 1000 * 60
    assert datakernel.deep_size(Array()) == (4_000_000, True)
    assert datakernel.deep_size({"a": Array(), "b": [Array()]})[0] > 8_000_000
    huge, whole = datakernel.deep_size(list(range(1000, 1000 + datakernel.WALK_LIMIT * 2)))
    assert not whole and huge > 0
    same = [words, words]
    assert datakernel.deep_size(same)[0] < 2 * size
    found = datakernel.memory_answer({"arr": Array(), "words": words, "n": 1}, ["n", "arr", "words", "gone"])
    assert [row[0] for row in found["variables"]] == ["arr", "words", "n"] and found["count"] == 3
    assert found["variables"][0][1:] == ["Array", "", 4_000_000, True] and found["rss"] > 1_000_000 and found["rss_kind"] == "now"
    assert datakernel.size_text(999) == "999 B" and datakernel.size_text(4_000_000) == "4.0 MB"


def test_the_memory_answer_in_words():
    answer = {"pid": 7, "rss": 250_000_000, "rss_kind": "now", "count": 3, "total": 81_000_100, "variables": [["df", "DataFrame", "1000000 x 5", 80_000_000, True], ["xs", "list", "len 9", 1_000_000, False], ["n", "int", "", 100, True]]}
    cells = [("c1", 12.5, ["df", "n"]), ("c2", None, ["later"]), ("c3", 0.25, ["xs"])]
    text = datatools.memory_text(answer, {"df": "c1", "xs": "c3", "n": "c1"}, cells)
    assert text.splitlines()[0] == "kernel process: 250.0 MB in memory now (pid 7)"
    assert "variables: 3, 81.0 MB together; the largest first:" in text
    assert "  df: DataFrame [1000000 x 5] 80.0 MB  (c1)" in text and "  xs: list [len 9] 1.0 MB or more  (c3)" in text
    assert "  c1: 12.50s  defines df 80.0 MB\n  c3: 0.25s  defines xs 1.0 MB" in text and "c2" not in text
    assert "No variables yet" in datatools.memory_text({"rss": None, "variables": []}, {}, [])


def test_memory_names_the_large_variables_and_the_slow_cells(tmp_path):
    cells = [
        CellSpec("import time\ntime.sleep(0.3)\nblob = bytearray(8_000_000)\nwords = [str(n) * 30 for n in range(20000)]"),
        CellSpec("small = 1"),
        CellSpec("import time\ntime.sleep(30)"),
    ]

    async def test(app, pilot, tools):
        empty = text_of(await tools.call("memory", {}))
        assert "kernel process: " in empty and "No variables yet" in empty
        await tools.call("cells_run", {"cells": "1-2"})
        text = text_of(await tools.call("memory", {}))
        lines = text.splitlines()
        assert lines[0].startswith("kernel process: ") and "in memory now (pid " in lines[0]
        assert lines[2].startswith("  blob: bytearray") and " 8.0 MB  (c1)" in lines[2]
        assert lines[3].startswith("  words: list") and lines[3].endswith(" MB  (c1)") and "  small: int" in text
        assert "cells by the time of their last run, the slowest first:\n  c1: 0." in text and "defines blob 8.0 MB, words " in text
        assert "_gp_data" not in text_of(await tools.call("python_eval", {"code": "print([name for name in dir() if 'gp_data' in name])"}))
        await tools.call("cells_run", {"cells": "3", "background": True})
        for _ in range(100):
            if app.pane.states[2].status == "running":
                break
            await asyncio.sleep(0.05)
        busy = await tools.call("memory", {})
        assert busy["isError"] and "Cells are running" in text_of(busy) and "run_wait" in text_of(busy)
        assert "Cells are running" in text_of(await tools.call("dataframe", {"name": "blob", "action": "head"}))
        await tools.call("kernel", {"action": "interrupt"})
        await asyncio.wait_for(tools.call("run_wait", {}), 60)

    ui(tmp_path, test, cells=cells)


def test_the_dataframe_tool_refuses_what_is_not_a_frame(tmp_path):
    async def test(app, pilot, tools):
        await tools.call("cells_run", {"cells": "1"})
        wrong = await tools.call("dataframe", {"name": "rows", "action": "head"})
        assert wrong["isError"] and "rows is a list of length 3, not a DataFrame" in text_of(wrong) and "variable_value" in text_of(wrong)
        assert "No variable nope in the kernel" in text_of(await tools.call("dataframe", {"name": "nope", "action": "head"}))
        assert "`action` must be one of" in text_of(await tools.call("dataframe", {"name": "rows", "action": "plot"}))
        assert "`action` must be one of" in text_of(await tools.call("dataframe", {"name": "rows"}))
        expression = await tools.call("dataframe", {"name": "rows[0]", "action": "head"})
        assert expression["isError"] and "python_eval" in text_of(expression)

    ui(tmp_path, test, cells=[CellSpec("rows = [1, 2, 3]")])


def test_the_dataframe_tool_on_a_pandas_frame(tmp_path):
    pytest.importorskip("pandas")
    code = (
        "import pandas as pd\n"
        "df = pd.DataFrame({'city': ['Oslo', 'Rome', 'Oslo', None] * 50, 'price': [1.5, 200.0, 30.0, 4.0] * 50, 'n': range(200)})\n"
        "prices = df['price']"
    )

    async def test(app, pilot, tools):
        await asyncio.wait_for(tools.call("cells_run", {"cells": "1"}), 90)
        schema = text_of(await tools.call("dataframe", {"name": "df", "action": "schema"}))
        assert schema.startswith("df (pandas DataFrame): 200 rows x 3 columns, ") and "city | " in schema and "| 150 | " in schema and "'Oslo', 'Rome'" in schema
        assert "n | int64 | 200 | 1.6 kB | 0, 1, 2" in schema
        head = text_of(await tools.call("dataframe", {"name": "df", "action": "head", "n": 3, "columns": ["city", "n"]}))
        assert head.startswith("df (pandas DataFrame): the first 3 of 200 rows") and "Rome" in head and "price" not in head and len(head.splitlines()) == 5
        assert "the last 10 of 200 rows" in text_of(await tools.call("dataframe", {"name": "df", "action": "tail"}))
        assert "a random 5 of 200 rows" in text_of(await tools.call("dataframe", {"name": "df", "action": "sample", "n": 5}))
        described = text_of(await tools.call("dataframe", {"name": "df", "action": "describe"}))
        assert "mean" in described and "unique" in described
        found = text_of(await tools.call("dataframe", {"name": "df", "action": "filter", "query": "price > 100 and city == 'Rome'", "n": 2}))
        assert "50 of 200 rows match" in found and "the first 2:" in found and found.count("Rome") == 3
        assert "0 of 200 rows match" in text_of(await tools.call("dataframe", {"name": "df", "action": "filter", "query": "price > 1000"}))
        bad = await tools.call("dataframe", {"name": "df", "action": "filter", "query": "cost > 1"})
        assert bad["isError"] and "The query failed" in text_of(bad) and "The columns are: city, price, n" in text_of(bad)
        counts = text_of(await tools.call("dataframe", {"name": "df", "action": "value_counts", "column": "city"}))
        assert "3 distinct values in 200 rows" in counts and "'Oslo' | 100 | 50.0%" in counts
        series = text_of(await tools.call("dataframe", {"name": "prices", "action": "value_counts"}))
        assert "prices (pandas Series)['price']: 4 distinct values" in series
        assert "Series: filter works on a DataFrame" in text_of(await tools.call("dataframe", {"name": "prices", "action": "filter", "query": "x"}))
        memory = text_of(await tools.call("memory", {}))
        assert "  df: DataFrame" in memory and "  prices: Series" in memory

    ui(tmp_path, test, cells=[CellSpec(code)])
