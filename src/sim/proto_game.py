"""精简原型的一局对局：经济、建造、波次、战斗、结算、存档导出（不依赖 pygame）。

每个 tick 的执行顺序固定，所以同种子同操作逐位一致：

    ① 经济与训练  ② 波次调度与刷怪  ③ 距离场与空间索引  ④ 士兵  ⑤ 敌人  ⑥ 哨塔
    ⑦ 单位间推挤  ⑧ 结算死亡与波次收尾（总督府被毁即结束）

表现层只读：``drain_events()`` 取走事件（受击、死亡、波次开始……），用来做闪白、飘字、横幅。
事件队列有上限，无人取用也不会增长。数值全部来自 ``src/core/params.py`` 的 P-PROTO-*。
"""
from __future__ import annotations

import math
import weakref
from collections import deque
from dataclasses import dataclass
from typing import Any, Mapping

from src.core.params import param
from src.core.rng import RngStreams
from src.core.serialize import content_hash
from src.sim.proto_map import HQ_SIZE, MAPGEN_VERSION, PASSABLE, GridMap, flow_field

HQ, LUMBER, MINE, BARRACKS, TOWER = "hq", "lumber", "mine", "barracks", "tower"
BUILD_ORDER = (LUMBER, MINE, BARRACKS, TOWER)
SOLDIER, RAIDER, BRUTE, ELITE = "soldier", "raider", "brute", "elite"
ENEMY_KINDS = (RAIDER, BRUTE, ELITE)
SOLDIER_SIDE, ENEMY_SIDE = 0, 1
GUARD, ATTACK, RETURN = 0, 1, 2          # 士兵：驻守 / 攻击 / 归位
MARCH = 0                                  # 敌人：行进（交战与士兵共用 ATTACK）

_STEP_ORDER = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
# 士兵守卫点：以总督府中心为原点的整数格偏移，由内向外三圈
_HOME_RINGS = (
    ((0, -3), (3, -3), (3, 0), (3, 3), (0, 3), (-3, 3), (-3, 0), (-3, -3)),
    ((0, -4), (2, -4), (4, -4), (4, -2), (4, 0), (4, 2), (4, 4), (2, 4),
     (0, 4), (-2, 4), (-4, 4), (-4, 2), (-4, 0), (-4, -2), (-4, -4), (-2, -4)),
    ((0, -5), (3, -5), (5, -5), (5, -3), (5, 0), (5, 3), (5, 5), (3, 5),
     (0, 5), (-3, 5), (-5, 5), (-5, 3), (-5, 0), (-5, -3), (-5, -5), (-3, -5)),
)
_SEPARATION = 0.06                         # 单位间每 tick 最多推开的安全距离步长（格）
_LIVE_GAMES: "weakref.WeakSet[ProtoGame]" = weakref.WeakSet()   # 存活的对局对象（弱引用，不影响释放）
_KEY_STRIDE = 4096                         # 空间索引的整数键：行号 × 4096 + 列号
_SCAN_EVERY = 8                            # 哨塔错峰索敌：每座塔每 8 tick 扫一次射程


@dataclass(frozen=True)
class BSpec:
    """一种建筑：占地、造价、生命，以及生产 / 训练参数。"""

    kind: str
    w: int
    h: int
    wood: int
    ore: int
    hp: int
    wood_s: float = 0.0
    ore_s: float = 0.0
    cap: int = 0
    train_ticks: int = 0


@dataclass(frozen=True)
class USpec:
    """一种单位的战斗数值。速度与间隔已换算成"每 tick"。"""

    hp: int
    dmg: int
    interval: int
    range: float
    speed: float
    aggro: float


@dataclass(frozen=True)
class Rules:
    """原型规则表：把参数表里的 P-PROTO-* 摊平成字段。测试可以用 ``replace`` 按需覆盖。"""

    tick_hz: int
    start_wood: float
    start_ore: float
    buildings: Mapping[str, BSpec]
    soldier: USpec
    soldier_leash: float
    tower_dmg: int
    tower_interval: int
    tower_range: float
    enemies: Mapping[str, USpec]
    retarget: int
    first_ticks: int
    interval_ticks: int
    spawn_gap: int
    count_base: int
    count_per_wave: int
    count_cap: int
    count_growth_after: int
    count_growth_every: int
    brute_from_wave: int
    brute_share: int
    elite_every: int
    elites_per_cycle: int
    hp_growth: int
    dmg_growth: int
    elite_hp_bonus: int
    enemies_max: int
    soldiers_max: int
    buildings_max: int
    events_max: int
    pending_max: int

    @classmethod
    def from_params(cls) -> "Rules":
        time_spec, econ, combat, wave, limit = (
            param("P-PROTO-01"), param("P-PROTO-03"), param("P-PROTO-04"),
            param("P-PROTO-05"), param("P-PROTO-06"))
        hz = int(time_spec["tick_hz"])
        if hz <= 0:
            raise ValueError("P-PROTO-01.tick_hz 必须为正")

        def ticks(seconds: float) -> int:
            return max(1, int(round(float(seconds) * hz)))

        def unit(data: Mapping[str, Any]) -> USpec:
            return USpec(int(data["hp"]), int(data["dmg"]), ticks(data["interval_s"]),
                         float(data["range"]), float(data["speed"]) / hz, float(data["aggro"]))

        buildings: dict[str, BSpec] = {}
        for kind, data in econ["buildings"].items():
            buildings[kind] = BSpec(kind, int(data["w"]), int(data["h"]), int(data["wood"]), int(data["ore"]),
                                    int(data["hp"]), float(data.get("wood_s", 0.0)),
                                    float(data.get("ore_s", 0.0)), int(data.get("cap", 0)),
                                    ticks(data["train_s"]) if "train_s" in data else 0)
        buildings[HQ] = BSpec(HQ, HQ_SIZE, HQ_SIZE, 0, 0, int(econ["hq_hp"]), 0.0, 0.0,
                              int(econ["hq_cap"]), 0)
        enemies = {kind: unit(combat[kind]) for kind in ENEMY_KINDS}
        return cls(
            tick_hz=hz, start_wood=float(econ["start"]["wood"]), start_ore=float(econ["start"]["ore"]),
            buildings=buildings, soldier=unit(combat["soldier"]),
            soldier_leash=float(combat["soldier_leash"]),
            tower_dmg=int(combat["tower"]["dmg"]), tower_interval=ticks(combat["tower"]["interval_s"]),
            tower_range=float(combat["tower"]["range"]),
            enemies=enemies, retarget=max(1, int(combat["retarget_ticks"])),
            first_ticks=ticks(wave["first_s"]), interval_ticks=ticks(wave["interval_s"]),
            spawn_gap=ticks(wave["spawn_gap_s"]),
            count_base=int(wave["count_base"]), count_per_wave=int(wave["count_per_wave"]),
            count_cap=int(wave["count_cap"]),
            count_growth_after=max(0, int(wave.get("count_growth_after", 0))),
            count_growth_every=max(1, int(wave.get("count_growth_every", 1))),
            brute_from_wave=int(wave["brute_from_wave"]), brute_share=int(wave["brute_share"]),
            elite_every=max(1, int(wave["elite_every"])), elites_per_cycle=int(wave["elites_per_cycle"]),
            hp_growth=int(wave["hp_growth"]), dmg_growth=int(wave["dmg_growth"]),
            elite_hp_bonus=int(wave["elite_hp_bonus"]),
            enemies_max=int(limit["enemies_max"]), soldiers_max=int(limit["soldiers_max"]),
            buildings_max=int(limit["buildings_max"]), events_max=int(limit["events_max"]),
            pending_max=max(0, int(limit.get("pending_max", 0))),
        )


