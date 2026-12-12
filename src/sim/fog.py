"""迷雾位图（系统 GDD §6.3）。

原型是两态、永久揭开：未探索 = 不透明迷雾，已探索 = 无遮罩。

存储：每 16 × 16 格一个"区域"，256 位装进 32 字节；从未揭开的区域不入表。
存档时每个区域做游程编码（RLE），所以探索 200 × 200 格也只有几 KB。

渲染层需要知道哪些缓存块受揭雾影响：每次揭雾，把受影响范围所在的 8 × 8 块及其
八个邻块记为"脏"，由渲染器取走（``take_dirty``）并重建对应遮罩。
"""
from __future__ import annotations

from itertools import groupby
from typing import Any, Iterable

DEFAULT_REGION_CELLS = 16
DEFAULT_BLOCK_CELLS = 8

DirtyBlocks = set[tuple[int, int]]
RegionKey = tuple[int, int]


def _encode(data: bytes, bits: int) -> list[int]:
    """位序列 → 交替游程，从"连续多少个 0"开始。位序：低位在前，与字节序一致。"""
    value = int.from_bytes(data, "little")
    stream = bin(value)[2:][::-1].zfill(bits)
    return [len(list(run)) for _, run in groupby(stream)]


def _decode(runs: Iterable[int], bits: int) -> bytes:
    position = total = 0
    value = 0
    bit = 0
    for run in runs:
        if not isinstance(run, int) or isinstance(run, bool) or run < 0:
            raise ValueError("游程必须是非负整数")
        if bit:
            value |= ((1 << run) - 1) << position
        position += run
        total += run
        bit ^= 1
    if total != bits:
        raise ValueError(f"游程总长 {total} 与区域位数 {bits} 不符")
    return value.to_bytes(bits // 8, "little")


def _popcount(data: bytes) -> int:
    return sum(bin(byte).count("1") for byte in data)


class FogMap:
    __slots__ = ("region_cells", "block_cells", "_bits", "_bytes", "_region_shift", "_block_shift",
                 "_regions", "_dirty", "explored_cells")

    def __init__(self, region_cells: int = DEFAULT_REGION_CELLS, block_cells: int = DEFAULT_BLOCK_CELLS) -> None:
        if region_cells <= 0 or region_cells % 8:
            raise ValueError("迷雾区域边长必须是 8 的倍数")
        if block_cells <= 0 or block_cells & (block_cells - 1):
            raise ValueError("缓存块边长必须是 2 的幂")
        self.region_cells = region_cells
        self.block_cells = block_cells
        self._bits = region_cells * region_cells
        self._bytes = self._bits // 8
        self._region_shift = region_cells.bit_length() - 1
        self._block_shift = block_cells.bit_length() - 1
        self._regions: dict[RegionKey, bytearray] = {}
        self._dirty: DirtyBlocks = set()
        self.explored_cells = 0

    # -- 查询 --
    def is_explored(self, tx: int, ty: int) -> bool:
        region = self._regions.get((tx >> self._region_shift, ty >> self._region_shift))
        if region is None:
            return False
        index = ((ty & (self.region_cells - 1)) << self._region_shift) | (tx & (self.region_cells - 1))
        return bool(region[index >> 3] & (1 << (index & 7)))

    def byte_size(self) -> int:
        """位图占用的字节数（指标用）。"""
        return len(self._regions) * self._bytes

    # -- 内部 --
    def _region(self, tx: int, ty: int) -> bytearray:
        key = (tx >> self._region_shift, ty >> self._region_shift)
        region = self._regions.get(key)
        if region is None:
            region = bytearray(self._bytes)
            self._regions[key] = region
        return region

    def _set_bit(self, tx: int, ty: int) -> bool:
        """置位；返回它是否是新揭开的。"""
        region = self._region(tx, ty)
        index = ((ty & (self.region_cells - 1)) << self._region_shift) | (tx & (self.region_cells - 1))
        if region[index >> 3] & (1 << (index & 7)):
            return False
        region[index >> 3] |= 1 << (index & 7)
        return True

    def _mark_dirty(self, tx0: int, ty0: int, tx1: int, ty1: int) -> None:
        """把覆盖 [tx0, tx1] × [ty0, ty1] 的缓存块、连同外扩一格遇到的邻块标脏。

        外扩一格是必要的：揭开会改变"邻块里的雾格是否处在前沿"。
        """
        shift = self._block_shift
        for by in range((ty0 - 1) >> shift, ((ty1 + 1) >> shift) + 1):
            for bx in range((tx0 - 1) >> shift, ((tx1 + 1) >> shift) + 1):
                self._dirty.add((bx, by))

    # -- 修改 --
    def reveal_cell(self, tx: int, ty: int) -> bool:
        """揭开一个格子；返回它是否是新揭开的。"""
        if not self._set_bit(tx, ty):
            return False
        self.explored_cells += 1
        self._mark_dirty(tx, ty, tx, ty)
        return True

    def reveal_circle(self, cx: int, cy: int, radius: int) -> int:
        """以 (cx, cy) 为圆心揭开半径 radius 的圆；返回新揭开的格子数。"""
        if radius < 0:
            raise ValueError("揭雾半径不能为负")
        limit = radius * radius
        fresh = 0
        for dy in range(-radius, radius + 1):
            span = limit - dy * dy
            y = cy + dy
            for dx in range(-radius, radius + 1):
                if dx * dx <= span and self._set_bit(cx + dx, y):
                    fresh += 1
        self.explored_cells += fresh
        if fresh:
            self._mark_dirty(cx - radius, cy - radius, cx + radius, cy + radius)
        return fresh

    def take_dirty(self) -> DirtyBlocks:
        """取走并清空脏块集合。渲染器每帧调用。"""
        dirty = self._dirty
        self._dirty = set()
        return dirty

    # -- 存档 --
    def to_rle(self) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {}
        for (rx, ry), region in sorted(self._regions.items()):
            encoded = _encode(bytes(region), self._bits)
            if encoded != [self._bits]:            # 全 0 的区域不存
                out[f"{rx},{ry}"] = encoded
        return out

    @classmethod
    def from_rle(cls, data: dict[str, Any], region_cells: int = DEFAULT_REGION_CELLS,
                 block_cells: int = DEFAULT_BLOCK_CELLS) -> "FogMap":
        fog = cls(region_cells, block_cells)
        for key, runs in data.items():
            try:
                rx_text, ry_text = str(key).split(",")
                rx, ry = int(rx_text), int(ry_text)
            except ValueError:
                raise ValueError(f"迷雾区域键 {key!r} 不合法") from None
            if not isinstance(runs, list):
                raise ValueError("迷雾游程必须是整数列表")
            fog._regions[(rx, ry)] = bytearray(_decode(runs, fog._bits))
        fog.explored_cells = sum(_popcount(bytes(region)) for region in fog._regions.values())
        return fog
