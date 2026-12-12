"""无头模式：不开窗口跑模拟并给出摘要 JSON（本模块不导入 pygame）。

用法：``main.py --headless --minutes 10 --speed 16 --seed 12345``
``speed`` 是"相当于多少倍速"：模拟的总 tick 数 = 分钟 × 60 × 倍速 × tick_hz。
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable

from src.core.metrics import process_metrics
from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import ProtoGame


def new_seed() -> int:
    """新种子的默认来源：操作系统的随机源。之后的全部随机都由它派生。"""
    return int.from_bytes(os.urandom(6), "big")


def run_headless(seed: int, minutes: float, speed: float = 1.0, bot: bool = True,
                 cells: int | None = None, rules=None,
                 on_tick: Callable[[ProtoGame], None] | None = None) -> dict[str, Any]:
    """跑一局无头模拟，返回摘要（纯数据，可直接 json 化）。"""
    game = ProtoGame(seed, rules=rules, cells=cells)
    builder = BuilderBot() if bot else None
    hz = game.rules.tick_hz
    max_ticks = max(1, int(round(minutes * 60.0 * speed * hz)))
    started = time.perf_counter()
    while not game.over and game.tick_no < max_ticks:
        if builder is not None:
            builder.act(game)
        game.tick()
        if on_tick is not None:
            on_tick(game)
    elapsed = time.perf_counter() - started
    metrics = process_metrics()
    peak = metrics.get("peak_working_set")
    private = metrics.get("private_bytes")
    summary = game.summary()
    summary.update({
        "mode": "headless", "seed": seed, "minutes": minutes, "speed": speed, "bot": bot,
        "status": "defeat" if game.over else "alive",
        "sim_minutes": round(game.tick_no / hz / 60.0, 2),
        "elapsed_s": round(elapsed, 3),
        "ticks_per_second": round(game.tick_no / elapsed, 1) if elapsed > 0 else None,
        "memory_peak_mb": round(peak / 1048576, 1) if peak else None,
        "private_mb": round(private / 1048576, 1) if private else None,
        "result": dict(game.result),
        "state_hash": game.state_hash(),
        "pygame_imported": "pygame" in sys.modules,
    })
    return summary
