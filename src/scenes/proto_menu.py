"""原型的标题、暂停菜单、结算三个界面场景（pygame）。

标题界面是"继续 / 新游戏"的入口：有能读通的存档才亮"继续游戏"；存档损坏或版本不符时提示新建。
"""
from __future__ import annotations

import pygame

from src.render.proto_hud import (BIG, GOLD, GRAY, GREEN, LINE_H, NOTICES, SCREEN_H, SCREEN_W, TEXT, WARN,
                                  WHITE, dim)
from src.scenes.base import Scene
from src.scenes.proto_ctx import UiContext
from src.sim.proto_game import ProtoGame

TITLE_SEED = 20261212          # 标题背景用的固定地图


def fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60}:{total % 60:02d}"


def draw_mouse(surface, x: int, y: int) -> None:
    """菜单里的小箭头光标（窗口里隐藏了系统光标）。"""
    pygame.draw.polygon(surface, (24, 16, 34), ((x, y), (x, y + 9), (x + 2, y + 7), (x + 4, y + 10),
                                                (x + 6, y + 9), (x + 4, y + 6), (x + 7, y + 6)))
    pygame.draw.polygon(surface, WHITE, ((x + 1, y + 2), (x + 1, y + 8), (x + 3, y + 6), (x + 4, y + 8),
                                        (x + 5, y + 7), (x + 4, y + 5), (x + 6, y + 5)))


