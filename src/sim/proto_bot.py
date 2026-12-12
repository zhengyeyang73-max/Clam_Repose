"""自动建造的"机器人玩家"（不依赖 pygame）。

无头运行、截图脚本和平衡性测试共用：不读输入，只按固定顺序发建造指令，
所以同种子下它每一步都一样，可以用来比对两次运行是否逐位一致。

选址规则：总督府四周 ``keep_clear`` 圈内不留建筑（那是士兵的守卫位）；
哨塔优先落在第 6 圈、兵营第 5 圈，经济建筑由近到远。
"""
from __future__ import annotations

from typing import Iterable, Mapping

from src.sim.proto_game import BARRACKS, LUMBER, MINE, TOWER, ProtoGame

DEFAULT_PLAN = (LUMBER, MINE, TOWER, LUMBER, BARRACKS, MINE, TOWER, LUMBER, MINE, TOWER,
                BARRACKS, TOWER, LUMBER, MINE, TOWER, TOWER, BARRACKS)
DEFAULT_CAPS = {LUMBER: 8, MINE: 8, BARRACKS: 6, TOWER: 40}
DEFAULT_RING = {BARRACKS: 5, TOWER: 3}       # 没列出的种类 = 由近到远；首座哨塔贴着总督府
TOWER_RING = (3, 8)                          # 哨塔落点范围（离总督府中心的圈层）


class BuilderBot:
    def __init__(self, plan: Iterable[str] | None = None, caps: Mapping[str, int] | None = None,
                 every_ticks: int = 10, search_limit: int = 600, keep_clear: int = 4) -> None:
        self.plan = tuple(DEFAULT_PLAN if plan is None else plan)
        if not self.plan:
            raise ValueError("建造计划不能为空")
        self.caps = dict(DEFAULT_CAPS)
        if caps:
            self.caps.update(caps)
        self.every = max(1, int(every_ticks))
        self.search_limit = max(1, int(search_limit))
        self.keep_clear = max(0, int(keep_clear))
        self.step = 0
        self.built = 0

    def act(self, game: ProtoGame) -> str | None:
        """尝试建一座建筑；返回建成的种类，没建则返回 None。"""
        if game.over or game.tick_no % self.every:
            return None
        for offset in range(len(self.plan)):
            kind = self.plan[(self.step + offset) % len(self.plan)]
            if game.count(kind) >= self.caps.get(kind, 0) or not game.can_afford(kind):
                continue
            spot = self.find_spot(game, kind)
            if spot is not None and game.build(kind, spot[0], spot[1]):
                self.step = (self.step + offset + 1) % len(self.plan)
                self.built += 1
                return kind
        return None

    def find_spot(self, game: ProtoGame, kind: str):
        """按圈层顺序找第一个合法的落点。"""
        ring = DEFAULT_RING.get(kind)
        centre_x = game.map.hq_x + 1
        centre_y = game.map.hq_y + 1
        if kind == TOWER and game.count(TOWER) > 0:
            return self._spread_tower(game, centre_x, centre_y)
        for tx, ty in game.search_order(ring)[: self.search_limit]:
            if ring is None and max(abs(tx - centre_x), abs(ty - centre_y)) < self.keep_clear:
                continue
            ok, _ = game.can_build(kind, tx, ty)
            if ok:
                return tx, ty
        return None

    def _spread_tower(self, game: ProtoGame, centre_x: int, centre_y: int):
        """第二座起的哨塔：在离已有哨塔最远的位置落子，把总督府四面包起来。"""
        towers = [(b.x + b.w * 0.5, b.y + b.h * 0.5) for b in game.buildings if b.kind == TOWER]
        best = None
        best_d = -1.0
        for tx, ty in game.search_order(TOWER_RING[0])[: self.search_limit]:
            ring = max(abs(tx - centre_x), abs(ty - centre_y))
            if ring < TOWER_RING[0] or ring > TOWER_RING[1]:
                continue
            ok, _ = game.can_build(TOWER, tx, ty)
            if not ok:
                continue
            px = tx + 0.5
            py = ty + 0.5
            nearest = min((px - x) ** 2 + (py - y) ** 2 for x, y in towers)
            if nearest > best_d:
                best_d = nearest
                best = (tx, ty)
        return best
