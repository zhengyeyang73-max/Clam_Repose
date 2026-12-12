"""窗口图标与 ICO 文件：加载器的有 / 无 / 损坏三条路径；make_ico 生成的文件头、图像数量、各尺寸的 PNG 魔数与像素内容。
测试图一律现做、放临时目录，不往 assets/icon/ 里留任何东西。"""
import io
import os
import pathlib
import struct

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from src.platform.host import apply_window_icon, load_window_icon  # noqa: E402
from tools.packaging import make_ico  # noqa: E402

pytestmark = pytest.mark.unit
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png(path: pathlib.Path, size=(32, 32)) -> None:
    """写一张测试用的透明 PNG，只有左上角一个半透明像素。"""
    surface = pygame.Surface(size, pygame.SRCALPHA)
    surface.set_at((0, 0), (200, 100, 50, 128))
    path.parent.mkdir(parents=True, exist_ok=True)
    pygame.image.save(surface, str(path))


def _parse(data: bytes) -> dict:
    """不借助 make_ico 自己的解析器，按 ICO 规范独立读一遍文件头与目录项。"""
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    entries = [struct.unpack_from("<BBBBHHII", data, 6 + 16 * index) for index in range(count)]
    return {"reserved": reserved, "type": kind, "count": count, "entries": entries}


def _source(edge: int = 256) -> pygame.Surface:
    """透明底，正中一块不透明的红：缩放后应当还在正中，四周仍然透明。"""
    surface = pygame.Surface((edge, edge), pygame.SRCALPHA)
    quarter = edge // 4
    pygame.draw.rect(surface, (230, 40, 40, 255), (quarter, quarter, edge // 2, edge // 2))
    return surface


def _image(data: bytes, size: int) -> pygame.Surface:
    for image in make_ico.read_ico(data):
        if image["size"] == (size, size):
            return pygame.image.load(io.BytesIO(data[image["offset"]:image["offset"] + image["length"]]))
    raise AssertionError(f"ICO 里没有 {size}×{size} 这一张")


# ---- 窗口图标 ----
def test_window_icon_loads_a_png_with_its_alpha(tmp_path):
    _png(tmp_path / "assets" / "icon" / "icon.png")
    icon = load_window_icon(str(tmp_path / "assets"))
    assert icon is not None and icon.get_size() == (32, 32) and icon.get_bitsize() == 32
    assert icon.get_at((0, 0)) == (200, 100, 50, 128)
    assert icon.get_at((5, 5)) == (0, 0, 0, 0)


def test_window_icon_is_skipped_when_the_file_is_missing(tmp_path):
    (tmp_path / "assets" / "icon").mkdir(parents=True)
    assert load_window_icon(str(tmp_path / "assets")) is None
    assert load_window_icon(str(tmp_path / "no-assets")) is None
    assert apply_window_icon(str(tmp_path / "assets")) is False


def test_window_icon_is_skipped_when_the_file_is_corrupt(tmp_path):
    path = tmp_path / "assets" / "icon" / "icon.png"
    _png(path)
    path.write_bytes(PNG_MAGIC + b"this is not a png")
    assert load_window_icon(str(tmp_path / "assets")) is None
    assert apply_window_icon(str(tmp_path / "assets")) is False


@pytest.mark.smoke
def test_window_icon_is_applied_on_a_real_display(tmp_path):
    _png(tmp_path / "assets" / "icon" / "icon.png")
    own = not pygame.display.get_init()
    pygame.display.init()
    try:
        if own:
            pygame.display.set_mode((64, 64))
        assert apply_window_icon(str(tmp_path / "assets")) is True
    finally:
        if own:
            pygame.display.quit()


# ---- ICO 文件 ----
def test_ico_header_lists_every_size_as_an_embedded_png():
    data = make_ico.build_ico(pygame.Surface((256, 256), pygame.SRCALPHA))
    parsed = _parse(data)
    assert (parsed["reserved"], parsed["type"], parsed["count"]) == (0, 1, 6)
    offset = 6 + 16 * 6                                   # 文件头 + 目录项之后是第一张图
    for index, entry in enumerate(parsed["entries"]):
        width, height, colours, reserved, planes, depth, length, start = entry
        size = make_ico.SIZES[index]
        assert (width or 256, height or 256) == (size, size)         # 256 在目录项里记作 0
        assert (colours, reserved, planes, depth) == (0, 0, 1, 32)
        assert start == offset                                         # 图像数据依次紧挨着排列
        blob = data[start:start + length]
        assert blob[:8] == PNG_MAGIC                                   # PNG 封装
        assert struct.unpack(">II", blob[16:24]) == (size, size)      # IHDR 里的宽高
        assert pygame.image.load(io.BytesIO(blob)).get_size() == (size, size)
        offset += length
    assert offset == len(data)                                         # 没有多余的字节


@pytest.mark.parametrize("size", [16, 64, 256])
def test_ico_keeps_the_picture_and_its_transparency(size):
    icon = _image(make_ico.build_ico(_source()), size)
    assert icon.get_at((size // 2, size // 2)) == (230, 40, 40, 255)   # 正中的色块还在正中
    assert icon.get_at((0, 0))[3] == 0 and icon.get_at((size // 2, 0))[3] == 0   # 四周仍然全透明


@pytest.mark.parametrize("edge,expected", [
    (256, (16, 32, 48, 64, 128, 256)),
    (64, (16, 32, 48, 64)),
    (32, (16, 32)),
    (10, (10,)),                       # 比最小的标准尺寸还小：原样放一张，不放大
])
def test_ico_never_upscales_a_small_source(edge, expected):
    data = make_ico.build_ico(_source(edge))
    assert [image["size"][0] for image in make_ico.read_ico(data)] == list(expected)


def test_ico_crops_a_non_square_source_at_its_centre():
    surface = pygame.Surface((64, 32), pygame.SRCALPHA)
    pygame.draw.rect(surface, (40, 200, 60, 255), (0, 0, 32, 32))      # 左半绿
    pygame.draw.rect(surface, (40, 60, 200, 255), (32, 0, 32, 32))     # 右半蓝
    icon = _image(make_ico.build_ico(surface), 16)
    assert icon.get_at((4, 8)) == (40, 200, 60, 255)
    assert icon.get_at((11, 8)) == (40, 60, 200, 255)
    assert icon.get_at((0, 0))[3] == 255 and icon.get_at((15, 15))[3] == 255   # 裁出来的是完整的高度


# ---- 命令行 ----
def test_cli_reports_a_missing_source_and_refuses_a_non_png(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        make_ico.main(["--src", str(tmp_path / "missing.png")])
    assert exc.value.code == 2
    not_png = tmp_path / "not.png"
    not_png.write_bytes(b"GIF89a" + bytes(40))
    assert make_ico.main(["--src", str(not_png), "--out", str(tmp_path / "x.ico")]) == 1
    assert "不是 PNG" in capsys.readouterr().err
    assert not (tmp_path / "x.ico").exists()


def test_cli_writes_the_ico_next_to_the_source_by_default(tmp_path, capsys):
    source = tmp_path / "assets" / "icon" / "icon.png"
    _png(source, (256, 256))
    assert make_ico.main(["--src", str(source)]) == 0
    output = tmp_path / "assets" / "icon" / "icon.ico"
    assert sorted(os.listdir(output.parent)) == ["icon.ico", "icon.png"]     # 目录里只多出这一个文件
    assert _parse(output.read_bytes())["count"] == 6
    assert "6 张" in capsys.readouterr().out