class Menu:
    """纵向菜单：上下键选择、回车确认；鼠标悬停高亮、左键确认。"""

    def __init__(self, rows, enabled=None) -> None:
        self.rows = list(rows)
        self.enabled = list(enabled) if enabled is not None else [True] * len(self.rows)
        self.index = next((i for i, ok in enumerate(self.enabled) if ok), 0)
        self.rect = (0, 0, 0, 0)

    def layout(self, top: int, width: int) -> None:
        self.rect = (SCREEN_W // 2 - width // 2, top, width, len(self.rows) * LINE_H + 12)

    def row_rect(self, index: int):
        x, y, w, _ = self.rect
        return (x + 4, y + 6 + index * LINE_H, w - 8, LINE_H)

    def handle(self, app) -> int | None:
        """处理一帧输入；返回被激活的行号，没有则 None。"""
        inp = app.input
        step = (1 if inp.was_pressed("down") else 0) - (1 if inp.was_pressed("up") else 0)
        if step:
            index = self.index
            for _ in range(len(self.rows)):
                index = (index + step) % len(self.rows)
                if self.enabled[index]:
                    break
            self.index = index
        for index in range(len(self.rows)):
            if self.enabled[index] and pygame.Rect(self.row_rect(index)).collidepoint(inp.mouse_x, inp.mouse_y):
                self.index = index
                if "left" in inp.mouse_pressed:
                    return index
        if inp.was_pressed("confirm") and self.enabled[self.index]:
            return self.index
        return None

    def draw(self, surface, art, font) -> None:
        x, y, w, h = self.rect
        surface.blit(art.panel(w, h), (x, y))
        for index, label in enumerate(self.rows):
            rx, ry, _, _ = self.row_rect(index)
            colour = TEXT if self.enabled[index] else GRAY
            if index == self.index and self.enabled[index]:
                font.draw(surface, ">", (rx, ry), GOLD)
            font.draw_center(surface, label, x + w // 2, ry, colour)


class TitleScene(Scene):
    modal = True
    opaque = True

    def __init__(self, ctx: UiContext) -> None:
        self.ctx = ctx
        self.loaded, self.status = ctx.store.load()
        best = ctx.store.best()
        self.menu = Menu(["继续游戏", "新游戏", "退出游戏"], [self.loaded is not None, True, True])
        if self.loaded is None:
            self.menu.index = 1
        self.menu.layout(108, 132)
        self.best_text = (f"最佳纪录  第 {best['wave']} 波 · 击杀 {best['kills']} · {fmt_time(best['seconds'])}"
                          if best["wave"] > 0 else "尚无纪录 · 总督府被毁即结算")
        self.notice = ""
        if self.status == "corrupt":
            self.notice = "存档损坏：旧档已备份，请新开一局"
        elif self.status == "version":
            self.notice = "存档版本不符：旧档已备份，请新开一局"
        ctx.view.bind(ProtoGame(TITLE_SEED))      # 标题背景：一张固定种子的地图

    def _start(self, app, game: ProtoGame) -> None:
        from src.scenes.proto_world import ProtoWorldScene
        self.loaded = None
        app.replace(ProtoWorldScene(self.ctx, game))

    def handle_input(self, app) -> bool:
        choice = self.menu.handle(app)
        if choice == 0 and self.loaded is not None:
            self._start(app, self.loaded)
        elif choice == 1:
            self._start(app, ProtoGame(self.ctx.next_seed()))
        elif choice == 2:
            app.request_quit()
        return True

    def draw(self, app, surface) -> None:
        art, font = self.ctx.art, self.ctx.fonts
        terrain = self.ctx.view.terrain
        if terrain is not None:
            surface.blit(terrain, (0, 0), (384, 384, SCREEN_W, SCREEN_H))
        dim(surface, 150)
        logo = art.logo()
        if logo is not None:
            surface.blit(logo, (SCREEN_W // 2 - logo.get_width() // 2, 20))
        else:
            font.draw_center(surface, "CLAM REPOSE", SCREEN_W // 2, 28, GOLD, BIG)
        font.draw_center(surface, "Clam Repose", SCREEN_W // 2, 74, TEXT)
        font.draw_center(surface, self.best_text, SCREEN_W // 2, 92, GRAY)
        self.menu.draw(surface, art, font)
        if self.notice:
            font.draw_center(surface, self.notice, SCREEN_W // 2, 176, WARN)
        font.draw_center(surface, "↑↓ 选择   Enter 确认   F11 全屏", SCREEN_W // 2, 192, TEXT)
        font.draw_center(surface, "完全离线 · 单机 · 自动存档", SCREEN_W // 2, 206, GRAY)
        if self.ctx.window.mouse_inside:
            draw_mouse(surface, app.input.mouse_x, app.input.mouse_y)


class PauseMenuScene(Scene):
    modal = True
    opaque = False

    def __init__(self, ctx: UiContext, world) -> None:
        self.ctx = ctx
        self.world = world
        self.menu = Menu(["继续游戏", "保存并返回标题", "退出游戏"])
        self.menu.layout(84, 148)
        self.previous_speed = 1

    def on_enter(self, app) -> None:
        self.previous_speed = app.clock.speed or 1
        app.clock.speed = 0
        app.clock.reset_accumulator()

    def on_exit(self, app) -> None:
        app.clock.speed = self.previous_speed

    def handle_input(self, app) -> bool:
        inp = app.input
        if inp.was_pressed("cancel") or inp.was_pressed("pause"):
            app.pop()
            return True
        if inp.was_pressed("music"):
            self.ctx.toggle_music()
        choice = self.menu.handle(app)
        if choice == 0:
            app.pop()
        elif choice == 1:
            self.world.save_now(app, "menu")
            app.replace(TitleScene(self.ctx))
        elif choice == 2:
            app.request_quit()
        return True

    def draw(self, app, surface) -> None:
        dim(surface, 120)
        self.ctx.fonts.draw_center(surface, "暂停", SCREEN_W // 2, self.menu.rect[1] - LINE_H - 6, GOLD, BIG)
        self.menu.draw(surface, self.ctx.art, self.ctx.fonts)
        music_line = "M  " + NOTICES["music_" + self.ctx.music_state()]
        self.ctx.fonts.draw_center(surface, music_line, SCREEN_W // 2,
                                   self.menu.rect[1] + self.menu.rect[3] + 8, TEXT)


class GameOverScene(Scene):
    modal = True
    opaque = False

    def __init__(self, ctx: UiContext, world, result: dict, best: dict, is_best: bool) -> None:
        self.ctx = ctx
        self.world = world
        self.result = dict(result)
        self.best = dict(best)
        self.is_best = bool(is_best)

    def handle_input(self, app) -> bool:
        inp = app.input
        if inp.was_pressed("cancel"):
            app.pop()
            app.replace(TitleScene(self.ctx))
            return True
        if inp.was_pressed("confirm") or "left" in inp.mouse_pressed:
            app.pop()                       # 先把自己弹掉，再让世界场景原地重开
            self.world.restart(app)
        return True

    def draw(self, app, surface) -> None:
        art, font = self.ctx.art, self.ctx.fonts
        dim(surface, 150)
        x, y, w, h = 18, 30, 220, 152
        surface.blit(art.panel(w, h), (x, y))
        font.draw_center(surface, "总督府陷落", SCREEN_W // 2, y + 10, WARN, BIG)
        result = self.result
        font.draw_center(surface, f"坚守到  第 {result.get('wave', 0)} 波", SCREEN_W // 2, y + 44, TEXT, BIG)
        lines = (f"击杀  {result.get('kills', 0)}        存活  {fmt_time(result.get('seconds', 0.0))}",
                 f"历史最佳  第 {self.best.get('wave', 0)} 波 · 击杀 {self.best.get('kills', 0)}")
        for index, line in enumerate(lines):
            font.draw_center(surface, line, SCREEN_W // 2, y + 70 + index * LINE_H, TEXT)
        if self.is_best:
            font.draw_center(surface, "新纪录！", SCREEN_W // 2, y + 102, GOLD)
        font.draw_center(surface, "Enter / 左键  重新开始（新地图）", SCREEN_W // 2, y + 122, GREEN)
        font.draw_center(surface, "Esc  返回标题", SCREEN_W // 2, y + 136, GRAY)
        if self.ctx.window.mouse_inside:
            draw_mouse(surface, app.input.mouse_x, app.input.mouse_y)
