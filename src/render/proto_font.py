"""原型的字体链与字形探测（pygame）。

为什么要有"字体链"：位图像素字体的字符集有限，改一句文案就可能撞上没画过的字，画出来是空心方框。
这里把字体按优先级排成一条链——随包的像素字体 → 其它随包字体 → 系统中文字体 → pygame 自带字体——
**逐字**找第一个画得出这个字的字体，再把相邻的同字体字符合成一段渲染、按基线拼成一张贴图。
所以主字体缺的字自动落到后备字体，文案怎么改都不会出现方框。

"画不画得出"不查 cmap，而是**渲染探测**：把字符画出来，和同一字体画"肯定没编码的码位"（只会得到
``.notdef``）的结果逐字节比较。cmap 里有、但指向空字形的码位因此也会被正确判为缺字。
探测结果按 (字体, 字符) 缓存，每个字符每种字体只探测一次；后备字体用到时才加载。
"""
from __future__ import annotations

import os
import unicodedata

import pygame

# 随包字体的优先级（文件名前缀）：主字体在前；目录里其它字体按文件名排在后面。
BUNDLED_PRIORITY = ("fusion-pixel-12px-proportional-zh_hans", "ark-pixel-12px-proportional-zh_hans")
FONT_EXTENSIONS = (".ttf", ".otf", ".ttc")
# 系统中文字体：仅在随包字体都缺字时才会用到；抗锯齿与否按各字体在 12px 下的清晰度定。
SYSTEM_FONTS = (("simhei", False), ("simsun", False), ("microsoftyahei", True),
                ("dengxian", True), ("notosanscjksc", True), ("malgungothic", True))
_PROBE_COLOUR = (255, 255, 255)
_NOTDEF_PROBES = ("\u0378", "\u0379")        # 两个未编码码位：任何字体都只会画出 .notdef
_IGNORABLE = ("Cc", "Cf", "Zl", "Zp", "Mn", "Me")


def gb2312_levels() -> tuple[str, str]:
    """GB2312 一级常用字（3755 个）与二级汉字（3008 个），给字体覆盖统计用。"""
    def rows(first: int, last: int) -> str:
        chars = []
        for hi in range(first, last):
            for lo in range(0xA1, 0xFF):
                try:
                    chars.append(bytes((hi, lo)).decode("gb2312"))
                except UnicodeDecodeError:
                    pass                                  # 该区未分配的码位
        return "".join(chars)
    return rows(0xB0, 0xD8), rows(0xD8, 0xF8)


def font_sources(assets_dir: str) -> list[tuple[str | None, bool, str]]:
    """字体链的候选表：[(路径或 None, 是否抗锯齿, 来源说明)]，按优先级排列。最后一项恒为 pygame 自带字体。"""
    fonts_dir = os.path.join(assets_dir, "fonts")
    try:
        names = sorted(name for name in os.listdir(fonts_dir)
                       if name.lower().endswith(FONT_EXTENSIONS) and os.path.isfile(os.path.join(fonts_dir, name)))
    except OSError:
        names = []
    bundled = []
    for key in BUNDLED_PRIORITY:
        bundled += [name for name in names if name.startswith(key)]
    bundled += [name for name in names if name not in bundled]
    sources = [(os.path.join(fonts_dir, name), False, "assets/fonts/" + name) for name in bundled]
    for name, antialias in SYSTEM_FONTS:
        try:
            path = pygame.font.match_font(name)
        except Exception:
            path = None
        if path:
            sources.append((path, antialias, "system:" + name))
    sources.append((None, False, "pygame-default"))
    return sources


def _ignorable(ch: str) -> bool:
    """空白、控制与组合用字符不需要可见字形。"""
    return ch.isspace() or unicodedata.category(ch) in _IGNORABLE


