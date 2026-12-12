"""原型的字体、文字缓存与 HUD（pygame）。

- 字体：走 ``src.render.proto_font.FontChain`` 字体链——随包像素字体（Fusion Pixel 12px，antialias=False、
  行高 16、整数坐标）→ 其它随包字体 → 系统中文字体（黑体 → 宋体 → 雅黑）→ pygame 自带字体。
  **逐字**回退：主字体没画的字自动用后备字体画，不会出空心方框；字体文件缺失或损坏时同样顺延到下一个。
- 文字按 (内容, 颜色, 字号) 缓存，条目有上限；每条都带 1px 深色投影。
- HUD 布局：顶栏 24px（资源 / 士兵 / 波次 / 速度）、状态行 16px（窄底板）、建造栏 40px（4 个格子）。
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

import pygame

from src.render.proto_font import FontChain, font_sources
from src.sim.proto_game import BUILD_ORDER

TEXT = (255, 247, 229)
SHADOW = (24, 16, 34)
WARN = (255, 122, 89)
GOLD = (255, 213, 79)
GRAY = (160, 160, 184)
GREEN = (132, 226, 132)
WHITE = (255, 255, 255)

BODY = 12                 # 正文字号
BIG = 24                  # 标题字号（12 的整数倍：位图字体整数放大不糊）
LINE_H = 16               # 行高
TOP_H = 24                # 顶栏高度
BAR_H = 40                # 建造栏高度
BAR_Y = 224 - BAR_H
STATUS_Y = BAR_Y - LINE_H
STATUS_PANEL_Y = STATUS_Y - 2                      # 状态行底板的上沿（底板比文字上下各宽 2px）
BAR_SLOT_X, BAR_SLOT_Y = 2, BAR_Y + 2              # 建造栏第一个条目的左上角
BAR_SLOT_W, BAR_SLOT_H, BAR_SLOT_PITCH = 62, 36, 63   # 条目的宽、高、相邻条目的间距
SCREEN_W, SCREEN_H = 256, 224

NAMES = {"hq": "总督府", "lumber": "伐木场", "mine": "矿场", "barracks": "兵营", "tower": "哨塔",
         "soldier": "士兵", "raider": "掠袭者", "brute": "蛮兵", "elite": "精英"}
NOTICES = {"no_res": "资源不足", "blocked": "此处不可建造", "limit": "建筑数量已达上限",
           "save_failed": "存档写入失败", "focus_pause": "窗口失去焦点，已暂停（空格继续）",
           "saved": "已保存", "corrupt": "存档损坏：旧档已另存备份，请开始新游戏",
           "music_on": "音乐：开", "music_off": "音乐：关", "music_unavailable": "音乐不可用"}
HINTS = ("1-4 建造  左键 放置/选中  右键 取消", "空格 暂停  T 切换 1×/2×/4×  F11 全屏",
         "WASD / 方向键 滚屏  Esc 菜单")


class FontBook:
    """按 (文字, 颜色, 字号) 缓存的文字贴图；条目有上限，不会随内容无限增长。"""

    def __init__(self, assets_dir: str, cache_max: int = 1024) -> None:
        if not pygame.font.get_init():
            pygame.font.init()
        self.sources = font_sources(assets_dir)         # 字体链候选表（按优先级）
        self.path, self.antialias, self.source = self.sources[0]     # 主字体
        self._chains: dict[int, FontChain] = {}
        self._cache: OrderedDict[tuple, pygame.Surface] = OrderedDict()
        self._max = max(8, int(cache_max))

    def __len__(self) -> int:
        return len(self._cache)

    def chain(self, size: int = BODY) -> FontChain:
        """某字号下的字体链（按字号缓存）。"""
        found = self._chains.get(size)
        if found is None:
            found = FontChain(self.sources, size)
            self._chains[size] = found
        return found

    def loaded(self, size: int = BODY) -> list[str]:
        """这条链里到目前为止真正加载过的字体（按先后）。"""
        return self.chain(size).loaded()

    def missing(self, text: str, bundled_only: bool = False) -> set[str]:
        """画不出的字符（给字体覆盖测试与自检用）。``bundled_only``：只看随包的像素字体。"""
        return self.chain(BODY).missing(text, bundled_only)

    def font(self, size: int = BODY) -> pygame.font.Font:
        """主字体的 Font 对象（只有确定是纯主字体文字时才直接用它）。"""
        return self.chain(size).primary.font

    def size(self, text: str, size: int = BODY) -> tuple[int, int]:
        chain = self.chain(size)
        return chain.width(text), chain.primary.height

    def render(self, text: str, color=TEXT, size: int = BODY) -> pygame.Surface:
        key = (text, color, size)
        surface = self._cache.get(key)
        if surface is None:
            surface = self.chain(size).render(text, color)
            self._cache[key] = surface
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        return surface

    def draw(self, surface, text: str, pos, color=TEXT, size: int = BODY, shadow: bool = True) -> int:
        """画在整数坐标上（带 1px 投影），返回文字宽度。"""
        image = self.render(text, color, size)
        x, y = int(pos[0]), int(pos[1])
        if shadow:
            surface.blit(self.render(text, SHADOW, size), (x + 1, y + 1))
        surface.blit(image, (x, y))
        return image.get_width()

    def draw_right(self, surface, text: str, right: int, top: int, color=TEXT, size: int = BODY) -> int:
        return self.draw(surface, text, (right - self.size(text, size)[0], top), color, size)

    def draw_center(self, surface, text: str, centre_x: int, top: int, color=TEXT, size: int = BODY) -> None:
        self.draw(surface, text, (centre_x - self.size(text, size)[0] // 2, top), color, size)


def dim(surface, alpha: int = 120) -> None:
    """压暗整个画面（暂停、结算时垫在场景上）。"""
    overlay = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
    overlay.fill((8, 6, 20, max(0, min(255, alpha))))
    surface.blit(overlay, (0, 0))


def cost_text(spec) -> str:
    parts = []
    if spec.wood:
        parts.append(f"木{spec.wood}")
    if spec.ore:
        parts.append(f"矿{spec.ore}")
    return " ".join(parts) or "免费"


def over_hud(y: int) -> bool:
    """逻辑纵坐标 y 是否压在 HUD 上（顶栏、状态行、建造栏）。这些地方的左键不落到地图上。"""
    return y < TOP_H or y >= STATUS_PANEL_Y


def build_bar_slot(mx: int, my: int) -> int | None:
    """逻辑坐标 (mx, my) 落在第几个建造栏条目上（0 起，对应数字键 1–4）；不在条目上返回 None。"""
    column, row = mx - BAR_SLOT_X, my - BAR_SLOT_Y
    if row < 0 or row >= BAR_SLOT_H or column < 0:
        return None
    index, offset = divmod(column, BAR_SLOT_PITCH)
    return index if offset < BAR_SLOT_W and index < len(BUILD_ORDER) else None


@dataclass
class HudState:
    """一帧的界面状态（由场景填写；HUD 只读）。"""

    build_kind: str | None = None
    placeable: bool | None = None      # 光标处能否放置；None = 光标不在地图上
    selected_id: int | None = None
    speed: int = 1
    hint: str = HINTS[0]
    notice: str = ""                   # 已翻译好的提示文字（优先于其他状态行）


def _status_line(game, state: HudState) -> tuple[str, str, tuple]:
    """状态行的内容：返回 (主体, 结尾提示, 结尾颜色)。"""
    if state.notice:
        return state.notice, "", WARN
    if state.build_kind is not None:
        spec = game.rules.buildings[state.build_kind]
        extra = {"lumber": f"每秒+{spec.wood_s:g}木", "mine": f"每秒+{spec.ore_s:g}矿",
                 "barracks": f"训练士兵 上限+{spec.cap}",
                 "tower": f"射程{game.rules.tower_range:g}"}[state.build_kind]
        if not game.can_afford(state.build_kind):
            tail, color = "资源不足", WARN
        elif state.placeable is False:
            tail, color = "此处不可建造", WARN
        else:
            tail, color = "左键放置", GREEN
        return f"{NAMES[state.build_kind]} 造价 {cost_text(spec)}  {extra}  ", tail, color
    entity = game.by_id.get(state.selected_id) if state.selected_id is not None else None
    if entity is not None and entity.hp > 0:
        kind = getattr(entity, "kind", "")
        label = NAMES.get(kind, kind)
        if hasattr(entity, "w"):
            extra = f"  射程{game.rules.tower_range:g}" if kind == "tower" else ""
        else:
            extra = f"  {'我方' if entity.side == 0 else '敌方'}"
        return f"{label}  生命 {entity.hp}/{entity.max_hp}{extra}", "", TEXT
    return state.hint, "", GRAY


def draw_hud(surface, font: FontBook, art, game, state: HudState) -> None:
    """画顶栏、状态行、建造栏。"""
    surface.blit(art.panel(SCREEN_W, TOP_H), (0, 0))
    x = 4
    for key, value in (("wood", game.res["wood"]), ("ore", game.res["ore"])):
        surface.blit(art.icon(key), (x, 4))
        x += 18
        x += font.draw(surface, str(int(value)), (x, 4)) + 8
    surface.blit(art.icon("soldier"), (x, 4))
    x += 18
    font.draw(surface, f"{len(game.soldiers)}/{game.soldier_cap}", (x, 4))
    secs = int(game.countdown_s() + 0.999)
    label = ("备战" if game.wave == 0 else f"第{game.wave}波") + f" {secs // 60}:{secs % 60:02d}"
    right = SCREEN_W - 4
    speed = "暂停" if state.speed == 0 else f"{state.speed}×"
    right -= font.draw_right(surface, speed, right, 4, WARN if state.speed == 0 else GOLD) + 8
    font.draw_right(surface, label, right, 4)

    main, tail, colour = _status_line(game, state)
    # 状态行垫一条窄窗口底板：直接画在地图上的话，复杂的地面花纹会让文字（与右缘的长文案）难以辨认。
    surface.blit(art.panel(SCREEN_W, LINE_H + 4), (0, STATUS_PANEL_Y))      # 底边 2px 压在建造栏下面
    width = font.draw(surface, main, (4, STATUS_Y), WARN if state.notice else TEXT)
    if tail:
        font.draw(surface, tail, (4 + width, STATUS_Y), colour)

    surface.blit(art.panel(SCREEN_W, BAR_H), (0, BAR_Y))
    for index, kind in enumerate(BUILD_ORDER):
        x = BAR_SLOT_X + index * BAR_SLOT_PITCH
        y = BAR_SLOT_Y
        surface.blit(art.panel(BAR_SLOT_W, BAR_SLOT_H), (x, y))
        if state.build_kind == kind:
            pygame.draw.rect(surface, GOLD, (x, y, BAR_SLOT_W, BAR_SLOT_H), 1)
            pygame.draw.rect(surface, GOLD, (x + 1, y + 1, BAR_SLOT_W - 2, BAR_SLOT_H - 2), 1)
        spec = game.rules.buildings[kind]
        affordable = game.can_afford(kind)
        icon = art.slot_icon(kind)
        surface.blit(icon, (x + 3, y + 2 + (16 - icon.get_height()) // 2))
        font.draw(surface, NAMES[kind], (x + 4 + icon.get_width(), y + 2), TEXT if affordable else GRAY)
        font.draw(surface, cost_text(spec), (x + 4, y + 18), TEXT if affordable else WARN)
        font.draw_right(surface, str(index + 1), x + 60, y + 18, GOLD)