class Building:
    __slots__ = ("id", "kind", "x", "y", "w", "h", "hp", "max_hp", "cd", "target", "progress")

    def __init__(self, bid: int, kind: str, x: int, y: int, w: int, h: int, hp: int) -> None:
        self.id = bid
        self.kind = kind
        self.x = x                      # 占地左上角（格）
        self.y = y
        self.w = w
        self.h = h
        self.hp = hp
        self.max_hp = hp
        self.cd = 0                    # 哨塔攻击冷却
        self.target: int | None = None
        self.progress = 0              # 兵营训练进度（tick）

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "x": self.x, "y": self.y, "hp": self.hp,
                "cd": self.cd, "target": self.target, "progress": self.progress}


class Unit:
    """士兵与敌人共用。``x`` / ``y`` 是格坐标下的浮点位置（格心为 ``n + 0.5``）。"""

    __slots__ = ("id", "kind", "side", "x", "y", "hp", "max_hp", "dmg", "cd", "target", "state",
                 "home_x", "home_y", "wave", "timer", "stuck", "dirx", "diry", "spd", "itv",
                 "rng", "aggro", "last_gap", "detour", "detour_d")

    def __init__(self, uid: int, kind: str, side: int, x: float, y: float) -> None:
        self.id = uid
        self.kind = kind
        self.side = side               # 0 我方士兵，1 敌人
        self.x = x
        self.y = y
        self.hp = 1
        self.max_hp = 1
        self.dmg = 1
        self.cd = 0                    # 攻击冷却
        self.target: int | None = None
        self.state = GUARD if side == SOLDIER_SIDE else MARCH
        self.home_x = x
        self.home_y = y
        self.wave = 0                  # 敌人所属波次
        self.timer = 0                 # 距下次重新索敌
        self.stuck = 0                 # 连续被挡的 tick 数
        self.dirx = 0                  # 上一步的方向（让沿距离场走得更直）
        self.diry = 0
        self.spd = 0.0                 # 格 / tick
        self.itv = 1                   # 攻击间隔（tick）
        self.rng = 1.0                 # 射程（格）
        self.aggro = 0.0               # 索敌半径（格）
        self.last_gap = 1e9            # 归位 / 追击时上一步离目标的距离（不进存档）
        self.detour = False            # 追击时是否正在绕行（不进存档）
        self.detour_d = 0.0            # 陷入死角那一格到目标的距离

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "side": self.side, "x": self.x, "y": self.y,
                "hp": self.hp, "max_hp": self.max_hp, "dmg": self.dmg, "cd": self.cd,
                "target": self.target, "state": self.state, "home_x": self.home_x,
                "home_y": self.home_y, "wave": self.wave, "timer": self.timer,
                "stuck": self.stuck, "dirx": self.dirx, "diry": self.diry}


