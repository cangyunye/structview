"""表格视图：每行一条记录，字段为列。

字段数超过每段上限时按字段分段打印：每段独立成表（列名正确、列宽不被挤压），
续段标题注明字段范围，# 记录序号在各段重复，表明各段属于同一文件行的同一记录。
上限缺省按终端宽度自动估算（列名/值的显示宽度 + 内边距 + 分隔线），也可用
--per-line 固定指定，0 = 不分段。
"""

from __future__ import annotations

from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table as RichTable
from rich.text import Text

from .. import models
from . import type_style

_RIGHT_TYPES = {"int", "dec"}

_COL_EXTRA = 3  # 每列左右内边距(2) + 分隔线(1)


def _auto_per_line(console: Console, res: models.ParseResult, raw_mode: bool) -> int:
    """按终端宽度估算每段可容纳的字段数，至少 1。"""
    first = res.records[0]
    widths = []
    for j, f in enumerate(first.fields):
        w = cell_len(f.name)
        for r in res.records:
            if j < len(r.fields):
                f = r.fields[j]
                v = "—" if f.missing else (f.raw.strip() if raw_mode else f.value)
                w = max(w, cell_len(v))
        widths.append(w)
    w_hash = max(cell_len(str(r.index)) for r in res.records) + _COL_EXTRA
    budget = console.width - 1  # 少量余量，防列头被省略号截断
    count, total = 0, w_hash
    for w in widths:
        if total + w + _COL_EXTRA > budget and count:
            break
        total += w + _COL_EXTRA
        count += 1
    return max(count, 1)


def show_table(console: Console, res: models.ParseResult, raw_mode: bool = False,
               per_line: int | None = None) -> None:
    if not res.records:
        console.print(Text("（无记录）", style="dim"))
        return
    first = res.records[0]
    n = len(first.fields)
    if per_line is not None and per_line <= 0:
        _show_block(console, res, raw_mode, first, 0, n)
        return
    limit = per_line if per_line else _auto_per_line(console, res, raw_mode)
    for s in range(0, n, limit):
        e = min(s + limit, n)
        if s:
            console.print()
            console.print(Text(f"── 接上 · 字段 {s + 1}-{e}/{n}（# 同上，同一批记录）",
                               style="cyan"))
        _show_block(console, res, raw_mode, first, s, e)


def _show_block(console: Console, res: models.ParseResult, raw_mode: bool,
                first: models.Record, s: int, e: int) -> None:
    t = RichTable(box=box.MINIMAL_HEAVY_HEAD, header_style="bold cyan",
                  padding=(0, 1))
    t.add_column("#", justify="right", style="dim")
    for f in first.fields[s:e]:
        justify = "right" if (not raw_mode and f.type in _RIGHT_TYPES) else "left"
        t.add_column(f.name, justify=justify)
    for r in res.records:
        if s >= len(r.fields):
            continue
        row_style = "yellow" if r.warning else None
        cells: list = [str(r.index)]
        for f in r.fields[s:e]:
            if f.missing:
                cells.append(Text("—", style="dim"))
                continue
            value = f.raw.strip() if raw_mode else f.value
            cells.append(Text(value, style="red" if f.error else type_style(f.type)))
        t.add_row(*cells, style=row_style)
    console.print(t)
