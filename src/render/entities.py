"""实体：按脚印底边排序后批量 blit（美术圣经 §3.4、R5、R7；ADR-003）。

技术验证（02-spike-report.md §3）：`Surface.blits` 批量比 `Actor.draw()` 快，
200 个单位的三件套叠层只要 0.65 ms。排序键是 ``(脚印底边 y, x, 实体 id)``，
y 相同时顺序仍然稳定。

一个 ``DrawItem`` 就是"某个世界位置上的一张预渲染精灵"。血条、选择圈这类必须与精灵
对齐的东西作为同一个位置的额外条目进入同一个序列，所以不会有 1 px 的相对偏移。
"""
from __future__ import annotations

from dataclasses import dataclass

import pygame

from src.render.camera import Camera
from src.render.sprites import SpriteArt
from src.render.stats import FrameStats

# 视口外扩量（屏幕像素）：要容得下比脚印高出很多的建筑（登陆舱高 352 px）。
CULL_MARGIN_PX = 512.0


@dataclass(slots=True)
class DrawItem:
    x: float                     # 脚印底边中点的世界像素
    y: float
    art: SpriteArt
    sort_id: int = 0             # 同一位置上的次级排序键；也是环与血条相对精灵的先后


class EntityRenderer:
    __slots__ = ("cull_margin_px",)

    def __init__(self, cull_margin_px: float = CULL_MARGIN_PX) -> None:
        self.cull_margin_px = cull_margin_px

    def draw(self, surface: pygame.Surface, camera: Camera, items: list[DrawItem],
             stats: FrameStats | None = None) -> int:
        """画出一批条目，返回实际 blit 的条数。"""
        x0, y0, x1, y1 = camera.visible_world(self.cull_margin_px)
        visible = [item for item in items if x0 <= item.x <= x1 and y0 <= item.y <= y1]
        if not visible:
            return 0
        visible.sort(key=lambda item: (item.y, item.x, item.sort_id))
        sequence = []
        for item in visible:
            art = item.art
            sx, sy = camera.to_screen(item.x, item.y)
            sequence.append((art.surface, (sx - art.width // 2, sy - (art.height - art.ground_offset))))
        surface.blits(sequence, False)
        if stats is not None:
            stats.entities_drawn += len(sequence)
        return len(sequence)
