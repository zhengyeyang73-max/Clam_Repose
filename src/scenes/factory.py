"""组装：把状态、场景、存档、指令日志接在一起（组合根）。

谁依赖谁在这里一次性接好，其余模块只关心自己的职责。
"""
from __future__ import annotations

import os

from src.app import App
from src.core.clock import FixedStepClock
from src.core.commands import CommandLog
from src.core.config import Tunables
from src.core.metrics import MetricsSink
from src.core.paths import RuntimeDirs, resolve_dirs
from src.core.save import SaveFile
from src.scenes.boot import BootScene
from src.scenes.world import WorldScene
from src.sim.state import GameState


def new_seed() -> int:
    """新游戏的种子：取自操作系统的随机源。之后的一切随机都由它派生（ADR-002）。"""
    return int.from_bytes(os.urandom(4), "little")


def make_world(seed: int, tunables: Tunables | None = None, save_file: SaveFile | None = None,
               command_log: CommandLog | None = None) -> WorldScene:
    """开一局新游戏。指令日志的落点在这里接到状态上。"""
    state = GameState(seed, tunables)
    state.log_sink = command_log.append if command_log is not None else None
    return WorldScene(state, save_file=save_file, command_log=command_log)


def build_app(tunables: Tunables | None = None, dirs: RuntimeDirs | None = None, seed: int | None = None,
              metrics: MetricsSink | None = None, command_log: CommandLog | None = None,
              start: str = "boot", speed: int | None = None) -> App:
    """组装一个可运行的 App。

    ``start="world"`` 跳过标题画面直接进对局（冒烟与调试用）；默认从标题画面开始。
    ``speed`` 指定新游戏的初始倍速（1 或 3）。
    """
    tunables = tunables if tunables is not None else Tunables()
    seed = new_seed() if seed is None else seed

    def spawn(app: App) -> WorldScene:
        world = make_world(seed, tunables, save_file, command_log)
        if speed is not None:
            world.state.set_speed(speed)
            app.clock.speed = speed
        return world

    save_file = SaveFile((dirs or resolve_dirs()).save_path())
    app = App(tunables, metrics=metrics)
    if start == "world":
        app.push(spawn(app))
    else:
        app.push(BootScene(spawn, seed))
    return app


__all__ = ["build_app", "make_world", "new_seed", "FixedStepClock"]
