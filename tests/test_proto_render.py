"""真实渲染管线的无窗口冒烟（SDL dummy 驱动，不需要显示器）。

覆盖：契约素材全部接入（或缺失即占位）、锚点与 manifest 一致、像素字体无抗锯齿、
整帧绘制不是空白、多次重开不泄漏、整数倍放大的选择、全屏居中。
"""
import gc
import os
import pathlib

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from src.core.metrics import process_metrics  # noqa: E402
from src.core.paths import RuntimeDirs  # noqa: E402
from src.render.proto_art import ICONS, SPRITES, TILE_ORDER, Art, read_manifest  # noqa: E402
from src.render.proto_hud import SCREEN_H, SCREEN_W  # noqa: E402
from src.platform.host import Window, build_session, choose_scale  # noqa: E402
from src.scenes.proto_world import ProtoWorldScene  # noqa: E402
from src.sim.proto_game import ProtoGame  # noqa: E402

pytestmark = pytest.mark.smoke
ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
TILE_NAMES = ("tile_grass", "tile_dirt", "tile_forest", "tile_rock", "tile_water", "tile_ore")
UI_NAMES = ("ui_cursor", "ui_panel", "ui_title_logo")


def _dirs(tmp) -> RuntimeDirs:
    return RuntimeDirs(project_root=str(ROOT), save_dir=str(tmp / "save"), log_dir=str(tmp / "logs"))


@pytest.fixture(scope="module")
def window():
    pygame.display.init()
    pygame.font.init()
    win = Window()
    win.open()
    yield win
    pygame.display.quit()


@pytest.fixture(scope="module")
def session(window, tmp_path_factory):
    return build_session(window, _dirs(tmp_path_factory.mktemp("render")), seed=777)


def _frames(session, count: int) -> None:
    app, win = session.app, session.window
    for _ in range(count):
        app.frame(1 / 60.0)
        app.draw(win.logical)
        win.present()


def test_all_contract_art_is_integrated_or_has_a_placeholder():
    art = Art(str(ASSETS)).load_all()
    for kind in TILE_ORDER:
        assert art.tile(kind, 0).get_size() == (16, 16)
        assert art.tile(kind, 7).get_size() == (16, 16)          # 变体下标越界也能取到
    for key, (name, size, offset) in SPRITES.items():
        assert art.sprite(key).get_size() == tuple(size), name
        assert art.white(key).get_size() == tuple(size)
        assert art.ghost(key).get_size() == tuple(size)
        assert art.offset(key) == tuple(offset) or name in art.manifest
        assert art.slot_icon(key).get_height() == 16
    for key in ICONS:
        assert art.icon(key).get_size() == (16, 16)
    assert art.cursor().get_size() == (16, 16)
    assert art.panel(62, 36).get_size() == (62, 36) and art.panel(SCREEN_W, SCREEN_H).get_size() == (256, 224)
    if (ASSETS / "pixel").is_dir():                              # 契约文件齐全时不应有任何占位
        assert art.missing == []


def test_missing_assets_fall_back_to_placeholders(tmp_path):
    art = Art(str(tmp_path / "nowhere")).load_all()
    assert set(art.missing) >= set(TILE_NAMES) | {name for name, _, _ in SPRITES.values()} | set(ICONS.values()) | set(UI_NAMES)
    for kind in TILE_ORDER:
        assert art.tile(kind, 3).get_size() == (16, 16)
    for key, (name, size, offset) in SPRITES.items():
        assert art.sprite(key).get_size() == tuple(size) and art.offset(key) == tuple(offset)
    assert art.logo() is None                                    # 徽记缺失：标题界面改画文字
    assert art.panel(256, 24).get_size() == (256, 24)


def test_offsets_come_from_the_manifest():
    art = Art(str(ASSETS)).load_all()
    manifest = read_manifest(str(ASSETS / "pixel"))
    assert manifest, "assets/pixel/manifest.json 应当可读"
    assert art.offset("hq") == (0, -16) and art.offset("tower") == (0, -16)
    assert art.offset("brute") == (-4, -8) and art.offset("elite") == (-8, -16)
    assert art.offset("lumber") == (0, 0) and art.offset("soldier") == (0, 0)


def test_pixel_font_renders_chinese_without_antialiasing(session):
    fonts = session.ctx.fonts
    assert fonts.antialias is False
    assert fonts.path is not None and fonts.path.lower().endswith((".ttf", ".otf", ".ttc"))
    surface = fonts.render("木材 矿石 士兵 第12波 暂停 总督府", (255, 255, 255))
    assert surface.get_width() > 80 and surface.get_height() == 16
    alphas = {surface.get_at((x, y))[3] for x in range(surface.get_width()) for y in range(16)}
    # 位图字体：要么 colorkey 透明，要么逐像素 alpha 只有透明与不透明两种，绝不出现半透明
    assert surface.get_colorkey() is not None or alphas <= {0, 255}


