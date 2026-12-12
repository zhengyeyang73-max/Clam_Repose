"""系统间同步事件总线。

用途：让发布者不认识订阅者。例如 S5 战斗在建筑将受致命伤害时发布事件，
由 S8 物品决定是否用守护核心拦截，S5 不读取任何物品数据。

与 pgzero 的调度器相反：**订阅者的异常向上传播**，不让游戏带着坏状态继续跑。
"""
from __future__ import annotations

from typing import Any, Callable

Handler = Callable[..., Any]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = {}

    def subscribe(self, name: str, handler: Handler) -> None:
        self._handlers.setdefault(name, []).append(handler)

    def unsubscribe(self, name: str, handler: Handler) -> None:
        handlers = self._handlers.get(name)
        if handlers and handler in handlers:
            handlers.remove(handler)

    def publish(self, name: str, **data: Any) -> int:
        """同步调用全部订阅者，返回被调用的个数。遍历副本，允许订阅者在回调里退订。"""
        handlers = list(self._handlers.get(name, ()))
        for handler in handlers:
            handler(**data)
        return len(handlers)

    def clear(self, name: str | None = None) -> None:
        if name is None:
            self._handlers.clear()
        else:
            self._handlers.pop(name, None)

    def listener_count(self, name: str | None = None) -> int:
        if name is None:
            return sum(len(handlers) for handlers in self._handlers.values())
        return len(self._handlers.get(name, ()))
