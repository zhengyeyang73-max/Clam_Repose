"""精简原型的有界格子地图与距离场（不依赖 pygame）。

- 一张 ``cells × cells`` 的地图由种子一次生成：高程噪声分出水域 / 山岩，另外三层噪声给出矿脉、
  森林和泥土空地；正中预留一块空地放总督府。
- 同种子必得同地图：只用整数哈希和固定顺序的浮点运算，不读全局随机源。
- ``flow_field`` 是"到总督府还有几步"的距离场，敌人顺着它走；建筑落成或被毁后由对局重算。
"""
from __future__ import annotations

from collections import deque
from hashlib import sha256

from src.core.params import param
from src.core.rng import mix64, seed_stream

MAPGEN_VERSION = 1          # 生成算法一变就升；旧存档因此作废

GRASS, DIRT, FOREST, ROCK, WATER, ORE = range(6)
TERRAIN_NAMES = ("grass", "dirt", "forest", "rock", "water", "ore")
PASSABLE = bytes((1, 1, 0, 0, 0, 0))       # 草地、泥土可通行；其余阻挡

HQ_SIZE = 3                                # 总督府占地边长（格）
MIN_SPAWN_CELLS = 8                        # 可用出生点少于这个数就开路

_MASK64 = (1 << 64) - 1
_LATTICE_A = 0x9E3779B97F4A7C15
_LATTICE_B = 0xC2B2AE3D27D4EB4F
_UNIT = 1.0 / 9007199254740992.0           # 2^-53：格点值落到 [0, 1)
_STEP_ORDER = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _lattice(seed: int, side: int) -> list[list[int]]:
    return [[mix64(((ix * _LATTICE_A) & _MASK64) ^ (((iy + 11) * _LATTICE_B) & _MASK64) ^ seed) >> 11
             for ix in range(side)]
            for iy in range(side)]


def _noise(table: list[list[int]], fx: float, fy: float) -> float:
    """双线性值噪声，格点间用 smoothstep 插值。"""
    x0 = int(fx)
    y0 = int(fy)
    tx = fx - x0
    ty = fy - y0
    row0 = table[y0]
    row1 = table[y0 + 1]
    sx = tx * tx * (3.0 - 2.0 * tx)
    sy = ty * ty * (3.0 - 2.0 * ty)
    top = row0[x0] + (row0[x0 + 1] - row0[x0]) * sx
    low = row1[x0] + (row1[x0 + 1] - row1[x0]) * sx
    return (top + (low - top) * sy) * _UNIT


def _fbm(seed: int, cells: int, scale: float, octaves: int) -> list[float]:
    """每个格心采样一次的分形值噪声，结果约落在 [0, 1]，均值 0.5。"""
    total = [0.0] * (cells * cells)
    weight = 1.0
    freq = 1.0 / scale
    norm = 0.0
    for octave in range(octaves):
        table = _lattice((seed + octave * 0x9E3779B1) & _MASK64, int(cells * freq) + 3)
        for y in range(cells):
            fy = (y + 0.5) * freq
            row = y * cells
            for x in range(cells):
                total[row + x] += _noise(table, (x + 0.5) * freq, fy) * weight
        norm += weight
        weight *= 0.5
        freq *= 2.0
    inv = 1.0 / norm
    return [value * inv for value in total]


def _quantile(values: list[float], percent: int) -> float:
    """分位数阈值：低于它的格子约占 ``percent`` %。"""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, len(ordered) * percent // 100)]


