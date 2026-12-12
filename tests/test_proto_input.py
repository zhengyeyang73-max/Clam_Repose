"""鼠标与键盘走真实事件路径：pygame.event.post → Window.poll → App.frame → 场景。

此前的验收都直接调 ``game.build()`` 或用机器人，从没测过"玩家点鼠标"这条路径；首个真人试玩
才发现地图上左键放不了建筑（HUD 的命中判定写反了，见 prototype-notes §14）。所以这里一律灌真实事件，
不直接调场景或模拟层的接口。
"""
import os
import pathlib

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from src.core.paths import RuntimeDirs  # noqa: E402
from src.render.proto_art import TILE_PX  # noqa: E402
from src.render.proto_hud import (BAR_SLOT_H, BAR_SLOT_PITCH, BAR_SLOT_W, BAR_SLOT_X, BAR_SLOT_Y,  # noqa: E402
                                  NOTICES, SCREEN_H, SCREEN_W, STATUS_PANEL_Y, STATUS_Y, TOP_H, build_bar_slot,
                                  over_hud)
from src.platform import host  # noqa: E402
from src.scenes.proto_menu import PauseMenuScene, TitleScene  # noqa: E402
from src.scenes.proto_world import ProtoWorldScene  # noqa: E402
from src.sim.proto_game import BUILD_ORDER, ProtoGame  # noqa: E402

pytestmark = pytest.mark.smoke
ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def window():
    host.prepare_dpi()
    pygame.display.init()
    pygame.font.init()
    win = host.Window(scale=4)
    win.open()
    yield win
    pygame.display.quit()


@pytest.fixture(scope="module")
def session(window, tmp_path_factory):
    base = tmp_path_factory.mktemp("input")
    dirs = RuntimeDirs(project_root=str(ROOT), save_dir=str(base / "save"), log_dir=str(base / "logs"))
    return host.build_session(window, dirs, seed=777)


@pytest.fixture
def world(session):
    """一局新开的对局（固定种子），测试结束后清空场景栈——模块级 session 共用一个 App。"""
    scene = ProtoWorldScene(session.ctx, ProtoGame(4242))
    session.app.replace(scene)
    yield scene
    while session.app.scenes:
        session.app.pop()


def _pump(session) -> None:
    assert session.window.poll(session.app)                # False = 玩家关了窗口
    session.app.frame(1 / 60.0)


def _tap(session, key: int) -> None:
    """按一下键盘：按下、松开各走一帧真实事件。"""
    for kind in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(kind, key=key, mod=0, scancode=0, unicode=""))
        _pump(session)


def _click(session, lx: int, ly: int, button: int = 1) -> None:
    """在逻辑坐标 (lx, ly) 上点一下鼠标：移过去 → 按下 → 松开，每一步都经过事件队列与窗口的坐标换算。"""
    win = session.window
    pos = (lx * win.scale + win.off_x, ly * win.scale + win.off_y)
    for kind in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(kind, button=button, pos=pos, touch=False))
        _pump(session)


def _spot(world, kind: str):
    """镜头里第一个能放下 kind 的格子：返回 ((格 x, 格 y), (逻辑像素 x, 逻辑像素 y))。"""
    game = world.game
    ox, oy = int(round(world.camera.x)), int(round(world.camera.y))
    for ty in range(game.cells):
        for tx in range(game.cells):
            if game.can_build(kind, tx, ty)[0]:
                lx, ly = tx * TILE_PX + TILE_PX // 2 - ox, ty * TILE_PX + TILE_PX // 2 - oy
                if 0 <= lx < SCREEN_W and TOP_H <= ly < STATUS_PANEL_Y:
                    return (tx, ty), (lx, ly)
    raise AssertionError("镜头里应当找得到能放建筑的格子")


def _slot_centre(index: int) -> tuple[int, int]:
    return BAR_SLOT_X + index * BAR_SLOT_PITCH + BAR_SLOT_W // 2, BAR_SLOT_Y + BAR_SLOT_H // 2


def _kinds_at(world, tx: int, ty: int) -> set:
    entity = world.game.by_id.get(world.game.entity_at(tx + 0.5, ty + 0.5))
    return {entity.kind} if entity is not None else set()


