"""暂停菜单（系统 GDD §4.7、§7.7；美术圣经 §6.3）。

- 暂停 = 把时钟倍速设为 0：模拟冻结，但渲染与输入照常（AC-S4-1）。
- 它是叠加层：不加暗色遮罩，下面的世界照常画（美术圣经 §6.3）。
- 它是模态的：菜单打开时世界收不到输入，所以菜单里的 Q 不会被当成"缩小"。

菜单里的操作都委托给下面的世界场景（存档、读档属于那一局游戏）。
"挂机时阻止休眠"开关（系统 GDD v0.3 §4.7）的界面行归 ENG-S4-01 / ENG-UI-01。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from src.render import palette
from src.render.hud import TextCache, make_panel, px
from src.scenes.base import Scene

if TYPE_CHECKING:
    from src.app import App
    from src.scenes.world import WorldScene

PANEL_W, PANEL_H = 320, 360


class PauseScene(Scene):
    modal = True
    opaque = False

    def __init__(self, world: "WorldScene") -> None:
        self._world = world
        self._text: TextCache | None = None
        self._panel = None

    def _prepare(self) -> tuple[TextCache, object]:
        if self._text is None:
            self._text = TextCache(size_px=22)
            self._panel = make_panel(px(PANEL_W), px(PANEL_H))
        return self._text, self._panel

    def on_enter(self, app: "App") -> None:
        app.clock.speed = 0

    def on_exit(self, app: "App") -> None:
        # 恢复到"这一局游戏自己的倍速"：读档之后可能是另一个值。
        app.clock.speed = self._world.state.speed

    def handle_input(self, app: "App") -> bool:
        pressed = app.input.pressed
        if pressed & {"pause", "confirm"}:
            app.pop()
        elif "save" in pressed:
            self._world.save_game(app, "manual")
        elif "load" in pressed:
            self._world.load_game(app)
        elif "quit_to_desktop" in pressed:
            app.request_quit()
        return True

    def draw(self, app: "App", surface) -> None:
        text, panel = self._prepare()
        width, height = surface.get_size()
        left, top = (width - px(PANEL_W)) // 2, (height - px(PANEL_H)) // 2
        surface.blit(panel, (left - 1, top - 1))
        x = left + px(24)
        text.draw(surface, "PAUSED", left + px(24), top + px(28))
        lines = (
            "ESC / ENTER    RESUME",
            "F5             SAVE",
            "F9             LOAD",
            "F10            SAVE & QUIT",
        )
        y = top + px(96)
        for line in lines:
            text.draw(surface, line, x, y)
            y += px(40)
        if not self._world.has_save:
            text.draw(surface, "NO SAVE YET", left + px(24), top + px(PANEL_H) - px(44))