def _quantile_at(values: list[float], indices: list[int], percent: int) -> float:
    """只在 ``indices`` 这些格子里取分位数；高于它的格子约占 ``percent`` %。"""
    ordered = sorted(values[i] for i in indices)
    return ordered[min(len(ordered) - 1, len(ordered) * (100 - percent) // 100)]


def flow_field(solid, cells: int, goals) -> list[int]:
    """8 邻域 BFS 距离场：每格到目标格集合的最少步数，不可达为 -1。

    斜向移动不允许"切角"（两侧的正交邻格都必须可走），所以沿场走的单位不会被卡进缝里。
    """
    dist = [-1] * (cells * cells)
    queue: deque[int] = deque()
    for x, y in goals:
        index = y * cells + x
        if not solid[index] and dist[index] < 0:
            dist[index] = 0
            queue.append(index)
    while queue:
        index = queue.popleft()
        step = dist[index] + 1
        x = index % cells
        y = index // cells
        row = y * cells
        for dx, dy in _STEP_ORDER:
            nx = x + dx
            ny = y + dy
            if nx < 0 or ny < 0 or nx >= cells or ny >= cells:
                continue
            j = ny * cells + nx
            if dist[j] >= 0 or solid[j]:
                continue
            if dx and dy and (solid[row + nx] or solid[ny * cells + x]):
                continue
            dist[j] = step
            queue.append(j)
    return dist


class GridMap:
    """一张生成好的地图：只读的地表、总督府位置、可用的敌人出生点。"""

    __slots__ = ("seed", "cells", "tiles", "hq_x", "hq_y", "spawn_cells", "signature")

    def __init__(self, seed: int, cells: int | None = None) -> None:
        spec = param("P-PROTO-02")
        n = int(spec["cells"] if cells is None else cells)
        if n < 24 or n > 256:
            raise ValueError("地图边长必须在 24 到 256 格之间")
        self.seed = int(seed)
        self.cells = n
        self.hq_x = (n - HQ_SIZE) // 2
        self.hq_y = self.hq_x
        elev = _fbm(seed_stream(self.seed, "elev"), n, float(spec["elev_scale"]), int(spec["elev_octaves"]))
        ore = _fbm(seed_stream(self.seed, "ore"), n, float(spec["ore_scale"]), 2)
        forest = _fbm(seed_stream(self.seed, "forest"), n, float(spec["forest_scale"]), 2)
        dirt = _fbm(seed_stream(self.seed, "dirt"), n, float(spec["dirt_scale"]), 2)
        water_cut = _quantile(elev, int(spec["water_pct"]))
        rock_cut = _quantile(elev, 100 - int(spec["rock_pct"]))
        dry = [i for i in range(n * n) if water_cut <= elev[i] <= rock_cut]
        ore_cut = _quantile_at(ore, dry, int(spec["ore_pct"]))
        plain = [i for i in dry if ore[i] <= ore_cut]
        forest_cut = _quantile_at(forest, plain, int(spec["forest_pct"]))
        soft = [i for i in plain if forest[i] <= forest_cut]
        dirt_cut = _quantile_at(dirt, soft, int(spec["dirt_pct"]))
        tiles = bytearray(n * n)
        for i in range(n * n):
            if elev[i] < water_cut:
                tiles[i] = WATER
            elif elev[i] > rock_cut:
                tiles[i] = ROCK
            elif ore[i] > ore_cut:
                tiles[i] = ORE
            elif forest[i] > forest_cut:
                tiles[i] = FOREST
            elif dirt[i] > dirt_cut:
                tiles[i] = DIRT
            else:
                tiles[i] = GRASS
        # 总督府四周的空地：保证开局就能落子
        half = int(spec["clearing"]) // 2
        for y in range(self.hq_y - half, self.hq_y + HQ_SIZE + half):
            row = y * n
            for x in range(self.hq_x - half, self.hq_x + HQ_SIZE + half):
                tiles[row + x] = GRASS
        self.tiles = bytes(tiles)
        spawn = self._reachable_border()
        if len(spawn) < MIN_SPAWN_CELLS:
            # 出生点被水域 / 山岩围死：从四面各开一条泥土路到总督府
            carved = bytearray(self.tiles)
            mid_x = self.hq_x + 1
            mid_y = self.hq_y + 1
            for x in range(0, self.hq_x):
                self._open_lane(carved, n, x, mid_y)
            for x in range(self.hq_x + HQ_SIZE, n):
                self._open_lane(carved, n, x, mid_y)
            for y in range(0, self.hq_y):
                self._open_lane(carved, n, mid_x, y)
            for y in range(self.hq_y + HQ_SIZE, n):
                self._open_lane(carved, n, mid_x, y)
            self.tiles = bytes(carved)
            spawn = self._reachable_border()
        self.spawn_cells = tuple(spawn)
        self.signature = sha256(self.tiles).hexdigest()[:16]

    @staticmethod
    def _open_lane(tiles: bytearray, cells: int, x: int, y: int) -> None:
        index = y * cells + x
        if not PASSABLE[tiles[index]]:
            tiles[index] = DIRT

    def _reachable_border(self) -> list[tuple[int, int]]:
        """从总督府四周出发，4 邻域泛洪能走到的边缘格（敌人只从这些格子进场）。"""
        n = self.cells
        tiles = self.tiles
        seen = bytearray(n * n)
        queue: deque[int] = deque()
        for y in range(self.hq_y - 1, self.hq_y + HQ_SIZE + 1):
            for x in range(self.hq_x - 1, self.hq_x + HQ_SIZE + 1):
                index = y * n + x
                if PASSABLE[tiles[index]] and not seen[index]:
                    seen[index] = 1
                    queue.append(index)
        border: list[tuple[int, int]] = []
        last = n - 1
        while queue:
            index = queue.popleft()
            x = index % n
            y = index // n
            if x == 0 or y == 0 or x == last or y == last:
                border.append((x, y))
            if x > 0:
                self._visit(tiles, seen, queue, index - 1)
            if x < last:
                self._visit(tiles, seen, queue, index + 1)
            if y > 0:
                self._visit(tiles, seen, queue, index - n)
            if y < last:
                self._visit(tiles, seen, queue, index + n)
        return border

    @staticmethod
    def _visit(tiles: bytes, seen: bytearray, queue: deque[int], index: int) -> None:
        if not seen[index] and PASSABLE[tiles[index]]:
            seen[index] = 1
            queue.append(index)

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.cells and 0 <= y < self.cells

    def tile(self, x: int, y: int) -> int:
        return self.tiles[y * self.cells + x]

    def passable(self, x: int, y: int) -> bool:
        """地形是否可通行（不含建筑）。"""
        return bool(PASSABLE[self.tiles[y * self.cells + x]])

    def terrain_counts(self) -> dict[str, int]:
        counts = {name: 0 for name in TERRAIN_NAMES}
        for kind in self.tiles:
            counts[TERRAIN_NAMES[kind]] += 1
        return counts
