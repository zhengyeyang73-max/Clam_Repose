"""字体覆盖：所有玩家可见文案在生效的字体链里逐字都有字形（渲染探测），并统计 GB2312 常用字覆盖。

不靠人工维护字表：
- 文案从三处自动收集——① 界面模块源码里的全部非 ASCII 字符串常量（AST 扫描，跳过文档串）；
  ② 界面用的查找表（提示、通知、名称）；③ 把标题 / 世界 HUD 的每种状态 / 暂停 / 结算界面逐一画一遍，
  拦下每一次文字渲染。
- "有没有字形"不查 cmap：把字符真画出来，与同一字体画 ``.notdef`` 的结果比较（``FontChain`` 的探测）。
"""
import ast
import faulthandler
import hashlib
import os
import pathlib
import string
from dataclasses import replace

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from src.core.paths import RuntimeDirs  # noqa: E402
from src.core.save import SaveFile  # noqa: E402
from src.render.proto_font import BUNDLED_PRIORITY, FontChain, gb2312_levels  # noqa: E402
from src.render.proto_hud import HINTS, NAMES, NOTICES, TEXT, FontBook  # noqa: E402
from src.scenes.proto_menu import GameOverScene, PauseMenuScene, TitleScene  # noqa: E402
from src.scenes.proto_world import ProtoWorldScene  # noqa: E402
from src.sim.proto_bot import BuilderBot  # noqa: E402
from src.sim.proto_game import BRUTE, BUILD_ORDER, ELITE, RAIDER, Rules, ProtoGame  # noqa: E402
from src.sim.proto_store import SAVE_VERSION as STORE_VERSION  # noqa: E402

pytestmark = pytest.mark.smoke
ROOT = pathlib.Path(__file__).resolve().parents[1]
FONTS = ROOT / "assets" / "fonts"
UI_MODULES = ("src/render/proto_hud.py", "src/render/proto_view.py", "src/scenes/proto_menu.py",
              "src/scenes/proto_world.py")
# 随包字体 → 记录其 SHA-256 的来源说明文件（下载脚本落盘时写入）：文件被改动时这里会报出来
SOURCE_NOTES = {"fusion-pixel-12px-proportional-zh_hans": "SOURCE-fusion-pixel.txt"}
# 曾经出现过的 21 个缺字：作为回归样本（它们本来就会被上面的自动收集覆盖到，这里只是点名）。
REPORTED_MISSING = "势即垫嵌徽执擎斜施概毁滚热然瞬窗筑纵缘警雾"


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    pygame.display.init()
    pygame.font.init()
    from src.platform.host import Window, build_session
    window = Window()
    window.open()
    dirs = RuntimeDirs(project_root=str(ROOT), save_dir=str(tmp_path_factory.mktemp("font") / "save"),
                       log_dir=str(tmp_path_factory.mktemp("font") / "logs"))
    built = build_session(window, dirs, seed=777)
    yield built
    pygame.display.quit()


def _source_text() -> str:
    """界面模块源码里所有非 ASCII 的字符串常量（文档串除外）：f 字符串的固定部分也在其中。"""
    chunks = []
    for rel in UI_MODULES:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = node.body[0] if node.body else None
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                if any(ord(ch) > 127 for ch in node.value):
                    chunks.append(node.value)
    return "".join(chunks)


