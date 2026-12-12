"""脚本化取证据：开真实窗口跑一局，在各时刻截图，并在同一进程内多次重开。

    main.py --shots shots --restarts 6                  # 默认窗口模式，不碰全屏
    main.py --shots shots --shots-fullscreen            # 额外出一张真实全屏图

- 模拟推进用"直接步进"（不等真实时间），渲染走与正常游玩完全相同的路径（App.frame → draw → 放大上屏）。
- 战斗图：机器人**少建**（经济各 2 座、1 座兵营、3 座哨塔），并把镜头对准交战点，等"飘字与弹道同帧"再抓。
- 闪白占空比条：另开一局无防御对局，让 6 只掠袭者贴着总督府连续攻击，每隔 0.5 秒抓一帧，共 4 帧拼成一条。
- 重开检查：每次重开后采样进程内存、句柄、GDI / USER 对象数，并数一数还活着的 ProtoGame 对象（应始终 1 个）。
"""
from __future__ import annotations

import os
import time

import pygame

from src.core.metrics import process_metrics
from src.render.proto_hud import SCREEN_H, SCREEN_W
from src.scenes.proto_menu import PauseMenuScene, TitleScene
from src.scenes.proto_world import ProtoWorldScene
from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import BARRACKS, LUMBER, MINE, RAIDER, TOWER, ProtoGame

SHOT_SEED = 24681357          # 固定种子：截图可复现
SHOT_PLAN = (LUMBER, MINE, BARRACKS, TOWER, LUMBER, MINE, TOWER, TOWER, BARRACKS, TOWER)
SHOT_CAPS = {LUMBER: 2, MINE: 2, BARRACKS: 1, TOWER: 3}     # 少建：总督府四周留得出看得见敌人的空地


