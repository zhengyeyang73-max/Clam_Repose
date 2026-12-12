"""长时浸泡（只给无头模式与测试用；本模块不导入 pygame）。

真实对局在约 1 小时模拟时间内就会陷落，跑不到"挂机一下午"的时长。所以浸泡用一份**总督府打不死**的规则
（``soak_rules``：只改 Rules 里的总督府生命与开局资源），其余模拟代码一行不改——波次、寻路、战斗、
死亡清理、随机源走的都是玩家实际走的那条路径。后半程战场长期满员（敌人 200 / 士兵上限 / 40 座哨塔），
是对 CPU 与内存最不友好的状态，也正是要泡的状态。

    main.py --headless --soak --soak-hours 4 --soak-seeds 1,777,99999 --soak-out docs/evidence/soak

每个种子一个独立进程并行跑；按 ``segments`` 等分模拟时间，每段结束采样一次进程资源与模拟规模，
并对每 tick 耗时给出均值 / p50 / p95 / 最大值，最后对内存、句柄、耗时做趋势对比。
"""
from __future__ import annotations

import gc
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from typing import Any

from src.core.metrics import percentile, process_metrics
from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import HQ, ProtoGame, Rules

SOAK_HQ_HP = 10 ** 12          # 总督府生命：按"200 只后期敌人连续打 24 小时"的量级留足余量


def soak_rules(base: Rules | None = None) -> Rules:
    """浸泡规则：总督府打不死、资源给足（只在测试与浸泡里用，玩家对局永远是默认规则）。"""
    rules = base if base is not None else Rules.from_params()
    hq = replace(rules.buildings[HQ], hp=SOAK_HQ_HP)
    return replace(rules, buildings={**rules.buildings, HQ: hq}, start_wood=1.0e9, start_ore=1.0e9)


def parse_seeds(text: str) -> list[int]:
    seeds = []
    for item in str(text).replace("，", ",").split(","):
        item = item.strip()
        if item:
            seeds.append(int(item))
    return seeds or [1]


def megabytes(value: int | None) -> float | None:
    return round(value / 1048576, 2) if value else None


def dist_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {"n": len(values), "mean": round(sum(values) / len(values), 4),
            "p50": percentile(values, 0.5), "p95": percentile(values, 0.95), "max": round(max(values), 4)}


def check_invariants(game: ProtoGame) -> list[str]:
    """这一刻的不变量：任何一条不成立都是真缺陷（对象泄漏、上限失效、数值坏掉）。"""
    rules = game.rules
    problems = []
    total = len(game.buildings) + len(game.soldiers) + len(game.enemies)
    if len(game.by_id) != total:
        problems.append(f"by_id 有 {len(game.by_id)} 项，但对象只有 {total} 个（有对象死了没摘掉）")
    if len(game.enemies) > rules.enemies_max:
        problems.append(f"敌人 {len(game.enemies)} 超过上限 {rules.enemies_max}")
    if len(game.soldiers) > rules.soldiers_max:
        problems.append(f"士兵 {len(game.soldiers)} 超过上限 {rules.soldiers_max}")
    if len(game.buildings) > rules.buildings_max:
        problems.append(f"建筑 {len(game.buildings)} 超过上限 {rules.buildings_max}")
    if len(game.events) > rules.events_max:
        problems.append(f"事件队列 {len(game.events)} 超过上限 {rules.events_max}")
    if rules.pending_max and len(game.pending) > rules.pending_max:
        problems.append(f"待刷队列 {len(game.pending)} 超过上限 {rules.pending_max}")
    if game.hq is None or game.hq.hp <= 0:
        problems.append("总督府没了（浸泡规则下不该发生）")
    for name in ("wood", "ore"):
        if not math.isfinite(game.res[name]):
            problems.append(f"资源 {name} 不是有限数")
    if ProtoGame.live_count() != 1:
        problems.append(f"进程里活着 {ProtoGame.live_count()} 个对局对象（应为 1）")
    return problems


