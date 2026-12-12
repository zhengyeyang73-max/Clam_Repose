"""精灵的内存表示与骨架期的占位表面。

`SpriteArt` 是渲染层唯一认识的精灵形态：一张预渲染好的表面，加上"脚印底边到图像
底部的距离"。锚点是脚印底边中点（美术圣经 §8.3）：画布底部固定留 12 px 给接触阴影
外溢，75% 档为 9 px。

骨架阶段精灵由代码生成；资产入库后由 `render/assets.py` 从 `images/` 加载，接口不变。
生成函数都是确定性的（不依赖全局随机状态），参数 `tile_px` 直接给目标尺寸，
不做运行时缩放（R10）。
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import pygame

from src.render import palette

SHADOW_OVERFLOW_PX = 12            # 100% 档的接触阴影外溢区
LANDMARK_FOOTPRINT = 3             # 登陆舱的脚印边长（格）
_LANDMARK_KEY = "bld_pod"


@dataclass(frozen=True, slots=True)
class SpriteArt:
    surface: pygame.Surface
    ground_offset: int             # 脚印底边到图像底部的距离

    @property
    def width(self) -> int:
        return self.surface.get_width()

    @property
    def height(self) -> int:
        return self.surface.get_height()


def _scaled(value: float, k: float) -> int:
    return round(value * k)


def landmark_key() -> str:
    """出生点地标的精灵键。资产入库后对应 images/bld/bld_pod_idle_00.png。"""
    return _LANDMARK_KEY


def make_tile(base, light, dark, variant: int, size: int) -> pygame.Surface:
    """一块地表：底色 + 2 处浅斑 + 1 条细线。变体只改变斑点的位置。"""
    rng = random.Random(1000 + variant)
    k = size / 64.0
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    surf.fill((*base, 255))
    for _ in range(2):
        x, y = rng.randrange(6, 44) * k, rng.randrange(6, 44) * k
        pygame.draw.ellipse(surf, (*light, 255),
                            (x, y, rng.randrange(12, 22) * k, rng.randrange(6, 11) * k))
    pygame.draw.line(surf, (*dark, 255),
                     (rng.randrange(4, 30) * k, rng.randrange(8, 56) * k),
                     (rng.randrange(34, 60) * k, rng.randrange(8, 56) * k), max(1, round(k)))
    return surf


def make_tileset(tile_px: int) -> list[list[pygame.Surface]]:
    """3 种地形 × 4 个变体，按目标尺寸直接绘制。下标顺序与 sim.terrain 的地形编号一致。"""
    specs = (
        (palette.GRASS_BASE, palette.GRASS_HI, palette.GRASS_SH),      # 草地
        (palette.GRASS_SH, palette.GRASS_BASE, palette.GRASS_DEEP),     # 森林（更深的草色）
        (palette.STONE_BASE, palette.STONE_HI, palette.STONE_SH),       # 岩地
    )
    return [[make_tile(*spec, variant, tile_px) for variant in range(4)] for spec in specs]


def make_fog_stamp(tile_px: int, feather: int) -> pygame.Surface:
    """迷雾软边图章：中心一格不透明，四周向外羽化 ``feather`` 像素（R14）。"""
    size = tile_px + 2 * feather
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    for step in range(feather, 0, -1):
        alpha = round(255 * (1 - step / (feather + 1)))
        pygame.draw.rect(surf, (*palette.FOG, alpha),
                         (feather - step, feather - step, tile_px + 2 * step, tile_px + 2 * step))
    core = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)
    core.fill((*palette.FOG, 255))
    surf.blit(core, (feather, feather))
    return surf


def make_landmark_pod(tile_px: int) -> SpriteArt:
    """出生点地标"登陆舱"的占位图（美术圣经 §10.3：胶囊形舱体、琥珀舷窗、金饰边、钢支架）。

    100% 档画布 224 × 352，脚印 3 × 3 格；脚印底边距画布底部 12 px。
    主光来自左上，所以接触阴影落在右下。
    """
    k = tile_px / 64.0
    width, height = round(224 * k), round(352 * k)
    offset = max(1, round(SHADOW_OVERFLOW_PX * k))
    ink, steel = (*palette.INK, 255), (*palette.STEEL, 255)
    line = max(2, round(2 * k))
    surf = pygame.Surface((width, height), pygame.SRCALPHA)

    foot_bottom = height - offset
    body_left, body_right = _scaled(40, k), _scaled(184, k)
    body_top, body_bottom = _scaled(64, k), foot_bottom - _scaled(4, k)
    radius = _scaled(56, k)

    pygame.draw.ellipse(surf, (*palette.SHADOW, 90),
                        (_scaled(24, k), foot_bottom - _scaled(28, k), _scaled(176, k), _scaled(40, k)))
    for top_x, foot_x in ((72, 52), (112, 112), (152, 172)):
        start, end = (_scaled(top_x, k), body_bottom - _scaled(8, k)), (_scaled(foot_x, k), foot_bottom)
        pygame.draw.line(surf, ink, start, end, line * 2)
        pygame.draw.line(surf, steel, start, end, line)
    # 先画轮廓色的外形，再画内缩一圈的舱体色，得到 2 px 轮廓线
    pygame.draw.rect(surf, ink, (body_left, body_top, body_right - body_left, body_bottom - body_top),
                     border_radius=radius)
    pygame.draw.rect(surf, (*palette.HULL_BASE, 255),
                     (body_left + line, body_top + line, body_right - body_left - 2 * line,
                      body_bottom - body_top - 2 * line), border_radius=max(1, radius - line))
    pygame.draw.ellipse(surf, (*palette.HULL_SH, 255),
                        (body_left + _scaled(14, k), body_top + _scaled(10, k),
                         body_right - body_left - _scaled(28, k), _scaled(66, k)))
    trim_y = body_top + _scaled(96, k)
    pygame.draw.line(surf, (*palette.GOLD_TRIM, 255), (body_left + _scaled(10, k), trim_y),
                     (body_right - _scaled(10, k), trim_y), max(2, round(3 * k)))
    for window_x in (86, 138):
        centre = (_scaled(window_x, k), trim_y + _scaled(54, k))
        pygame.draw.circle(surf, ink, centre, _scaled(15, k))
        pygame.draw.circle(surf, (*palette.AMBER, 255), centre, _scaled(12, k))
    return SpriteArt(surf, offset)


def landmark_anchor_world(tx: int, ty: int, world_tile_px: int) -> tuple[float, float]:
    """以格子 (tx, ty) 为中心的地标：返回其脚印底边中点的世界像素。"""
    return ((tx + 0.5) * world_tile_px, (ty + 0.5 + LANDMARK_FOOTPRINT / 2.0) * world_tile_px)
