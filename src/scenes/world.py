"""世界场景：对局进行时的那一层。

职责只有三件：
1. 把语义输入翻译成对 `GameState` 的调用——玩家意图一律走 ``state.issue(...)``（控制清单 C-07）；
2. 驱动相机（纯视图状态，不属于模拟）；
3. 存档与读档（手动、120 秒间隔、退出前），并给 HUD 提供要显示的数字。

场景不持有游戏规则的副本：它只有 `self.state` 这一个引用。
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from src.core.commands import CommandLog
from src.core.config import TIER_100, TIER_75, WORLD_TILE_PX
from src.core.metrics import process_metrics
from src.core.save import AutosaveTimer, SaveError, SaveFile, SaveNotFound, SaveVersionMismatch
from src.render.camera import Camera
from src.render.entities import DrawItem
from src.render.hud import HudInfo
from src.render.renderer import WorldRenderer
from src.render.sprites import landmark_anchor_world, landmark_key
from src.scenes.base import Scene
from src.scenes.pause import PauseScene
from src.sim.resources import RES_ORE, RES_PARTS, RES_WOOD
from src.sim.state import GameState

if TYPE_CHECKING:
    from src.app import App

MEBIBYTE = 1024 * 1024
REASON_INTERVAL, REASON_MANUAL, REASON_QUIT = "interval", "manual", "quit"


class WorldScene(Scene):
    modal = False
    opaque = True

    def __init__(self, state: GameState, save_file: SaveFile | None = None,
                 command_log: CommandLog | None = None, camera: Camera | None = None,
                 wall_clock: Callable[[], float] | None = None) -> None:
        self.state = state
        self.save_file = save_file
        self.command_log = command_log
        self.wall_clock = wall_clock if wall_clock is not None else time.time
        self.renderer = WorldRenderer(state)
        self.hud = HudInfo()
        self.debug = False
        spawn_x, spawn_y = state.spawn_tile
        self.camera = camera if camera is not None else Camera.centered_on(
            (spawn_x + 0.5) * WORLD_TILE_PX, (spawn_y + 0.5) * WORLD_TILE_PX)
        # 自动保存按真实时间计（系统 GDD v0.3 §7.3）：暂停、倍速、系统休眠都不影响。
        self._autosave = AutosaveTimer(state.tunables.autosave_interval_s, clock=self.wall_clock)
        self._last_write: float | None = None
        self._notice = ""
        self._notice_until = 0.0
        self._items: list[DrawItem] = []
        self._items_tier: int | None = None

    # ---- 生命周期 ----
    def on_enter(self, app: "App") -> None:
        app.clock.speed = self.state.speed
        app.clock.reset_accumulator()
        self.renderer.prime(self.camera)

    def on_quit(self, app: "App") -> None:
        # 退出前保存（系统 GDD §7.3）。失败不能阻塞退出，所以这里静默。
        if self.save_file is not None:
            self._write(REASON_QUIT)

    @property
    def has_save(self) -> bool:
        return self.save_file is not None and self.save_file.exists()

    # ---- 输入 → 指令 ----
    def handle_input(self, app: "App") -> bool:
        inp = app.input
        if "pause" in inp.pressed:
            app.push(PauseScene(self))
            return True
        if "zoom_in" in inp.pressed or inp.wheel > 0:
            self._set_tier(TIER_100)
        elif "zoom_out" in inp.pressed or inp.wheel < 0:
            self._set_tier(TIER_75)
        if "save" in inp.pressed:
            self.save_game(app, REASON_MANUAL)
        if "load" in inp.pressed:
            self.load_game(app)
        if "debug_hud" in inp.pressed:
            self.debug = not self.debug
        if "debug_reveal" in inp.pressed:
            self._reveal_at_camera()
        return False

    def _set_tier(self, tier: int) -> None:
        """切换缩放档。相机中心对准同一个世界坐标；新档首次使用时同步建好可见的地面块。"""
        if self.camera.set_tier(tier):
            self.renderer.prime(self.camera)

    def _reveal_at_camera(self) -> None:
        """调试指令：以相机中心为圆心揭雾。经过 state.issue，所以会被记录、可以回放。"""
        centre_x, centre_y = self.camera.center_world()
        self.state.issue("reveal_at", tx=int(centre_x // WORLD_TILE_PX), ty=int(centre_y // WORLD_TILE_PX))

    # ---- 模拟与表现 ----
    def tick(self, app: "App") -> None:
        self.state.tick()

    def update(self, app: "App", dt: float) -> None:
        inp = app.input
        scale = self.camera.scale
        speed = self.state.tunables.camera_pan_speed * dt / scale      # 屏幕上的平移速度在各档一致
        dx = (inp.is_held("pan_right") - inp.is_held("pan_left")) * speed
        dy = (inp.is_held("pan_down") - inp.is_held("pan_up")) * speed
        if "middle" in inp.mouse_held:
            dx -= inp.mouse_dx / scale
            dy -= inp.mouse_dy / scale
        if dx or dy:
            self.camera.x += dx
            self.camera.y += dy
        if self.save_file is not None and self._autosave.due():
            self.save_game(app, REASON_INTERVAL)

    def draw(self, app: "App", surface) -> None:
        resources = self.state.resources
        hud = self.hud
        hud.wood, hud.ore, hud.parts = (resources.amount(RES_WOOD), resources.amount(RES_ORE),
                                        resources.amount(RES_PARTS))
        hud.wood_cap, hud.ore_cap, hud.parts_cap = (resources.cap(RES_WOOD), resources.cap(RES_ORE),
                                                    resources.cap(RES_PARTS))
        speed = app.clock.speed
        hud.speed_label = "PAUSED" if speed == 0 else f"{speed}X"
        hud.tick = self.state.tick_index
        hud.debug_lines = self._debug_lines(app) if self.debug else None
        hud.notice = self._notice if self.wall_clock() < self._notice_until else ""
        self.renderer.draw(surface, self.camera, hud, self._draw_items())

    def _draw_items(self) -> list[DrawItem]:
        """要画的实体。精灵按缩放档取，所以档位变了才重建这个列表。"""
        tier = self.camera.tier_index
        if self._items_tier != tier:
            tx, ty = self.state.spawn_tile
            x, y = landmark_anchor_world(tx, ty, WORLD_TILE_PX)
            self._items = [DrawItem(x, y, self.renderer.art(landmark_key(), tier), 0)]
            self._items_tier = tier
        return self._items

    def _debug_lines(self, app: "App") -> list[str]:
        state, memory, stats = self.state, self.renderer.memory(), self.renderer.stats
        rss = process_metrics().get("private_bytes")
        return [
            f"FPS {app.fps:5.0f}  UPDATE {app.update_ms:5.2f} MS  DRAW {app.draw_ms:5.2f} MS  "
            f"TICK {app.tick_ms:4.2f} MS",
            f"RSS {rss / MEBIBYTE:6.1f} MB  SPEED {app.clock.speed}  DROPPED TICKS {app.clock.dropped_ticks}",
            f"CAMERA ({self.camera.x:.0f}, {self.camera.y:.0f})  TIER {round(self.camera.scale * 100)}%",
            f"CHUNKS {len(state.world)}/{state.tunables.chunk_cache_max}  GENERATED {state.world.generated}",
            f"GROUND {memory['ground_blocks']} BLOCKS {memory['ground_bytes'] / MEBIBYTE:5.1f} MB  "
            f"MISSING {stats.blocks_missing}",
            f"FOG {memory['fog_masks']} MASKS {memory['fog_bytes'] / MEBIBYTE:5.1f} MB  "
            f"EXPLORED {state.fog.explored_cells} CELLS",
        ]

    def metrics(self) -> dict[str, int]:
        """给指标文件的计数（模拟 + 渲染缓存）。"""
        data: dict[str, int] = dict(self.state.metrics())
        data.update(self.renderer.memory())
        data["entities_drawn"] = self.renderer.stats.entities_drawn
        data["ground_blocks_missing"] = self.renderer.stats.blocks_missing
        return data

    # ---- 存档与读档（ADR-007）----
    def _payload(self, reason: str) -> dict[str, Any]:
        return {
            "sim": self.state.export(),
            "view": {"camera": self.camera.snapshot()},
            "meta": {"reason": reason, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "gen": None},
        }

    def _show(self, text: str, seconds: float = 2.0) -> None:
        self._notice = text
        self._notice_until = self.wall_clock() + seconds

    def _write(self, reason: str) -> bool:
        """一次写入。任意两次写入至少间隔 1 秒（系统 GDD §7.6 的节流）。"""
        assert self.save_file is not None
        now = self.wall_clock()
        if self._last_write is not None and now - self._last_write < self.state.tunables.save_throttle_s:
            return False
        try:
            self.save_file.save(self._payload(reason))
        except OSError:
            self._show("SAVE FAILED")
            return False
        self._last_write = now
        self._autosave.mark_saved(now)
        return True

    def save_game(self, app: "App", reason: str = REASON_MANUAL) -> bool:
        if self.save_file is None:
            self._show("NO SAVE DIRECTORY")
            return False
        if not self._write(reason):
            return False
        self._show("AUTOSAVED" if reason == REASON_INTERVAL else "SAVED")
        return True

    def load_game(self, app: "App") -> bool:
        if self.save_file is None:
            self._show("NO SAVE DIRECTORY")
            return False
        built: list[GameState] = []

        def accept(payload: dict[str, Any]) -> bool:
            # 语义检查：文件校验通过但状态无法重建（例如随机源状态缺失）时回退到备份，
            # 绝不静默重新播种（系统 GDD v0.3 §7.3）。
            try:
                built.append(GameState.restore(payload["sim"], self.state.tunables))
            except (KeyError, TypeError, ValueError):
                return False
            return True

        try:
            payload = self.save_file.load(validate=accept)
        except SaveNotFound:
            self._show("NO SAVE")
            return False
        except SaveVersionMismatch:
            self._show("SAVE VERSION MISMATCH")
            return False
        except SaveError:
            self._show("SAVE DAMAGED")
            return False
        self.load_state(payload, built[-1])
        app.clock.reset_accumulator()
        self._autosave.mark_saved()
        self._show("LOADED")
        return True

    def load_state(self, payload: dict[str, Any], state: GameState) -> None:
        """用读出来的状态替换当前对局。渲染缓存全部重建；是否暂停由上层的暂停菜单决定。"""
        state.log_sink = self.command_log.append if self.command_log is not None else None
        self.state = state
        self.renderer = WorldRenderer(state)
        view = payload.get("view")
        if isinstance(view, dict) and isinstance(view.get("camera"), dict):
            self.camera.restore(view["camera"])
        self._items_tier = None
        self.renderer.prime(self.camera)
