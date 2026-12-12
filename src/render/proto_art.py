"""原型的美术接入层（pygame）。

- 按 docs/prototype/00-proto-scope.md §5 的文件名从 ``assets/pixel/`` 加载；尺寸、锚点
  （``blit_offset``，相对占地左上角）与九宫格切边优先读 ``assets/pixel/manifest.json``，
  读不到就用本文件里的契约默认值。
- 任何文件缺失或损坏都回退到程序化占位绘制：游戏任何时候都能跑。``missing`` 列出走了占位的键。
- 可选的地形变体：同名加 ``_2`` / ``_3``（如 ``tile_grass_2``），尺寸相同则按格子哈希混用。
- 受击闪白用"保留 alpha 的纯白剪影"，不设 colorkey。
"""
from __future__ import annotations

import json
import os
import pygame

from src.sim.proto_map import ORE, GRASS, DIRT, FOREST, ROCK, WATER

INK = (43, 33, 48)                 # 全局描边色 #2B2130
TILE_PX = 16

TILE_ORDER = (GRASS, DIRT, FOREST, ROCK, WATER, ORE)
TILE_NAMES = {GRASS: "grass", DIRT: "dirt", FOREST: "forest", ROCK: "rock", WATER: "water", ORE: "ore"}
# 键 → （契约文件名, 契约尺寸, 契约 blit_offset 相对占地左上角）
SPRITES = {
    "hq": ("bld_hq", (48, 64), (0, -16)),
    "lumber": ("bld_lumber", (32, 32), (0, 0)),
    "mine": ("bld_mine", (32, 32), (0, 0)),
    "barracks": ("bld_barracks", (32, 32), (0, 0)),
    "tower": ("bld_tower", (16, 32), (0, -16)),
    "soldier": ("unit_soldier", (16, 16), (0, 0)),
    "raider": ("enemy_raider", (16, 16), (0, 0)),
    "brute": ("enemy_brute", (24, 24), (-4, -8)),
    "elite": ("enemy_elite", (32, 32), (-8, -16)),
}
ICONS = {"wood": "icon_wood", "ore": "icon_ore", "soldier": "icon_soldier"}
UI = {"cursor": ("ui_cursor", (16, 16)), "panel": ("ui_panel", (48, 48)), "logo": ("ui_title_logo", None)}
PANEL_BORDER = 8                   # ui_panel 九宫格切边（px）
MAX_VARIANTS = 4