def _drive_screens(session) -> str:
    """把每个界面、每种 HUD 状态画一遍，返回期间渲染过的全部文字。"""
    app, ctx, win = session.app, session.ctx, session.window
    seen: set[str] = set()
    original = FontBook.render

    def spy(self, text, color=TEXT, size=12):
        seen.add(text)
        return original(self, text, color, size)

    def frames(count=1):
        for _ in range(count):
            app.frame(1 / 60.0)
            app.draw(win.logical)

    def pop_all():
        while app.scenes:
            app.pop()

    FontBook.render = spy
    try:
        # —— 标题：有纪录 / 无纪录 / 存档损坏 / 版本不符 ——
        ctx.store.update_best({"wave": 12, "kills": 345, "seconds": 678.9})
        app.push(TitleScene(ctx)); frames()
        ctx.store.clear()
        with open(ctx.store.file.path, "w", encoding="utf-8") as handle:
            handle.write("{ 这不是存档")
        app.push(TitleScene(ctx)); frames(); pop_all()
        SaveFile(ctx.store.file.path, version=STORE_VERSION + 1).save({"x": 1})
        app.push(TitleScene(ctx)); frames(); pop_all()
        ctx.store.clear()
        app.push(TitleScene(ctx)); frames(); pop_all()
        ctx.store.update_best({"wave": 12, "kills": 345, "seconds": 678.9})

        # —— 世界：提示轮换、四种建筑的每种放置状态、六种通知、选中各种对象、三档倍速与暂停 ——
        game = ProtoGame(4242)
        world = ProtoWorldScene(ctx, game)
        app.push(world)
        frames(2)

        def point_at(cx, cy):
            world.camera.clamp(game)
            app.input.mouse_x = int(cx * 16 + 8 - round(world.camera.x))
            app.input.mouse_y = int(cy * 16 + 8 - round(world.camera.y))

        bot = BuilderBot()
        for index in range(len(HINTS)):
            world.hint_index, world.hint_clock = index, 0.0
            frames()
        for kind in BUILD_ORDER:
            world.ui.build_kind = kind
            world.ui.mouse_inside = True
            game.res["wood"] = game.res["ore"] = 5000.0
            spot = bot.find_spot(game, kind)
            point_at(spot[0], spot[1])
            frames()                                        # 可放置
            point_at(game.hq.x, game.hq.y)
            frames()                                        # 此处不可建造
            game.res["wood"] = game.res["ore"] = 0.0
            point_at(spot[0], spot[1])
            frames()                                        # 资源不足
        world.ui.build_kind = None
        for code in NOTICES:
            world._show(NOTICES[code], 3.0)
            frames()
        world.notice = ""
        for speed in (0, 1, 2, 4):                          # 暂停浮层 + 三档倍速
            app.clock.speed = speed
            frames()
        app.clock.speed = 1
        world.ui.selected_id = game.hq.id
        frames()
        for kind in BUILD_ORDER:                            # 选中建筑（哨塔带射程）
            game.res["wood"] = game.res["ore"] = 5000.0
            spot = bot.find_spot(game, kind)
            assert game.build(kind, spot[0], spot[1])
            world.ui.selected_id = game.buildings[-1].id
            frames()
        soldier = game._spawn_soldier(game.hq.x + 0.5, game.hq.y + 4.5)
        world.ui.selected_id = soldier.id
        frames()
        for kind in (RAIDER, BRUTE, ELITE):                 # 选中三种敌人
            foe = game._spawn_enemy(kind, 1, game.hq.x - 0.5, game.hq.y + 4.5)
            world.ui.selected_id = foe.id
            game.wave = 7
            frames()
        world.ui.selected_id = None
        world.view.effects.on_events([("wave_start", 7, False)], game)
        frames()
        world.view.effects.on_events([("wave_start", 10, True), ("hit", game.hq.id, 32.0, 32.0, 12)], game)
        frames()
        app.push(PauseMenuScene(ctx, world)); frames(); app.pop()
        game.over = True
        game.result = {"wave": 7, "kills": 99, "seconds": 321.0}
        for is_best in (False, True):
            app.push(GameOverScene(ctx, world, game.result, {"wave": 7, "kills": 99}, is_best))
            frames()
            app.pop()
        pop_all()
    finally:
        FontBook.render = original
    return "".join(seen)


def test_every_visible_character_has_a_glyph_in_the_effective_font_chain(session):
    fonts = session.ctx.fonts
    tables = "".join([*NOTICES.values(), *HINTS, *NAMES.values()])
    captured = _drive_screens(session)
    assert captured                                                    # 确实拦到了文字
    for phrase in ("总督府", "暂停", "新游戏", "第7波", "造价", "此处不可建造", "资源不足", "窗口失去焦点"):
        assert phrase in captured, f"没有画到包含「{phrase}」的文案：状态没有覆盖全"
    text = tables + captured + _source_text() + REPORTED_MISSING + string.printable
    whole = fonts.missing(text)
    bundled = fonts.missing(text, bundled_only=True)
    assert not whole, f"整条字体链都画不出：{''.join(sorted(whole))}"
    assert not bundled, f"随包像素字体缺字（会落到系统字体，风格不一致）：{''.join(sorted(bundled))}"
    assert len(set(text)) > 200                                         # 收集面足够大，不是只查了几句话


def test_reported_missing_characters_are_regression_checked(session):
    """曾经出现过的 21 个缺字：主字体自己就要画得出，不能靠回退。"""
    fonts = session.ctx.fonts
    assert fonts.path is not None and fonts.source.startswith("assets/fonts/")
    assert not fonts.chain().primary.has("\u0378")                      # 探测器认得出 .notdef
    assert fonts.missing(REPORTED_MISSING, bundled_only=True) == set()


def test_gb2312_level_one_is_fully_covered_and_level_two_is_reported(session):
    """GB2312 一级常用字（3755）必须全有字形——以后改文案基本不会超出这个范围。"""
    fonts = session.ctx.fonts
    level1, level2 = gb2312_levels()
    assert len(level1) == 3755 and len(level2) == 3008
    missing1 = fonts.missing(level1, bundled_only=True)
    missing2 = fonts.missing(level2, bundled_only=True)
    print(f"\nGB2312 一级常用字覆盖 {len(level1) - len(missing1)}/{len(level1)}，"
          f"二级汉字覆盖 {len(level2) - len(missing2)}/{len(level2)}，缺：{''.join(sorted(missing2))}")
    assert not missing1, f"一级常用字缺：{''.join(sorted(missing1))}"
    assert len(missing2) <= 0.05 * len(level2)
    assert not fonts.missing(level2)                                    # 二级缺的字也由系统字体兜住，不出方框


