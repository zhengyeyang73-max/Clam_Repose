"""相机：浮点位置、两档缩放、唯一的世界 ↔ 屏幕换算（ADR-003、ADR-006，美术圣经 R4）。

坐标约定
--------
- 世界像素（``wx, wy``）：与缩放档无关的"真实"坐标，1 格 = 64。
- 屏幕像素（``sx, sy``）：逻辑分辨率下的整数坐标。

变换：每帧先算出两个整数偏移 ``off = floor(cam × s + 0.5)``（``begin_frame``），
之后每个对象 ``sx = floor(wx × s + 0.5) − off_x``。所有对象共用同一个整数偏移，
所以对象之间不会相对抖动；缓存块的世界坐标是 512 的整数倍，缩放后仍是整数，块之间无接缝。

不用 Python 的 ``round()``：它是银行家舍入，会让相机的步进忽大忽小。
"""
from __future__ import annotations

import math
from typing import Any

from src.core.config import LOGICAL_HEIGHT, LOGICAL_WIDTH, TIER_100, ZOOM_TIERS, ZoomTier


def snap(value: float) -> int:
    """四舍五入到整数（.5 向上），对负数同样成立。"""
    return math.floor(value + 0.5)


class Camera:
    __slots__ = ("x", "y", "tier_index", "_off_x", "_off_y")

    def __init__(self, x: float = 0.0, y: float = 0.0, tier_index: int = TIER_100) -> None:
        self.tier_index = self._check_tier(tier_index)
        self.x = float(x)
        self.y = float(y)
        self._off_x = snap(self.x * self.scale)
        self._off_y = snap(self.y * self.scale)

    # ---- 缩放档 ----
    @staticmethod
    def _check_tier(tier_index: int) -> int:
        if not 0 <= tier_index < len(ZOOM_TIERS):
            raise ValueError(f"缩放档必须是 0 到 {len(ZOOM_TIERS) - 1}，收到 {tier_index!r}")
        return tier_index

    @property
    def tier(self) -> ZoomTier:
        return ZOOM_TIERS[self.tier_index]

    @property
    def scale(self) -> float:
        return ZOOM_TIERS[self.tier_index].scale

    @property
    def tile_px(self) -> int:
        return ZOOM_TIERS[self.tier_index].tile_px

    def set_tier(self, tier_index: int) -> bool:
        """切换缩放档，保持屏幕中心对准同一个世界坐标。返回是否发生了变化。"""
        tier_index = self._check_tier(tier_index)
        if tier_index == self.tier_index:
            return False
        center_x, center_y = self.center_world()
        self.tier_index = tier_index
        scale = self.scale
        self.x = center_x - LOGICAL_WIDTH / (2.0 * scale)
        self.y = center_y - LOGICAL_HEIGHT / (2.0 * scale)
        return True

    def center_world(self) -> tuple[float, float]:
        scale = self.scale
        return (self.x + LOGICAL_WIDTH / (2.0 * scale), self.y + LOGICAL_HEIGHT / (2.0 * scale))

    def center_on(self, wx: float, wy: float) -> None:
        scale = self.scale
        self.x = wx - LOGICAL_WIDTH / (2.0 * scale)
        self.y = wy - LOGICAL_HEIGHT / (2.0 * scale)

    @classmethod
    def centered_on(cls, wx: float, wy: float, tier_index: int = TIER_100) -> "Camera":
        camera = cls(0.0, 0.0, tier_index)
        camera.center_on(wx, wy)
        return camera

    # ---- 变换 ----
    def begin_frame(self) -> None:
        """每帧绘制前调用一次，算出本帧的整数偏移。"""
        self._off_x = snap(self.x * self.scale)
        self._off_y = snap(self.y * self.scale)

    @property
    def offset(self) -> tuple[int, int]:
        return self._off_x, self._off_y

    def to_screen(self, wx: float, wy: float) -> tuple[int, int]:
        """世界像素 → 屏幕整数坐标。世界内的屏幕坐标只能来自这里（控制清单 C-16）。"""
        scale = self.scale
        return snap(wx * scale) - self._off_x, snap(wy * scale) - self._off_y

    def to_world(self, sx: float, sy: float) -> tuple[float, float]:
        """屏幕坐标 → 世界像素（鼠标拾取用）。"""
        scale = self.scale
        return (sx + self._off_x) / scale, (sy + self._off_y) / scale

    def visible_world(self, margin_px: float = 0.0) -> tuple[float, float, float, float]:
        """可见范围（世界像素）：(x0, y0, x1, y1)。``margin_px`` 是屏幕像素的外扩量。"""
        scale = self.scale
        margin = margin_px / scale
        return (self.x - margin, self.y - margin,
                self.x + LOGICAL_WIDTH / scale + margin, self.y + LOGICAL_HEIGHT / scale + margin)

    def visible_blocks(self, block_world_px: int, margin_px: float = 0.0) -> tuple[int, int, int, int]:
        """与视口相交的缓存块范围（含两端），用于地面与迷雾。"""
        x0, y0, x1, y1 = self.visible_world(margin_px)
        return (math.floor(x0 / block_world_px), math.floor(y0 / block_world_px),
                math.floor(x1 / block_world_px), math.floor(y1 / block_world_px))

    # ---- 存档（视图状态，不进状态哈希）----
    def snapshot(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "tier": self.tier_index}

    def restore(self, data: dict[str, Any]) -> None:
        self.tier_index = self._check_tier(int(data["tier"]))
        self.x = float(data["x"])
        self.y = float(data["y"])
        self.begin_frame()