def read_manifest(root: str) -> dict:
    """读 manifest.json 的 assets 段；缺失或损坏时返回空字典（改用契约默认值）。"""
    try:
        with open(os.path.join(root, "manifest.json"), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    assets = data.get("assets") if isinstance(data, dict) else None
    return assets if isinstance(assets, dict) else {}


def _load(path: str, expected):
    """加载一张 PNG；尺寸与期望不符时最近邻缩放到期望尺寸。失败返回 None。"""
    if not os.path.isfile(path):
        return None
    try:
        surface = pygame.image.load(path)
        if pygame.display.get_init():
            surface = surface.convert_alpha()
        if expected is not None and surface.get_size() != tuple(expected):
            surface = pygame.transform.scale(surface, tuple(expected))
        return surface
    except Exception:
        return None


def _expected(manifest: dict, name: str, contract):
    entry = manifest.get(name)
    if isinstance(entry, dict):
        size = entry.get("size")
        if isinstance(size, (list, tuple)) and len(size) == 2:
            return (int(size[0]), int(size[1]))
    return contract


def _offset(manifest: dict, name: str, contract) -> tuple[int, int]:
    entry = manifest.get(name)
    if isinstance(entry, dict):
        offset = entry.get("blit_offset")
        if isinstance(offset, (list, tuple)) and len(offset) == 2:
            return (int(offset[0]), int(offset[1]))
    return contract


def nine_slice(source, border: int, width: int, height: int):
    """九宫格拉伸：四角固定，边与中心最近邻拉伸。"""
    sw, sh = source.get_size()
    border = max(1, min(border, sw // 2, sh // 2))
    width = max(width, 2 * border + 1)
    height = max(height, 2 * border + 1)
    out = pygame.Surface((width, height))
    b = border
    out.blit(source, (0, 0), (0, 0, b, b))
    out.blit(source, (width - b, 0), (sw - b, 0, b, b))
    out.blit(source, (0, height - b), (0, sh - b, b, b))
    out.blit(source, (width - b, height - b), (sw - b, sh - b, b, b))
    inner_w, inner_h = sw - 2 * b, sh - 2 * b
    out.blit(pygame.transform.scale(source.subsurface((b, 0, inner_w, b)), (width - 2 * b, b)), (b, 0))
    out.blit(pygame.transform.scale(source.subsurface((b, sh - b, inner_w, b)), (width - 2 * b, b)),
             (b, height - b))
    out.blit(pygame.transform.scale(source.subsurface((0, b, b, inner_h)), (b, height - 2 * b)), (0, b))
    out.blit(pygame.transform.scale(source.subsurface((sw - b, b, b, inner_h)), (b, height - 2 * b)),
             (width - b, b))
    out.blit(pygame.transform.scale(source.subsurface((b, b, inner_w, inner_h)),
                                    (width - 2 * b, height - 2 * b)), (b, b))
    return out


def white_copy(surface):
    """保留 alpha 的纯白剪影（受击闪白用）。"""
    white = surface.copy()
    white.fill((255, 255, 255, 0), special_flags=pygame.BLEND_RGBA_MAX)
    return white


class Art:
    """全部美术资源。``load_all()`` 一次加载完；之后只读。"""

    def __init__(self, assets_dir: str) -> None:
        self.root = os.path.abspath(assets_dir)
        self.pixel_dir = os.path.join(self.root, "pixel")
        self.manifest = read_manifest(self.pixel_dir)
        self.missing: list[str] = []         # 走了占位绘制的键
        self._tiles: dict[int, list] = {}
        self._sprites: dict[str, object] = {}
        self._offsets: dict[str, tuple[int, int]] = {}
        self._icons: dict[str, object] = {}
        self._ui: dict[str, object] = {}
        self._white: dict[int, object] = {}
        self._panels: dict[tuple[int, int], object] = {}
        self._ghosts: dict[str, object] = {}
        self._slots: dict[str, object] = {}

    # ---- 加载 ----
    def load_all(self) -> "Art":
        for kind in TILE_ORDER:
            self._tiles[kind] = self._load_tiles("tile_" + TILE_NAMES[kind], kind)
        for key, (name, size, offset) in SPRITES.items():
            surface = _load(self._path(name + ".png"), _expected(self.manifest, name, size))
            if surface is None:
                surface = placeholder_sprite(key)
                self.missing.append(name)
            self._sprites[key] = surface
            self._offsets[key] = _offset(self.manifest, name, offset)
        for key, name in ICONS.items():
            surface = _load(self._path(name + ".png"), _expected(self.manifest, name, (16, 16)))
            if surface is None:
                surface = placeholder_icon(key)
                self.missing.append(name)
            self._icons[key] = surface
        for key, (name, size) in UI.items():
            contract = (95, 48) if key == "logo" else size
            surface = _load(self._path(name + ".png"), _expected(self.manifest, name, contract))
            if surface is None:
                if key == "logo":
                    self.missing.append(name)     # 徽记缺失：标题界面改画文字，不需要占位图
                else:
                    surface = placeholder_ui(key)
                    self.missing.append(name)
            self._ui[key] = surface
        return self

    def _path(self, filename: str) -> str:
        return os.path.join(self.pixel_dir, filename)

    def _load_tiles(self, name: str, kind: int):
        """地形：主文件 + 可选变体（_2、_3…）；全缺则用占位。返回各变体的列表。"""
        expected = _expected(self.manifest, name, (TILE_PX, TILE_PX))
        frames = []
        for suffix in ("", "_2", "_3"):
            surface = _load(self._path(name + suffix + ".png"), expected)
            if surface is not None:
                frames.append(surface)
            if len(frames) >= MAX_VARIANTS:
                break
        if not frames:
            self.missing.append(name)
            return [placeholder_tile(kind, variant) for variant in range(4)]
        return frames

    # ---- 查询 ----
    def tile(self, kind: int, variant: int):
        frames = self._tiles[kind]
        return frames[variant % len(frames)]

    def sprite(self, key: str):
        return self._sprites[key]

    def offset(self, key: str) -> tuple[int, int]:
        return self._offsets[key]

    def icon(self, key: str):
        return self._icons[key]

    def cursor(self):
        return self._ui["cursor"]

    def logo(self):
        return self._ui["logo"]

    def panel(self, width: int, height: int):
        """窗口面板（九宫格拉伸，按尺寸缓存）。"""
        key = (int(width), int(height))
        surface = self._panels.get(key)
        if surface is None:
            source = self._ui["panel"]
            entry = self.manifest.get("ui_panel")
            border = PANEL_BORDER
            if isinstance(entry, dict) and isinstance(entry.get("nine_slice"), dict):
                border = int(entry["nine_slice"].get("border", PANEL_BORDER))
            surface = nine_slice(source, border, key[0], key[1])
            self._panels[key] = surface
        return surface

    def white(self, key: str):
        surface = self._white.get(key)
        if surface is None:
            surface = white_copy(self._sprites[key])
            self._white[key] = surface
        return surface

    def ghost(self, key: str):
        """半透明的建筑预览（放置时的虚影）。"""
        surface = self._ghosts.get(key)
        if surface is None:
            surface = self._sprites[key].copy()
            surface.set_alpha(112)
            self._ghosts[key] = surface
        return surface

    def slot_icon(self, key: str):
        """建造栏用的小图标：把建筑图等比缩到 16px 高。"""
        surface = self._slots.get(key)
        if surface is None:
            source = self._sprites[key]
            width, height = source.get_size()
            new_w = max(1, min(16, round(width * 16 / height)))
            surface = pygame.transform.scale(source, (new_w, 16)) if (new_w, 16) != (width, height) else source
            self._slots[key] = surface
        return surface


# ---- 程序化占位（素材缺失时用；取色与 assets/pixel/manifest.json 的全局调色板一致）----
_GRASS, _GRASS_D, _GRASS_L = (62, 154, 74), (30, 106, 56), (116, 192, 90)
_BROWN, _BROWN_D, _BROWN_L = (168, 106, 56), (122, 74, 38), (201, 146, 90)
_WATER, _WATER_L = (46, 120, 188), (90, 168, 220)
_ROCK, _ROCK_D, _ROCK_L = (110, 106, 124), (62, 58, 76), (158, 154, 174)
_BLUE, _BLUE_L, _GOLD, _STEEL, _WHITE = (44, 76, 160), (82, 120, 208), (216, 154, 36), (136, 148, 172), (205, 214, 226)
_SKIN, _PURPLE, _RED = (224, 168, 120), (118, 51, 235), (216, 56, 90)
_UI_DEEP, _UI_BLUE = (14, 20, 64), (32, 56, 140)


def _new(width: int, height: int):
    return pygame.Surface((max(1, width), max(1, height)), pygame.SRCALPHA)


def _outlined(inner):
    """给不透明像素的外圈加 1px 描边；结果比输入大 2px。"""
    width, height = inner.get_size()
    mask = _new(width + 2, height + 2)
    for ox, oy in ((0, 0), (2, 0), (0, 2), (2, 2)):
        mask.blit(inner, (ox, oy), special_flags=pygame.BLEND_RGBA_MAX)
    mask.fill((0, 0, 0, 0), special_flags=pygame.BLEND_RGB_MIN)
    out = mask.copy()
    out.fill(INK + (0,), special_flags=pygame.BLEND_RGB_MAX)
    out.blit(inner, (1, 1))
    return out


def _mount(inner, width: int, height: int):
    """描边后的图贴回契约尺寸的画布。"""
    out = _new(width, height)
    out.blit(_outlined(inner), (0, 0))
    return out


def _speckle(surface, color, seed: int, count: int, size) -> None:
    import random
    rng = random.Random(seed * 7919 + 13)
    w, h = surface.get_size()
    for _ in range(count):
        surface.fill(color, (rng.randrange(w), rng.randrange(h), size[0], size[1]))


def placeholder_tile(kind: int, variant: int = 0):
    surface = pygame.Surface((TILE_PX, TILE_PX))
    if kind == GRASS:
        surface.fill(_GRASS)
        _speckle(surface, _GRASS_D, variant, 5, (2, 1))
        _speckle(surface, _GRASS_L, variant + 7, 3, (1, 1))
    elif kind == DIRT:
        surface.fill(_BROWN)
        _speckle(surface, _BROWN_D, variant, 5, (2, 1))
        _speckle(surface, _BROWN_L, variant + 7, 3, (1, 1))
    elif kind == FOREST:
        surface.fill(_GRASS_D)
        surface.fill((20, 80, 44), (0, 0, 16, 16))
        surface.fill(_GRASS_D, (1, 1, 14, 14))
        surface.fill(_GRASS, (3, 3, 10, 8))
        surface.fill(_GRASS_L, (4, 4, 5, 3))
    elif kind == ROCK:
        surface.fill(_ROCK_D)
        surface.fill(_ROCK, (2, 2, 12, 7))
        surface.fill(_ROCK, (1, 8, 14, 6))
        surface.fill(_ROCK_L, (4, 3, 7, 2))
    elif kind == WATER:
        surface.fill(_WATER)
        surface.fill((28, 78, 140), (0, 11 + variant, 16, 2))
        surface.fill(_WATER_L, (2 + variant * 2, 4, 5, 1))
        surface.fill(_WATER_L, (9 - variant, 9, 4, 1))
    else:                                    # ORE
        surface.fill(_ROCK_D)
        surface.fill(_ROCK, (1, 1, 14, 14))
        for x, y in ((3, 4), (10, 3), (6, 10), (12, 11)):
            surface.fill(_GOLD, (x, y, 3, 2))
            surface.fill((252, 236, 156), (x, y, 1, 1))
    return surface


def _unit(body, face, hood, legs, big: bool = False) -> None:
    w, h = body.get_size()
    cx = w // 2
    pygame.draw.rect(body, legs, (cx - 3, h - 5, 2, 4))
    pygame.draw.rect(body, legs, (cx + 1, h - 5, 2, 4))
    pygame.draw.rect(body, hood, (cx - 4, h - 11, 8, 7))
    pygame.draw.rect(body, face, (cx - 3, h - 16, 6, 5))
    pygame.draw.rect(body, hood, (cx - 4, h - 18, 8, 3))
    pygame.draw.rect(body, INK, (cx - 2, h - 14, 1, 1))
    pygame.draw.rect(body, INK, (cx + 1, h - 14, 1, 1))
    if big:
        pygame.draw.rect(body, _STEEL, (cx + 5, h - 18, 2, 14))


def placeholder_sprite(key: str):
    width, height = SPRITES[key][1]
    s = _new(width - 2, height - 2)
    w, h = s.get_size()
    if key == "hq":
        pygame.draw.rect(s, _STEEL, (3, 32, w - 6, h - 33))
        for x in range(3, w - 6, 7):
            pygame.draw.rect(s, _WHITE, (x, 28, 4, 4))
        pygame.draw.rect(s, _WHITE, (10, 14, w - 20, 22))
        pygame.draw.polygon(s, _BLUE, ((8, 14), (w - 8, 14), (w - 14, 4), (14, 4)))
        pygame.draw.polygon(s, _BLUE_L, ((14, 4), (w - 14, 4), (w - 16, 8), (16, 8)))
        pygame.draw.rect(s, _GOLD, (w // 2, 0, 1, 5))
        pygame.draw.rect(s, _RED, (w // 2 + 1, 1, 6, 4))
        pygame.draw.rect(s, _BROWN_D, (w // 2 - 4, h - 12, 8, 12))
        for x in (w // 2 - 12, w // 2 + 9):
            pygame.draw.rect(s, _GOLD, (x, 36, 3, 5))
            pygame.draw.rect(s, _BLUE_L, (x + 1, 37, 1, 3))
    elif key == "tower":
        pygame.draw.rect(s, _STEEL, (4, 9, w - 8, h - 9))
        pygame.draw.rect(s, _WHITE, (2, 3, w - 4, 6))
        for x in (2, 7, 12):
            pygame.draw.rect(s, _WHITE, (x, 1, 3, 2))
        pygame.draw.rect(s, INK, (w // 2 - 1, 15, 2, 5))
    elif key in ("lumber", "mine", "barracks"):
        roof = {"lumber": _BROWN_D, "mine": _ROCK, "barracks": _RED}[key]
        wall = {"lumber": _BROWN, "mine": _ROCK_D, "barracks": _STEEL}[key]
        pygame.draw.rect(s, wall, (2, 13, w - 4, h - 13))
        pygame.draw.polygon(s, roof, ((0, 13), (w, 13), (w - 5, 4), (5, 4)))
        pygame.draw.rect(s, _BROWN_D, (w // 2 - 3, 19, 6, h - 19))
        if key == "lumber":
            pygame.draw.rect(s, _BROWN_L, (w - 11, h - 8, 8, 4))
        elif key == "mine":
            pygame.draw.rect(s, INK, (w // 2 - 3, 17, 6, h - 17))
            pygame.draw.rect(s, _GOLD, (6, 16, 3, 2))
        else:
            pygame.draw.rect(s, _GOLD, (5, 16, 4, 5))
    elif key == "soldier":
        _unit(s, _SKIN, _BLUE, _STEEL)
    elif key == "raider":
        _unit(s, _SKIN, _PURPLE, _RED)
    elif key in ("brute", "elite"):
        _unit(s, _SKIN if key == "brute" else _WHITE, _PURPLE if key == "brute" else INK,
              (60, 52, 80) if key == "brute" else _BLUE, True)
        if key == "elite":
            pygame.draw.rect(s, _GOLD, (w // 2 - 6, h // 2, 12, 2))
    return _mount(s, width, height)


def placeholder_icon(key: str):
    s = _new(14, 14)
    if key == "wood":
        pygame.draw.rect(s, _BROWN, (1, 8, 12, 4))
        pygame.draw.rect(s, _BROWN_L, (2, 3, 12, 4))
        pygame.draw.rect(s, _BROWN_D, (12, 4, 2, 2))
    elif key == "ore":
        pygame.draw.rect(s, _ROCK, (2, 6, 11, 7))
        pygame.draw.rect(s, _GOLD, (4, 3, 5, 5))
        pygame.draw.rect(s, (252, 236, 156), (5, 4, 2, 2))
    else:
        pygame.draw.rect(s, _STEEL, (4, 3, 7, 4))
        pygame.draw.rect(s, _SKIN, (5, 7, 5, 4))
        pygame.draw.rect(s, _RED, (6, 1, 3, 2))
    return _mount(s, 16, 16)


def placeholder_ui(key: str):
    if key == "cursor":
        s = _new(16, 16)
        for x, y, sx, sy in ((1, 1, 1, 1), (14, 1, -1, 1), (1, 14, 1, -1), (14, 14, -1, -1)):
            pygame.draw.rect(s, _WHITE, (min(x, x + sx * 4), min(y, y + sy * 4), 5, 1))
            pygame.draw.rect(s, _WHITE, (min(x, x + sx * 4), min(y, y + sy * 4), 1, 5))
        return s
    # 窗口：深蓝渐变 + 3px 描边圈（四角 8px 固定，九宫格可拉伸）
    s = pygame.Surface((48, 48))
    s.fill(_UI_DEEP)
    s.fill(_UI_BLUE, (3, 3, 42, 42))
    for y in range(4, 44):
        ratio = (y - 4) / 40.0
        s.fill((int(32 + 24 * (1 - ratio)), int(56 + 48 * (1 - ratio)), int(140 + 72 * (1 - ratio))),
               (4, y, 40, 1))
    return s