_SFNT_TAGS = (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf")


def checked_font_path(path: str | None) -> str | None:
    """交给 SDL_ttf 之前先验一下文件：不是 sfnt（TTF / OTF / TTC），或表目录越界（截断），就判为不可用。

    SDL_ttf 打开畸形字体时可能直接访问违例——那是进程级崩溃，Python 的 try/except 接不住，
    所以不能靠"建 Font 失败再换下一个"来兜底。这里只读文件头与表目录，不读整个字体。
    """
    if path is None:
        return None
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            start = 0
            head = handle.read(12)
            if head[:4] == b"ttcf":                      # 字体集合：第一个字体的表目录在它给的偏移处
                start = int.from_bytes(head[12:16], "big")
                handle.seek(start)
                head = handle.read(12)
            if len(head) < 12 or head[:4] not in _SFNT_TAGS:
                raise ValueError
            count = int.from_bytes(head[4:6], "big")
            directory = handle.read(16 * count)
            if not 0 < count <= 4096 or len(directory) != 16 * count:
                raise ValueError
            for index in range(count):
                entry = index * 16
                offset = int.from_bytes(directory[entry + 8:entry + 12], "big")
                length = int.from_bytes(directory[entry + 12:entry + 16], "big")
                if offset + length > size:
                    raise ValueError
    except (OSError, ValueError):
        raise ValueError(f"不是可用的字体文件：{os.path.basename(path)}") from None
    return path


class GlyphFace:
    """一个字体文件在某字号下的实例，带逐字的字形探测缓存。"""

    def __init__(self, path: str | None, size: int, antialias: bool = False) -> None:
        self.path = path
        self.antialias = bool(antialias)
        self.font = pygame.font.Font(checked_font_path(path), size)
        self.ascent = self.font.get_ascent()
        self.descent = -self.font.get_descent()          # 基线以下的像素数（正数）
        self.height = self.font.get_height()
        self._known: dict[str, bool] = {}
        self._notdef: frozenset | None = None

    def _stamp(self, text: str) -> tuple:
        """一段文字的位图指纹：(宽, 高, 像素字节)。"""
        surface = self.font.render(text, self.antialias, _PROBE_COLOUR)
        return surface.get_width(), surface.get_height(), bytes(surface.get_buffer())

    def _missing_stamps(self) -> frozenset:
        if self._notdef is None:
            self._notdef = frozenset(self._stamp(probe) for probe in _NOTDEF_PROBES)
        return self._notdef

    def has(self, ch: str) -> bool:
        """渲染探测：这个字符画出来是否不同于 ``.notdef``。"""
        known = self._known.get(ch)
        if known is None:
            known = _ignorable(ch) or self._stamp(ch) not in self._missing_stamps()
            self._known[ch] = known
        return known


class FontChain:
    """一条字体链在某字号下的实例：逐字选字体、分段渲染。"""

    def __init__(self, sources: list[tuple[str | None, bool, str]], size: int) -> None:
        if not pygame.font.get_init():
            pygame.font.init()                   # 字体链可以脱离 FontBook 单独使用
        self.size = int(size)
        self.candidates = [tuple(source) for source in sources] or [(None, False, "pygame-default")]
        self.faces: list[GlyphFace | None] = [None] * len(self.candidates)
        self.dropped: list[str] = []              # 加载失败被跳过的字体（文件损坏等）
        if self._face(0) is None:
            raise RuntimeError("没有任何可用字体（连 pygame 自带字体都建不出来）")

    def _face(self, index: int) -> GlyphFace | None:
        """第 index 个候选字体的实例；用到才加载，加载失败就从链里剔除并顺延到下一个。"""
        while index < len(self.candidates):
            face = self.faces[index]
            if face is not None:
                return face
            path, antialias, label = self.candidates[index]
            try:
                face = GlyphFace(path, self.size, antialias)
            except Exception:                     # 文件损坏 / 不受支持的格式：不让它拖垮启动
                self.dropped.append(label)
                del self.candidates[index]
                del self.faces[index]
                continue
            self.faces[index] = face
            return face
        return None

    @property
    def primary(self) -> GlyphFace:
        face = self.faces[0]
        assert face is not None
        return face

    def loaded(self) -> list[str]:
        return [self.candidates[i][2] for i, face in enumerate(self.faces) if face is not None]

    def _covered(self, ch: str, limit: int | None = None) -> bool:
        index = 0
        end = len(self.candidates) if limit is None else limit
        while index < end:
            face = self._face(index)
            if face is None:
                return False
            if face.has(ch):
                return True
            index += 1
        return False

    @property
    def bundled_count(self) -> int:
        """链里随包字体（``assets/fonts/``）的个数；它们排在最前面。"""
        return sum(1 for source in self.candidates if source[2].startswith("assets/fonts/"))

    def missing(self, text: str, bundled_only: bool = False) -> set[str]:
        """画不出的字符。``bundled_only`` 时只看随包字体（系统字体不算数：那是保底，不该是常态）。"""
        limit = self.bundled_count if bundled_only else None
        return {ch for ch in text if not self._covered(ch, limit)}

    def _index_for(self, ch: str) -> int:
        """第一个画得出这个字的字体的下标；都画不出时用主字体（保持缺字方框的样式一致）。"""
        index = 0
        while index < len(self.candidates):
            face = self._face(index)
            if face is None:
                break
            if face.has(ch):
                return index
            index += 1
        return 0

    def used_for(self, text: str) -> list[str]:
        """这段文字实际用到的字体（来源说明，按先后）。"""
        return [self.candidates[index][2] for index in sorted({index for index, _ in self.plan(text)})]

    def plan(self, text: str) -> list[tuple[int, str]]:
        """把文字切成"同字体的连续段"：[(字体下标, 段文字), …]。"""
        runs: list[list] = []
        for ch in text:
            index = self._index_for(ch)
            if runs and runs[-1][0] == index:
                runs[-1] = (index, runs[-1][1] + ch)
            else:
                runs.append([index, ch])
        return [(index, run) for index, run in runs]

    def width(self, text: str) -> int:
        total = 0
        for index, run in self.plan(text):
            total += self._face(index).font.size(run)[0]
        return total

    def render(self, text: str, color) -> pygame.Surface:
        runs = self.plan(text)
        if len(runs) == 1:
            face = self._face(runs[0][0])
            return face.font.render(text, face.antialias, color)
        ascent = max(self._face(index).ascent for index, _ in runs)
        descent = max(self._face(index).descent for index, _ in runs)
        out = pygame.Surface((max(1, self.width(text)), max(1, ascent + descent)), pygame.SRCALPHA)
        x = 0
        for index, run in runs:
            face = self._face(index)
            out.blit(face.font.render(run, face.antialias, color), (x, ascent - face.ascent))
            x += face.font.size(run)[0]
        return out