def _snapshot(game: ProtoGame, tick_ms: list[float], started: float, index: int) -> dict[str, Any]:
    metrics = process_metrics()
    elapsed = time.perf_counter() - started
    return {
        "segment": index,
        "sim_minutes": round(game.tick_no / game.rules.tick_hz / 60.0, 2),
        "wave": game.wave,
        "elapsed_s": round(elapsed, 1),
        "private_mb": megabytes(metrics["private_bytes"]),
        "working_mb": megabytes(metrics["working_set"]),
        "peak_working_mb": megabytes(metrics["peak_working_set"]),
        "handles": metrics["handles"],
        "gdi_objects": metrics["gdi_objects"],
        "user_objects": metrics["user_objects"],
        "threads": metrics["threads"],
        "gc_garbage": len(gc.garbage),
        "enemies": len(game.enemies),
        "soldiers": len(game.soldiers),
        "buildings": len(game.buildings),
        "by_id": len(game.by_id),
        "pending": len(game.pending),
        "waves_open": len(game.wave_left),
        "events": len(game.events),
        "occupied_cells": len(game.occ),
        "grid_buckets": len(game.egrid) + len(game.sgrid),
        "kills": game.kills,
        "tick_ms": dist_stats(tick_ms),
        "ticks_per_second": round(len(tick_ms) / (sum(tick_ms) / 1000.0), 1) if sum(tick_ms) > 0 else None,
    }


