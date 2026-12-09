"""table 视图分页渲染：终端自动分页与翻页键。"""

from rich.console import Console

from structview import models
from structview.render import table as table_mod


def make_result(n: int) -> models.ParseResult:
    res = models.ParseResult()
    res.records = [
        models.Record(index=i, fields=[
            models.Field(name="A", type="str", value=f"v{i}"),
            models.Field(name="B", type="int", value=str(i)),
        ])
        for i in range(1, n + 1)
    ]
    return res


def terminal() -> Console:
    # 固定尺寸的伪终端：height=10 → 自动每页 3 条，10 条共 4 页
    return Console(force_terminal=True, color_system=None, width=100, height=10)


class FakeKeys:
    def __init__(self, keys):
        self._keys = iter(keys)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def read(self):
        return next(self._keys)


def fake_keys(monkeypatch, keys):
    monkeypatch.setattr(table_mod, "KeyReader", lambda: FakeKeys(keys))


def test_auto_paging_renders_only_visited_pages(monkeypatch, capsys):
    fake_keys(monkeypatch, [" ", "j", "q"])
    table_mod.show_table(terminal(), make_result(10))
    out = capsys.readouterr().out
    assert "第 1/4 页 · 记录 1-3/10" in out
    assert "第 3/4 页 · 记录 7-9/10" in out
    assert "第 4/4 页" not in out


def test_prev_key_goes_back(monkeypatch, capsys):
    fake_keys(monkeypatch, [" ", "b", "q"])
    table_mod.show_table(terminal(), make_result(10))
    out = capsys.readouterr().out
    assert out.count("第 1/4 页") == 2   # 第 2 页按 b 回到第 1 页
    assert out.count("第 2/4 页") == 1
    assert "第 3/4 页" not in out


def test_eof_stops_after_current_page(monkeypatch, capsys):
    fake_keys(monkeypatch, [""])
    table_mod.show_table(terminal(), make_result(10))
    out = capsys.readouterr().out
    assert "第 1/4 页" in out and "第 2/4 页" not in out


def test_page_size_zero_disables_auto_paging(monkeypatch, capsys):
    fake_keys(monkeypatch, [" "])
    table_mod.show_table(terminal(), make_result(10), page_size=0)
    out = capsys.readouterr().out
    assert "页" not in out
    assert "v10" in out                  # 全部记录一次性输出
