"""原型的对局场景：输入（建造 / 选中 / 滚屏 / 暂停 / 倍速）、镜头、自动存档、结算与原地重开。

帧编排沿用 app.App：输入先于 tick（暂停当帧生效、指令一定落在下一次 tick 之前）。
本场景只做"表现 + 会话"：模拟全在 ProtoGame 里，这里不碰战斗数值。
"""
from __future__ import annotations

from src.core.params import param
from src.core.save import AutosaveTimer
from src.render.proto_art import TILE_PX
from src.render.proto_hud import (BIG, GOLD, HINTS, NOTICES, SCREEN_H, SCREEN_W, TEXT, HudState, build_bar_slot,
                                  dim, draw_hud, over_hud)
from src.render.proto_view import Camera, ViewUi
from src.scenes.base import Scene
from src.scenes.proto_ctx import UiContext
from src.sim.proto_game import BUILD_ORDER, ProtoGame

SPEEDS = (1, 2, 4)


def _limits() -> dict:
    """稳定性与存档相关的参数（P-PROTO-06）。"""
    return param("P-PROTO-06")


class ProtoWorldScene(Scene):
    modal = True
    opaque = True

    def __init__(self, ctx: UiContext, game: ProtoGame) -> None:
        self.ctx = ctx
        self.game = game
        self.view = ctx.view
        self.camera = Camera()
        self.ui = ViewUi()
        self.app = None
        self.last_speed = 1
        self.hint_index = 0
        self.hint_clock = 0.0
        self.notice = ""
        self.notice_left = 0.0
        self.autosave = None
        self.last_save = -1e9
        self.bot = None                  # 可选的自动建造机器人（取证脚本 / 浸泡用）；玩家操作不受影响
        self._centre()

    def _centre(self) -> None:
        hq = self.game.hq
        self.camera.centre_on_cell(self.game, hq.x + hq.w / 2, hq.y + hq.h / 2)

    # ---- 生命周期 ----
    def on_enter(self, app) -> None:
        self.app = app
        app.clock.speed = 1
        app.clock.reset_accumulator()
        self.autosave = AutosaveTimer(float(_limits()["autosave_s"]), clock=app.wall_time)
        self.last_save = -1e9
        app.events.subscribe("focus_lost", self._focus_lost)
        self.view.reset(self.game)

    def on_exit(self, app) -> None:
        app.events.unsubscribe("focus_lost", self._focus_lost)

    def on_quit(self, app) -> None:
        """关窗口或退出：先存一次。"""
        if not self.game.over:
            self.save_now(app, "quit")

    def _focus_lost(self) -> None:
        """窗口失焦自动暂停（P-PROTO-06.pause_on_focus_loss）：回来时不会发现老家已经没了。"""
        app = self.app
        if not _limits()["pause_on_focus_loss"] or self.game.over or app is None:
            return
        if app.current is self and app.clock.speed != 0:
            self.last_speed = app.clock.speed
            app.clock.speed = 0
            app.clock.reset_accumulator()
            self._show(NOTICES["focus_pause"], 6.0)

    # ---- 输入 ----
    def handle_input(self, app) -> bool:
        inp = app.input
        game = self.game
        if game.over:
            return True
        if inp.was_pressed("music"):
            self._show(NOTICES["music_" + self.ctx.toggle_music()], 2.5)
        for index, kind in enumerate(BUILD_ORDER):
            if inp.was_pressed(f"build_{index + 1}"):
                self._select_build(kind)
        if "left" in inp.mouse_pressed:
            slot = build_bar_slot(inp.mouse_x, inp.mouse_y)
            if slot is not None:                      # 左键点建造栏条目 = 按对应数字键
                self._select_build(BUILD_ORDER[slot])
        if inp.was_pressed("pause"):
            self._toggle_pause(app)
        if inp.was_pressed("speed"):
            self._cycle_speed(app)
        if inp.was_pressed("cancel") or "right" in inp.mouse_pressed:
            if self.ui.build_kind is not None:
                self.ui.build_kind = None
            elif not over_hud(inp.mouse_y) or inp.was_pressed("cancel"):
                self._open_menu(app)
                return True
        self.ui.mouse_inside = self.ctx.window.mouse_inside
        self.ui.hover = self._cell()
        if ("left" in inp.mouse_pressed and self.ui.hover is not None
                and not over_hud(inp.mouse_y)):
            hx, hy = self.ui.hover
            if self.ui.build_kind is not None:
                game.build(self.ui.build_kind, hx, hy)
            else:
                self.ui.selected_id = game.entity_at(hx + 0.5, hy + 0.5)
        return True

    def _select_build(self, kind: str) -> None:
        """选中一种建筑；再选同一种则取消（数字键与点击建造栏条目共用）。"""
        self.ui.build_kind = None if self.ui.build_kind == kind else kind

    def _toggle_pause(self, app) -> None:
        if app.clock.speed == 0:
            app.clock.speed = self.last_speed
        else:
            self.last_speed = app.clock.speed
            app.clock.speed = 0
        app.clock.reset_accumulator()

    def _cycle_speed(self, app) -> None:
        speed = app.clock.speed
        if speed == 0:
            app.clock.speed = self.last_speed
        else:
            app.clock.speed = SPEEDS[(SPEEDS.index(speed) + 1) % len(SPEEDS)] if speed in SPEEDS else 1
            self.last_speed = app.clock.speed
        app.clock.reset_accumulator()

    def _open_menu(self, app) -> None:
        from src.scenes.proto_menu import PauseMenuScene
        app.push(PauseMenuScene(self.ctx, self))

    def _cell(self):
        """鼠标处的格子坐标；不在地图上返回 None。"""
        self.camera.clamp(self.game)
        ox, oy = int(round(self.camera.x)), int(round(self.camera.y))
        mx = self.app.input.mouse_x + ox
        my = self.app.input.mouse_y + oy
        n = self.game.cells
        if not (self.ui.mouse_inside and 0 <= mx < n * TILE_PX and 0 <= my < n * TILE_PX):
            return None
        return mx // TILE_PX, my // TILE_PX

    def _show(self, text: str, seconds: float) -> None:
        self.notice = text
        self.notice_left = seconds

    # ---- 模拟与会话 ----
    def tick(self, app) -> None:
        game = self.game
        if game.over or app.current is not self:
            return
        if self.bot is not None:
            self.bot.act(game)
        game.tick()
        events = game.drain_events()
        wave_ended = False
        if events:
            self.view.effects.on_events(events, game)
            wave_ended = any(event[0] == "wave_end" for event in events)
        if game.over:
            self._finish(app)
        elif wave_ended:                       # 每波结束自动保存
            self.save_now(app, "wave")
        elif self.autosave.due():               # 每 60 秒自动保存
            self.save_now(app, "interval")

    def save_now(self, app, reason: str) -> bool:
        """保存到单槽。任意两次写入至少间隔 save_throttle_s 秒（退出前的那次不限）。"""
        now = app.wall_time()
        if reason != "quit" and now - self.last_save < float(_limits()["save_throttle_s"]):
            return False
        try:
            self.ctx.store.save(self.game)
        except OSError:
            self._show(NOTICES["save_failed"], 3.0)
            return False
        self.last_save = now
        self.autosave.mark_saved(now)
        return True

    def _finish(self, app) -> None:
        """总督府被毁：记下历史最佳、清空存档槽、弹出结算界面。"""
        game = self.game
        result = dict(game.result)
        is_best = self.ctx.store.update_best(result)
        self.ctx.store.clear()
        best = self.ctx.store.best()
        self.ui.build_kind = None
        self.notice = ""
        from src.scenes.proto_menu import GameOverScene
        app.push(GameOverScene(self.ctx, self, result, best, is_best))

    def restart(self, app) -> None:
        """一键重开：新种子、新地图，不重启进程。旧对局对象随之释放。"""
        self.game = ProtoGame(self.ctx.next_seed())
        self.ui = ViewUi()
        self.notice = ""
        self.view.reset(self.game)
        self._centre()
        app.clock.speed = 1
        app.clock.reset_accumulator()
        self.autosave = AutosaveTimer(float(_limits()["autosave_s"]), clock=app.wall_time)
        self.last_save = -1e9

    # ---- 表现 ----
    def update(self, app, dt: float) -> None:
        dt = min(dt, 0.1)
        self.view.update(dt)
        inp = app.input
        step = float(param("P-PROTO-01")["scroll_cells_s"]) * TILE_PX * dt
        dx = (step if inp.is_held("right") else 0.0) - (step if inp.is_held("left") else 0.0)
        dy = (step if inp.is_held("down") else 0.0) - (step if inp.is_held("up") else 0.0)
        self.camera.x += dx
        self.camera.y += dy
        self.camera.clamp(self.game)
        if self.notice_left > 0:
            self.notice_left -= dt
        else:
            self.notice = ""
        self.hint_clock += dt
        if self.hint_clock >= 6.0:
            self.hint_clock = 0.0
            self.hint_index = (self.hint_index + 1) % len(HINTS)

    def draw(self, app, surface) -> None:
        game = self.game
        self.ui.selected_id = self._selected()
        self.ui.mouse_inside = self.ctx.window.mouse_inside
        self.ui.hover = self._cell()
        self.view.draw(surface, game, self.camera, self.ui)
        paused = app.clock.speed == 0 and not game.over and app.current is self
        if paused:
            dim(surface, 90)
            font = self.ctx.fonts
            font.draw_center(surface, "暂停", SCREEN_W // 2, 92, GOLD, BIG)
            font.draw_center(surface, "空格 继续    Esc 菜单", SCREEN_W // 2, 124, TEXT)
        placeable = None
        if self.ui.hover is not None and self.ui.build_kind is not None:
            placeable = game.can_build(self.ui.build_kind, self.ui.hover[0], self.ui.hover[1])[0]
        state = HudState(
            build_kind=self.ui.build_kind, placeable=placeable, selected_id=self.ui.selected_id,
            speed=app.clock.speed, hint=HINTS[self.hint_index],
            notice=self.notice or NOTICES.get(game.notice or "", ""))
        draw_hud(surface, self.ctx.fonts, self.ctx.art, game, state)

    def _selected(self):
        entity = self.game.by_id.get(self.ui.selected_id)
        return self.ui.selected_id if entity is not None and entity.hp > 0 else None
