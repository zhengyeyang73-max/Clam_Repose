"""渲染路径浸泡（SDL dummy 驱动，不开窗口；只给浸泡与测试用）。

与真实游玩走**同一条路径**：``App.frame``（输入 → 固定步长 tick → 表现更新）→ ``draw`` → 整数倍最近邻放大
上屏。对局用"总督府打不死"的浸泡规则（``src.sim.proto_soak.soak_rules``），机器人照常建造，所以后半程
一直有战斗特效、飘字与闪白；每段结束重开一局（换地图 → 重建地形缓存），顺带检查重开不泄漏。

加速方式：默认**不限速**——每帧喂固定的 ``1 / fps`` 秒（与 60 FPS 下 ``pygame.time.Clock`` 给出的 dt 相同），
但不调用 ``Clock.tick()`` 去睡掉帧间等待。所以"30 分钟等效 = 30 × 60 × 60 = 108,000 帧"几分钟就能跑完，
游戏逻辑看到的帧序列与真实 60 FPS 一致，只是没有帧与帧之间的等待。``realtime=True`` 时才按真实节奏跑。

    main.py --soak-render --minutes 30 --speed 4 --seed 777 --soak-out docs/evidence/soak

"游戏持有多少张 Surface"用 ``surface_inventory`` 清点：pygame 的 Surface 对象不参与垃圾回收，
``gc.get_objects()`` 数不到它（而且在 CPython 3.14 上那一下调用本身就会让进程多提交几百 MB，污染内存读数），
所以这里直接把游戏里所有装表面的容器加起来。
"""
from __future__ import annotations

import gc
import time
from typing import Any

import pygame

from src.core.metrics import process_metrics
from src.platform.host import Window, build_session
from src.scenes.proto_world import ProtoWorldScene
from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import ProtoGame
from src.sim.proto_soak import check_invariants, dist_stats, megabytes, soak_rules, trend_of


def surface_inventory(ctx, view, window) -> dict[str, int]:
    """游戏当前持有的 Surface 分项清点：美术各缓存 + 字体贴图缓存 + 地形缓存 + 视图小件 + 窗口面。

    各容器的键都来自有限集合（种类、面板尺寸、LRU 文字缓存），所以每一项都有天然上限；
    ``panel`` / ``white`` / ``ghost`` / ``slot`` 是用到才建的懒缓存，前几分钟里会逐步填满。
    """
    art, fonts = ctx.art, ctx.fonts
    parts = {
        "art_static": sum(len(frames) for frames in art._tiles.values())
        + len(art._sprites) + len(art._icons) + len(art._ui),        # 地形 / 建筑 / 单位 / 图标 / UI：加载时一次建好
        "white": len(art._white),                                      # 受击闪白剪影（按种类）
        "ghost": len(art._ghosts),                                     # 放置虚影（按建筑种类）
        "slot": len(art._slots),                                       # 建造栏小图标（按建筑种类）
        "panel": len(art._panels),                                     # 窗口面板（按尺寸）
        "font": len(fonts),                                            # 文字贴图缓存（含投影色版本；有 LRU 上限）
        "terrain": 1,                                                  # 地形缓存：同一时刻只有当前地图这一张
        "view_misc": 3,                                                # 单位投影 + 可放置 / 不可放置两种着色块
        "window": 4,                                                   # logical / scaled / canvas / screen
    }
    parts["total"] = sum(parts.values())
    return parts


LAZY_CACHE_MAX = 16                    # 懒缓存的上限：种类 / 尺寸一共不到 10 种，留一倍余量


