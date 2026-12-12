"""迷雾的分块遮罩缓存（ADR-005，基准方案 F2c）。

每帧 p50 0.09–0.20 ms（技术验证 §4），是"逐格盖图章"的 1/1.1 到 1/3.9。

块与地面缓存块同网格（8 × 8 格），三种形态：
- 内部块：块内全雾，且外圈一格也全是雾 → 用一张共享的不透明表面整块 blit。
- 前沿块：其余有雾的块 → 建一张遮罩表面：雾格不透明填充，只在"雾格且八邻含已探索格"
  的位置盖软边图章；只 blit 其中有雾的包围盒。
- 无雾块：跳过。

揭雾时 `FogMap` 把受影响的块标脏；`WorldRenderer` 每帧取走脏块并交给**所有档位**的
迷雾渲染器失效，所以切档后不会用到过期的遮罩。
"""
from __future__ import annotations

from collections import OrderedDict

import pygame

from src.core.config import BLOCK_CELLS, WORLD_TILE_PX
from src.render import palette
from src.render.camera import Camera
from src.render.sprites import make_fog_stamp
from src.render.stats import FrameStats
from src.sim.fog import DirtyBlocks, FogMap

MaskKey = tuple[int, int]

NONE, FULL, EDGE = 0, 1, 2          # 块的形态
_NEIGHBOURS = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))


class FogRenderer:
    __slots__ = ("fog", "tile_px", "feather", "block_cells", "block_world_px", "block_px", "max_masks",
                 "_stamp", "_opaque", "_cache")

    def __init__(self, fog: FogMap, tile_px: int, feather: int = 8, max_masks: int = 24,
                 block_cells: int = BLOCK_CELLS) -> None:
        self.fog = fog
        self.tile_px = tile_px
        self.feather = feather
        self.block_cells = block_cells
        self.block_world_px = block_cells * WORLD_TILE_PX
        self.block_px = block_cells * tile_px
        self.max_masks = max_masks
        self._stamp = make_fog_stamp(tile_px, feather)
        self._opaque = pygame.Surface((self.block_px, self.block_px))
        self._opaque.fill((*palette.FOG, 255))
        self._cache: OrderedDict[MaskKey, tuple] = OrderedDict()

    def clear(self) -> None:
        self._cache.clear()

    def invalidate(self, keys: DirtyBlocks) -> None:
        for key in keys:
            self._cache.pop(key, None)

    @property
    def mask_count(self) -> int:
        return sum(1 for entry in self._cache.values() if entry[0] == EDGE)

    @property
    def memory_bytes(self) -> int:
        total = 0
        for entry in self._cache.values():
            if entry[0] == EDGE:
                surface = entry[1]
                total += surface.get_width() * surface.get_height() * 4
        return total

    def classify(self, bx: int, by: int) -> tuple:
        """判定一个块的形态，必要时建好遮罩表面。返回 (形态, 表面, blit 区域)。"""
        fog, n = self.fog, self.block_cells
        x0, y0 = bx * n, by * n
        explored = fog.is_explored
        fogged = [[not explored(x0 + i, y0 + j) for i in range(n)] for j in range(n)]
        if not any(any(row) for row in fogged):
            return NONE, None, None
        all_inside = all(all(row) for row in fogged)
        if all_inside and all(not explored(x, y)
                              for y in range(y0 - 1, y0 + n + 1)
                              for x in range(x0 - 1, x0 + n + 1)):
            # 块内与外圈一格全是雾：内部块，没有任何一侧需要软边。
            return FULL, self._opaque, None

        edge = [(i, j) for j in range(n) for i in range(n)
                if fogged[j][i] and any(not explored(x0 + i + di, y0 + j + dj) for di, dj in _NEIGHBOURS)]
        tile, f = self.tile_px, self.feather
        size = self.block_px + 2 * f
        surf = pygame.Surface((size, size), pygame.SRCALPHA)
        min_x = min_y = size
        max_x = max_y = -1
        for j in range(n):
            for i in range(n):
                if fogged[j][i]:
                    left, top = f + i * tile, f + j * tile
                    pygame.draw.rect(surf, (*palette.FOG, 255), (left, top, tile, tile))
                    min_x, min_y = min(min_x, left), min(min_y, top)
                    max_x, max_y = max(max_x, left + tile), max(max_y, top + tile)
        for i, j in edge:
            surf.blit(self._stamp, (i * tile, j * tile))      # 图章的雾芯正好落在格 (i, j) 上
            min_x, min_y = min(min_x, i * tile), min(min_y, j * tile)
            max_x, max_y = max(max_x, (i + 1) * tile + 2 * f), max(max_y, (j + 1) * tile + 2 * f)
        return EDGE, surf, pygame.Rect(min_x, min_y, max_x - min_x, max_y - min_y)

    def draw(self, surface: pygame.Surface, camera: Camera, stats: FrameStats | None = None) -> None:
        world_px, f = self.block_world_px, self.feather
        bx0, by0, bx1, by1 = camera.visible_blocks(world_px, margin_px=f)
        cache, to_screen = self._cache, camera.to_screen
        full = masks = 0
        for by in range(by0, by1 + 1):
            for bx in range(bx0, bx1 + 1):
                key = (bx, by)
                entry = cache.get(key)
                if entry is None:
                    entry = self.classify(bx, by)
                    cache[key] = entry
                    while len(cache) > self.max_masks:
                        cache.popitem(last=False)
                else:
                    cache.move_to_end(key)
                kind = entry[0]
                if kind == NONE:
                    continue
                sx, sy = to_screen(bx * world_px, by * world_px)
                if kind == FULL:
                    surface.blit(self._opaque, (sx, sy))
                    full += 1
                else:
                    area = entry[2]
                    surface.blit(entry[1], (sx - f + area.x, sy - f + area.y), area)
                    masks += 1
        if stats is not None:
            stats.fog_full_blocks += full
            stats.fog_mask_blocks += masks
            stats.fog_bytes += self.memory_bytes
