"""地面缓存块（美术圣经 R3；ADR-003、ADR-004）。

世界按 8 × 8 格切成缓存块，每块预渲染成一张**不透明**表面，之后每帧只做整块 blit。
4 × 4 块正好是 1 个区块（32 × 32 格），所以一个块永远不会跨区块。

每帧预算（技术验证 §2.3、§2.4：无预算时滚屏最坏帧 8.9 ms、瞬移首帧 11.4 ms）：
- 最多建 ``build_budget`` 个块（默认 3）；
- 最多生成 ``gen_budget`` 个区块（默认 1，系统 GDD §6.6）。
预算用完的块这一帧先画临时底色（只限视口内的），下一帧继续。
平时多请求视口外一圈块作为预取，所以正常滚屏看不到临时底色。
"""
from __future__ import annotations

from collections import OrderedDict

import pygame

from src.core.config import BLOCK_CELLS, LOGICAL_HEIGHT, LOGICAL_WIDTH, WORLD_TILE_PX
from src.render import palette
from src.render.camera import Camera
from src.render.stats import FrameStats
from src.sim.world import ChunkStore

BlockKey = tuple[int, int]


class GroundCache:
    __slots__ = ("world", "tile_px", "block_cells", "block_world_px", "block_px", "max_blocks",
                 "build_budget", "gen_budget", "_tiles", "_blocks", "_built", "_gens")

    def __init__(self, world: ChunkStore, tiles: list[list[pygame.Surface]], tile_px: int,
                 block_cells: int = BLOCK_CELLS, max_blocks: int = 64,
                 build_budget: int | None = 3, gen_budget: int | None = 1) -> None:
        if world.cells % block_cells:
            raise ValueError("缓存块边长必须能整除区块边长，否则一个块会跨区块")
        if tile_px <= 0 or max_blocks < 1:
            raise ValueError("地块像素必须为正，缓存块上限至少为 1")
        self.world = world
        self.tile_px = tile_px
        self.block_cells = block_cells
        self.block_world_px = block_cells * WORLD_TILE_PX     # 块在世界里的边长（恒为 512）
        self.block_px = block_cells * tile_px                 # 块在屏幕上的边长（512 或 384）
        self.max_blocks = max_blocks
        self.build_budget = build_budget
        self.gen_budget = gen_budget
        self._tiles = tiles
        self._blocks: OrderedDict[BlockKey, pygame.Surface] = OrderedDict()
        self._built = 0
        self._gens = 0

    def __len__(self) -> int:
        return len(self._blocks)

    @property
    def memory_bytes(self) -> int:
        return len(self._blocks) * self.block_px * self.block_px * 4

    def clear(self) -> None:
        self._blocks.clear()

    def begin_frame(self) -> None:
        self._built = 0
        self._gens = 0

    def build(self, bx: int, by: int) -> pygame.Surface | None:
        """建一个缓存块。受本帧预算约束；预算用完或需要的新区块超限时返回 None。"""
        if self.build_budget is not None and self._built >= self.build_budget:
            return None
        key = self.world.key(bx * self.block_cells, by * self.block_cells)
        chunk = self.world.peek(*key)
        if chunk is None:
            if self.gen_budget is not None and self._gens >= self.gen_budget:
                return None
            chunk = self.world.get(*key)
            self._gens += 1
        n, tile = self.block_cells, self.tile_px
        surf = pygame.Surface((n * tile, n * tile))            # 不透明表面：比带 alpha 的快
        cells = self.world.cells
        row0, col0 = by * n - chunk.cy * cells, bx * n - chunk.cx * cells
        terrain_rows, variant_rows, tiles = chunk.terrain_rows, chunk.variant_rows, self._tiles
        for cy in range(n):
            terrain_row, variant_row = terrain_rows[row0 + cy], variant_rows[row0 + cy]
            for cx in range(n):
                surf.blit(tiles[terrain_row[col0 + cx]][variant_row[col0 + cx]], (cx * tile, cy * tile))
        self._blocks[(bx, by)] = surf
        self._built += 1
        while len(self._blocks) > self.max_blocks:
            self._blocks.popitem(last=False)
        return surf

    def draw(self, surface: pygame.Surface, camera: Camera, stats: FrameStats | None = None) -> None:
        """画出视口内的全部缓存块，按需建块。"""
        self.begin_frame()
        self._render(surface, camera, stats, margin_blocks=1)

    def prime(self, camera: Camera) -> int:
        """同步建好当前可见范围内的块（不留预算），返回新建的块数。读档、首次切档时用。

        已经缓存的块不动；只处理视口内的块，视口外那一圈仍按每帧预算慢慢预取。
        """
        budget, gen_budget = self.build_budget, self.gen_budget
        self.build_budget = self.gen_budget = None
        self.begin_frame()
        try:
            bx0, by0, bx1, by1 = camera.visible_blocks(self.block_world_px)
            for by in range(by0, by1 + 1):
                for bx in range(bx0, bx1 + 1):
                    if (bx, by) not in self._blocks:
                        self.build(bx, by)
        finally:
            self.build_budget, self.gen_budget = budget, gen_budget
        return self._built

    def _render(self, surface: pygame.Surface, camera: Camera, stats: FrameStats | None,
                margin_blocks: int) -> None:
        world_px = self.block_world_px
        # 预取余量按"块"计：一块在屏幕上是 self.block_px 像素，换算回世界坐标由相机完成。
        bx0, by0, bx1, by1 = camera.visible_blocks(world_px, margin_px=margin_blocks * self.block_px)
        scale = camera.scale
        centre_bx = (camera.x + LOGICAL_WIDTH / (2.0 * scale)) / world_px
        centre_by = (camera.y + LOGICAL_HEIGHT / (2.0 * scale)) / world_px
        blocks, blit = self._blocks, surface.blit
        missing: list[BlockKey] | None = None
        blitted = 0
        for by in range(by0, by1 + 1):
            for bx in range(bx0, bx1 + 1):
                key = (bx, by)
                block = blocks.get(key)
                if block is None:
                    if missing is None:
                        missing = []
                    missing.append(key)
                    continue
                blocks.move_to_end(key)
                blit(block, camera.to_screen(bx * world_px, by * world_px))
                blitted += 1
        absent = 0
        if missing:
            # 离屏幕中心近的先建：瞬移或补块时画面从中心向外补齐。
            missing.sort(key=lambda key: (key[0] + 0.5 - centre_bx) ** 2 + (key[1] + 0.5 - centre_by) ** 2)
            for bx, by in missing:
                block = self.build(bx, by)
                if block is None:
                    # 预算用完：只有落在视口内的块才画临时底色（预取圈里的块在屏幕外，不用管）。
                    sx, sy = camera.to_screen(bx * world_px, by * world_px)
                    if self._overlaps_view(sx, sy):
                        pygame.draw.rect(surface, palette.GROUND_PENDING, (sx, sy, self.block_px, self.block_px))
                        absent += 1
                    continue
                blit(block, camera.to_screen(bx * world_px, by * world_px))
                blitted += 1
        if stats is not None:
            stats.blocks_blitted += blitted
            stats.blocks_built += self._built
            stats.chunks_generated += self._gens
            stats.blocks_missing += absent
            stats.ground_bytes += self.memory_bytes

    def _overlaps_view(self, sx: int, sy: int) -> bool:
        return (-self.block_px < sx < LOGICAL_WIDTH) and (-self.block_px < sy < LOGICAL_HEIGHT)