def test_world_renders_real_frames(session, tmp_path):
    app, win = session.app, session.window
    world = ProtoWorldScene(session.ctx, ProtoGame(4242))
    app.push(world)
    world.ui.build_kind = "tower"
    app.input.mouse_x, app.input.mouse_y = 120, 96
    _frames(session, 4)
    colours = set()
    for y in range(0, SCREEN_H, 4):
        for x in range(0, SCREEN_W, 4):
            colours.add(win.logical.get_at((x, y))[:3])
    assert len(colours) > 40                                     # 不是一片空白
    path = str(tmp_path / "frame.png")
    win.save(path)
    assert os.path.getsize(path) > 1000
    assert win.scale >= 2 and win.logical.get_size() == (SCREEN_W, SCREEN_H)
    assert win.screen.get_size() == (SCREEN_W * win.scale, SCREEN_H * win.scale)


def test_restarts_do_not_leak(session):
    app = session.app
    while app.scenes:                                            # 模块级 session 共用一个 App：先清掉前面测试留下的场景
        app.pop()
    world = ProtoWorldScene(session.ctx, ProtoGame(1))
    app.push(world)
    _frames(session, 2)
    gc.collect()
    before = process_metrics()
    seeds = set()
    samples = []
    for index in range(6):
        world.restart(app)
        _frames(session, 3)
        for _ in range(200):
            world.tick(app)
        gc.collect()
        assert ProtoGame.live_count() == 1                       # 旧对局已释放，只剩场景持有的这一局
        seeds.add(world.game.seed)
        assert len(world.view.effects.floaters) <= 64 and len(world.view.effects.shots) <= 64
        metrics = process_metrics()
        samples.append((metrics["private_bytes"], metrics["working_set"], metrics["handles"]))
    after = process_metrics()
    print("\nrestart samples (private_mb, working_set_mb, handles):",
          [(round(p / 1048576, 1), round(w / 1048576, 1), h) for p, w, h in samples if p and w],
          "before", round(before["private_bytes"] / 1048576, 1) if before["private_bytes"] else None,
          before["handles"])
    assert len(seeds) == 6                                       # 每次重开都换了新种子
    assert after["private_bytes"] - before["private_bytes"] < 16 * 1024 * 1024
    assert after["working_set"] - before["working_set"] < 16 * 1024 * 1024
    assert samples[-1][2] - samples[0][2] <= 2                   # 句柄数不随重开增长
    assert len(session.ctx.fonts) <= 1024


def test_choose_scale_picks_the_largest_integer_multiple():
    assert choose_scale(1920, 1200) == 4
    assert choose_scale(1920, 1080) == 4
    assert choose_scale(2560, 1440) == 5
    assert choose_scale(3840, 2160) == 8
    assert choose_scale(1366, 768) == 3
    assert choose_scale(640, 480) == 2                           # 放不下也不低于下限 2
    assert choose_scale(1920, 1200, requested=3) == 3


def test_fullscreen_uses_integer_scale_and_centres(session):
    win = session.window
    try:
        win.toggle_fullscreen()
    except pygame.error:
        pytest.skip("dummy 驱动不支持全屏")
    try:
        assert win.fullscreen and win.screen.get_size() == win.desktop
        assert win.scale >= 1 and win.off_x >= 0 and win.off_y >= 0
        point = (win.off_x + 3 * win.scale + 1, win.off_y + 2 * win.scale + 1)
        assert win.to_logical(point) == (3, 2)
        _frames(session, 2)
    finally:
        win.toggle_fullscreen()
    assert not win.fullscreen and win.to_logical((win.scale + 2, win.scale + 2)) == (1, 1)


def test_capture_script_runs_under_the_dummy_driver(session, tmp_path):
    """取证脚本本身不需要真显示器：在 dummy 驱动下把每一张图都出一遍，并核对战斗图与闪白条的指标。"""
    from src.platform.shots import capture
    out = str(tmp_path / "evidence")
    try:
        summary = capture(session, out, restarts=2)
    finally:
        if session.window.fullscreen:
            session.window.toggle_fullscreen()
        while session.app.scenes:                               # 模块级 session 共用一个 App：清场
            session.app.pop()
    names = [os.path.basename(path) for path in summary["shots"]]
    assert sorted(names) == sorted(["00-title.png", "01-start.png", "02-built.png", "03-combat.png", "04-gameover.png",
                                    "06-pause.png", "07-pause-menu.png", "08-flash-duty.png"])
    for path in summary["shots"]:
        assert os.path.getsize(path) > 2000
    assert summary["fullscreen"] == {"skipped": "需要 --shots-fullscreen"}
    combat = summary["combat"]
    assert combat["visible_enemies"] >= 3 and combat["floaters"] >= 2 and combat["shots"] >= 1
    assert sum(summary["flash_duty"]["hq_white_in_sampled_frame"]) <= 1 and summary["flash_duty"]["hq_hits_taken"] > 0
    assert summary["window"]["fullscreen"] is False
