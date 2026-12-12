"""进程指标采样与指标落盘（QA 接口 IF-06、IF-14；QA 测试策略 §3.3）。

本模块是 src/ 里唯一允许使用 ctypes 的地方（合规门豁免），且只调用只读的系统查询：
``GetCurrentProcess``、``GetProcessHandleCount``、``K32GetProcessMemoryInfo``、``GetGuiResources``。

落盘内容（都写在日志目录下，每个进程启动时重置，所以不会随游玩次数无限增长）：

- ``metrics.jsonl``  每 5 秒一行：进程内存、句柄、GDI / USER 对象、线程数，加上调用方提供的
  模拟与世界计数（tick、倍速、掉 tick、实体数、区块数、缓存占用……）。
- ``frames.jsonl``   每 60 秒一行：这一分钟帧间隔与 update / draw / tick 耗时的分位数，
  以及超过 33.4 ms、100 ms 的帧数。
- ``summary.json``   结束时一次：全程汇总与内存的"基线 / 终值 / 增量 / 分段趋势"。

内存是否有界的**判定**不在这里做，留给 QA 的脚本（QA §3.3）；这里只给出实际值。
指标只用于观测：采不到就返回 None，绝不让它影响游戏。
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
from collections import deque
from typing import Any, Callable

from src.core.commands import wall_time_ms

METRICS_FILE = "metrics.jsonl"
FRAMES_FILE = "frames.jsonl"
SUMMARY_FILE = "summary.json"
METRICS_ROTATE_BYTES = 8 * 1024 * 1024      # metrics.jsonl 超过此大小就轮转一份
SLOW_FRAME_MS = 33.4
STALL_FRAME_MS = 100.0

_windows: tuple[Any, Any, Any] | None = None


def process_metrics() -> dict[str, int | None]:
    """当前进程的资源占用。不支持的平台或查询失败时，对应项为 None。"""
    result: dict[str, int | None] = {
        "private_bytes": None, "working_set": None, "peak_working_set": None,
        "handles": None, "gdi_objects": None, "user_objects": None,
        "threads": threading.active_count(),
    }
    if sys.platform != "win32":
        return result
    try:
        import ctypes
        from ctypes import wintypes

        global _windows
        if _windows is None:
            class _Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                            ("PrivateUsage", ctypes.c_size_t)]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
            user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            user32.GetGuiResources.restype = wintypes.DWORD
            _windows = (kernel32, user32, _Counters)
        kernel32, user32, counters_class = _windows
        handle = kernel32.GetCurrentProcess()
        handles = wintypes.DWORD()
        kernel32.GetProcessHandleCount(handle, ctypes.byref(handles))
        counters = counters_class()
        counters.cb = ctypes.sizeof(counters_class)
        kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        result.update(
            private_bytes=counters.PrivateUsage,
            working_set=counters.WorkingSetSize,
            peak_working_set=counters.PeakWorkingSetSize,
            handles=handles.value,
            gdi_objects=user32.GetGuiResources(handle, 0),
            user_objects=user32.GetGuiResources(handle, 1),
        )
    except Exception:
        # 指标只是观测手段：采不到就保持 None，不能影响游戏。
        return result
    return result


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(p * len(ordered)) - 1))
    return round(ordered[index], 3)


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "p99": None, "max": None}
    return {"n": len(values), "p50": percentile(values, 0.5), "p95": percentile(values, 0.95),
            "p99": percentile(values, 0.99), "max": round(max(values), 3)}


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    return round(percentile(values, 0.5), 3)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


class MetricsSink:
    """收集帧与 tick 的耗时，按固定节奏写成三份文件。

    ``log_dir`` 为 None 时只累计计数、不写文件（无头测试用）。
    ``collect`` 是调用方提供的回调，返回模拟与世界的计数（必须是纯数据）。
    时间轴用调用方传入的 ``now``（单调时钟，秒），不读墙钟，测试可以快进。
    """

    def __init__(self, log_dir: str | None, collect: Callable[[], dict[str, Any]] | None = None,
                 interval_s: float = 5.0, window_s: float = 60.0) -> None:
        self._dir = log_dir
        self._collect = collect
        self._interval_s = interval_s
        self._window_s = window_s
        self._start: float | None = None
        self._last_now: float | None = None
        self._next_metrics = 0.0
        self._window_end = 0.0
        self._intervals: list[float] = []
        self._updates: list[float] = []
        self._draws: list[float] = []
        self._ticks: list[float] = []
        self._samples: list[dict[str, Any]] = []
        self._tail: deque[dict[str, Any]] = deque(maxlen=20)
        self._window_p50: list[float] = []
        self._window_p99: list[float] = []
        self._window_update_p50: list[float] = []
        self._window_draw_p50: list[float] = []
        self._window_draw_p95: list[float] = []
        self._window_tick_p99: list[float] = []
        self._total_frames = 0
        self._over_slow = 0
        self._over_stall = 0
        self._max_interval = 0.0
        self._closed = False
        if log_dir is not None:
            os.makedirs(log_dir, exist_ok=True)
            for name in (METRICS_FILE, FRAMES_FILE):
                with open(os.path.join(log_dir, name), "w", encoding="utf-8", newline="\n"):
                    pass

    @property
    def enabled(self) -> bool:
        return self._dir is not None

    # -- 采样 --
    def frame(self, interval_ms: float, update_ms: float = 0.0, draw_ms: float = 0.0) -> None:
        """每帧调用一次：帧间隔与本帧的 update / draw 耗时（毫秒）。"""
        self._total_frames += 1
        self._intervals.append(max(0.0, float(interval_ms)))
        self._updates.append(max(0.0, float(update_ms)))
        self._draws.append(max(0.0, float(draw_ms)))
        if interval_ms > SLOW_FRAME_MS:
            self._over_slow += 1
        if interval_ms > STALL_FRAME_MS:
            self._over_stall += 1
        if interval_ms > self._max_interval:
            self._max_interval = float(interval_ms)

    def tick(self, tick_ms: float) -> None:
        """每执行一个 tick 调用一次。"""
        self._ticks.append(max(0.0, float(tick_ms)))

    def poll(self, now: float) -> bool:
        """每帧调用：到点就写指标行或帧统计行。返回本次是否写了指标行。"""
        if self._dir is None:
            return False
        if self._start is None:
            self._start = now
            self._next_metrics = now + self._interval_s
            self._window_end = now + self._window_s
        self._last_now = now
        wrote = False
        if now >= self._next_metrics:
            while self._next_metrics <= now:
                self._next_metrics += self._interval_s
            self._write_metrics(now)
            wrote = True
        if now >= self._window_end:
            self._window_end = now + self._window_s
            self._write_frames(now)
        return wrote

    # -- 落盘 --
    def _elapsed(self, now: float) -> float:
        return round(now - (self._start or now), 3)

    def _write_metrics(self, now: float) -> None:
        collected = self._collect() if self._collect else {}
        record: dict[str, Any] = {"t": wall_time_ms(), "monotonic_s": self._elapsed(now)}
        record.update(collected or {})
        record.update(process_metrics())
        self._samples.append({"monotonic_s": record["monotonic_s"],
                              "private_bytes": record.get("private_bytes")})
        self._tail.append(record)
        self._append(METRICS_FILE, record)

    def _write_frames(self, now: float) -> None:
        interval, update, draw, tick = _stats(self._intervals), _stats(self._updates), _stats(self._draws), _stats(self._ticks)
        self._window_p50.append(interval["p50"] or 0.0)
        self._window_p99.append(interval["p99"] or 0.0)
        self._window_update_p50.append(update["p50"] or 0.0)
        self._window_draw_p50.append(draw["p50"] or 0.0)
        self._window_draw_p95.append(draw["p95"] or 0.0)
        self._window_tick_p99.append(tick["p99"] or 0.0)
        record = {
            "t": wall_time_ms(), "monotonic_s": self._elapsed(now), "frames": len(self._intervals),
            "interval_ms": interval,
            "over_33_4_ms": sum(1 for value in self._intervals if value > SLOW_FRAME_MS),
            "over_100_ms": sum(1 for value in self._intervals if value > STALL_FRAME_MS),
            "update_ms": update, "draw_ms": draw, "tick_ms": tick,
        }
        self._intervals.clear()
        self._updates.clear()
        self._draws.clear()
        self._ticks.clear()
        self._append(FRAMES_FILE, record)

    def _append(self, name: str, record: dict[str, Any]) -> None:
        assert self._dir is not None
        path = os.path.join(self._dir, name)
        try:
            if name == METRICS_FILE and os.path.getsize(path) > METRICS_ROTATE_BYTES:
                os.replace(path, path.replace(".jsonl", ".1.jsonl"))
            with open(path, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError:
            # 磁盘满或目录只读：指标写不进去也不能让游戏停下来。
            return

    def memory_summary(self, baseline_window_s: float = 300.0) -> dict[str, Any]:
        """按 QA §3.3 的口径给出内存曲线的摘要。样本不足时只报告样本数。

        预热期取运行时长的六分之一；运行满 30 分钟时夹在 5 到 30 分钟之间（QA 的口径），
        更短的运行直接用六分之一，这样冒烟与短浸泡也有数可看。
        """
        points = [(s["monotonic_s"], s["private_bytes"]) for s in self._samples
                  if s.get("private_bytes") is not None]
        if len(points) < 3:
            return {"samples": len(points)}
        start, end = points[0][0], points[-1][0]
        duration = end - start
        warmup = duration / 6.0
        if duration >= 1800.0:
            warmup = min(max(warmup, 300.0), 1800.0)
        after = [(t, v) for t, v in points if t >= start + warmup]
        if not after:
            return {"samples": len(points), "warmup_s": round(warmup, 1)}
        window = min(baseline_window_s, max((end - start - warmup), 1.0))
        baseline = _mean([v for t, v in after if t < start + warmup + window])
        final = _mean([v for t, v in after if t >= end - window])
        span = end - (start + warmup)
        segments: list[float | None] = []
        for index in range(4):
            low = start + warmup + span * index / 4.0
            high = start + warmup + span * (index + 1) / 4.0
            segments.append(_mean([v for t, v in after if low <= t < high] or
                                  ([after[-1][1]] if index == 3 else [])))
        usable = [(start + warmup + span * (i + 0.5) / 4.0 / 3600.0, m) for i, m in enumerate(segments) if m is not None]
        slope = None
        if len(usable) >= 2:
            mean_x = sum(x for x, _ in usable) / len(usable)
            mean_y = sum(y for _, y in usable) / len(usable)
            denom = sum((x - mean_x) ** 2 for x, _ in usable)
            if denom > 0:
                slope = round(sum((x - mean_x) * (y - mean_y) for x, y in usable) / denom, 1)
        return {
            "samples": len(points), "warmup_s": round(warmup, 1), "baseline_window_s": round(window, 1),
            "baseline_private_bytes": round(baseline, 1) if baseline is not None else None,
            "final_private_bytes": round(final, 1) if final is not None else None,
            "growth_bytes": round(final - baseline, 1) if baseline is not None and final is not None else None,
            "segment_means_private_bytes": [round(m, 1) if m is not None else None for m in segments],
            "slope_bytes_per_hour": slope,
        }

    def close(self, extra: dict[str, Any] | None = None) -> str | None:
        """写出 summary.json。可重复调用；只有第一次写。"""
        if self._dir is None or self._closed:
            return None
        self._closed = True
        duration = self._elapsed(self._last_now) if self._last_now is not None else 0.0
        last = self._tail[-1] if self._tail else {}
        summary = {
            "t": wall_time_ms(),
            "duration_s": duration,
            "frames": self._total_frames,
            "fps_mean": round(self._total_frames / duration, 2) if duration > 0 else None,
            "frames_per_window": len(self._window_p50),
            "interval_p50_median_ms": _median(self._window_p50),
            "interval_p99_max_ms": round(max(self._window_p99), 3) if self._window_p99 else None,
            "interval_max_ms": round(self._max_interval, 3),
            "over_33_4_ms": self._over_slow,
            "over_100_ms": self._over_stall,
            "update_p50_median_ms": _median(self._window_update_p50),
            "draw_p50_median_ms": _median(self._window_draw_p50),
            "draw_p95_max_ms": round(max(self._window_draw_p95), 3) if self._window_draw_p95 else None,
            "tick_p99_max_ms": round(max(self._window_tick_p99), 3) if self._window_tick_p99 else None,
            "memory": self.memory_summary(),
            "last_counters": {key: value for key, value in last.items()
                              if key not in ("t", "monotonic_s")},
        }
        if extra:
            summary["extra"] = extra
        path = os.path.join(self._dir, SUMMARY_FILE)
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(summary, handle, ensure_ascii=False, indent=1, sort_keys=True)
        except OSError:
            return None
        return path

    def tail(self, count: int = 20) -> list[dict[str, Any]]:
        """最近若干条指标记录（给崩溃现场用）。"""
        return list(self._tail)[-count:]
