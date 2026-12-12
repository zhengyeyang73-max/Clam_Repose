"""世界渲染器：按美术圣经 §8.4 的顺序把世界画出来。

绘制顺序只在这个文件里出现（控制清单 C-14）。原型是白天、无光照，所以 §8.4 的 11 层
目前落地 4 层，其余随对应 Story 加入并登记到架构文档 §8.3：

    1 地面（GroundCache） → 4 实体（EntityRenderer） → 8 迷雾（FogRenderer） → 10 HUD

每一档缩放各有一套地面缓存与迷雾遮罩（ADR-006），切档时不需要重建。
迷雾的脏块每帧在这里取一次并分发给所有档位的迷雾渲染器，保证切档后不会用到过期遮罩。
"""
from __future__ import annotations

import pygame

from src.core.config import Tunables, TIER_100, ZOOM_TIERS
from src.render.camera import Camera
from src.render.entities import DrawItem, EntityRenderer
from src.render.fog import FogRenderer
from src.render.ground import GroundCache
from src.render.hud import HudInfo, HudRenderer
from src.render.sprites import SpriteArt, landmark_key, make_landmark_pod, make_tileset
from src.render.stats import FrameStats
from src.sim.state import GameState

_FOG_FEATHER_PX = 8          # 100% 档的迷雾羽化宽度；75% 档按比例缩小


class WorldRenderer:
    def __init__(self, state: GameState, tunables: Tunables | None = None) -> None:
        self.state = state
        self.tunables = tunables if tunables is not None else state.tunables
        self.entities = EntityRenderer()
        self.hud = HudRenderer(self.tunables.text_cache_max)
        self.stats = FrameStats()
        self._grounds: dict[int, GroundCache] = {}
        self._fogs: dict[int, FogRenderer] = {}
        self._arts: dict[int, dict[str, SpriteArt]] = {}

    # ---- 各档的资源（惰性建立）----
    def ground(self, tier_index: int) -> GroundCache:
        ground = self._grounds.get(tier_index)
        if ground is None:
            tile_px = ZOOM_TIERS[tier_index].tile_px
            ground = GroundCache(self.state.world, make_tileset(tile_px), tile_px,
                                 max_blocks=self.tunables.ground_block_max,
                                 build_budget=self.tunables.ground_build_budget,
                                 gen_budget=self.tunables.chunk_gen_budget)
            self._grounds[tier_index] = ground
        return ground

    def fog(self, tier_index: int) -> FogRenderer:
        fog = self._fogs.get(tier_index)
        if fog is None:
            scale = ZOOM_TIERS[tier_index].scale
            fog = FogRenderer(self.state.fog, ZOOM_TIERS[tier_index].tile_px,
                              feather=max(1, round(_FOG_FEATHER_PX * scale)),
                              max_masks=self.tunables.fog_mask_max)
            self._fogs[tier_index] = fog
        return fog

    def art(self, key: str, tier_index: int = TIER_100) -> SpriteArt:
        arts = self._arts.get(tier_index)
        if arts is None:
            tile_px = ZOOM_TIERS[tier_index].tile_px
            arts = {landmark_key(): make_landmark_pod(tile_px)}
            self._arts[tier_index] = arts
        return arts[key]

    # ---- 每帧 ----
    def prime(self, camera: Camera) -> int:
        """同步建好当前可见范围的地面块（读档、首次进入某档缩放时用）。返回新建的块数。"""
        return self.ground(camera.tier_index).prime(camera)

    def draw(self, surface: pygame.Surface, camera: Camera, hud: HudInfo,
             items: list[DrawItem] | None = None) -> FrameStats:
        tier = camera.tier_index
        dirty = self.state.fog.take_dirty()
        if dirty:
            for fog in self._fogs.values():
                fog.invalidate(dirty)
        self.stats.reset()
        camera.begin_frame()
        self.ground(tier).draw(surface, camera, self.stats)                 # 1 地面
        self.entities.draw(surface, camera, items or (), self.stats)        # 4 实体
        self.fog(tier).draw(surface, camera, self.stats)                    # 8 迷雾
        self.hud.draw(surface, hud)                                          # 10 HUD
        return self.stats

    def memory(self) -> dict[str, int]:
        """各缓存的当前占用（字节），给调试 HUD 与指标用。"""
        return {
            "ground_bytes": sum(ground.memory_bytes for ground in self._grounds.values()),
            "fog_bytes": sum(fog.memory_bytes for fog in self._fogs.values()),
            "ground_blocks": sum(len(ground) for ground in self._grounds.values()),
            "fog_masks": sum(fog.mask_count for fog in self._fogs.values()),
        }
