"""场景协议（基类）。

一个场景是"栈里的一层"：标题画面、世界、暂停菜单、胜负画面。

- ``modal``：为 True 时，本场景**下面的**场景收不到输入（如暂停菜单）。
- ``opaque``：为 True 时，不绘制本场景下面的场景（如标题画面）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pygame

    from src.app import App


class Scene:
    modal: bool = True
    opaque: bool = True

    def on_enter(self, app: "App") -> None:
        """被压入场景栈时调用。"""

    def on_exit(self, app: "App") -> None:
        """被移出场景栈时调用。与 ``on_enter`` 成对，适合订阅 / 退订事件。"""

    def handle_input(self, app: "App") -> bool:
        """处理本帧输入。返回 True 表示"输入到此为止"，不再往下传。"""
        return False

    def tick(self, app: "App") -> None:
        """模拟推进一个 tick。只有持有模拟状态的场景需要实现。"""

    def update(self, app: "App", dt: float) -> None:
        """每帧的表现更新（相机、界面动效）。``dt`` 是真实帧间隔，只影响表现。"""

    def draw(self, app: "App", surface: "pygame.Surface") -> None:
        """把本场景画到表面。"""

    def on_quit(self, app: "App") -> None:
        """退出流程：窗口关闭或玩家选择退出时调用，先于进程结束。需要保存的场景在这里保存。"""
