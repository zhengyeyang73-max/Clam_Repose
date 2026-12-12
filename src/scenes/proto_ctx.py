"""原型各场景共用的上下文：美术、字体、存档、窗口、视图，以及"下一局的种子从哪来"。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.sim.proto_headless import new_seed


@dataclass
class UiContext:
    art: Any                 # render.proto_art.Art
    fonts: Any               # render.proto_hud.FontBook
    store: Any               # sim.proto_store.ProtoStore
    window: Any              # platform.host.Window
    app: Any                 # app.App
    view: Any                # render.proto_view.ProtoView
    first_seed: int | None = None     # 命令行给的种子：只用于第一局
    used_seed: bool = False
    audio: Any = None                 # platform.proto_audio.Music；无头 / 浸泡 / 取证 / --no-music 时为 None

    def toggle_music(self) -> str:
        """开关背景音乐，返回 "on" / "off" / "unavailable"；这次启动没有音乐时恒为 unavailable。"""
        return self.audio.toggle() if self.audio is not None else "unavailable"

    def music_state(self) -> str:
        """背景音乐当前的状态，含义同 ``toggle_music`` 的返回值。"""
        return self.audio.state if self.audio is not None else "unavailable"

    def next_seed(self) -> int:
        """第一局用命令行种子（如有），重开一律换新种子。"""
        if self.first_seed is not None and not self.used_seed:
            self.used_seed = True
            return self.first_seed
        return new_seed()
