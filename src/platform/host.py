"""窗口宿主（pygame）：DPI 处理、整数倍最近邻放大、全屏、输入映射、主循环。

为什么直接用 pygame-ce 的主循环而不是 pgzero.go()：
- 要把 256×224 的离屏面按整数倍最近邻放大、全屏时居中留黑边；pgzero 的 go() 接管窗口与绘制，不便控制。
- 要用固定步长 + 帧时间钳制 + 单帧 tick 上限（复用 core.clock.FixedStepClock）；pgzero 固定按 60fps 的 dt 调 update。
- 无头模式不能导入 pygame；pgzero 在导入期就依赖全局 screen 等约定。
pgzero 仍在虚拟环境里，本原型只把它当作 pygame-ce 的安装来源。

放大倍数：自动取"适配屏幕的最大整数倍"（给标题栏与任务栏留边），下限 2，可用 --scale 指定。
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Any

import pygame

from src.app import App
from src.core.clock import FixedStepClock
from src.core.params import param
from src.core.paths import resource_root
from src.platform.proto_audio import Music, music_allowed
from src.render.proto_art import Art
from src.render.proto_hud import SCREEN_H, SCREEN_W, FontBook
from src.render.proto_view import ProtoView
from src.scenes.proto_ctx import UiContext
from src.sim.proto_headless import new_seed
from src.sim.proto_store import ProtoStore

BUTTONS = {1: "left", 2: "middle", 3: "right"}
KEYMAP = {
    pygame.K_a: "left", pygame.K_LEFT: "left", pygame.K_d: "right", pygame.K_RIGHT: "right",
    pygame.K_w: "up", pygame.K_UP: "up", pygame.K_s: "down", pygame.K_DOWN: "down",
    pygame.K_SPACE: "pause", pygame.K_ESCAPE: "cancel",
    pygame.K_RETURN: "confirm", pygame.K_KP_ENTER: "confirm",
    pygame.K_t: "speed", pygame.K_TAB: "speed",
    pygame.K_m: "music",
}
for _index in range(1, 5):
    KEYMAP[getattr(pygame, f"K_{_index}")] = f"build_{_index}"
    KEYMAP[getattr(pygame, f"K_KP_{_index}")] = f"build_{_index}"


def prepare_dpi() -> None:
    """让窗口按物理像素 1:1 显示。必须在显示子系统初始化**之前**调用。

    Windows 开了显示缩放（125% / 150%）时，不声明 DPI 感知的进程会被系统把窗口位图整体拉伸，
    整数倍放大的像素图就会发虚。这里声明"按显示器感知"，并让 SDL 不再按 DPI 放大窗口尺寸。
    任何一步失败都静默跳过：最坏情况只是画面被系统拉伸，不影响可玩。
    """
    if sys.platform != "win32":
        return
    os.environ.setdefault("SDL_WINDOWS_DPI_SCALING", "0")
    try:
        import ctypes
        user32 = ctypes.windll.user32
        try:
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))      # Win10 1703+
        except Exception:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)             # Win8.1+
            except Exception:
                user32.SetProcessDPIAware()                                # Vista+
    except Exception:
        pass


def choose_scale(desktop_w: int, desktop_h: int, logical_w: int = SCREEN_W, logical_h: int = SCREEN_H,
                 min_scale: int = 2, requested: int = 0) -> int:
    """窗口放大倍数：给标题栏与任务栏留边后，能放下的最大整数倍；下限 min_scale。"""
    usable_w = desktop_w - 48
    usable_h = desktop_h - max(96, desktop_h // 12)
    fitted = min(usable_w // logical_w, usable_h // logical_h)
    scale = int(requested) if requested > 0 else max(min_scale, fitted)
    return max(1, scale)


def assets_dir() -> str:
    """只读资源的目录 ``<资源根>/assets``（冻结后资源根是解包目录，不是 exe 旁）。"""
    return os.path.join(resource_root(), "assets")


def load_window_icon(assets: str) -> pygame.Surface | None:
    """读 ``assets/icon/icon.png``，转成 32 位带 alpha 的面；文件缺失或损坏返回 None。

    窗口图标是锦上添花：不值得因为它打断玩家，所以任何读取上的问题都只当作"没有图标"。
    """
    path = os.path.join(assets, "icon", "icon.png")
    if not os.path.isfile(path):
        return None
    try:
        loaded = pygame.image.load(path)
        icon = pygame.Surface(loaded.get_size(), pygame.SRCALPHA)
        icon.blit(loaded, (0, 0))
        return icon
    except Exception:
        return None


def apply_window_icon(assets: str) -> bool:
    """给窗口设图标（``assets/icon/icon.png``）。返回有没有设上；没有文件或设置失败都不报错。"""
    icon = load_window_icon(assets)
    if icon is None:
        return False
    try:
        pygame.display.set_icon(icon)
    except Exception:
        return False
    return True


class Window:
    """逻辑面（256×224）→ 整数倍最近邻放大 → 窗口。全屏时居中，四周留黑边。"""

    def __init__(self, logical=(SCREEN_W, SCREEN_H), scale: int = 0, fullscreen: bool = False,
                 min_scale: int = 2) -> None:
        self.logical_w, self.logical_h = int(logical[0]), int(logical[1])
        self.config_scale = int(scale)
        self.min_scale = int(min_scale)
        self.fullscreen = bool(fullscreen)
        self.desktop = (self.logical_w * self.min_scale, self.logical_h * self.min_scale)
        self.scale = self.min_scale
        self.off_x = self.off_y = 0
        self.screen = None
        self.canvas = None
        self.scaled = None
        self.logical = None
        self.mouse_inside = True
        self.dpi_stretched = False

    def open(self) -> None:
        pygame.display.init()
        sizes = pygame.display.get_desktop_sizes()
        self.desktop = (sizes[0][0], sizes[0][1]) if sizes else self.desktop
        self.scale = choose_scale(self.desktop[0], self.desktop[1], self.logical_w, self.logical_h,
                                  self.min_scale, self.config_scale)
        pygame.display.set_caption("Clam Repose")
        self._set_mode()
        apply_window_icon(assets_dir())
        pygame.mouse.set_visible(False)
        try:
            pygame.key.stop_text_input()      # 不需要文本输入：避免中文输入法截走 WASD
        except Exception:
            pass

    def _set_mode(self) -> None:
        if self.fullscreen:
            size = self.desktop
            self.scale = max(1, min(size[0] // self.logical_w, size[1] // self.logical_h))
            flags = pygame.FULLSCREEN
        else:
            size = (self.logical_w * self.scale, self.logical_h * self.scale)
            flags = 0
        self.screen = pygame.display.set_mode(size, flags)
        actual = self.screen.get_size()
        if actual != size:                    # 系统仍按 DPI 改了窗口尺寸：按实际像素重新对齐
            self.dpi_stretched = True
            self.scale = max(1, min(actual[0] // self.logical_w, actual[1] // self.logical_h))
        self.off_x = (actual[0] - self.logical_w * self.scale) // 2
        self.off_y = (actual[1] - self.logical_h * self.scale) // 2
        self.scaled = pygame.Surface((self.logical_w * self.scale, self.logical_h * self.scale))
        self.canvas = pygame.Surface(actual) if (self.off_x or self.off_y) else None
        self.logical = pygame.Surface((self.logical_w, self.logical_h))

    def toggle_fullscreen(self) -> None:
        previous = self.fullscreen
        try:
            self.fullscreen = not self.fullscreen
            self._set_mode()
        except pygame.error:
            self.fullscreen = previous
            self._set_mode()

    def present(self) -> None:
        """逻辑面 → 整数倍最近邻放大 → 窗口。"""
        pygame.transform.scale(self.logical, self.scaled.get_size(), self.scaled)
        if self.canvas is not None:
            self.canvas.fill((0, 0, 0))
            self.canvas.blit(self.scaled, (self.off_x, self.off_y))
            self.screen.blit(self.canvas, (0, 0))
        else:
            self.screen.blit(self.scaled, (self.off_x, self.off_y))
        pygame.display.flip()

    def save(self, path: str) -> None:
        """把当前显示的画面按窗口尺寸存成 PNG（取证据用）。"""
        pygame.image.save(self.canvas if self.canvas is not None else self.scaled, path)

    def to_logical(self, pos) -> tuple[int, int]:
        return (max(0, min(self.logical_w - 1, (pos[0] - self.off_x) // self.scale)),
                max(0, min(self.logical_h - 1, (pos[1] - self.off_y) // self.scale)))

    def poll(self, app: App) -> bool:
        """把 SDL 事件翻译成语义输入。返回 False 表示玩家关了窗口。"""
        inp = app.input
        for event in pygame.event.get():
            kind = event.type
            if kind == pygame.QUIT:
                return False
            elif kind == pygame.KEYDOWN:
                alt = event.mod & pygame.KMOD_ALT
                if event.key == pygame.K_F11 or (alt and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER)):
                    self.toggle_fullscreen()
                    continue
                inp.key_down(KEYMAP.get(event.key))
            elif kind == pygame.KEYUP:
                inp.key_up(KEYMAP.get(event.key))
            elif kind == pygame.MOUSEMOTION:
                inp.mouse_move(*self.to_logical(event.pos))
            elif kind == pygame.MOUSEBUTTONDOWN:
                name = BUTTONS.get(event.button)
                if name:
                    inp.mouse_down(name, *self.to_logical(event.pos))
            elif kind == pygame.MOUSEBUTTONUP:
                name = BUTTONS.get(event.button)
                if name:
                    inp.mouse_up(name, *self.to_logical(event.pos))
            elif kind == pygame.WINDOWFOCUSLOST:
                inp.clear_held()              # 系统可能不再补发"松开"
                app.events.publish("focus_lost")
            elif kind == pygame.WINDOWMINIMIZED:
                inp.clear_held()
            elif kind == pygame.WINDOWLEAVE:
                self.mouse_inside = False
            elif kind == pygame.WINDOWENTER:
                self.mouse_inside = True
        return True


@dataclass
class Session:
    """一次窗口会话的组装结果。"""

    app: App
    ctx: UiContext
    window: Window


def build_session(window: Window, dirs, seed: int | None, audio: Any = None) -> Session:
    assets = assets_dir()
    art = Art(assets).load_all()
    fonts = FontBook(assets)
    time_spec = param("P-PROTO-01")
    clock = FixedStepClock(int(time_spec["tick_hz"]), int(time_spec["max_catchup_ticks"]),
                           float(time_spec["max_frame_dt"]))
    app = App(clock=clock)
    view = ProtoView(art, fonts, int(param("P-PROTO-06")["events_max"]))
    ctx = UiContext(art=art, fonts=fonts, store=ProtoStore(dirs), window=window, app=app, view=view,
                    first_seed=seed, audio=audio)
    return Session(app, ctx, window)


def start_music(args) -> Music | None:
    """交互模式才开背景音乐（P-PROTO-08）。没有曲目、没有音频输出都当没有这回事，返回的对象可能没在播。"""
    if not music_allowed(args):
        return None
    try:
        music = Music(assets_dir(), float(param("P-PROTO-08")["music_volume"]))
        music.start()
        return music
    except Exception:
        return None


def run_loop(app: App, window: Window, context: dict[str, Any] | None = None) -> int:
    """主循环：事件 → 输入 → 固定步长 tick → 表现更新 → 绘制 → 放大上屏。"""
    fps = int(param("P-PROTO-01")["target_fps"])
    clock = pygame.time.Clock()
    while True:
        dt = clock.tick(fps) / 1000.0
        if not window.poll(app):
            app.request_quit()                # 抛 SystemExit(0)：各场景的 on_quit 在这里存档
        app.frame(dt)
        app.draw(window.logical)
        window.present()
        if context is not None:
            game = getattr(app.current, "game", None)
            if game is not None:
                context["tick"] = game.tick_no
                context["wave"] = game.wave
                context["seed"] = game.seed


def launch(args, dirs, context: dict[str, Any]) -> int:
    """窗口模式入口。退出码：0 正常，其余由异常路径（bootstrap）决定。"""
    prepare_dpi()
    window = Window(scale=args.scale, fullscreen=args.fullscreen,
                    min_scale=int(param("P-PROTO-01")["min_scale"]))
    window.open()
    audio = None
    try:
        audio = start_music(args)
        session = build_session(window, dirs, args.seed, audio)
        context.update(font=session.ctx.fonts.source, scale=window.scale, fullscreen=window.fullscreen,
                       placeholder_art=len(session.ctx.art.missing))
        if args.shots:
            from src.platform.shots import capture
            summary = capture(session, args.shots, int(args.restarts),
                              fullscreen=bool(getattr(args, "shots_fullscreen", False)))
            text = json.dumps(summary, ensure_ascii=False, indent=1)
            print(text)
            try:                       # 摘要同时落盘到证据目录，便于复核
                with open(os.path.join(args.shots, "shots-summary.json"), "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
            except OSError:
                pass
            return 0
        from src.scenes.proto_menu import TitleScene
        session.app.push(TitleScene(session.ctx))
        try:
            run_loop(session.app, window, context)
        except SystemExit as exc:
            code = exc.code
            return code if isinstance(code, int) else 0
        return 0
    finally:
        if audio is not None:
            audio.shutdown()
        pygame.display.quit()
        pygame.quit()


__all__ = ["Window", "apply_window_icon", "assets_dir", "build_session", "choose_scale", "launch", "load_window_icon",
           "new_seed", "prepare_dpi", "run_loop", "start_music"]