def trend_of(samples: list[dict[str, Any]], key: str, time_key: str = "sim_minutes") -> dict[str, Any]:
    """某个量随时间的趋势：首尾值、线性回归斜率（每小时）、首三分之一 / 末三分之一均值、最小值与最大值。

    ``time_key`` 是时间轴字段（分钟）：无头浸泡用模拟时间，渲染浸泡用等效游玩时间（重开后模拟时间会归零）。
    第一个采样点不参与回归（它含启动期的一次性分配），只作为 ``first`` 报告。
    """
    points = [(s[time_key] / 60.0, s[key]) for s in samples
              if s.get(key) is not None and s.get(time_key, 0.0) > samples[0][time_key]]
    first = samples[0].get(key)
    last = samples[-1].get(key)
    if not points or first is None or last is None:
        return {"first": first, "last": last}
    mean_x = sum(x for x, _ in points) / len(points)
    mean_y = sum(y for _, y in points) / len(points)
    denom = sum((x - mean_x) ** 2 for x, _ in points)
    slope = round(sum((x - mean_x) * (y - mean_y) for x, y in points) / denom, 4) if denom > 0 else None
    third = max(1, len(points) // 3)
    head = sum(y for _, y in points[:third]) / third
    tail = sum(y for _, y in points[-third:]) / len(points[-third:])
    return {"first": first, "last": last, "delta": round(last - first, 4),
            "head_mean": round(head, 4), "tail_mean": round(tail, 4), "tail_over_head": round(tail / head, 3) if head else None,
            "slope_per_hour": slope, "min": min(p[1] for p in points), "max": max(p[1] for p in points)}


def run_soak(seed: int, hours: float, segments: int = 10, bot: bool = True, rules: Rules | None = None,
             on_segment=None) -> dict[str, Any]:
    """单种子浸泡：跑满 ``hours`` 小时模拟时间，返回纯数据报告。"""
    started = time.perf_counter()
    game = ProtoGame(seed, rules=soak_rules(rules))
    builder = BuilderBot() if bot else None
    hz = game.rules.tick_hz
    total_ticks = max(1, int(round(float(hours) * 3600.0 * hz)))
    segments = max(1, int(segments))
    per_segment = max(1, total_ticks // segments)
    samples: list[dict[str, Any]] = []
    violations: list[str] = []
    tick_ms: list[float] = []
    clock = time.perf_counter
    cpu_clock = time.process_time
    index = 0
    while index < segments and not game.over:
        tick_ms.clear()
        seg_wall, seg_cpu = clock(), cpu_clock()
        target = game.tick_no + (per_segment if index < segments - 1 else total_ticks - index * per_segment)
        while game.tick_no < target and not game.over:
            if builder is not None:
                builder.act(game)
            t0 = clock()
            game.tick()
            tick_ms.append((clock() - t0) * 1000.0)
        sample = _snapshot(game, tick_ms, started, index)
        sample["wall_s"] = round(clock() - seg_wall, 2)
        sample["cpu_s"] = round(cpu_clock() - seg_cpu, 2)
        # 进程拿到的 CPU 时间占墙钟的比例：明显小于 1 说明这段是被别的进程 / 系统抢了 CPU，单 tick 的长停顿不是模拟自己造成的
        sample["cpu_share"] = round(sample["cpu_s"] / sample["wall_s"], 3) if sample["wall_s"] > 0 else None
        samples.append(sample)
        violations.extend(f"[seed {seed} 段 {index} tick {game.tick_no}] {text}" for text in check_invariants(game))
        if on_segment is not None:
            on_segment(sample)
        index += 1
    gc.collect()
    tick_series = [s["tick_ms"]["mean"] for s in samples if s["tick_ms"].get("mean")]
    report: dict[str, Any] = {
        "mode": "headless-soak", "seed": seed, "requested_hours": hours, "segments": segments, "bot": bot,
        "status": "ok" if not game.over else "ended",
        "ticks": game.tick_no, "sim_minutes": round(game.tick_no / hz / 60.0, 2),
        "sim_hours": round(game.tick_no / hz / 3600.0, 3),
        "elapsed_s": round(time.perf_counter() - started, 1),
        "ticks_per_second": round(game.tick_no / (time.perf_counter() - started), 1),
        "pygame_imported": "pygame" in sys.modules,
        "peak_entities": dict(game.peak), "final": game.summary(),
        "samples": samples,
        "trend": {
            "private_mb": trend_of(samples, "private_mb"), "working_mb": trend_of(samples, "working_mb"),
            "handles": trend_of(samples, "handles"),
            "tick_ms_mean": trend_of([{"sim_minutes": s["sim_minutes"], "tick_ms": s["tick_ms"].get("mean")} for s in samples], "tick_ms"),
            "tick_ms_p95": trend_of([{"sim_minutes": s["sim_minutes"], "tick_ms": s["tick_ms"].get("p95")} for s in samples], "tick_ms"),
            "enemies": trend_of(samples, "enemies"), "soldiers": trend_of(samples, "soldiers"),
            "by_id": trend_of(samples, "by_id"), "pending": trend_of(samples, "pending"),
            "waves_open": trend_of(samples, "waves_open"),
        },
        "invariant_violations": violations,
        "gc_garbage_after_collect": len(gc.garbage),
        "live_games_after_run": ProtoGame.live_count(),
    }
    del game, builder
    return report


def _job(args) -> dict[str, Any]:
    seed, hours, segments = args
    return run_soak(seed, hours, segments)


def run_soak_suite(seeds: list[int], hours: float, segments: int = 10, workers: int = 0,
                   out_dir: str | None = None) -> dict[str, Any]:
    """多个种子各占一个进程并行浸泡，再汇总。``out_dir`` 给了就把报告落盘成 ``headless-soak.json``。"""
    seeds = list(seeds)
    started = time.perf_counter()
    if workers <= 1 or len(seeds) == 1:
        runs = [run_soak(seed, hours, segments) for seed in seeds]
    else:
        with ProcessPoolExecutor(max_workers=min(len(seeds), workers)) as pool:
            runs = list(pool.map(_job, [(seed, hours, segments) for seed in seeds]))
    report = {
        "mode": "headless-soak", "requested_hours": hours, "segments": segments, "seeds": seeds,
        "elapsed_s": round(time.perf_counter() - started, 1),
        "min_sim_hours": round(min(run["sim_hours"] for run in runs), 3),
        "max_invariant_violations": max(len(run["invariant_violations"]) for run in runs),
        "verdict": verdict(runs),
        "runs": runs,
    }
    if out_dir:
        import json
        import os
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "headless-soak.json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
    return report


def verdict(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """按固定口径给出"有没有持续增长"的判断（阈值写在这里，证据里同时保留原始数字）。

    - 内存：私有字节回归斜率 ≤ 2 MB / 模拟小时，且末段均值不超过首段 1.5 倍；
    - 句柄：首尾变化 ≤ 2；
    - 实体：每个采样的敌人 / 士兵 / 建筑都不超过 P-PROTO-06 的上限，对象索引与对象数一致（不变量零违例）。
    """
    def slope(run: dict[str, Any]) -> float:
        return run["trend"]["private_mb"].get("slope_per_hour") or 0.0     # 样本太少算不出斜率时按 0

    def ratio(run: dict[str, Any]) -> float:
        return run["trend"]["private_mb"].get("tail_over_head") or 1.0

    memory_ok = all(slope(run) <= 2.0 and ratio(run) <= 1.5 for run in runs)
    handles_ok = all(abs(run["trend"]["handles"].get("delta") or 0) <= 2 for run in runs)
    return {
        "no_memory_growth": memory_ok,
        "no_handle_growth": handles_ok,
        "invariants_hold": all(not run["invariant_violations"] for run in runs),
        "all_reached_requested_hours": all(run["sim_hours"] >= run["requested_hours"] * 0.999 for run in runs),
    }
