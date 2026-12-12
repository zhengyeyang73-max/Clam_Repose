"""无头步进与回放（QA 接口 IF-02、IF-05）。

不依赖场景、渲染或任何引擎：给一个 ``GameState`` 和一串帧间隔，就能推进模拟。
用途：确定性测试、浸泡快进、Bug 复现、回放真实窗口记录的指令日志。

回放规则：逐条指令，先把状态推进到指令的 tick 戳，再执行同一个处理器。
运行时"先处理输入、后推进 tick"的顺序（`01-architecture.md` §5.1）保证了
"第 tick 个 tick 之后发出"在回放里落在同一个位置。
"""
from __future__ import annotations

from typing import Iterable

from src.core.clock import FixedStepClock
from src.core.commands import Command, read_commands
from src.sim.state import GameState


class HeadlessDriver:
    """把帧间隔换算成 tick 数并推进状态。"""

    def __init__(self, state: GameState, clock: FixedStepClock | None = None) -> None:
        self.state = state
        self.clock = clock if clock is not None else FixedStepClock.from_tunables(state.tunables)

    def frame(self, dt_seconds: float) -> int:
        """推进一帧，返回本帧执行的 tick 数。"""
        ticks = self.clock.advance(dt_seconds)
        self.state.advance(ticks)
        return ticks

    def run(self, frame_dts: Iterable[float]) -> int:
        """按给定的帧间隔序列推进，返回累计 tick 数。"""
        return sum(self.frame(dt) for dt in frame_dts)


def apply_command(state: GameState, command: Command) -> None:
    """把一条带 tick 戳的指令应用到状态上（先推进到它的 tick）。"""
    if command.tick < state.tick_index:
        raise ValueError(f"指令 {command.kind!r} 的 tick 戳 {command.tick} 早于当前状态 {state.tick_index}；"
                         "指令日志必须是递增的")
    state.advance(command.tick - state.tick_index)
    state.issue(command.kind, **command.args)


def replay(state: GameState, commands: Iterable[Command]) -> int:
    """依次应用指令，返回应用的条数。会话类指令（存档、读档等）不在模拟的处理器表里，
    调用方应先用 ``GameState.COMMANDS`` 过滤。"""
    applied = 0
    for command in commands:
        apply_command(state, command)
        applied += 1
    return applied


def replay_sim_commands(state: GameState, commands: Iterable[Command]) -> int:
    """只回放模拟指令，跳过会话指令（存档、读档、新游戏、设倍速）。"""
    return replay(state, (command for command in commands if command.kind in GameState.COMMANDS))
