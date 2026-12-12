"""App：帧编排、场景栈、退出流程。不依赖 pygame。

一帧的顺序是固定的（`01-architecture.md` §5.1、§6.2）：

    ① 自顶向下分发输入（场景在此发出指令）
    ② clock.advance(dt) 算出本帧的 tick 数，逐个 tick 调用场景
    ③ 场景的表现更新（相机等，用帧时间）
    ④ draw(surface)：从最上面的不透明场景开始往上画

"输入先于 tick"保证了暂停当帧生效、指令一定落在下一次 tick 之前。
"""
from __future__ import annotations

import time
from time import perf_counter
from typing import Callable

from src.core.clock import FixedStepClock
from src.core.config import Tunables
from src.core.events import EventBus
from src.core.input import InputState
from src.core.metrics import MetricsSink
from src.scenes.base import Scene


class App:
    def __init__(self, tunables: Tunables | None = None, metrics: MetricsSink | None = None,
                 clock: FixedStepClock | None = None) -> None:
        self.tunables = tunables if tunables is not None else Tunables()
        # 未指定时用 Tunables 的步长（完整版 10 Hz）；精简原型传入自己的时钟（P-PROTO-01）。
        self.clock = clock if clock is not None else FixedStepClock.from_tunables(self.tunables)
        self.events = EventBus()
        self.input = InputState()
        self.metrics = metrics
        self.time = 0.0              # 累计帧时间（秒）：只给表现层用，不进模拟
        self.fps = 0.0               # 由宿主每帧更新
        self.update_ms = 0.0         # 上一帧 frame() 的耗时
        self.draw_ms = 0.0           # 上一帧 draw() 的耗时
        self.tick_ms = 0.0           # 上一帧里全部 tick 的耗时
        self._wall_clock: Callable[[], float] = time.time
        self._scenes: list[Scene] = []

    # ---- 场景栈 ----
    @property
    def scenes(self) -> tuple[Scene, ...]:
        return tuple(self._scenes)

    @property
    def current(self) -> Scene | None:
        return self._scenes[-1] if self._scenes else None

    def push(self, scene: Scene) -> None:
        self._scenes.append(scene)
        scene.on_enter(self)

    def pop(self) -> Scene | None:
        if not self._scenes:
            return None
        scene = self._scenes.pop()
        scene.on_exit(self)
        return scene

    def replace(self, scene: Scene) -> None:
        """用新场景替换栈顶。"""
        self.pop()
        self.push(scene)

    # ---- 时间 ----
    def wall_time(self) -> float:
        """墙钟（秒）。只给自动保存计时与提示计时用；模拟代码禁止调用。"""
        return self._wall_clock()

    def set_wall_clock(self, clock: Callable[[], float]) -> None:
        """注入墙钟（测试用）。"""
        self._wall_clock = clock

    # ---- 帧编排 ----
    def frame(self, dt_seconds: float) -> int:
        """推进一帧，返回本帧执行的 tick 数。"""
        started = perf_counter()
        self._dispatch_input()
        ticks = self.clock.advance(dt_seconds)
        if ticks:
            tick_started = perf_counter()
            scenes = tuple(self._scenes)
            for _ in range(ticks):
                for scene in scenes:
                    scene.tick(self)
            self.tick_ms = (perf_counter() - tick_started) * 1000.0
            if self.metrics is not None:
                self.metrics.tick(self.tick_ms / ticks)
        else:
            self.tick_ms = 0.0
        for scene in tuple(self._scenes):
            scene.update(self, dt_seconds)
        if not self._scenes:
            raise SystemExit(0)          # 栈空即退出
        self.time += dt_seconds
        self.input.end_frame()
        self.update_ms = (perf_counter() - started) * 1000.0
        return ticks

    def draw(self, surface) -> None:
        """从最上面的不透明场景开始，一路画到栈顶。"""
        started = perf_counter()
        if not self._scenes:
            raise SystemExit(0)
        first = 0
        for index, scene in enumerate(self._scenes):
            if scene.opaque:
                first = index
        for scene in tuple(self._scenes[first:]):
            scene.draw(self, surface)
        self.draw_ms = (perf_counter() - started) * 1000.0

    def _dispatch_input(self) -> None:
        # 自顶向下；场景处理了，或它本身就是模态的，输入就不再往下传。
        for scene in reversed(tuple(self._scenes)):
            if scene.handle_input(self) or scene.modal:
                break

    # ---- 退出 ----
    def request_quit(self) -> None:
        """请求退出：自顶向下调用各场景的 on_quit（存档在这里发生），然后结束进程。"""
        for scene in reversed(tuple(self._scenes)):
            scene.on_quit(self)
        raise SystemExit(0)
