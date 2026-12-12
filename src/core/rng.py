"""计数器随机源（ADR-002）。

第 n 个取值只取决于 ``(seed, stream, n)``，所以随机源的"状态"就是一个整数计数器：
导出即保存，读档后从第 n+1 个继续，不会把开局那段随机序列重放一遍。
纯整数运算，与平台、与 Python 的哈希随机化都无关。
"""
from __future__ import annotations

from typing import Any, Sequence

_MASK64 = (1 << 64) - 1
_GOLDEN = 0x9E3779B97F4A7C15
_STREAM_SALT = 0xD1342543DE82EF95


def _mix(value: int) -> int:
    """SplitMix64 的最终混合函数：把一个整数搅成均匀的 64 位。"""
    value = (value + _GOLDEN) & _MASK64
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK64
    return value ^ (value >> 31)


def mix64(value: int) -> int:
    """整数哈希，返回 64 位无符号数。地形生成也用它。"""
    return _mix(value & _MASK64)


def seed_stream(seed: int, name: str) -> int:
    """由主种子派生出某条随机流的种子。同名同种子必得同值。"""
    return _mix((seed & _MASK64) ^ (_mix(sum((i + 1) * ord(ch) for i, ch in enumerate(name))) ))


def hash01(ix, iy, seed):
    """格子坐标 → [0, 1) 的浮点数（向量化，供地形生成使用）。"""
    import numpy as np

    u64 = np.uint64
    x = np.asarray(ix).astype(np.int64).astype(u64)
    y = np.asarray(iy).astype(np.int64).astype(u64)
    h = (x * u64(0x9E3779B97F4A7C15)) ^ (y * u64(0xC2B2AE3D27D4EB4F)) ^ u64(seed & 0xFFFFFFFF)
    h ^= h >> u64(31)
    h *= u64(0xBF58476D1CE4E5B9)
    h ^= h >> u64(29)
    h *= u64(0x94D049BB133111EB)
    h ^= h >> u64(32)
    return (h >> u64(11)).astype(np.float64) * (1.0 / (1 << 53))


class RngStream:
    """一条具名随机流。状态只有 ``counter``（已取用的个数）。"""

    __slots__ = ("seed", "name", "counter")

    def __init__(self, seed: int, name: str, counter: int = 0) -> None:
        if counter < 0:
            raise ValueError("随机源计数不能为负")
        self.seed = seed
        self.name = name
        self.counter = counter

    def random(self) -> float:
        """[0, 1) 的浮点数，53 位精度。"""
        self.counter += 1
        return (mix64(self.seed ^ (self.counter * _STREAM_SALT & _MASK64)) >> 11) * (1.0 / (1 << 53))

    def randrange(self, stop: int) -> int:
        """[0, stop) 的整数。"""
        if stop <= 0:
            raise ValueError("randrange 的上界必须为正")
        self.counter += 1
        return mix64(self.seed ^ (self.counter * _STREAM_SALT & _MASK64)) % stop

    def chance(self, probability: float) -> bool:
        """以给定概率返回 True。概率用 0–1 的小数表示。"""
        if not 0.0 <= probability <= 1.0:
            raise ValueError("概率必须在 0 到 1 之间")
        return self.random() < probability

    def choice(self, seq: Sequence[Any]) -> Any:
        if not seq:
            raise IndexError("不能从空序列中选择")
        return seq[self.randrange(len(seq))]


class RngStreams:
    """一个世界持有的全部随机流。按名字惰性建立，计数器随存档保存。"""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        self._streams: dict[str, RngStream] = {}

    def stream(self, name: str) -> RngStream:
        found = self._streams.get(name)
        if found is None:
            found = RngStream(seed_stream(self.seed, name), name)
            self._streams[name] = found
        return found

    def export(self) -> dict[str, int]:
        """各流的计数器。空流（从未取值）不导出。"""
        return {name: stream.counter for name, stream in sorted(self._streams.items()) if stream.counter}

    def load(self, data: dict[str, int]) -> None:
        self._streams.clear()
        for name, counter in data.items():
            self._streams[name] = RngStream(seed_stream(self.seed, name), name, int(counter))
