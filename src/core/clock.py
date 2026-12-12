"""固定步长时钟（ADR-002）。

模拟以固定步长推进（默认 10 Hz），与渲染帧率解耦。累加器用整数微秒，
所以"3 倍速跑 60 秒"与"1 倍速跑 180 秒"得到的 tick 数逐位相等。

本类不读墙钟：dt 由调用者给出（窗口宿主给真实帧间隔，无头测试给任意节奏）。
"""
from __future__ import annotations

from typing import Iterable

from src.core.config import Tunables


class FixedStepClock:
    """把一串不均匀的帧间隔换算成每帧应执行的 tick 数。"""

    __slots__ = ("_step_us", "max_catchup", "max_frame_us", "_speed", "dropped_ticks", "_acc_us")

    def __init__(self, tick_hz: int = 10, max_catchup: int = 5, max_frame_dt: float = 0.25) -> None:
        if tick_hz <= 0:
            raise ValueError("tick_hz 必须为正")
        if not 1 <= max_catchup <= tick_hz:
            raise ValueError("max_catchup 必须在 1 到 tick_hz 之间")
        if max_frame_dt <= 0:
            raise ValueError("max_frame_dt 必须为正")
        self._step_us = 1_000_000 // tick_hz
        self.max_catchup = max_catchup
        self.max_frame_us = int(round(max_frame_dt * 1_000_000))
        self._speed = 1
        self.dropped_ticks = 0      # 因钳制而被丢弃的 tick 累计数
        self._acc_us = 0

    @classmethod
    def from_tunables(cls, tunables: Tunables) -> "FixedStepClock":
        return cls(tunables.tick_hz, tunables.max_catchup_ticks, tunables.max_frame_dt)

    @property
    def speed(self) -> int:
        """倍速档位：0 暂停，其余为正整数倍速（完整版用 1 / 3，原型用 1 / 2 / 4）。"""
        return self._speed

    @speed.setter
    def speed(self, value: int) -> None:
        if value not in (0, 1, 2, 3, 4):
            raise ValueError(f"倍速只能是 0 / 1 / 2 / 3 / 4，收到 {value!r}")
        self._speed = value

    @property
    def step_us(self) -> int:
        return self._step_us

    def advance(self, dt_seconds: float) -> int:
        """送入本帧的 dt，返回本帧应执行的 tick 数。"""
        dt_us = int(round(min(max(dt_seconds, 0.0), self.max_frame_us / 1_000_000) * 1_000_000))
        self._acc_us += dt_us * self._speed
        ticks, self._acc_us = divmod(self._acc_us, self._step_us)
        if ticks > self.max_catchup:
            # 掉帧严重时宁可让模拟变慢，也不能越补越多（"模拟变慢但不错乱"）。
            self.dropped_ticks += ticks - self.max_catchup
            ticks = self.max_catchup
            self._acc_us = 0
        return ticks

    def reset_accumulator(self) -> None:
        """清掉不足一个 tick 的零头（读档后调用）。"""
        self._acc_us = 0


def ticks_for(frame_dts: Iterable[float], speed: int = 1, tick_hz: int = 10) -> int:
    """按给定的帧间隔序列推进时钟，返回累计 tick 数（测试与无头步进用）。"""
    clock = FixedStepClock(tick_hz)
    clock.speed = speed
    return sum(clock.advance(dt) for dt in frame_dts)
