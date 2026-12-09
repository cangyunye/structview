"""终端分页输入：分页期间保持 cbreak，读取单个按键（无需回车）。

table 视图在终端里自动分页时用。优先从 /dev/tty 读键：`sv read -` 等场景下
stdin 已被数据读取占用，不能再拿它当键盘。cbreak 覆盖整个翻页会话而不是单次
read，避免用户在渲染下一页时按键（typeahead）被行缓冲吞掉。

拿不到可交互终端时 read() 返回空串，调用方按“不再翻页”处理（只显示当前页）。
"""

from __future__ import annotations

import sys

try:
    import termios
    import tty
except ImportError:  # Windows：没有 termios，退化为按行读
    termios = None
    tty = None


class KeyReader:
    """进入时切 cbreak，退出时恢复终端属性；不可交互时 read() 返回空串。"""

    def __init__(self) -> None:
        self._stream = None
        self._saved = None

    def __enter__(self) -> "KeyReader":
        stream = None
        try:
            stream = open("/dev/tty", "r", encoding="utf-8", errors="replace")
        except OSError:
            if sys.stdin.isatty():
                stream = sys.stdin
        if stream is not None and stream.isatty():
            self._stream = stream
            if termios is not None:
                self._saved = termios.tcgetattr(stream.fileno())
                # TCSANOW 保留进入分页前已输入的按键（setcbreak 缺省 TCSAFLUSH 会丢弃）
                tty.setcbreak(stream.fileno(), termios.TCSANOW)
        elif stream is not None and stream is not sys.stdin:
            stream.close()
        return self

    def read(self) -> str:
        if self._stream is None:
            return ""
        try:
            if termios is None:
                line = self._stream.readline()
                return line[:1] if line else ""
            return self._stream.read(1)
        except (OSError, ValueError):
            return ""

    def close(self) -> None:
        if self._stream is None:
            return
        if self._saved is not None:
            try:
                termios.tcsetattr(self._stream.fileno(), termios.TCSADRAIN, self._saved)
            except (OSError, ValueError):
                pass
        if self._stream is not sys.stdin:
            try:
                self._stream.close()
            except OSError:
                pass
        self._stream = None
        self._saved = None

    def __exit__(self, *exc) -> None:
        self.close()
