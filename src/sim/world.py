"""区块存储：只读基底 + LRU（ADR-004）。

区块由种子派生，不含任何玩家可改变的状态。被淘汰的区块下次访问时重算，结果逐位相同，
所以淘汰永远安全。玩家造成的变化（遗迹已拾取、营地已摧毁……）由后续 Story 放在
不会被淘汰的覆盖层里，见 `01-architecture.md` 的控制清单 C-11。
"""
from __future__ import annotations

from collections import OrderedDict

import numpy as np

from src.sim.terrain import generate_terrain

ChunkKey = tuple[int, int]


class Chunk:
    """一个区块的地形基底。``*_rows`` 是转成列表的副本，供建缓存块时快速按下标取值。"""

    __slots__ = ("cx", "cy", "terrain", "variant", "terrain_rows", "variant_rows")

    def __init__(self, cx: int, cy: int, terrain: np.ndarray, variant: np.ndarray) -> None:
        self.cx = cx
        self.cy = cy
        self.terrain = terrain
        self.variant = variant
        self.terrain_rows = terrain.tolist()
        self.variant_rows = variant.tolist()


class ChunkStore:
    """按需生成并缓存区块。容量满时淘汰最久未使用的。"""

    def __init__(self, seed: int, cells: int = 32, max_chunks: int = 256) -> None:
        if cells <= 0 or cells & (cells - 1):
            raise ValueError("区块边长必须是 2 的幂")
        if max_chunks < 1:
            raise ValueError("max_chunks 必须为正")
        self.seed = seed
        self.cells = cells
        self.max_chunks = max_chunks
        self.generated = 0           # 累计生成次数（含淘汰后的重算）
        self._shift = cells.bit_length() - 1
        self._chunks: OrderedDict[ChunkKey, Chunk] = OrderedDict()

    def __len__(self) -> int:
        return len(self._chunks)

    def key(self, tx: int, ty: int) -> ChunkKey:
        """格子坐标 → 区块坐标。`>>` 对负数向下取整，负坐标无需特判。"""
        return tx >> self._shift, ty >> self._shift

    def peek(self, ccx: int, ccy: int) -> Chunk | None:
        """只查不生成。"""
        chunk = self._chunks.get((ccx, ccy))
        if chunk is not None:
            self._chunks.move_to_end((ccx, ccy))
        return chunk

    def get(self, ccx: int, ccy: int) -> Chunk:
        key = (ccx, ccy)
        chunk = self._chunks.get(key)
        if chunk is not None:
            self._chunks.move_to_end(key)
            return chunk
        terrain, variant = generate_terrain(ccx, ccy, self.seed, self.cells)
        chunk = Chunk(ccx, ccy, terrain, variant)
        self._chunks[key] = chunk
        self.generated += 1
        while len(self._chunks) > self.max_chunks:
            self._chunks.popitem(last=False)
        return chunk

    def terrain_at(self, tx: int, ty: int) -> int:
        """某个格子的地形（GRASS / FOREST / ROCK）。"""
        chunk = self.get(*self.key(tx, ty))
        inside = self.cells - 1
        return chunk.terrain_rows[ty & inside][tx & inside]