def capture(session, out_dir: str, restarts: int = 6, fullscreen: bool = False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    app, ctx, window = session.app, session.ctx, session.window
    started = time.perf_counter()
    game = ProtoGame(SHOT_SEED)
    world = ProtoWorldScene(ctx, game)
    world.bot = BuilderBot(plan=SHOT_PLAN, caps=SHOT_CAPS)
    bot = world.bot
    app.push(world)
    shots: list[str] = []

    def frames(count: int) -> None:
        for _ in range(count):
            app.frame(1 / 60.0)
            app.draw(window.logical)
            window.present()

    def shot(name: str) -> None:
        app.draw(window.logical)
        window.present()
        path = os.path.join(out_dir, name)
        window.save(path)
        shots.append(path)

    def step(ticks: int) -> None:
        for _ in range(ticks):
            world.tick(app)

    def pop_to_world() -> None:
        while app.current is not world:
            app.pop()

    # ⓪ 标题界面（全新存档目录：显示"尚无纪录"）
    window.mouse_inside = True
    app.input.mouse_x, app.input.mouse_y = 128, 132
    app.push(TitleScene(ctx))
    frames(4)
    shot("00-title.png")
    app.pop()

    # ① 开局：总督府在正中空地，选中伐木场显示放置预览
    app.input.mouse_x, app.input.mouse_y = 150, 104
    world.ui.build_kind = "lumber"
    frames(6)
    shot("01-start.png")
    world.ui.build_kind = None

    # ② 建造后：机器人把少量经济与防御搭起来
    app.input.mouse_x, app.input.mouse_y = 128, 120
    for _ in range(600):
        if (game.count(TOWER) >= 2 and game.count(BARRACKS) >= 1 and len(game.soldiers) >= 4
                and game.tick_no > game.rules.first_ticks - 600):
            break
        step(20)
    frames(4)
    built = game.summary()
    shot("02-built.png")

    # ③ 战斗中：镜头对准敌人质心，等"≥1 条弹道 + ≥2 条飘字同帧、且没有波次横幅"再抓
    fx = world.view.effects
    centre = [0.0, 0.0]
    seen = 0
    hq = game.hq
    for _ in range(3000):
        step(10)
        engaged = [unit for unit in game.enemies                 # 已接战：挨过打、正在追打，或已到总督府一带
                   if unit.hp < unit.max_hp or unit.target is not None
                   or (abs(unit.x - hq.x - 1.5) <= 8 and abs(unit.y - hq.y - 1.5) <= 8)]
        if len(engaged) >= 3:
            cx = sum(unit.x for unit in engaged) / len(engaged)
            cy = sum(unit.y for unit in engaged) / len(engaged)
            world.camera.centre_on_cell(game, cx, cy)
            centre = [round(cx, 1), round(cy, 1)]
            for _ in range(40):
                frames(1)
                if len(fx.floaters) >= 2 and len(fx.shots) >= 1 and fx.banner[1] <= 0:
                    break
            near = [unit for unit in engaged
                    if abs(unit.x - cx) <= 7.5 and abs(unit.y - cy) <= 6.5]
            if len(fx.floaters) >= 2 and len(fx.shots) >= 1 and fx.banner[1] <= 0 and len(near) >= 3:
                seen = len(near)
                break
        if game.over:
            break
    app.input.mouse_x, app.input.mouse_y = 4, 100
    frames(1)
    combat = game.summary()
    combat.update(visible_enemies=seen, floaters=len(fx.floaters), shots=len(fx.shots), camera_centre=centre)
    shot("03-combat.png")

    # ⑥ 空格暂停浮层；⑦ Esc 暂停菜单
    speed = app.clock.speed or 1
    app.clock.speed = 0
    frames(2)
    shot("06-pause.png")
    app.clock.speed = speed
    app.push(PauseMenuScene(ctx, world))
    frames(2)
    shot("07-pause-menu.png")
    app.pop()

    # ④ 结算：停止建造，让波次把总督府磨掉
    world.bot = None
    for _ in range(4000):
        if game.over:
            break
        step(100)
    if not game.over:                      # 兜底：实在守得太牢就直接判定，保证脚本可收尾
        game.hq.hp = 0
        step(1)
    frames(20)
    shot("04-gameover.png")
    final = dict(game.result)

    # ⑤ 全屏：只有显式要求才切（会短暂占用整块屏幕）
    full = {"skipped": "需要 --shots-fullscreen"}
    if fullscreen:
        full = {"supported": False}
        try:
            window.toggle_fullscreen()
            frames(3)
            shot("05-fullscreen.png")
            full = {"supported": bool(window.fullscreen), "scale": window.scale,
                    "size": list(window.screen.get_size()), "offset": [window.off_x, window.off_y]}
        except Exception as exc:           # 全屏失败不算证据链断裂：如实记录，窗口照常可玩
            full = {"supported": False, "error": f"{type(exc).__name__}: {exc}"}
            if window.fullscreen:
                window.toggle_fullscreen()
        frames(2)

    # ⑧ 闪白占空比条：新开一局、不建任何东西，6 只掠袭者贴着总督府连打，每 0.5 秒抓一帧
    pop_to_world()
    world.restart(app)
    world.bot = None
    hq = world.game.hq
    for index in range(6):
        world.game._spawn_enemy(RAIDER, 1, hq.x - 0.5 - index * 0.1, hq.y + 0.5 + index * 0.45)
    for _ in range(900):
        if len(fx.floaters) >= 3:
            break
        frames(1)
    app.clock.speed = 1
    strip = pygame.Surface((SCREEN_W * 4 + 6, SCREEN_H))
    strip.fill((24, 16, 34))
    white = []
    for index in range(4):
        frames(30)                          # 0.5 秒
        app.draw(window.logical)
        strip.blit(window.logical, (index * (SCREEN_W + 2), 0))
        white.append(hq.id in fx.flashing)
    path = os.path.join(out_dir, "08-flash-duty.png")
    pygame.image.save(strip, path)
    shots.append(path)
    flash = {"hq_white_in_sampled_frame": white, "hq_hits_taken": hq.max_hp - hq.hp,
             "interval_s": 0.5, "frames": 4}
    game = None                            # 脚本自己不再持有第一局：之后数到的都应是场景持有的那一局

    # ⑨ 同进程多次重开：每次都换新种子、新地图
    samples = []
    for index in range(max(1, int(restarts))):
        pop_to_world()
        world.restart(app)
        app.input.mouse_x, app.input.mouse_y = 128, 112
        frames(3)
        step(600)
        frames(2)
        metrics = process_metrics()
        samples.append({
            "restart": index + 1, "seed": world.game.seed, "wave": world.game.wave,
            "proto_games_alive": ProtoGame.live_count(),
            "private_mb": round(metrics["private_bytes"] / 1048576, 1) if metrics["private_bytes"] else None,
            "working_mb": round(metrics["working_set"] / 1048576, 1) if metrics["working_set"] else None,
            "handles": metrics["handles"], "gdi_objects": metrics["gdi_objects"],
            "user_objects": metrics["user_objects"],
            "floaters": len(world.view.effects.floaters), "shots": len(world.view.effects.shots),
            "font_cache": len(ctx.fonts),
        })
    return {
        "mode": "shots", "seed": SHOT_SEED, "shots": shots,
        "window": {"scale": window.scale, "size": list(window.screen.get_size()),
                   "fullscreen": window.fullscreen, "dpi_stretched": window.dpi_stretched},
        "font": ctx.fonts.source, "antialias": ctx.fonts.antialias, "font_chain": ctx.fonts.loaded(),
        "placeholder_art": list(ctx.art.missing), "fullscreen": full,
        "built": built, "combat": combat, "result": final, "flash_duty": flash,
        "restarts": samples,
        "elapsed_s": round(time.perf_counter() - started, 2),
    }