class ProtoGame:
    """一局原型对局的全部模拟状态。"""

    def __init__(self, seed: int, rules: Rules | None = None, cells: int | None = None) -> None:
        self.seed = int(seed)
        self.rules = rules if rules is not None else Rules.from_params()
        self.map = GridMap(self.seed, cells)
        n = self.map.cells
        self.cells = n
        self.rng = RngStreams(self.seed)
        self.tick_no = 0
        self.res = {"wood": float(self.rules.start_wood), "ore": float(self.rules.start_ore)}
        self.buildings: list[Building] = []
        self.soldiers: list[Unit] = []
        self.enemies: list[Unit] = []
        self.by_id: dict[int, Any] = {}
        self.next_id = 1
        self.next_home = 0
        self.wave = 0                  # 已开始的最后一波编号（0 = 还没来波）
        self.next_wave_tick = self.rules.first_ticks
        self.spawn_cd = 0
        self.pending: deque[tuple[str, int]] = deque()   # 等待刷出的 (种类, 波次)
        self.anchors: list[int] = []   # 本波的出生点下标（map.spawn_cells）
        self.wave_total: dict[int, int] = {}
        self.wave_left: dict[int, int] = {}
        self.kills = 0
        self.start_tick = 0
        self.over = False
        self.result: dict[str, Any] = {}
        self.notice: str | None = None  # 给 HUD 的短提示代码
        self.notice_ticks = 0
        self.events: deque[tuple] = deque(maxlen=max(8, self.rules.events_max))
        self.peak = {"enemies": 0, "soldiers": 0, "buildings": 0}
        self.solid = bytearray(0 if PASSABLE[t] else 1 for t in self.map.tiles)
        self.bld = [0] * (n * n)       # 格下标 → 建筑编号（0 = 无）
        self.flow: list[int] = []
        self._siege_flow: list[int] | None = None
        self.flow_dirty = True
        self.occ: set[int] = set()     # 上一 tick 有单位站立的格
        self.egrid: dict[int, list[Unit]] = {}
        self.sgrid: dict[int, list[Unit]] = {}
        self.hq: Building | None = None
        self._soldier_cap = 0
        self._search: dict[int | None, tuple[tuple[int, int], ...]] = {}
        self.home_slots = self._make_home_slots()
        self._place(HQ, self.map.hq_x, self.map.hq_y)
        self._rebuild_flow()
        _LIVE_GAMES.add(self)

    @classmethod
    def live_count(cls) -> int:
        """当前进程里还活着的对局对象数（给"多次重开不泄漏"的检查用；重开后应当只剩 1 个）。"""
        return len(_LIVE_GAMES)

    # ---- 基础查询 ----
    @property
    def soldier_cap(self) -> int:
        """士兵上限：总督府自带 + 每座兵营提供的名额（建筑增减时重算）。"""
        return self._soldier_cap

    def _refresh_cap(self) -> None:
        cap = 0
        specs = self.rules.buildings
        for building in self.buildings:
            if building.hp > 0:
                cap += specs[building.kind].cap
        self._soldier_cap = min(self.rules.soldiers_max, cap)

    def count(self, kind: str) -> int:
        return sum(1 for b in self.buildings if b.kind == kind and b.hp > 0)

    def can_afford(self, kind: str) -> bool:
        spec = self.rules.buildings[kind]
        return self.res["wood"] >= spec.wood and self.res["ore"] >= spec.ore

    def countdown_s(self) -> float:
        """距离下一波的秒数。"""
        return max(0.0, (self.next_wave_tick - self.tick_no) / self.rules.tick_hz)

    def entity_at(self, x: float, y: float) -> int | None:
        """格坐标 (x, y) 处的对象编号：先看建筑，再找 0.6 格内最近的我方或敌方单位。"""
        cx, cy = int(x), int(y)
        if 0 <= cx < self.cells and 0 <= cy < self.cells:
            owner = self.bld[cy * self.cells + cx]
            if owner:
                return owner
        best = None
        best_d = 0.36
        for unit in self.soldiers:
            found = self._within(unit, x, y, best_d)
            if found is not None:
                best, best_d = unit.id, found
        for unit in self.enemies:
            found = self._within(unit, x, y, best_d)
            if found is not None:
                best, best_d = unit.id, found
        return best

    @staticmethod
    def _within(unit: Unit, x: float, y: float, limit: float) -> float | None:
        """单位在 (x, y) 的 ``limit`` 格内时返回距离平方，否则 None。"""
        if unit.hp <= 0:
            return None
        dx = unit.x - x
        dy = unit.y - y
        d2 = dx * dx + dy * dy
        return d2 if d2 <= limit else None


    # ---- 建造 ----
    def anchor(self, kind: str, tx: int, ty: int) -> tuple[int, int]:
        """光标所在的格对应到占地左上角：奇数边长以光标为中心，偶数边长以光标为左上。"""
        spec = self.rules.buildings[kind]
        return tx - (spec.w - 1) // 2, ty - (spec.h - 1) // 2

    def can_build(self, kind: str, tx: int, ty: int) -> tuple[bool, str]:
        """能否在光标格放置。返回 (是否可放, 不可放的原因代码)。任意选址，只查重叠与资源。"""
        spec = self.rules.buildings.get(kind) if isinstance(kind, str) else None
        if spec is None or kind == HQ:
            return False, "unknown"
        n = self.cells
        ax, ay = self.anchor(kind, int(tx), int(ty))
        if ax < 0 or ay < 0 or ax + spec.w > n or ay + spec.h > n:
            return False, "blocked"
        solid = self.solid
        occ = self.occ
        for y in range(ay, ay + spec.h):
            row = y * n
            for x in range(ax, ax + spec.w):
                index = row + x
                if solid[index] or index in occ:      # 阻挡地形、已有建筑或有单位站着
                    return False, "blocked"
        if len(self.buildings) >= self.rules.buildings_max:
            return False, "limit"
        if not self.can_afford(kind):
            return False, "no_res"
        return True, ""

    def build(self, kind: str, tx: int, ty: int) -> bool:
        """放置一座建筑；失败时给出提示并返回 False，状态不变。"""
        ok, why = self.can_build(kind, tx, ty)
        if not ok:
            self.show_notice(why if why in ("no_res", "limit") else "blocked")   # 上限 / 缺资源各有各的提示
            return False
        spec = self.rules.buildings[kind]
        self.res["wood"] -= spec.wood
        self.res["ore"] -= spec.ore
        ax, ay = self.anchor(kind, int(tx), int(ty))
        self._place(kind, ax, ay)
        self._emit(("build", kind, ax, ay))
        return True

    def show_notice(self, code: str) -> None:
        self.notice = code
        self.notice_ticks = 2 * self.rules.tick_hz

    def _place(self, kind: str, ax: int, ay: int) -> Building:
        spec = self.rules.buildings[kind]
        building = Building(self.next_id, kind, ax, ay, spec.w, spec.h, spec.hp)
        self.next_id += 1
        self.buildings.append(building)
        self.by_id[building.id] = building
        n = self.cells
        for y in range(ay, ay + spec.h):
            row = y * n
            for x in range(ax, ax + spec.w):
                self.solid[row + x] = 1
                self.bld[row + x] = building.id
        if kind == HQ:
            self.hq = building
        self.flow_dirty = True
        self._refresh_cap()
        return building

    def _unmark(self, building: Building) -> None:
        """建筑被毁：它的占地恢复成"只看地形"的通行状态。"""
        n = self.cells
        tiles = self.map.tiles
        for y in range(building.y, building.y + building.h):
            row = y * n
            for x in range(building.x, building.x + building.w):
                index = row + x
                self.solid[index] = 0 if PASSABLE[tiles[index]] else 1
                self.bld[index] = 0
        self.flow_dirty = True

    def search_order(self, radius: int | None = None) -> tuple[tuple[int, int], ...]:
        """全图格子的遍历顺序（给自动选址用）：离总督府由近到远；给了 ``radius`` 则优先该圈层。"""
        cached = self._search.get(radius)
        if cached is not None:
            return cached
        n = self.cells
        cx = self.map.hq_x + 1
        cy = self.map.hq_y + 1
        cells = [(x, y) for y in range(n) for x in range(n)]

        def ring(cell: tuple[int, int]) -> int:
            return max(abs(cell[0] - cx), abs(cell[1] - cy))

        if radius is None:
            cells.sort(key=lambda cell: (ring(cell), cell[1], cell[0]))
        else:
            cells.sort(key=lambda cell: (abs(ring(cell) - radius), ring(cell), cell[1], cell[0]))
        order = tuple(cells)
        self._search[radius] = order
        return order

    # ---- 经济与训练 ----
    def _economy(self) -> None:
        rules = self.rules
        hz = rules.tick_hz
        res = self.res
        for building in self.buildings:
            spec = rules.buildings[building.kind]
            if spec.wood_s:
                res["wood"] += spec.wood_s / hz
            elif spec.ore_s:
                res["ore"] += spec.ore_s / hz
            elif spec.train_ticks:
                if building.progress < spec.train_ticks:
                    building.progress += 1
                if building.progress >= spec.train_ticks and len(self.soldiers) < self.soldier_cap:
                    spot = self._free_cell_near(building)
                    if spot is not None:
                        self._spawn_soldier(spot[0], spot[1])
                        building.progress = 0

    def _free_cell_near(self, building: Building) -> tuple[float, float] | None:
        """建筑外圈里离总督府最近的空格（兵营在这里出兵）。"""
        n = self.cells
        hx = self.map.hq_x + 1.5
        hy = self.map.hq_y + 1.5
        best = None
        best_d = 1e18
        for y in range(building.y - 1, building.y + building.h + 1):
            for x in range(building.x - 1, building.x + building.w + 1):
                inner = (building.x <= x < building.x + building.w
                         and building.y <= y < building.y + building.h)
                if inner or not (0 <= x < n and 0 <= y < n):
                    continue
                index = y * n + x
                if self.solid[index] or index in self.occ:
                    continue
                dx = x + 0.5 - hx
                dy = y + 0.5 - hy
                dist = dx * dx + dy * dy
                if dist < best_d:
                    best_d = dist
                    best = (x + 0.5, y + 0.5)
        return best

    def _spawn_soldier(self, x: float, y: float) -> None:
        spec = self.rules.soldier
        unit = Unit(self.next_id, SOLDIER, SOLDIER_SIDE, x, y)
        self.next_id += 1
        unit.hp = unit.max_hp = spec.hp
        unit.dmg = spec.dmg
        unit.spd, unit.itv, unit.rng, unit.aggro = spec.speed, spec.interval, spec.range, spec.aggro
        slots = self.home_slots
        unit.home_x, unit.home_y = slots[self.next_home % len(slots)]
        self.next_home += 1
        unit.state = RETURN
        self.soldiers.append(unit)
        self.by_id[unit.id] = unit
        self.occ.add(int(y) * self.cells + int(x))
        self._emit(("spawn", unit.id, x, y, SOLDIER_SIDE))
        return unit

    def _make_home_slots(self) -> tuple[tuple[float, float], ...]:
        """总督府周围三圈可走的格心，作为士兵的守卫点（只用整数偏移，跨平台一致）。"""
        n = self.cells
        base_x = self.map.hq_x + 1
        base_y = self.map.hq_y + 1
        tiles = self.map.tiles
        slots = []
        for ring in _HOME_RINGS:
            for dx, dy in ring:
                x = base_x + dx
                y = base_y + dy
                if 0 <= x < n and 0 <= y < n and PASSABLE[tiles[y * n + x]]:
                    slots.append((x + 0.5, y + 0.5))
        return tuple(slots) or ((base_x + 0.5, base_y + 2.5),)

    # ---- 主循环 ----
    def tick(self) -> None:
        """推进一个逻辑 tick。结束后（总督府已毁）不再推进。"""
        if self.over:
            return
        self.tick_no += 1
        self._economy()
        self._waves()
        if self.flow_dirty:
            self._rebuild_flow()
        self._index()
        self._update_soldiers()
        self._update_enemies()
        self._update_towers()
        self._separate(self.soldiers, self.sgrid)
        self._separate(self.enemies, self.egrid)
        self._resolve_deaths()
        if self.notice_ticks > 0:
            self.notice_ticks -= 1
            if self.notice_ticks == 0:
                self.notice = None
        peak = self.peak
        if len(self.enemies) > peak["enemies"]:
            peak["enemies"] = len(self.enemies)
        if len(self.soldiers) > peak["soldiers"]:
            peak["soldiers"] = len(self.soldiers)
        if len(self.buildings) > peak["buildings"]:
            peak["buildings"] = len(self.buildings)

    def drain_events(self) -> list[tuple]:
        """取走并清空表现层事件。"""
        items = list(self.events)
        self.events.clear()
        return items

    def _emit(self, event: tuple) -> None:
        self.events.append(event)

    # ---- 波次 ----
    def wave_scaling(self, n: int) -> tuple[int, int]:
        """第 n 波的生命 / 伤害倍率（百分比）。纯函数。"""
        rules = self.rules
        hp = 100 + rules.hp_growth * (n - 1)
        if n % rules.elite_every == 0:
            hp += rules.elite_hp_bonus
        return hp, 100 + rules.dmg_growth * (n - 1)

    def wave_plan(self, n: int) -> tuple[list[str], bool]:
        """第 n 波的出怪序列（按出场先后）与是否精英波。纯函数，只依赖参数表。"""
        rules = self.rules
        if n < 1:
            raise ValueError("波次从 1 开始")
        total = min(rules.count_cap, rules.count_base + rules.count_per_wave * (n - 1))
        if rules.count_growth_after:
            total += max(0, n - rules.count_growth_after) // rules.count_growth_every
        brutes = 0 if n < rules.brute_from_wave else total * rules.brute_share // 100
        elites = 0
        if n % rules.elite_every == 0:
            elites = min((n // rules.elite_every) * rules.elites_per_cycle, total // 2)
        raiders = total - brutes - elites
        order = [RAIDER] * raiders
        span = raiders + brutes
        for i in range(brutes):                 # 蛮兵均匀穿插在掠袭者之间
            order.insert(min(len(order), (i + 1) * span // (brutes + 1)), BRUTE)
        order.extend([ELITE] * elites)          # 精英压轴
        return order, elites > 0

    def _waves(self) -> None:
        if self.tick_no >= self.next_wave_tick:
            self.wave += 1
            order, elite = self.wave_plan(self.wave)
            kept = order[:max(0, self.rules.pending_max - len(self.pending))] if self.rules.pending_max else order
            for _ in order[len(kept):]:          # 待刷队列已满（战场长期满员）：多出的按已消灭计，队列不会无限长
                self._wave_lost(self.wave)
            self.pending.extend((kind, self.wave) for kind in kept)
            self.wave_total[self.wave] = len(order)
            self.wave_left[self.wave] = len(order)
            count = len(self.map.spawn_cells)
            stream = self.rng.stream("waves")
            first = stream.randrange(count)
            self.anchors = [first] if self.wave < 5 else [first, (first + count // 2) % count]
            self.next_wave_tick = self.tick_no + self.rules.interval_ticks
            self._emit(("wave_start", self.wave, elite))
        if self.pending and self.spawn_cd > 0:
            self.spawn_cd -= 1
        if self.pending and self.spawn_cd == 0 and len(self.enemies) < self.rules.enemies_max:
            kind, wave_no = self.pending.popleft()
            spot = self._spawn_pos()
            if spot is None:
                self._wave_lost(wave_no)        # 整圈出生点都被堵死：按已消灭计，波次才能收尾
            else:
                self._spawn_enemy(kind, wave_no, spot[0], spot[1])
            self.spawn_cd = self.rules.spawn_gap

    def _spawn_pos(self) -> tuple[float, float] | None:
        """在地图边缘挑一个可走的出生格：以本波锚点为中心，顺时针找最近的空位。"""
        spawn = self.map.spawn_cells
        count = len(spawn)
        stream = self.rng.stream("waves")
        base = self.anchors[stream.randrange(len(self.anchors))] if self.anchors else 0
        start = (base + stream.randrange(5) - 2) % count
        n = self.cells
        for step in range(count):
            x, y = spawn[(start + step) % count]
            if not self.solid[y * n + x]:
                return (x + 0.5 + (stream.random() - 0.5) * 0.6,
                        y + 0.5 + (stream.random() - 0.5) * 0.6)
        return None

    def _spawn_enemy(self, kind: str, wave_no: int, x: float, y: float) -> None:
        spec = self.rules.enemies[kind]
        hp_mul, dmg_mul = self.wave_scaling(wave_no)
        unit = Unit(self.next_id, kind, ENEMY_SIDE, x, y)
        self.next_id += 1
        unit.hp = unit.max_hp = max(1, spec.hp * hp_mul // 100)
        unit.dmg = max(1, spec.dmg * dmg_mul // 100)
        unit.spd, unit.itv, unit.rng, unit.aggro = spec.speed, spec.interval, spec.range, spec.aggro
        unit.wave = wave_no
        unit.state = MARCH
        self.enemies.append(unit)
        self.by_id[unit.id] = unit
        self._emit(("spawn", unit.id, x, y, ENEMY_SIDE))
        return unit

    def _wave_lost(self, wave_no: int) -> None:
        left = self.wave_left.get(wave_no)
        if left is not None:
            self.wave_left[wave_no] = left - 1

    # ---- 空间索引与距离场 ----
    def _index(self) -> None:
        """每 tick 重建：单位占用格（给放置规则用）与按格分桶的单位表（给索敌用）。"""
        n = self.cells
        occ: set[int] = set()
        egrid: dict[int, list[Unit]] = {}
        sgrid: dict[int, list[Unit]] = {}
        for unit in self.enemies:
            if unit.hp <= 0:
                continue
            cx = int(unit.x)
            cy = int(unit.y)
            key = cy * _KEY_STRIDE + cx
            bucket = egrid.get(key)
            if bucket is None:
                egrid[key] = [unit]
            else:
                bucket.append(unit)
            occ.add(cy * n + cx)
        for unit in self.soldiers:
            if unit.hp <= 0:
                continue
            cx = int(unit.x)
            cy = int(unit.y)
            key = cy * _KEY_STRIDE + cx
            bucket = sgrid.get(key)
            if bucket is None:
                sgrid[key] = [unit]
            else:
                bucket.append(unit)
            occ.add(cy * n + cx)
        self.occ = occ
        self.egrid = egrid
        self.sgrid = sgrid

    def _rebuild_flow(self) -> None:
        n = self.cells
        hq = self.hq
        goals = []
        if hq is not None:
            for y in range(hq.y - 1, hq.y + hq.h + 1):
                for x in range(hq.x - 1, hq.x + hq.w + 1):
                    if 0 <= x < n and 0 <= y < n and not self.solid[y * n + x]:
                        goals.append((x, y))
        self.flow = flow_field(self.solid, n, goals)
        self._siege_flow = None             # 建筑变了，"到最近建筑"的距离场待重算（首次用到时才算）
        self.flow_dirty = False

    def siege_flow(self) -> list[int]:
        """到"任意一座建筑旁"的距离场。总督府被围墙挡住时，敌人靠它找墙去拆。"""
        flow = self._siege_flow
        if flow is None:
            n = self.cells
            solid = self.solid
            goals = []
            for building in self.buildings:
                if building.hp <= 0:
                    continue
                for y in range(building.y - 1, building.y + building.h + 1):
                    for x in range(building.x - 1, building.x + building.w + 1):
                        if 0 <= x < n and 0 <= y < n and not solid[y * n + x]:
                            goals.append((x, y))
            flow = flow_field(solid, n, goals)
            self._siege_flow = flow
        return flow

    def _adjacent_building(self, x: int, y: int, px: float, py: float) -> Building | None:
        """所在格四周 3×3 里离 (px, py) 最近的那座建筑。"""
        n = self.cells
        bld = self.bld
        best = None
        best_d = 1e18
        for cy in (y - 1, y, y + 1):
            if cy < 0 or cy >= n:
                continue
            row = cy * n
            for cx in (x - 1, x, x + 1):
                if cx < 0 or cx >= n:
                    continue
                owner = bld[row + cx]
                if not owner:
                    continue
                building = self.by_id.get(owner)
                if building is None or building.hp <= 0:
                    continue
                dist = _rect_gap(px, py, building.x, building.y, building.w, building.h)
                if dist < best_d:
                    best_d = dist
                    best = building
        return best

    def _next_step(self, flow: list[int], x: float, y: float, pref_x: int, pref_y: int) -> tuple[int, int] | None:
        """沿距离场走一格：返回下一格的坐标；已到目标环上或无路可走时返回 None。"""
        n = self.cells
        solid = self.solid
        cx = int(x)
        cy = int(y)
        dist = flow[cy * n + cx]
        if dist <= 0:
            return None
        want = dist - 1
        row = cy * n
        best = None
        for dx, dy in _STEP_ORDER:
            nx = cx + dx
            ny = cy + dy
            if nx < 0 or ny < 0 or nx >= n or ny >= n:
                continue
            if flow[ny * n + nx] != want:
                continue
            if dx and dy and (solid[row + nx] or solid[ny * n + cx]):
                continue
            if dx == pref_x and dy == pref_y:
                return nx, ny
            if best is None:
                best = (nx, ny)
        return best

    # ---- 移动 ----
    def _slide(self, unit: Unit, mx: float, my: float) -> bool:
        """按 (mx, my) 移动一格以内；被挡时沿单轴滑。绝不进入不可通行的格或越出地图。"""
        solid = self.solid
        cells = self.cells
        x = unit.x
        y = unit.y
        moved = False
        if mx:
            nx = x + mx
            if 0.0 <= nx < cells and not solid[int(y) * cells + int(nx)]:
                x = nx
                moved = True
        if my:
            ny = y + my
            if 0.0 <= ny < cells and not solid[int(ny) * cells + int(x)]:
                y = ny
                moved = True
        if moved:
            unit.x = x
            unit.y = y
        return moved

    def _step_toward(self, unit: Unit, tx: float, ty: float) -> bool:
        ox = unit.x
        oy = unit.y
        dx = tx - unit.x
        dy = ty - unit.y
        dist = math.sqrt(dx * dx + dy * dy)
        if dist < 1e-9:
            return False
        step = unit.spd
        if dist <= step:
            moved = self._slide(unit, dx, dy)
        else:
            k = step / dist
            moved = self._slide(unit, dx * k, dy * k)
        if moved:
            unit.dirx = (unit.x > ox) - (unit.x < ox)      # 记下实际走向：撞进死角时靠它继续绕
            unit.diry = (unit.y > oy) - (unit.y < oy)
        return moved

    def _step_to_rect(self, unit: Unit, bx: int, by: int, bw: int, hh: int) -> bool:
        """朝一座建筑的最近点走一步。"""
        return self._step_toward(unit, min(max(unit.x, bx), bx + bw),
                                 min(max(unit.y, by), by + hh))

    def _step_grid_toward(self, unit: Unit, tx: float, ty: float) -> bool:
        """追击用：在周围可走的邻格里挑"格心离目标最近"的一格走，绕得开建筑与死角。

        贪心只接受比当前格中心更近的邻格。遇到凹角（邻格都不更近）时进入"绕行"：沿上一步的方向
        继续走，直到某一格比陷入死角的那一格更近才恢复贪心——否则会在两格之间来回抖。
        被围死或只能往回走时退回"直线走 + 滑墙"。
        """
        n = self.cells
        solid = self.solid
        cx = int(unit.x)
        cy = int(unit.y)
        row = cy * n
        same_cell = (cx == int(tx) and cy == int(ty))
        here_d = (cx + 0.5 - tx) * (cx + 0.5 - tx) + (cy + 0.5 - ty) * (cy + 0.5 - ty)
        best = None
        best_d = here_d                       # 和当前格中心比
        for dx, dy in _STEP_ORDER:
            nx = cx + dx
            ny = cy + dy
            if nx < 0 or ny < 0 or nx >= n or ny >= n or solid[ny * n + nx]:
                continue
            if dx and dy and (solid[row + nx] or solid[ny * n + cx]):
                continue
            ex = nx + 0.5 - tx
            ey = ny + 0.5 - ty
            dist = ex * ex + ey * ey
            if dist < best_d:
                best_d = dist
                best = (nx, ny)
        if best is None and not same_cell and not unit.detour:
            unit.detour = True                # 局部死角：开始绕行
            unit.detour_d = here_d
        if unit.detour:
            if best is not None and best_d < unit.detour_d - 1e-9:
                unit.detour = False           # 已绕到比死角更近的位置：恢复贪心
            else:
                best = None                  # 绕行期间不贪心，顺着惯性走
                score_best = -9.0
                for dx, dy in _STEP_ORDER:
                    nx = cx + dx
                    ny = cy + dy
                    if nx < 0 or ny < 0 or nx >= n or ny >= n or solid[ny * n + nx]:
                        continue
                    if dx and dy and (solid[row + nx] or solid[ny * n + cx]):
                        continue
                    score = dx * unit.dirx + dy * unit.diry
                    if score > score_best:
                        score_best = score
                        best = (nx, ny)
                if best is None or score_best < 0:
                    unit.detour = False       # 绕不出去（被围死或只剩回头路）
                    best = None
        if best is None:
            return self._step_toward(unit, tx, ty)      # 目标就在本格，或四周都走不通：直线走 + 滑墙
        moved = self._step_toward(unit, best[0] + 0.5, best[1] + 0.5)
        unit.dirx = best[0] - cx                           # 惯性以"选中的邻格"为准
        unit.diry = best[1] - cy
        return moved

    # ---- 索敌与出手 ----
    def _living(self, target_id: int | None, side: int) -> Unit | None:
        """目标还活着才返回，否则 None。"""
        if target_id is None:
            return None
        target = self.by_id.get(target_id)
        if target is None or target.hp <= 0 or target.side != side:
            return None
        return target

    def _enemy_for(self, unit: Unit) -> Unit | None:
        """士兵索敌：自己索敌半径内、且没跑出守卫点追击范围的最近敌人。"""
        spec = self.rules.soldier
        reach = spec.aggro * spec.aggro
        leash = self.rules.soldier_leash * self.rules.soldier_leash
        r = int(spec.aggro)
        grid = self.egrid
        cx = int(unit.x)
        cy = int(unit.y)
        best = None
        best_d = reach
        for gy in range(cy - r, cy + r + 1):
            key = gy * _KEY_STRIDE + cx - r
            for _ in range(2 * r + 1):
                bucket = grid.get(key)
                key += 1
                if not bucket:
                    continue
                for other in bucket:
                    dx = other.x - unit.x
                    dy = other.y - unit.y
                    d2 = dx * dx + dy * dy
                    if d2 > best_d:
                        continue
                    hx = other.x - unit.home_x
                    hy = other.y - unit.home_y
                    if hx * hx + hy * hy > leash:
                        continue
                    best = other
                    best_d = d2
        return best

    def _soldier_near(self, unit: Unit) -> Unit | None:
        """敌人索敌：索敌半径内最近的士兵。"""
        r = int(unit.aggro)
        grid = self.sgrid
        cx = int(unit.x)
        cy = int(unit.y)
        best = None
        best_d = unit.aggro * unit.aggro
        for gy in range(cy - r, cy + r + 1):
            key = gy * _KEY_STRIDE + cx - r
            for _ in range(2 * r + 1):
                bucket = grid.get(key)
                key += 1
                if not bucket:
                    continue
                for other in bucket:
                    dx = other.x - unit.x
                    dy = other.y - unit.y
                    d2 = dx * dx + dy * dy
                    if d2 <= best_d:
                        best = other
                        best_d = d2
        return best

    def _enemy_in_range(self, building: Building) -> Unit | None:
        """哨塔索敌：射程内离总督府最近（沿距离场步数最少）的敌人。"""
        rules = self.rules
        reach = rules.tower_range * rules.tower_range
        r = int(rules.tower_range) + 1
        x = building.x + 0.5
        y = building.y + 0.5
        grid = self.egrid
        flow = self.flow
        n = self.cells
        best = None
        best_key = None
        for gy in range(building.y - r, building.y + r + 1):
            slot = gy * _KEY_STRIDE + building.x - r
            for _ in range(2 * r + 1):
                bucket = grid.get(slot)
                slot += 1
                if not bucket:
                    continue
                for other in bucket:
                    dx = other.x - x
                    dy = other.y - y
                    if dx * dx + dy * dy > reach:
                        continue
                    step = flow[int(other.y) * n + int(other.x)]
                    key = (step if step >= 0 else 1_000_000, other.id)
                    if best_key is None or key < best_key:
                        best = other
                        best_key = key
        return best

    def _damage(self, target: Any, dmg: int) -> None:
        target.hp -= dmg
        if isinstance(target, Building):
            self._emit(("hit", target.id, target.x + target.w * 0.5, target.y + target.h * 0.5, dmg))
        else:
            self._emit(("hit", target.id, target.x, target.y, dmg))

    # ---- 士兵：自动索敌，追不出守卫点太远，打完归位 ----
    def _update_soldiers(self) -> None:
        rules = self.rules
        spec = rules.soldier
        reach = spec.range * spec.range
        leash = rules.soldier_leash * rules.soldier_leash
        for unit in self.soldiers:
            if unit.hp <= 0:
                continue
            if unit.cd > 0:
                unit.cd -= 1
            unit.timer += 1
            previous = unit.target
            target = self._living(unit.target, ENEMY_SIDE)
            if unit.timer >= rules.retarget:
                unit.timer = 0
                if target is None:
                    target = self._enemy_for(unit)
            unit.target = None
            if target is not None:
                hx = target.x - unit.home_x
                hy = target.y - unit.home_y
                if hx * hx + hy * hy > leash:
                    target = None
            if target is not None:
                if target.id != previous:               # 换了目标：重新计"有没有在接近"
                    unit.stuck = 0
                    unit.last_gap = 1e9
                    unit.detour = False
                unit.target = target.id
                unit.state = ATTACK
                dx = target.x - unit.x
                dy = target.y - unit.y
                gap = dx * dx + dy * dy
                if gap <= reach:
                    if unit.cd == 0:
                        unit.cd = unit.itv
                        self._damage(target, unit.dmg)
                    continue
                if gap < unit.last_gap - 0.05:
                    unit.stuck = 0
                else:
                    unit.stuck += 1
                unit.last_gap = gap
                if unit.stuck < 60:
                    self._step_grid_toward(unit, target.x, target.y)
                    continue
                unit.stuck = 0                         # 一阵子都接近不了：先放一放，回守卫点
                unit.target = None
                unit.timer = -3 * rules.retarget
            # 没有目标：回到守卫点
            hx = unit.home_x - unit.x
            hy = unit.home_y - unit.y
            if hx * hx + hy * hy <= 0.16:
                unit.state = GUARD
                unit.stuck = 0
                unit.last_gap = 1e9
                continue
            if unit.state != RETURN:
                unit.state = RETURN
                unit.last_gap = 1e9           # 刚开始归位：重新计"有没有在靠近"
            gap = math.sqrt(hx * hx + hy * hy)
            if gap < unit.last_gap - 0.02:
                unit.stuck = 0
            else:
                unit.stuck += 1
            unit.last_gap = gap
            if abs(hx) <= 2.5 and abs(hy) <= 2.5:
                self._step_toward(unit, unit.home_x, unit.home_y)
            else:
                nxt = self._next_step(self.flow, unit.x, unit.y, unit.dirx, unit.diry)
                if nxt is None:
                    self._step_toward(unit, unit.home_x, unit.home_y)
                else:
                    self._step_toward(unit, nxt[0] + 0.5, nxt[1] + 0.5)
            if unit.stuck >= 90:              # 守卫点被占了或被墙隔开：就地驻守
                unit.stuck = 0
                unit.last_gap = 1e9
                unit.home_x, unit.home_y = unit.x, unit.y
                unit.state = GUARD

    # ---- 敌人：沿距离场奔向总督府，路上遇到士兵就交战；无路可走时改打最近的建筑 ----
    def _update_enemies(self) -> None:
        rules = self.rules
        n = self.cells
        flow = self.flow
        hq = self.hq
        for unit in self.enemies:
            if unit.hp <= 0:
                continue
            if unit.cd > 0:
                unit.cd -= 1
            unit.timer += 1
            previous = unit.target
            target = self._living(unit.target, SOLDIER_SIDE)
            if unit.timer >= rules.retarget:
                unit.timer = 0
                if target is None:
                    target = self._soldier_near(unit)
            unit.target = None
            dx = dy = 0.0
            if target is not None:
                dx = target.x - unit.x
                dy = target.y - unit.y
                limit = unit.aggro * 1.8
                if dx * dx + dy * dy > limit * limit:      # 追不出太远：回头去打总督府
                    target = None
            if target is not None:
                if target.id != previous:
                    unit.stuck = 0
                    unit.last_gap = 1e9
                    unit.detour = False
                unit.target = target.id
                unit.state = ATTACK
                gap = dx * dx + dy * dy
                if gap <= unit.rng * unit.rng:
                    if unit.cd == 0:
                        unit.cd = unit.itv
                        self._damage(target, unit.dmg)
                    continue
                if gap < unit.last_gap - 0.05:
                    unit.stuck = 0
                else:
                    unit.stuck += 1
                unit.last_gap = gap
                if unit.stuck < 40:
                    self._step_grid_toward(unit, target.x, target.y)
                    continue
                # 够不着这个士兵（被建筑隔开）：先放一放，继续推进
                unit.stuck = 0
                unit.target = None
                unit.timer = -6 * rules.retarget
            unit.state = MARCH
            if hq is not None and _rect_gap(unit.x, unit.y, hq.x, hq.y, hq.w, hq.h) <= unit.rng:
                if unit.cd == 0:
                    unit.cd = unit.itv
                    self._damage(hq, unit.dmg)
                continue
            nxt = self._next_step(self.flow, unit.x, unit.y, unit.dirx, unit.diry)
            if nxt is not None:
                unit.dirx = nxt[0] - int(unit.x)
                unit.diry = nxt[1] - int(unit.y)
                if self._step_toward(unit, nxt[0] + 0.5, nxt[1] + 0.5):
                    unit.stuck = 0
                else:
                    unit.stuck += 1
                    if unit.stuck >= 15:            # 被新落的建筑挡住：强制重算距离场
                        unit.stuck = 0
                        self.flow_dirty = True
            elif flow[int(unit.y) * n + int(unit.x)] >= 0:
                self._step_to_rect(unit, hq.x, hq.y, hq.w, hq.h)   # 已到总督府环上，贴近到射程内
            else:
                self._siege(unit)

    def _siege(self, unit: Unit) -> None:
        """到总督府无路可走（被围墙挡住）：顺着"离最近建筑"的距离场走，挨着哪座就拆哪座。"""
        cx = int(unit.x)
        cy = int(unit.y)
        building = self._adjacent_building(cx, cy, unit.x, unit.y)
        if building is None:
            nxt = self._next_step(self.siege_flow(), unit.x, unit.y, unit.dirx, unit.diry)
            if nxt is not None:
                unit.dirx = nxt[0] - cx
                unit.diry = nxt[1] - cy
                self._step_toward(unit, nxt[0] + 0.5, nxt[1] + 0.5)
            return
        if _rect_gap(unit.x, unit.y, building.x, building.y, building.w, building.h) <= unit.rng:
            if unit.cd == 0:
                unit.cd = unit.itv
                self._damage(building, unit.dmg)
        else:
            self._step_to_rect(unit, building.x, building.y, building.w, building.h)

    # ---- 哨塔：射程内自动攻击 ----
    def _update_towers(self) -> None:
        rules = self.rules
        reach = rules.tower_range * rules.tower_range
        for building in self.buildings:
            if building.kind != TOWER or building.hp <= 0:
                continue
            if building.cd > 0:
                building.cd -= 1
            target = self._living(building.target, ENEMY_SIDE)
            if target is not None:
                dx = target.x - (building.x + 0.5)
                dy = target.y - (building.y + 0.5)
                if dx * dx + dy * dy > reach:
                    target = None
            if target is None and (self.tick_no + building.id) % _SCAN_EVERY == 0:
                target = self._enemy_in_range(building)     # 错峰索敌：每座塔每 4 tick 扫一次
            building.target = target.id if target is not None else None
            if target is not None and building.cd == 0:
                building.cd = rules.tower_interval
                self._emit(("shot", building.x + 0.5, building.y + 0.1, target.x, target.y))
                self._damage(target, rules.tower_dmg)

    # ---- 推挤：行进中的同类单位互相让开，避免叠成一摞 ----
    def _separate(self, units: list[Unit], grid: dict[int, list[Unit]]) -> None:
        if not grid:
            return
        for unit in units:
            if unit.hp <= 0 or (unit.state != MARCH and unit.state != RETURN):
                continue
            cx = int(unit.x)
            cy = int(unit.y)
            push_x = push_y = 0.0
            count = 0
            for gy in (cy - 1, cy, cy + 1):
                key = gy * _KEY_STRIDE + cx - 1
                for _ in range(3):
                    bucket = grid.get(key)
                    key += 1
                    if not bucket:
                        continue
                    for other in bucket:
                        if other is unit or other.hp <= 0:
                            continue
                        dx = unit.x - other.x
                        dy = unit.y - other.y
                        d2 = dx * dx + dy * dy
                        if d2 >= 0.25:                  # 0.5 格以外不推
                            continue
                        if d2 < 1e-6:                   # 完全重叠：按编号定一个确定的方向
                            sign = 1.0 if unit.id < other.id else -1.0
                            dx, dy, d2 = 0.05 * sign, 0.05 * sign, 0.005
                        inv = 1.0 / math.sqrt(d2)
                        push_x += dx * inv
                        push_y += dy * inv
                        count += 1
                        if count >= 6:
                            break
                    if count >= 6:
                        break
                if count >= 6:
                    break
            if count:
                self._slide(unit, push_x / count * _SEPARATION, push_y / count * _SEPARATION)

    # ---- 结算 ----
    def _resolve_deaths(self) -> None:
        hq_dead = False
        dead = [b for b in self.buildings if b.hp <= 0]
        if dead:
            for building in dead:
                self.by_id.pop(building.id, None)
                self._unmark(building)
                if building.kind == HQ:
                    hq_dead = True
                self._emit(("die", building.id, building.x + building.w * 0.5,
                            building.y + building.h, building.kind, -1))
            self.buildings = [b for b in self.buildings if b.hp > 0]
            self._refresh_cap()
        dead = [u for u in self.enemies if u.hp <= 0]
        if dead:
            for unit in dead:
                self.by_id.pop(unit.id, None)
                self.kills += 1
                self._wave_lost(unit.wave)
                self._emit(("die", unit.id, unit.x, unit.y, unit.kind, ENEMY_SIDE))
            self.enemies = [u for u in self.enemies if u.hp > 0]
        dead = [u for u in self.soldiers if u.hp <= 0]
        if dead:
            for unit in dead:
                self.by_id.pop(unit.id, None)
                self._emit(("die", unit.id, unit.x, unit.y, unit.kind, SOLDIER_SIDE))
            self.soldiers = [u for u in self.soldiers if u.hp > 0]
        for wave_no in [n for n, left in self.wave_left.items() if left <= 0]:
            del self.wave_left[wave_no]
            self.wave_total.pop(wave_no, None)
            self._emit(("wave_end", wave_no))
        if hq_dead:
            self._game_over()

    def _game_over(self) -> None:
        self.over = True
        self.result = {"wave": self.wave, "kills": self.kills,
                       "seconds": (self.tick_no - self.start_tick) / self.rules.tick_hz}
        self._emit(("game_over", self.wave, self.kills))

    # ---- 存档 ----
    def export(self) -> dict[str, Any]:
        """导出为纯数据（存档与状态哈希共用）。地图由种子重建，不进存档。"""
        return {
            "mapgen": MAPGEN_VERSION, "seed": self.seed, "tick": self.tick_no,
            "rng": self.rng.export(),
            "res": {"wood": self.res["wood"], "ore": self.res["ore"]},
            "wave": self.wave, "next_wave_tick": self.next_wave_tick, "spawn_cd": self.spawn_cd,
            "anchors": list(self.anchors),
            "pending": [[kind, wave_no] for kind, wave_no in self.pending],
            "waves": [[n, self.wave_total.get(n, 0), left]
                      for n, left in sorted(self.wave_left.items())],
            "next_id": self.next_id, "next_home": self.next_home,
            "buildings": [b.to_dict() for b in self.buildings],
            "soldiers": [u.to_dict() for u in self.soldiers],
            "enemies": [u.to_dict() for u in self.enemies],
            "kills": self.kills, "start_tick": self.start_tick,
            "notice": [self.notice, self.notice_ticks] if self.notice else None,
        }

    def state_hash(self) -> str:
        """规范化状态哈希（SHA-256）。同种子同操作必得同值。"""
        return content_hash(self.export())

    @classmethod
    def from_save(cls, payload: Any, rules: Rules | None = None) -> "ProtoGame":
        seed = _int(payload.get("seed") if isinstance(payload, dict) else None, "种子", 0, (1 << 63) - 1)
        game = cls(seed, rules)
        game.restore(payload)
        return game

    def restore(self, data: Any) -> None:
        """用导出数据重建整局。任何不符都抛 ValueError，且不会留下半成品。"""
        if not isinstance(data, dict):
            raise ValueError("存档不是对象")
        if data.get("mapgen") != MAPGEN_VERSION:
            raise ValueError("地图生成版本不符")
        if _int(data.get("seed"), "种子", 0, (1 << 63) - 1) != self.seed:
            raise ValueError("种子不符")
        rules = self.rules
        n = self.cells
        tick = _int(data.get("tick"), "tick", 0, 1 << 62)
        rng_data = data.get("rng")
        if not isinstance(rng_data, dict):
            raise ValueError("随机源状态缺失")
        counters: dict[str, int] = {}
        for name, counter in rng_data.items():
            if not isinstance(name, str) or not name or len(name) > 32:
                raise ValueError("随机源名字不对")
            counters[name] = _int(counter, "随机源计数", 0, 1 << 62)
        res = data.get("res")
        if not isinstance(res, dict):
            raise ValueError("资源记录缺失")
        wood = _num(res.get("wood"), "木材", 0.0, 1e12)
        ore = _num(res.get("ore"), "矿石", 0.0, 1e12)
        wave = _int(data.get("wave"), "波次", 0, 1 << 30)
        next_wave_tick = _int(data.get("next_wave_tick"), "下一波时间", 0, 1 << 62)
        spawn_cd = _int(data.get("spawn_cd"), "刷怪间隔", 0, 1 << 30)
        spawn_count = max(1, len(self.map.spawn_cells))
        anchors = [_int(item, "出生点", 0, spawn_count - 1) for item in _list(data.get("anchors"), "出生点")]
        pending: deque[tuple[str, int]] = deque()
        for item in _list(data.get("pending"), "待刷怪"):
            if not isinstance(item, (list, tuple)) or len(item) != 2 or item[0] not in rules.enemies:
                raise ValueError("待刷怪记录不对")
            pending.append((item[0], _int(item[1], "待刷怪波次", 1, 1 << 30)))
        wave_total: dict[int, int] = {}
        wave_left: dict[int, int] = {}
        for item in _list(data.get("waves"), "波次进度"):
            if not isinstance(item, (list, tuple)) or len(item) != 3:
                raise ValueError("波次进度记录不对")
            wave_no = _int(item[0], "波次编号", 1, 1 << 30)
            total = _int(item[1], "波次总数", 1, 1 << 30)
            left = _int(item[2], "波次剩余", 1, total)
            wave_total[wave_no] = total
            wave_left[wave_no] = left
        next_id = _int(data.get("next_id"), "对象编号", 1, 1 << 62)
        next_home = _int(data.get("next_home"), "守卫点游标", 0, 1 << 62)
        buildings = [self._building_from(item) for item in _list(data.get("buildings"), "建筑")]
        soldiers = [self._unit_from(item, SOLDIER_SIDE) for item in _list(data.get("soldiers"), "士兵")]
        enemies = [self._unit_from(item, ENEMY_SIDE) for item in _list(data.get("enemies"), "敌人")]
        hqs = [b for b in buildings if b.kind == HQ]
        if len(hqs) != 1:
            raise ValueError("总督府记录不对")
        kills = _int(data.get("kills"), "击杀数", 0, 1 << 62)
        start_tick = _int(data.get("start_tick"), "开局时间", 0, tick)
        ids = [b.id for b in buildings] + [u.id for u in soldiers] + [u.id for u in enemies]
        if len(set(ids)) != len(ids) or max(ids, default=0) >= next_id:
            raise ValueError("对象编号重复或倒退")
        notice = data.get("notice")
        notice_code: str | None = None
        notice_ticks = 0
        if notice is not None:
            if (not isinstance(notice, (list, tuple)) or len(notice) != 2
                    or not isinstance(notice[0], str)):
                raise ValueError("提示记录不对")
            notice_code = notice[0]
            notice_ticks = _int(notice[1], "提示时长", 0, 1 << 30)

        # —— 校验全部通过，才提交 ——
        self.rng.load(counters)
        self.tick_no = tick
        self.res["wood"], self.res["ore"] = wood, ore
        self.wave, self.next_wave_tick, self.spawn_cd = wave, next_wave_tick, spawn_cd
        self.anchors, self.pending = anchors, pending
        self.wave_total, self.wave_left = wave_total, wave_left
        self.next_id, self.next_home = next_id, next_home
        self.buildings, self.soldiers, self.enemies = buildings, soldiers, enemies
        self.hq = hqs[0]
        self.kills, self.start_tick = kills, start_tick
        self.notice, self.notice_ticks = notice_code, notice_ticks
        self.events.clear()
        self.over = False
        self.result = {}
        self.solid = bytearray(0 if PASSABLE[t] else 1 for t in self.map.tiles)
        self.bld = [0] * (n * n)
        self.by_id = {}
        for building in buildings:
            self.by_id[building.id] = building
            for y in range(building.y, building.y + building.h):
                row = y * n
                for x in range(building.x, building.x + building.w):
                    self.solid[row + x] = 1
                    self.bld[row + x] = building.id
        for unit in soldiers:
            self.by_id[unit.id] = unit
        for unit in enemies:
            self.by_id[unit.id] = unit
        self.flow_dirty = True
        self._rebuild_flow()
        self._index()
        self._refresh_cap()

    def _building_from(self, item: Any) -> Building:
        if not isinstance(item, dict):
            raise ValueError("建筑记录不是对象")
        kind = item.get("kind")
        spec = self.rules.buildings.get(kind) if isinstance(kind, str) else None
        if spec is None:
            raise ValueError("未知的建筑种类")
        building = Building(_int(item.get("id"), "建筑编号", 1, 1 << 62), kind,
                            _int(item.get("x"), "建筑位置", 0, self.cells - spec.w),
                            _int(item.get("y"), "建筑位置", 0, self.cells - spec.h),
                            spec.w, spec.h, _int(item.get("hp"), "建筑生命", 1, spec.hp))
        building.cd = _int(item.get("cd"), "建筑冷却", 0, 1 << 30)
        building.progress = _int(item.get("progress"), "训练进度", 0, 1 << 30)
        target = item.get("target")
        building.target = None if target is None else _int(target, "建筑目标", 1, 1 << 62)
        return building

    def _unit_from(self, item: Any, side: int) -> Unit:
        if not isinstance(item, dict):
            raise ValueError("单位记录不是对象")
        kind = item.get("kind")
        if not isinstance(kind, str):
            raise ValueError("单位种类缺失")
        if side == SOLDIER_SIDE:
            if kind != SOLDIER:
                raise ValueError("士兵记录的种类不对")
            spec = self.rules.soldier
        else:
            spec = self.rules.enemies.get(kind)
            if spec is None:
                raise ValueError("未知的敌人种类")
        edge = float(self.cells) - 1e-9
        unit = Unit(_int(item.get("id"), "单位编号", 1, 1 << 62), kind, side,
                    _num(item.get("x"), "单位位置", 0.0, edge),
                    _num(item.get("y"), "单位位置", 0.0, edge))
        unit.max_hp = _int(item.get("max_hp"), "生命上限", 1, 1 << 40)
        unit.hp = _int(item.get("hp"), "单位生命", 1, unit.max_hp)
        unit.dmg = _int(item.get("dmg"), "单位伤害", 1, 1 << 40)
        unit.cd = _int(item.get("cd"), "单位冷却", 0, 1 << 30)
        target = item.get("target")
        unit.target = None if target is None else _int(target, "单位目标", 1, 1 << 62)
        unit.state = _int(item.get("state"), "单位状态", 0, 2)
        unit.home_x = _num(item.get("home_x"), "守卫点", 0.0, edge)
        unit.home_y = _num(item.get("home_y"), "守卫点", 0.0, edge)
        unit.wave = _int(item.get("wave"), "单位波次", 0, 1 << 30)
        unit.timer = _int(item.get("timer"), "索敌计时", -(1 << 24), 1 << 30)
        unit.stuck = _int(item.get("stuck"), "卡住计时", 0, 1 << 30)
        unit.dirx = _int(item.get("dirx"), "方向", -1, 1)
        unit.diry = _int(item.get("diry"), "方向", -1, 1)
        unit.spd, unit.itv, unit.rng, unit.aggro = spec.speed, spec.interval, spec.range, spec.aggro
        return unit

    def summary(self) -> dict[str, Any]:
        """给无头模式与截图脚本的小结（纯数据）。"""
        return {
            "wave": self.wave, "kills": self.kills, "ticks": self.tick_no,
            "seconds": round((self.tick_no - self.start_tick) / self.rules.tick_hz, 1),
            "over": self.over, "hq_hp": self.hq.hp if self.hq is not None else 0,
            "enemies": len(self.enemies), "soldiers": len(self.soldiers),
            "soldier_cap": self.soldier_cap,
            "buildings": {kind: self.count(kind) for kind in (HQ,) + BUILD_ORDER},
            "peak": dict(self.peak), "map": self.map.signature,
        }


def _int(value: Any, name: str, lo: int, hi: int) -> int:
    """存档字段校验：必须是 ``[lo, hi]`` 内的整数（布尔值不算）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name}不是整数")
    if value < lo or value > hi:
        raise ValueError(f"{name}超出范围")
    return value


def _num(value: Any, name: str, lo: float, hi: float) -> float:
    """存档字段校验：必须是 ``[lo, hi]`` 内的有限数值。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}不是数值")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name}不是数值") from None
    if not math.isfinite(number) or number < lo or number > hi:
        raise ValueError(f"{name}超出范围")
    return number


def _list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{name}记录缺失")
    return value


def _rect_gap(x: float, y: float, bx: int, by: int, bw: int, bh: int) -> float:
    """点到矩形（建筑占地）的欧氏距离，点在矩形内为 0。"""
    dx = bx - x if x < bx else (x - (bx + bw) if x > bx + bw else 0.0)
    dy = by - y if y < by else (y - (by + bh) if y > by + bh else 0.0)
    return math.sqrt(dx * dx + dy * dy)
