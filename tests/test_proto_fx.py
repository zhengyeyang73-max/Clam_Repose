"""受击闪白的占空比：持续受击时"短亮 + 冷却"（P-PROTO-07），原画在四分之三的时间里看得见。"""
import os
import tempfile

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pytest  # noqa: E402

from src.core.params import param  # noqa: E402
from src.render.proto_view import Effects  # noqa: E402
from src.sim.proto_game import RAIDER, ProtoGame  # noqa: E402

pytestmark = pytest.mark.smoke


def runs_and_gaps(flags):
    runs, gaps, run, gap = [], [], 0, 0
    for flag in flags:
        if flag:
            if run == 0 and runs:
                gaps.append(gap)
            run += 1
            gap = 0
        elif run:
            runs.append(run)
            run, gap = 0, 1
        else:
            gap += 1
    if run:
        runs.append(run)
    return runs, gaps


def test_flash_is_three_ticks_on_then_at_least_nine_ticks_off_under_continuous_hits():
    hz = int(param("P-PROTO-01")["tick_hz"])
    spec = param("P-PROTO-07")
    fx = Effects()
    assert round(fx.flash_on * hz) == 3 and round(fx.flash_gap * hz) == 9
    assert fx.flash_on == spec["flash_on_s"] and fx.flash_gap == spec["flash_gap_s"]
    game = ProtoGame(1)
    hq = game.hq
    flags = []
    for _ in range(hz * 60):                       # 一分钟，**每个 tick 都挨一下**
        fx.on_events([("hit", hq.id, 1.0, 1.0, 3)], game)
        flags.append(hq.id in fx.flashing)
        fx.update(1.0 / hz)
    duty = sum(flags) / len(flags)
    runs, gaps = runs_and_gaps(flags)
    assert 0.2 < duty <= fx.flash_on / (fx.flash_on + fx.flash_gap) + 0.01      # 25%
    assert max(runs) <= 3 and min(gaps) >= 9                                       # 亮 ≤ 3 tick，灭 ≥ 9 tick
    assert len(fx.flashing) <= 1 and len(fx.cooldown) <= 1 and len(fx.floaters) <= fx.max
    fx.on_events([("die", hq.id, 1.0, 1.0, "hq", -1)], game)
    assert not fx.flashing and not fx.cooldown                                      # 对象没了，表项随之清掉


def test_old_behaviour_would_have_stayed_white():
    """对照：旧实现"每次命中都续满 0.12 秒"，同样的一分钟里占空比是 100%。"""
    hz = int(param("P-PROTO-01")["tick_hz"])
    left, white = 0.0, 0
    for _ in range(hz * 60):
        left = 0.12                                  # 旧 Effects.on_events：self.flash[uid] = 0.12
        white += left > 0
        left -= 1.0 / hz
    assert white == hz * 60


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    import pygame
    from src.core.paths import RuntimeDirs
    from src.platform.host import Window, build_session
    pygame.display.init()
    pygame.font.init()
    window = Window()
    window.open()
    dirs = RuntimeDirs(project_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       save_dir=str(tmp_path_factory.mktemp("fx") / "save"),
                       log_dir=str(tmp_path_factory.mktemp("fx") / "logs"))
    yield build_session(window, dirs, seed=777)
    pygame.display.quit()


def test_surrounded_headquarters_are_white_in_at_most_a_quarter_of_drawn_frames(session):
    """复现方式：无防御，多只敌人贴着总督府连续攻击，逐帧看画面上总督府是不是白的。"""
    app, win = session.app, session.window
    while app.scenes:
        app.pop()
    game = ProtoGame(777)
    world = __import__("src.scenes.proto_world", fromlist=["ProtoWorldScene"]).ProtoWorldScene(session.ctx, game)
    app.push(world)
    hq = game.hq
    for index in range(6):
        game._spawn_enemy(RAIDER, 1, hq.x - 0.5 - index * 0.1, hq.y + 0.5 + index * 0.45)
    fx = world.view.effects
    white = 0
    frames = 900                                    # 15 秒
    for _ in range(frames):
        app.frame(1 / 60.0)
        app.draw(win.logical)
        white += hq.id in fx.flashing
    assert hq.hp < hq.max_hp                         # 确实在挨打
    assert white / frames <= 0.3, f"总督府有 {white}/{frames} 帧是白的"