def run_render_soak(seed: int, minutes: float, dirs, speed: int = 4, fps: int = 60, segments: int = 10,
                    realtime: bool = False, restart_each_segment: bool = True) -> dict[str, Any]:
    """跑 ``minutes`` 分钟等效的帧循环，分段采样，返回纯数据报告。"""
    pygame.display.init()
    pygame.font.init()
    window = Window()
    window.open()
    started = time.perf_counter()
    try:
        session = build_session(window, dirs, seed)
        app, ctx = session.app, session.ctx
        world = ProtoWorldScene(ctx, ProtoGame(seed, rules=soak_rules()))
        world.bot = BuilderBot()
        app.push(world)
        app.clock.speed = speed
        view, fonts = world.view, ctx.fonts
        clock = pygame.time.Clock()
        total_frames = max(1, int(round(float(minutes) * 60.0 * fps)))
        segments = max(1, int(segments))
        per_segment = max(1, total_frames // segments)
        samples: list[dict[str, Any]] = []
        violations: list[str] = []
        frame_ms: list[float] = []
        draw_ms: list[float] = []
        tick_ms: list[float] = []
        restarts = 0
        seg_start = [time.perf_counter()]
        done = [0]                                    # 累计帧数：重开后单局的模拟时间会归零，趋势的时间轴用它

        def frames(count: int) -> None:
            for _ in range(count):
                dt = clock.tick(fps) / 1000.0 if realtime else 1.0 / fps
                t0 = time.perf_counter()
                app.frame(dt)
                tick_ms.append(app.tick_ms)
                app.draw(window.logical)
                draw_ms.append(app.draw_ms)
                window.present()
                frame_ms.append((time.perf_counter() - t0) * 1000.0)
            done[0] += count

        def sample(index: int) -> None:
            game = world.game                      # 永远用场景当前持有的那一局，采样器自己不留旧对局的引用
            effects = view.effects
            private_before = megabytes(process_metrics()["private_bytes"])
            gc.collect()
            metrics = process_metrics()
            wall = time.perf_counter() - seg_start[0]
            surfaces = surface_inventory(ctx, view, window)
            samples.append({
                "segment": index,
                "eq_minutes": round(done[0] / fps / 60.0, 2),      # 等效游玩分钟数（按 60 FPS 计）
                "sim_minutes": round(game.tick_no / game.rules.tick_hz / 60.0, 2),
                "wave": game.wave, "frames": len(frame_ms), "wall_s": round(wall, 2),
                "measured_fps": round(len(frame_ms) / wall, 1) if wall > 0 else None,
                "private_mb": private_before, "private_mb_after_gc": megabytes(metrics["private_bytes"]),
                "working_mb": megabytes(metrics["working_set"]),
                "handles": metrics["handles"], "gdi_objects": metrics["gdi_objects"],
                "user_objects": metrics["user_objects"], "threads": metrics["threads"],
                "surfaces": surfaces["total"], "surface_breakdown": surfaces,
                "font_cache": len(fonts), "font_faces": len(fonts.loaded()),
                "terrain_builds": view.terrain_builds,
                "terrain_size": list(view.terrain.get_size()) if view.terrain is not None else None,
                "floaters": len(effects.floaters), "shots": len(effects.shots),
                "flashing": len(effects.flashing), "cooldowns": len(effects.cooldown),
                "enemies": len(game.enemies), "soldiers": len(game.soldiers),
                "buildings": len(game.buildings), "by_id": len(game.by_id),
                "proto_games_alive": ProtoGame.live_count(),
                "frame_ms": dist_stats(frame_ms), "draw_ms": dist_stats(draw_ms), "tick_ms": dist_stats(tick_ms),
            })

        restart_from = segments // 2 if restart_each_segment else segments + 1   # 前半程同一局跑到满员战场，后半程逐段重开

        for index in range(segments):
            frame_ms.clear()
            draw_ms.clear()
            tick_ms.clear()
            seg_start[0] = time.perf_counter()
            frames(per_segment if index < segments - 1 else total_frames - index * per_segment)
            sample(index)
            effects = view.effects
            if len(effects.floaters) > effects.max or len(effects.shots) > effects.max:
                violations.append(f"[段 {index}] 特效池超限：飘字 {len(effects.floaters)} / 弹道 {len(effects.shots)}")
            if len(fonts) > fonts._max:
                violations.append(f"[段 {index}] 字体缓存 {len(fonts)} 超过上限 {fonts._max}")
            for cache in ("panel", "white", "ghost", "slot"):
                if samples[-1]["surface_breakdown"][cache] > LAZY_CACHE_MAX:
                    violations.append(f"[段 {index}] 表面缓存 {cache} 有 {samples[-1]['surface_breakdown'][cache]} 项，超过 {LAZY_CACHE_MAX}")
            violations.extend(f"[段 {index} tick {world.game.tick_no}] {text}" for text in check_invariants(world.game))
            if index >= restart_from and index < segments - 1:
                world.restart(app)                 # 换地图：地形缓存重建，旧对局应当被释放
                app.clock.speed = speed            # 重开会把倍速复位成 1×：浸泡要保持压力
                restarts += 1
                frames(5)
        elapsed = time.perf_counter() - started
        base = samples[1] if len(samples) > 1 else samples[0]          # 第 0 段含懒加载预热，不作基线
        last = samples[-1]
        if last["handles"] > base["handles"] + 2:
            violations.append(f"句柄数从 {base['handles']} 变为 {last['handles']}（重开 {restarts} 次后应回到基线）")
        if view.terrain_builds != restarts + 1:
            violations.append(f"地形缓存重建了 {view.terrain_builds} 次，但只重开了 {restarts} 次")
        game = world.game
        return {
            "mode": "render-soak", "seed": seed, "minutes_equivalent": minutes, "fps": fps, "speed": speed,
            "realtime": realtime, "segments": segments, "restarts": restarts,
            "frames": total_frames, "elapsed_s": round(elapsed, 1),
            "frames_per_second": round(total_frames / elapsed, 1),
            "window": {"scale": window.scale, "size": list(window.screen.get_size())},
            "font": ctx.fonts.source, "font_chain": ctx.fonts.loaded(),
            "surface_growth_after_warmup": last["surfaces"] - base["surfaces"],
            "first_surface_breakdown": samples[0]["surface_breakdown"],
            "last_surface_breakdown": last["surface_breakdown"],
            "status": "ok" if not game.over else "ended",
            "final": game.summary(),
            "samples": samples,
            "trend": {key: trend_of(samples, key, "eq_minutes") for key in
                      ("private_mb", "private_mb_after_gc", "working_mb", "handles", "surfaces", "font_cache")},
            "timing_trend": {name: trend_of([{"eq_minutes": s["eq_minutes"], "v": s[name].get("mean")}
                                             for s in samples], "v", "eq_minutes")
                             for name in ("frame_ms", "draw_ms", "tick_ms")},
            "invariant_violations": violations,
        }
    finally:
        pygame.display.quit()
        pygame.quit()