def test_primary_font_is_the_bundled_pixel_font_and_nothing_fell_back():
    fonts = FontBook(str(FONTS.parent))                 # 新建一份：不受其它测试探测过的字体影响
    assert fonts.source == "assets/fonts/fusion-pixel-12px-proportional-zh_hans.ttf"
    assert fonts.antialias is False and fonts.path == str(FONTS / "fusion-pixel-12px-proportional-zh_hans.ttf")
    assert fonts.loaded() == [fonts.source]
    fonts.render("总督府 木材 矿石 士兵 第12波 暂停 伐木场 1×/2×/4× WASD")
    assert fonts.loaded() == [fonts.source]             # 常见文案只用到主字体


@pytest.mark.parametrize("name", sorted(BUNDLED_PRIORITY))
def test_each_bundled_font_file_is_present_and_unmodified(name):
    path = FONTS / (name + ".ttf")
    assert path.is_file() and path.stat().st_size > 1_000_000, "随包像素字体文件缺失"
    note = SOURCE_NOTES.get(name)
    if note:                                    # 分发的必须是上游原文件（OFL：未修改的版本才保留原字体名）
        recorded = next(line.split(":", 1)[1].strip() for line in (FONTS / note).read_text(encoding="utf-8").splitlines()
                        if line.startswith("Font file SHA-256"))
        assert hashlib.sha256(path.read_bytes()).hexdigest() == recorded


def test_chain_falls_back_per_character_and_aligns_on_the_baseline(session):
    """主字体缺的字由下一个字体逐字补上：宽度相加、基线对齐，画出来的不是缺字方框。"""
    ark = str(FONTS / "ark-pixel-12px-proportional-zh_hans.ttf")
    fusion = str(FONTS / "fusion-pixel-12px-proportional-zh_hans.ttf")
    chain = FontChain([(ark, False, "ark"), (fusion, False, "fusion")], 12)
    assert chain.missing("毁", bundled_only=True) and not chain.missing("毁")
    assert chain.plan("木毁") == [(0, "木"), (1, "毁")] and chain.plan("木") == [(0, "木")]
    assert chain.used_for("木毁") == ["ark", "fusion"]
    surface = chain.render("木毁", (255, 255, 255))
    assert surface.get_size() == (chain.primary.font.size("木")[0] + chain.faces[1].font.size("毁")[0], 16)
    assert chain.width("木毁") == surface.get_width()
    only_ark = FontChain([(ark, False, "ark")], 12)
    box = only_ark.render("\u0378", (255, 255, 255))                     # Ark 的缺字方框
    fallback = chain.render("毁", (255, 255, 255))
    assert (fallback.get_size(), bytes(fallback.get_buffer())) != (box.get_size(), bytes(box.get_buffer()))
    assert set(surface.get_at((x, y))[3] for x in range(surface.get_width()) for y in range(16)) <= {0, 255}


def test_broken_primary_font_is_dropped_without_crashing(tmp_path):
    broken = tmp_path / "broken.ttf"
    broken.write_bytes(b"not a font at all" * 64)
    good = str(FONTS / "fusion-pixel-12px-proportional-zh_hans.ttf")
    faulthandler.disable()          # SDL 打开损坏字体时内部有一次被它自己接住的访问违例，faulthandler 会把它当致命错误打印
    try:
        chain = FontChain([(str(broken), False, "broken"), (good, False, "good")], 12)
    finally:
        faulthandler.enable()
    assert chain.dropped == ["broken"] and chain.loaded() == ["good"]
    assert not chain.missing("总督府") and chain.render("总督府", (255, 255, 255)).get_width() > 20


def test_chain_without_any_bundled_font_still_renders_chinese(tmp_path):
    """assets/fonts 被整个删掉：退到系统中文字体，中文照样可读（不出方框、不崩溃）。"""
    fonts = FontBook(str(tmp_path / "no-assets"))
    assert fonts.source.startswith(("system:", "pygame-default"))
    if not fonts.chain().primary.has("中"):
        pytest.skip("这台机器上没有可用的系统中文字体")
    assert not fonts.missing("中文Clam Repose")
    assert fonts.render("中文Clam Repose", (255, 255, 255)).get_width() > 40


def test_building_limit_notice_is_reachable():
    """到达建筑上限时的提示是"数量已达上限"，不是笼统的"此处不可建造"。"""
    game = ProtoGame(505, rules=replace(Rules.from_params(), buildings_max=2))     # 总督府 + 1 座就到上限
    game.res["wood"] = game.res["ore"] = 5000.0
    cells = [cell for cell in game.search_order(None) if game.can_build("mine", cell[0], cell[1])[0]]
    assert len(cells) >= 2
    assert game.build("lumber", *cells[0])
    assert not game.build("mine", *cells[len(cells) // 2]) and game.notice == "limit"
    assert NOTICES["limit"] == "建筑数量已达上限"
