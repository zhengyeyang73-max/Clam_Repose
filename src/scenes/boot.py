"""标题画面：游戏名、操作说明、开始与退出。

进入对局由 ``new_game(app)`` 工厂决定（组装逻辑在 `scenes/factory.py`）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from src.render import palette
from src.render.hud import TextCache, make_panel, px
from src.scenes.base import Scene

if TYPE_CHECKING:
    from src.app import App


class BootScene(Scene):
    modal = True
    opaque = True

    def __init__(self, new_game: Callable[["App"], Scene], seed: int, subtitle: str = "PROTOTYPE SKELETON") -> None:
        self._new_game = new_game
        self._seed = seed
        self._subtitle = subtitle
        self._text: TextCache | None = None
        self._strip = None

    def _prepare(self) -> tuple[TextCache, object]:
        if self._text is None:
            self._text = TextCache(size_px=22)
            self._strip = make_panel(600, 3, radius=2, color=palette.AMBER, alpha=255, border=palette.AMBER)
        return self._text, self._strip

    def handle_input(self, app: "App") -> bool:
        if app.input.any_pressed(("confirm",)):
            app.replace(self._new_game(app))
        elif app.input.any_pressed(("pause",)):
            app.request_quit()
        return True

    def draw(self, app: "App", surface) -> None:
        text, strip = self._prepare()
        width, height = surface.get_size()
        centre = width // 2
        surface.fill(palette.SCREEN_BG)
        text.draw_centered(surface, "CLAM REPOSE", centre, 196)
        text.draw_centered(surface, self._subtitle, centre, 240)
        surface.blit(strip, (centre - strip.get_width() // 2, 292))
        lines = (
            "WASD / ARROW KEYS   PAN CAMERA        Q / E / WHEEL   ZOOM 100% / 75%",
            "MIDDLE MOUSE DRAG   PAN CAMERA        ESC             PAUSE MENU",
            "F3   DEBUG HUD      F4   REVEAL AROUND CAMERA",
            "F5   SAVE           F9   LOAD",
        )
        top = 330
        for line in lines:
            text.draw_centered(surface, line, centre, top)
            top += 34
        text.draw_centered(surface, f"SEED {self._seed}", centre, top + 16)
        text.draw_centered(surface, "ENTER   START          ESC   QUIT", centre, height - 84)
