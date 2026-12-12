"""原型的世界绘制（pygame）：地形缓存、按底边行号排序的实体、光标、表现层特效。

- 整张地图的地形一次画进一张缓存面，每帧只 blit 视口那一块。
- 建筑与单位按"占地底边的行号"排序（画家算法），总督府与哨塔高出的 16px 才会被南侧单位正确遮挡。
- 特效（闪白、飘字、弹道、震屏、横幅）只存在于本模块，不进模拟、不进存档，数量有上限。
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import pygame

from src.core.params import param
from src.render.proto_art import TILE_PX, Art
from src.render.proto_hud import BIG, GOLD, SCREEN_H, SCREEN_W, WARN, WHITE, FontBook

GREEN_TINT = (96, 255, 144, 70)
RED_TINT = (255, 80, 80, 96)
BAR_GREEN, BAR_GOLD, BAR_RED, BAR_BG = (110, 224, 110), (240, 208, 64), (240, 80, 72), (24, 16, 34)


def clamp(value, lo, hi):
    return lo if value < lo else (hi if value > hi else value)


class Camera:
    """镜头左上角的世界像素坐标（浮点，绘制时取整并钳制在地图内）。"""

    __slots__ = ("x", "y")

    def __init__(self, x: float = 0.0, y: float = 0.0) -> None:
        self.x = float(x)
        self.y = float(y)

    def clamp(self, game) -> None:
        size = game.cells * TILE_PX
        self.x = clamp(self.x, 0.0, size - SCREEN_W)
        self.y = clamp(self.y, 0.0, size - SCREEN_H)

    def centre_on_cell(self, game, cx: float, cy: float) -> None:
        self.x = cx * TILE_PX - SCREEN_W / 2
        self.y = cy * TILE_PX - SCREEN_H / 2
        self.clamp(game)


@dataclass
class ViewUi:
    """一帧的绘制参数（由场景填写）。"""

    hover: tuple[int, int] | None = None
    mouse_inside: bool = False
    build_kind: str | None = None
    selected_id: int | None = None


class Effects:
    """表现层状态：全部有上限、随时间清理。

    受击闪白是"短亮 + 冷却"（P-PROTO-07）：同一个对象被连续攻击时，每次只亮 ``flash_on`` 秒，
    之后至少隔 ``flash_gap`` 秒才会再亮。占空比 ≤ flash_on / (flash_on + flash_gap) = 25%，
    所以被围攻时建筑与单位的原画在四分之三的时间里看得见（旧实现每次命中都续满，围攻下整栋一直是白的）。
    """

    def __init__(self, max_floaters: int = 64, flash_on: float | None = None,
                 flash_gap: float | None = None) -> None:
        self.max = max(1, int(max_floaters))
        spec = param("P-PROTO-07")
        self.flash_on = float(spec["flash_on_s"] if flash_on is None else flash_on)
        self.flash_gap = float(spec["flash_gap_s"] if flash_gap is None else flash_gap)
        self.floater_life = float(spec["floater_s"])
        self.tracer_life = float(spec["tracer_s"])
        self.flashing: dict[int, float] = {}     # 对象编号 → 还要亮多少秒
        self.cooldown: dict[int, float] = {}     # 对象编号 → 距下次允许闪白还有多少秒
        self.floaters: list[list] = []           # [格x, 格y, 文字, 剩余秒]
        self.shots: list[list] = []              # [格x0, 格y0, 格x1, 格y1, 剩余秒]
        self.shake = 0.0
        self.banner: tuple[str, float] = ("", 0.0)

    def clear(self) -> None:
        self.flashing.clear()
        self.cooldown.clear()
        self.floaters.clear()
        self.shots.clear()
        self.shake = 0.0
        self.banner = ("", 0.0)

    def trigger_flash(self, uid: int) -> bool:
        """请求闪白：冷却中直接忽略（返回 False），否则亮 ``flash_on`` 秒并进入冷却。"""
        if self.cooldown.get(uid, 0.0) > 0.0:
            return False
        self.flashing[uid] = self.flash_on
        self.cooldown[uid] = self.flash_on + self.flash_gap
        return True

    def on_events(self, events, game) -> None:
        hq_id = game.hq.id if game.hq is not None else -1
        for event in events:
            kind = event[0]
            if kind == "hit":
                self.trigger_flash(event[1])
                if len(self.floaters) >= self.max:
                    self.floaters.pop(0)
                self.floaters.append([event[2], event[3], str(event[4]), self.floater_life])
                if event[1] == hq_id:
                    self.shake = max(self.shake, 1.5)
            elif kind == "shot":
                if len(self.shots) >= self.max:
                    self.shots.pop(0)
                self.shots.append([event[1], event[2], event[3], event[4], self.tracer_life])
            elif kind == "die":
                self.flashing.pop(event[1], None)
                self.cooldown.pop(event[1], None)
            elif kind == "wave_start":
                self.banner = (f"第 {event[1]} 波" + ("  精英" if event[2] else ""), 2.5)
            elif kind == "game_over":
                self.shake = 5.0

    def update(self, dt: float) -> None:
        self.flashing = {uid: left - dt for uid, left in self.flashing.items() if left > dt}
        self.cooldown = {uid: left - dt for uid, left in self.cooldown.items() if left > dt}
        for floater in self.floaters:
            floater[3] -= dt
        self.floaters = [f for f in self.floaters if f[3] > 0]
        for shot in self.shots:
            shot[4] -= dt
        self.shots = [s for s in self.shots if s[4] > 0]
        self.shake = max(0.0, self.shake - 16.0 * dt)
        if self.banner[1] > 0:
            self.banner = (self.banner[0], self.banner[1] - dt)


class ProtoView:
    def __init__(self, art: Art, font: FontBook, max_floaters: int = 64) -> None:
        self.art = art
        self.font = font
        self.effects = Effects(max_floaters)
        self.terrain = None
        self.terrain_builds = 0            # 地形缓存重建次数（每换一张地图 +1；浸泡检查用）
        self._terrain_map = None
        self.shake_x = 0
        self.shake_y = 0
        self._shadow = pygame.Surface((12, 4), pygame.SRCALPHA)
        pygame.draw.ellipse(self._shadow, (20, 16, 34, 110), (0, 0, 12, 4))
        self._tint = {}
        for ok, color in ((True, GREEN_TINT), (False, RED_TINT)):
            tint = pygame.Surface((TILE_PX, TILE_PX), pygame.SRCALPHA)
            tint.fill(color)
            self._tint[ok] = tint

    # ---- 地形缓存 ----
    def bind(self, game) -> None:
        """换了一局（新地图）就重建地形缓存。"""
        if self._terrain_map is not game.map:
            self.build_terrain(game)

    def build_terrain(self, game) -> None:
        n = game.cells
        tiles = game.map.tiles
        art = self.art
        terrain = pygame.Surface((n * TILE_PX, n * TILE_PX))
        for y in range(n):
            row = y * n
            for x in range(n):
                variant = ((x * 73856093) ^ (y * 19349663)) & 4095
                terrain.blit(art.tile(tiles[row + x], variant), (x * TILE_PX, y * TILE_PX))
        self.terrain = terrain
        self._terrain_map = game.map
        self.terrain_builds += 1

    def reset(self, game) -> None:
        self.effects.clear()
        self.bind(game)

    # ---- 每帧 ----
    def update(self, dt: float) -> None:
        self.effects.update(min(dt, 0.1))
        amp = self.effects.shake
        if amp >= 1.0:
            self.shake_x = random.randint(-int(amp), int(amp))
            self.shake_y = random.randint(-int(amp), int(amp))
        else:
            self.shake_x = self.shake_y = 0

    def draw(self, surface, game, cam: Camera, ui: ViewUi) -> None:
        self.bind(game)
        art = self.art
        effects = self.effects
        size = game.cells * TILE_PX
        ox = clamp(int(round(cam.x)) + self.shake_x, 0, size - SCREEN_W)
        oy = clamp(int(round(cam.y)) + self.shake_y, 0, size - SCREEN_H)
        surface.blit(self.terrain, (0, 0), (ox, oy, SCREEN_W, SCREEN_H))
        left, top = ox - 24, oy - 48
        right, bottom = ox + SCREEN_W + 24, oy + SCREEN_H + 8
        items = []
        for building in game.buildings:
            if building.hp <= 0:
                continue
            bx, by = building.x * TILE_PX, building.y * TILE_PX
            if (bx + building.w * TILE_PX < left or bx > right
                    or by + building.h * TILE_PX < top or by > bottom):
                continue
            off = art.offset(building.kind)
            items.append((building.y + building.h, building.id, building.kind,
                          bx + off[0] - ox, by + off[1] - oy, building))
        for unit in game.soldiers:
            self._collect(items, unit, ox, oy, left, top, right, bottom)
        for unit in game.enemies:
            self._collect(items, unit, ox, oy, left, top, right, bottom)
        items.sort(key=lambda item: (item[0], item[1]))
        for _, uid, kind, sx, sy, entity in items:
            image = art.white(kind) if uid in effects.flashing else art.sprite(kind)
            is_unit = not hasattr(entity, "w")
            if is_unit:
                surface.blit(self._shadow, (sx + (image.get_width() - 12) // 2, sy + image.get_height() - 3))
            surface.blit(image, (sx, sy))
            if ui.selected_id == uid:
                if is_unit:
                    box = (sx + (image.get_width() - TILE_PX) // 2, sy + image.get_height() - TILE_PX,
                           TILE_PX, TILE_PX)
                else:
                    box = (entity.x * TILE_PX - ox, entity.y * TILE_PX - oy,
                           entity.w * TILE_PX, entity.h * TILE_PX)
                pygame.draw.rect(surface, WHITE, box, 1)
            if entity.hp < entity.max_hp:
                width = 14 if is_unit else max(14, getattr(entity, "w", 1) * TILE_PX - 8)
                x0 = sx + (image.get_width() - width) // 2
                y0 = sy - 4
                ratio = entity.hp / entity.max_hp
                colour = BAR_GREEN if ratio > 0.5 else (BAR_GOLD if ratio > 0.25 else BAR_RED)
                pygame.draw.rect(surface, BAR_BG, (x0 - 1, y0 - 1, width + 2, 4))
                pygame.draw.rect(surface, colour, (x0, y0, max(1, round(width * ratio)), 2))
        for shot in effects.shots:
            pygame.draw.line(surface, (255, 240, 196),
                             (round(shot[0] * TILE_PX) - ox, round(shot[1] * TILE_PX) - oy),
                             (round(shot[2] * TILE_PX) - ox, round(shot[3] * TILE_PX) - oy), 1)
        self._draw_cursor(surface, game, ui, ox, oy)
        for floater in effects.floaters:
            text = floater[2]
            self.font.draw(surface, text,
                           (round(floater[0] * TILE_PX) - ox - self.font.size(text)[0] // 2,
                            round(floater[1] * TILE_PX) - oy - 16), WARN)
        if effects.banner[1] > 0:
            self.font.draw_center(surface, effects.banner[0], SCREEN_W // 2, 64, GOLD, BIG)

    def _collect(self, items, unit, ox, oy, left, top, right, bottom) -> None:
        if unit.hp <= 0:
            return
        px, py = round(unit.x * TILE_PX - 8), round(unit.y * TILE_PX - 8)
        if px + TILE_PX < left or px > right or py + TILE_PX < top or py > bottom:
            return
        off = self.art.offset(unit.kind)
        items.append((unit.y, unit.id, unit.kind, px + off[0] - ox, py + off[1] - oy, unit))

    def _draw_cursor(self, surface, game, ui: ViewUi, ox, oy) -> None:
        if not ui.mouse_inside or ui.hover is None:
            return
        hx, hy = ui.hover
        art = self.art
        if ui.build_kind is None:
            surface.blit(art.cursor(), (hx * TILE_PX - ox, hy * TILE_PX - oy))
            return
        ok, _ = game.can_build(ui.build_kind, hx, hy)
        spec = game.rules.buildings[ui.build_kind]
        ax, ay = game.anchor(ui.build_kind, hx, hy)
        tint = self._tint[ok]
        for yy in range(spec.h):
            for xx in range(spec.w):
                surface.blit(tint, ((ax + xx) * TILE_PX - ox, (ay + yy) * TILE_PX - oy))
        off = art.offset(ui.build_kind)
        surface.blit(art.ghost(ui.build_kind), (ax * TILE_PX + off[0] - ox, ay * TILE_PX + off[1] - oy))
        cursor = art.cursor()
        for yy in range(spec.h):
            for xx in range(spec.w):
                surface.blit(cursor, ((ax + xx) * TILE_PX - ox, (ay + yy) * TILE_PX - oy))
