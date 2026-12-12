"""文字缓存与 HUD（美术圣经 R11、§3.6、§10.7）。

- 静态面板（顶栏）整图缓存；文字按内容缓存，只在字符串变化时才重新渲染。
- 布局常量集中在文件顶部，并统一乘以界面缩放系数 ``UI_SCALE``
  （发布版要支持 100 / 125 / 150%，原型阶段先预留，见美术圣经 §9）。
- 骨架期用 pygame 自带字体，只显示 ASCII；中文字体入库后（D8）改 ``FONT_FILE``。
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

import pygame

from src.core.config import LOGICAL_WIDTH
from src.render import palette

# ---- 布局常量（美术圣经 §3.6：顶栏 56 px，两侧安全边距 16 px）----
UI_SCALE = 1.0                 # 界面缩放系数
TOP_BAR_H = 56
MARGIN_X = 16
HUD_ALPHA = 224                # 顶栏不透明度 0.88 × 255
FONT_FILE: str | None = None   # 中文字体入库后指向 fonts/ 下的文件名
BODY_FONT_PX = 22              # 资源数值 22 px
SMALL_FONT_PX = 16             # 可访问性下限：中文不小于 16 px
LINE_H = 18
NOTICE_BOTTOM = 128            # 提示文字距屏幕底部的距离


def px(value: float) -> int:
    """按界面缩放系数换算的像素值。HUD 内的坐标与尺寸都必须经过它。"""
    return round(value * UI_SCALE)


def make_panel(width: int, height: int, radius: int = 12, color: tuple[int, int, int] = palette.PANEL,
               alpha: int = 224, border: tuple[int, int, int] = palette.HULL_SH):
    """带 1 px 描边的圆角面板。场景需要底板时用它，不必自己 import pygame。

    返回的表面比请求的宽高各大 2 px（描边在外侧），贴到 ``(x - 1, y - 1)`` 即可。
    """
    surf = pygame.Surface((max(1, width) + 2, max(1, height) + 2), pygame.SRCALPHA)
    pygame.draw.rect(surf, (*border, alpha), surf.get_rect(), border_radius=radius)
    pygame.draw.rect(surf, (*color, alpha), (1, 1, max(1, width), max(1, height)),
                     border_radius=max(1, radius - 1))
    return surf


class TextCache:
    """按内容缓存的文字贴图。条目数有上限，不会随文字内容无限增长。"""

    __slots__ = ("_font", "_color", "_max_entries", "_cache")

    def __init__(self, size_px: int = BODY_FONT_PX, color: tuple[int, int, int] = palette.TEXT,
                 max_entries: int = 256, font_file: str | None = FONT_FILE) -> None:
        if not pygame.font.get_init():
            pygame.font.init()
        self._font = pygame.font.Font(font_file, px(size_px))
        self._color = color
        self._max_entries = max(1, max_entries)
        self._cache: OrderedDict[str, pygame.Surface] = OrderedDict()

    def __len__(self) -> int:
        return len(self._cache)

    def render(self, text: str) -> pygame.Surface:
        surface = self._cache.get(text)
        if surface is None:
            surface = self._font.render(text, True, (*self._color, 255))
            self._cache[text] = surface
            while len(self._cache) > self._max_entries:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(text)
        return surface

    def size(self, text: str) -> tuple[int, int]:
        return self._font.size(text)

    @property
    def line_height(self) -> int:
        return self._font.get_height()

    def draw(self, surface: pygame.Surface, text: str, pos: tuple[int, int]) -> None:
        surface.blit(self.render(text), (int(pos[0]), int(pos[1])))

    def draw_centered(self, surface: pygame.Surface, text: str, centre_x: int, top: int) -> None:
        image = self.render(text)
        surface.blit(image, (round(centre_x - image.get_width() / 2.0), top))

    def clear(self) -> None:
        self._cache.clear()


@dataclass(slots=True)
class HudInfo:
    """一帧的 HUD 内容。由场景每帧填写；渲染器只读。"""

    wood: int = 0
    ore: int = 0
    parts: int = 0
    wood_cap: int = 400
    ore_cap: int = 400
    parts_cap: int = 400
    speed_label: str = "1X"
    tick: int = 0
    fps: float = 0.0
    update_ms: float = 0.0
    draw_ms: float = 0.0
    rss_mb: float = 0.0
    debug_lines: list[str] | None = None
    notice: str = ""


class HudRenderer:
    __slots__ = ("_bar", "_text", "_small", "_debug_bg", "_line", "_cache_limit")

    def __init__(self, text_cache_max: int = 256) -> None:
        self._cache_limit = text_cache_max
        self._bar = pygame.Surface((px(LOGICAL_WIDTH), px(TOP_BAR_H)), pygame.SRCALPHA)
        self._bar.fill((*palette.PANEL, HUD_ALPHA))
        self._text = TextCache(BODY_FONT_PX, palette.TEXT, text_cache_max)
        self._small = TextCache(SMALL_FONT_PX, (214, 224, 238), text_cache_max)
        self._line = px(LINE_H)
        self._debug_bg = pygame.Surface((px(560), px(LINE_H) * 9 + px(8)), pygame.SRCALPHA)
        self._debug_bg.fill((*palette.PANEL, 208))

    @property
    def text_cache_size(self) -> int:
        return len(self._text) + len(self._small)

    def clear_text_cache(self) -> None:
        self._text.clear()
        self._small.clear()

    def draw(self, surface: pygame.Surface, info: HudInfo) -> None:
        surface.blit(self._bar, (0, 0))
        text, top = self._text, px(16)
        text.draw(surface, info.speed_label, (px(MARGIN_X), top))
        columns = (("WOOD", info.wood, info.wood_cap), ("ORE", info.ore, info.ore_cap),
                   ("PARTS", info.parts, info.parts_cap))
        for index, (label, value, cap) in enumerate(columns):
            text.draw(surface, f"{label} {value}/{cap}", (px(112 + index * 152), top))
        text.draw(surface, f"TICK {info.tick}", (px(LOGICAL_WIDTH) - px(200), top))

        lines = info.debug_lines
        if lines:
            width = max(self._small.size(line)[0] for line in lines) + px(16)
            height = self._line * len(lines) + px(8)
            area = pygame.Rect(0, 0, min(width, self._debug_bg.get_width()),
                               min(height, self._debug_bg.get_height()))
            surface.blit(self._debug_bg, (px(MARGIN_X), px(TOP_BAR_H) + px(8)), area)
            for index, line in enumerate(lines):
                self._small.draw(surface, line, (px(MARGIN_X) + px(8), px(TOP_BAR_H) + px(8) + px(4) + index * self._line))
        if info.notice:
            self._text.draw_centered(surface, info.notice, px(LOGICAL_WIDTH) // 2,
                                     surface.get_height() - px(NOTICE_BOTTOM))
