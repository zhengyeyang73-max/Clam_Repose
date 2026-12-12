"""三种资源的账本（系统 GDD §2）：整数毫单位，永不为负（ADR-002）。

1 单位 = 1000 毫单位。显示时向下取整。所有入口都做整体判定：
余额不足就整体失败，不产生部分扣减（AC-S2-4）。
"""
from __future__ import annotations

from typing import Any, Mapping

from src.core.config import Tunables
from src.core.params import RESOURCE_KINDS, RES_ORE, RES_PARTS, RES_WOOD, param

MILLI = 1000


class ResourcePool:
    __slots__ = ("_milli", "_caps")

    def __init__(self, tunables: Tunables | None = None) -> None:
        start = param("P-RES-03")
        base_cap = param("P-RES-01")
        self._milli = {kind: int(start.get(kind, 0)) * MILLI for kind in RESOURCE_KINDS}
        self._caps = {kind: int(base_cap) * MILLI for kind in RESOURCE_KINDS}

    # -- 查询 --
    def _check(self, kind: str) -> None:
        if kind not in self._milli:
            raise KeyError(f"未知资源种类 {kind!r}")

    def milli(self, kind: str) -> int:
        self._check(kind)
        return self._milli[kind]

    def amount(self, kind: str) -> int:
        """以"单位"计的余额，向下取整。"""
        return self.milli(kind) // MILLI

    def cap_milli(self, kind: str) -> int:
        self._check(kind)
        return self._caps[kind]

    def cap(self, kind: str) -> int:
        return self.cap_milli(kind) // MILLI

    def is_full(self, kind: str) -> bool:
        return self.milli(kind) >= self.cap_milli(kind)

    # -- 修改 --
    def set_cap(self, kind: str, units: int) -> None:
        self._check(kind)
        if units < 0:
            raise ValueError("储量上限不能为负")
        self._caps[kind] = int(units) * MILLI

    def add_cap(self, kind: str, units: int) -> None:
        """增减储量上限（仓库的增减）。上限可以降到库存以下，此为"软超限"。"""
        self._check(kind)
        self._caps[kind] = max(0, self._caps[kind] + int(units) * MILLI)

    def add(self, kind: str, milli: int) -> int:
        """入账，受储量上限约束；返回实际入账的毫单位数。"""
        self._check(kind)
        if milli < 0:
            raise ValueError("入账数量不能为负；扣减请用 try_spend")
        room = self._caps[kind] - self._milli[kind]
        added = min(milli, max(0, room))
        self._milli[kind] += added
        return added

    def try_spend(self, costs: Mapping[str, int]) -> bool:
        """原子扣减（毫单位）。任何一项不足就整体失败，不产生部分扣减。"""
        for kind, cost in costs.items():
            self._check(kind)
            if cost < 0:
                raise ValueError("扣减数量不能为负")
            if self._milli[kind] < cost:
                return False
        for kind, cost in costs.items():
            self._milli[kind] -= cost
        return True

    # -- 存档 --
    def export(self) -> dict[str, dict[str, int]]:
        return {"milli": {kind: self._milli[kind] for kind in RESOURCE_KINDS},
                "caps": {kind: self._caps[kind] for kind in RESOURCE_KINDS}}

    def load(self, data: Mapping[str, Any]) -> None:
        milli, caps = data.get("milli"), data.get("caps")
        if not isinstance(milli, dict) or not isinstance(caps, dict):
            raise ValueError("资源存档缺少 milli 或 caps")
        for kind in RESOURCE_KINDS:
            value, cap = int(milli[kind]), int(caps[kind])
            if value < 0 or cap < 0:
                raise ValueError("资源余额与上限不能为负")
            self._milli[kind], self._caps[kind] = value, cap


__all__ = ["MILLI", "RES_WOOD", "RES_ORE", "RES_PARTS", "RESOURCE_KINDS", "ResourcePool"]
