"""一帧的渲染统计（给 F3 调试 HUD 与指标文件用）。每帧原地重置，不新分配。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class FrameStats:
    blocks_blitted: int = 0
    blocks_built: int = 0
    chunks_generated: int = 0
    blocks_missing: int = 0
    ground_bytes: int = 0
    entities_drawn: int = 0
    fog_full_blocks: int = 0
    fog_mask_blocks: int = 0
    fog_bytes: int = 0

    def reset(self) -> None:
        for name in self.__slots__:
            setattr(self, name, 0)