# ---- HUD 的命中判定 ----
def test_hud_hit_test_covers_top_bar_status_line_and_build_bar_but_not_the_map():
    assert over_hud(0) and over_hud(TOP_H - 1)                     # 顶栏
    assert over_hud(STATUS_PANEL_Y) and over_hud(SCREEN_H - 1)     # 状态行底板 + 建造栏
    assert not over_hud(TOP_H) and not over_hud(STATUS_PANEL_Y - 1)   # 夹在中间的地图可视区
    assert TOP_H < STATUS_PANEL_Y


@pytest.mark.parametrize("index", range(len(BUILD_ORDER)))
def test_build_bar_slots_match_the_drawn_layout(index):
    x0, y0 = BAR_SLOT_X + index * BAR_SLOT_PITCH, BAR_SLOT_Y
    assert build_bar_slot(x0, y0) == index and build_bar_slot(x0 + BAR_SLOT_W - 1, y0 + BAR_SLOT_H - 1) == index
    assert build_bar_slot(x0 - 1, y0) is None                       # 条目之间的 1px 缝
    assert build_bar_slot(x0, y0 - 1) is None and build_bar_slot(x0, y0 + BAR_SLOT_H) is None


def test_build_bar_has_no_dead_slot_beyond_the_last_entry():
    last = BAR_SLOT_X + (len(BUILD_ORDER) - 1) * BAR_SLOT_PITCH + BAR_SLOT_W
    assert build_bar_slot(last, BAR_SLOT_Y) is None                 # 最右一个条目右边的地方点了没反应
    assert last <= SCREEN_W


# ---- 真实事件路径：从标题界面进游戏，数字键选建筑，鼠标在地图上放置 ----
def test_a_player_can_start_a_game_and_place_a_building_with_the_mouse(session, world):
    app = session.app
    app.replace(TitleScene(session.ctx))
    _tap(session, pygame.K_RETURN)                                 # 标题：回车 = 新游戏
    scene = app.current
    assert isinstance(scene, ProtoWorldScene)
    before = len(scene.game.buildings)
    (tx, ty), (lx, ly) = _spot(scene, "lumber")
    _tap(session, pygame.K_1)                                      # 选伐木场
    assert scene.ui.build_kind == "lumber"
    _click(session, lx, ly)                                        # 在地图上左键
    assert scene.ui.build_kind == "lumber"                         # 放完仍保持选中，可以连放
    assert len(scene.game.buildings) == before + 1
    assert _kinds_at(scene, tx, ty) == {"lumber"}
    assert 120 - 40 <= scene.game.res["wood"] < 120 - 40 + 1    # 扣了造价（伐木场放下后可能已产出一点）


def test_left_click_selects_what_is_under_the_cursor(session, world):
    hq = world.game.hq
    ox, oy = int(round(world.camera.x)), int(round(world.camera.y))
    _click(session, int((hq.x + hq.w / 2) * TILE_PX - ox), int((hq.y + hq.h / 2) * TILE_PX - oy))
    assert world.ui.selected_id == hq.id
    assert world.game.by_id[world.ui.selected_id].kind == "hq"


