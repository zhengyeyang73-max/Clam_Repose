"""一帧内的语义输入快照。

场景只认识"动作名"（见 config.ACTIONS），不认识键码。键码到动作名的映射只存在于
platform/pgzero_host.py 的 KEYMAP，所以模拟、场景、界面都可以脱离键盘测试。

约定：``pressed`` / ``released`` / ``mouse_pressed`` / ``mouse_released`` / ``wheel`` /
``mouse_dx`` / ``mouse_dy`` 是"本帧发生过的边缘事件"，每帧结束时由 ``end_frame()`` 清空；
``held`` / ``mouse_held`` 是持续状态，窗口失焦时必须用 ``clear_held()`` 清掉，
否则会出现"松开按键后相机还在走"。
"""
from __future__ import annotations

from typing import Iterable


class InputState:
    __slots__ = ("held", "pressed", "released", "mouse_held", "mouse_pressed", "mouse_released",
                 "mouse_x", "mouse_y", "mouse_dx", "mouse_dy", "wheel")

    def __init__(self) -> None:
        self.held: set[str] = set()
        self.pressed: set[str] = set()
        self.released: set[str] = set()
        self.mouse_held: set[str] = set()
        self.mouse_pressed: set[str] = set()
        self.mouse_released: set[str] = set()
        self.mouse_x = 0
        self.mouse_y = 0
        self.mouse_dx = 0
        self.mouse_dy = 0
        self.wheel = 0

    # -- 键盘（已映射为动作名；None 表示这个键没有绑定）--
    def key_down(self, action: str | None) -> None:
        if action is None:
            return
        self.held.add(action)
        self.pressed.add(action)

    def key_up(self, action: str | None) -> None:
        if action is None:
            return
        self.held.discard(action)
        self.released.add(action)

    # -- 鼠标 --
    def mouse_down(self, button: str, x: int | None = None, y: int | None = None) -> None:
        self.mouse_held.add(button)
        self.mouse_pressed.add(button)
        if x is not None and y is not None:
            self.mouse_x, self.mouse_y = int(x), int(y)

    def mouse_up(self, button: str, x: int | None = None, y: int | None = None) -> None:
        self.mouse_held.discard(button)
        self.mouse_released.add(button)
        if x is not None and y is not None:
            self.mouse_x, self.mouse_y = int(x), int(y)

    def mouse_move(self, x: int, y: int, dx: int = 0, dy: int = 0) -> None:
        self.mouse_x, self.mouse_y = int(x), int(y)
        self.mouse_dx += int(dx)
        self.mouse_dy += int(dy)

    def add_wheel(self, delta: int) -> None:
        self.wheel += int(delta)

    # -- 查询 --
    def is_held(self, action: str) -> bool:
        return action in self.held

    def was_pressed(self, action: str) -> bool:
        return action in self.pressed

    def any_pressed(self, actions: Iterable[str]) -> bool:
        return not self.pressed.isdisjoint(actions)

    # -- 生命周期 --
    def clear_held(self) -> None:
        """窗口失焦时调用：操作系统可能不会再补发"松开"事件。"""
        self.held.clear()
        self.mouse_held.clear()

    def end_frame(self) -> None:
        self.pressed.clear()
        self.released.clear()
        self.mouse_pressed.clear()
        self.mouse_released.clear()
        self.wheel = 0
        self.mouse_dx = 0
        self.mouse_dy = 0
