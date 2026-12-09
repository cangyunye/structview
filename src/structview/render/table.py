"""表格视图：每行一条记录，字段为列。

字段数超过每段上限时按字段分段打印：每段独立成表（列名正确、列宽不被挤压），
续段标题注明字段范围，# 记录序号在各段重复，表明各段属于同一文件行的同一记录。
上限缺省按终端宽度自动估算（列名/值的显示宽度 + 内边距 + 分隔线），也可用
--per-line 固定指定，0 = 不分段。

记录数超过一页时按页渲染：终端交互下缺省按窗口高度自动分页（只渲染当前页，
避免一次渲染上万行既慢又刷屏），空格/回车下一页、b 上一页、q 退出；管道输出
缺省不分页，保持完整结果。--page-size N 固定每页记录数（0 = 不分页），
--page K 只输出第 K 页。
"""

from __future__ import annotations

from contextlib import nullcontext

from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table as RichTable
from rich.text import Text

from .. import models
from . import type_style
from .pager import KeyReader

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


def _auto_page_size(console: Console, segments: int) -> int:
    """按终端高度估算每页记录数：扣除文件头、页眉、表头与翻页提示所占行数。"""
    avail = max(console.height - 7, 4)
    # 字段分段时每条记录占 segments 行，各段还有自己的表头
    return max(avail // max(segments, 1) - 1, 1)


def show_table(console: Console, res: models.ParseResult, raw_mode: bool = False,
               per_line: int | None = None, page_size: int | None = None,
               page: int | None = None) -> None:
    if not res.records:
        console.print(Text("（无记录）", style="dim"))
        return
    first = res.records[0]
    n = len(first.fields)
    limit = 0
    if per_line is None or per_line > 0:
        limit = per_line or _auto_per_line(console, res, raw_mode)
    segments = 1 if limit <= 0 else max(1, (n + limit - 1) // limit)

    if page_size is None:
        # 交互终端按窗口高度自动分页；管道/重定向保持完整输出
        page_size = _auto_page_size(console, segments) if console.is_terminal else 0
    if page_size <= 0:
        _show_segments(console, res.records, raw_mode, first, limit)
        return

    total = len(res.records)
    pages = (total + page_size - 1) // page_size
    if page is not None:
        _show_page(console, res, raw_mode, first, limit,
                   min(max(page, 1), pages) - 1, page_size, pages)
        return

    p = 0
    # cbreak 覆盖整个翻页会话：翻页期间渲染下一页时的按键不会因行缓冲丢失
    keys_ctx = KeyReader() if console.is_terminal else nullcontext(None)
    with keys_ctx as keys:
        while True:
            _show_page(console, res, raw_mode, first, limit, p, page_size, pages)
            if p >= pages - 1:
                break
            if keys is None:
                p += 1
                continue
            step = _ask_next(console, keys, p)
            if step is None:
                return
            p += step


def _show_page(console: Console, res: models.ParseResult, raw_mode: bool,
               first: models.Record, limit: int, p: int, page_size: int,
               pages: int) -> None:
    total = len(res.records)
    lo = p * page_size
    hi = min(lo + page_size, total)
    if pages > 1:
        console.print(Text(f"── 第 {p + 1}/{pages} 页 · 记录 {lo + 1}-{hi}/{total}",
                           style="cyan"))
    _show_segments(console, res.records[lo:hi], raw_mode, first, limit)


def _ask_next(console: Console, keys: KeyReader, p: int) -> int | None:
    """读翻页键：返回翻页偏移（1/-1），q 或不可交互时返回 None。"""
    label = "  空格/回车 下一页"
    if p:
        label += " · b 上一页"
    label += " · q 退出"
    while True:
        console.print(Text(label, style="dim"), end="")
        console.file.flush()
        try:
            key = keys.read()
        except KeyboardInterrupt:  # Ctrl-C：结束分页，后续警告/文件尾仍会输出
            key = "q"
        console.print()
        if key in ("q", "Q", "\x04", ""):
            return None
        if key in ("b", "B", "k"):
            if p:
                return -1
            continue
        if key in (" ", "\r", "\n", "j", "J"):
            return 1
        # 其它键（方向键转义序列等）忽略，继续等待


def _show_segments(console: Console, records: list[models.Record], raw_mode: bool,
                   first: models.Record, limit: int) -> None:
    n = len(first.fields)
    if limit <= 0:
        _show_block(console, records, raw_mode, first, 0, n)
        return
    for s in range(0, n, limit):
        e = min(s + limit, n)
        if s:
            console.print()
            console.print(Text(f"── 接上 · 字段 {s + 1}-{e}/{n}（# 同上，同一批记录）",
                               style="cyan"))
        _show_block(console, records, raw_mode, first, s, e)


def _show_block(console: Console, records: list[models.Record], raw_mode: bool,
                first: models.Record, s: int, e: int) -> None:
    t = RichTable(box=box.MINIMAL_HEAVY_HEAD, header_style="bold cyan",
                  padding=(0, 1))
    t.add_column("#", justify="right", style="dim")
    for f in first.fields[s:e]:
        justify = "right" if (not raw_mode and f.type in _RIGHT_TYPES) else "left"
        t.add_column(f.name, justify=justify)
    for r in records:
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