@pytest.mark.parametrize("label,lx,ly", [
    ("top-bar", SCREEN_W // 2, TOP_H // 2),
    ("status-line", 4, STATUS_Y + 4),
    ("build-bar-gap", BAR_SLOT_X + BAR_SLOT_W, BAR_SLOT_Y + BAR_SLOT_H // 2),
    ("build-bar-edge", BAR_SLOT_X + len(BUILD_ORDER) * BAR_SLOT_PITCH, BAR_SLOT_Y + BAR_SLOT_H // 2),
])
def test_left_click_on_the_hud_never_places_a_building(session, world, label, lx, ly):
    assert over_hud(ly), label                                     # 这几个点确实都在 HUD 上
    before = len(world.game.buildings)
    _tap(session, pygame.K_1)
    assert world.ui.build_kind == "lumber"
    _click(session, lx, ly)
    assert len(world.game.buildings) == before
    assert world.ui.selected_id is None                            # 也不会隔着 HUD 选中下面的东西


def test_clicking_a_build_bar_slot_behaves_like_its_number_key(session, world):
    _click(session, *_slot_centre(0))                               # 点第 1 格 = 按 1
    assert world.ui.build_kind == BUILD_ORDER[0] == "lumber"
    _click(session, *_slot_centre(1))                               # 点另一格 = 换选
    assert world.ui.build_kind == BUILD_ORDER[1] == "mine"
    before = len(world.game.buildings)
    _click(session, *_slot_centre(1))                               # 再点同一格 = 取消
    assert world.ui.build_kind is None
    assert len(world.game.buildings) == before                     # 点建造栏本身不会放置
    _tap(session, pygame.K_1)
    assert world.ui.build_kind == "lumber"                         # 键盘与鼠标选的是同一个状态
    _click(session, *_slot_centre(0))
    assert world.ui.build_kind is None


def test_mouse_only_player_can_build_without_touching_the_keyboard(session, world):
    before = len(world.game.buildings)
    _click(session, *_slot_centre(1))                               # 只用鼠标：点建造栏选矿场
    assert world.ui.build_kind == "mine"
    _, (lx, ly) = _spot(world, "mine")
    _click(session, lx, ly)                                        # 到地图上放下
    assert len(world.game.buildings) == before + 1


def test_right_click_on_the_map_opens_the_pause_menu(session, world):
    assert world.ui.build_kind is None
    _, (lx, ly) = _spot(world, "lumber")
    _click(session, lx, ly, button=3)
    assert isinstance(session.app.current, PauseMenuScene)
    session.app.pop()


def test_right_click_first_cancels_the_selected_building(session, world):
    before = len(world.game.buildings)
    _tap(session, pygame.K_2)
    _, (lx, ly) = _spot(world, "mine")
    _click(session, lx, ly, button=3)                              # 选着建筑时右键 = 取消建造
    assert world.ui.build_kind is None
    assert not isinstance(session.app.current, PauseMenuScene)     # 不顺手打开菜单
    assert len(world.game.buildings) == before
    _click(session, lx, ly, button=3)                              # 再右键才是菜单
    assert isinstance(session.app.current, PauseMenuScene)
    session.app.pop()


def test_m_key_works_in_the_pause_menu_which_shows_the_music_state(session, world):
    class FakeMusic:
        state = "on"

        def toggle(self):
            self.state = "off" if self.state == "on" else "on"
            return self.state

    world.ctx.audio = FakeMusic()
    try:
        _tap(session, pygame.K_ESCAPE)                              # 没选建筑时 Esc 打开暂停菜单
        menu = session.app.current
        assert isinstance(menu, PauseMenuScene)
        _tap(session, pygame.K_m)                                   # 菜单里按 M 同样生效
        assert world.ctx.music_state() == "off"
        drawn = []
        original = world.ctx.fonts.draw_center
        world.ctx.fonts.draw_center = lambda surface, text, x, y, *rest: (drawn.append(text), original(
            surface, text, x, y, *rest))[1]
        try:
            session.app.draw(session.window.logical)
        finally:
            world.ctx.fonts.draw_center = original
        assert "M  音乐：关" in drawn                                # 菜单下沿用现有字体版式的一行按键说明
        _tap(session, pygame.K_m)
        assert world.ctx.music_state() == "on"
        _tap(session, pygame.K_ESCAPE)                              # 回到对局
        assert session.app.current is world
    finally:
        world.ctx.audio = None


def test_m_key_toggles_music_and_reports_the_state(session, world):
    assert list(host.KEYMAP.values()).count("music") == 1          # M 没有被别的功能占用
    assert world.ctx.audio is None                                 # 这个 session 没有开音乐
    _tap(session, pygame.K_m)
    assert world.notice == NOTICES["music_unavailable"]
    calls = []

    class FakeMusic:
        def toggle(self):
            calls.append(1)
            return "off"

    world.ctx.audio = FakeMusic()
    try:
        _tap(session, pygame.K_m)
        assert world.notice == NOTICES["music_off"] and len(calls) == 1
    finally:
        world.ctx.audio = None
