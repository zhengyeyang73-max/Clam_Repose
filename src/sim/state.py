"""世界状态：聚合根，也是状态变化的唯一写入口（ADR-002、ADR-004）。

两条写入通道，别无其他：

- ``issue(kind, **args)`` —— 玩家意图。立即生效（不占 tick），盖当前 tick 戳，写入指令日志。
- ``tick()`` —— 规则推进。每个 tick 固定 0.1 秒，各系统按系统 GDD §0.4 的顺序执行。

导出（``export``）、导入（``restore``）、状态哈希（``state_hash``）共用同一条序列化路径，
并与存档内容一致（QA 接口 IF-04）。
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from src.core.commands import Command
from src.core.config import WORLDGEN_VERSION, Tunables
from src.core.events import EventBus
from src.core.rng import RngStreams
from src.core.serialize import content_hash
from src.sim.fog import FogMap
from src.sim.resources import ResourcePool
from src.sim.world import ChunkStore

CommandHandler = Callable[["GameState", Mapping[str, Any]], None]
LogSink = Callable[[Command], None]

# 地形之外的可变世界状态目前还没有；随 S1 / S6 的 Story 落地。
_EXPORT_KEYS = ("gen", "seed", "tick", "speed", "spawn", "rng", "resources", "fog")


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"指令参数 {name!r} 必须是整数，收到 {value!r}")
    return value


def cmd_reveal_at(state: "GameState", args: Mapping[str, Any]) -> None:
    """调试指令：以 (tx, ty) 为中心揭雾。``radius`` 省略时用初始视野半径。"""
    tx = _as_int(args.get("tx"), "tx")
    ty = _as_int(args.get("ty"), "ty")
    radius = args.get("radius", state.tunables.spawn_reveal_radius)
    radius = _as_int(radius, "radius")
    if not 0 <= radius <= 32:
        raise ValueError("揭雾半径必须在 0 到 32 格之间")
    state.fog.reveal_circle(tx, ty, radius)


class GameState:
    """一局游戏的全部模拟状态。"""

    # 指令处理器表。新指令在这里登记，并在架构文档 §5.2 补一行说明（控制清单 C-13）。
    COMMANDS: dict[str, CommandHandler] = {
        "reveal_at": cmd_reveal_at,
    }

    def __init__(self, seed: int, tunables: Tunables | None = None, *, new_game: bool = True) -> None:
        self.tunables = tunables or Tunables()
        self.seed = int(seed)
        self.tick_index = 0
        self.speed = 1
        self.spawn_tile = (0, 0)
        self.events = EventBus()
        self.rng = RngStreams(self.seed)
        self.resources = ResourcePool(self.tunables)
        self.world = ChunkStore(self.seed, self.tunables.chunk_cells, self.tunables.chunk_cache_max)
        self.fog = FogMap(self.tunables.fog_region_cells)
        # 指令日志的落点（CommandLog.append）。None 表示不记录，例如无头测试。
        self.log_sink: LogSink | None = None
        if new_game:
            self.fog.reveal_circle(self.spawn_tile[0], self.spawn_tile[1], self.tunables.spawn_reveal_radius)

    # ---- 写入通道一：指令 ----
    def issue(self, kind: str, **args: Any) -> Command:
        """发出一条指令：立即执行并记录。未知指令或参数非法时抛 ValueError，状态不变。"""
        handler = self.COMMANDS.get(kind)
        if handler is None:
            raise ValueError(f"未知指令 {kind!r}；已登记的指令：{sorted(self.COMMANDS)}")
        command = Command(self.tick_index, kind, dict(args))
        handler(self, command.args)
        if self.log_sink is not None:
            self.log_sink(command)
        return command

    def set_speed(self, speed: int) -> None:
        """设定倍速（0 / 1 / 3）。属于会话指令：场景调用并自行记入指令日志。"""
        if speed not in self.tunables.speeds:
            raise ValueError(f"倍速只能是 {self.tunables.speeds}，收到 {speed!r}")
        self.speed = speed

    # ---- 写入通道二：规则 ----
    def tick(self) -> None:
        """推进一个逻辑 tick。执行顺序固定，保证挂机与读档结果一致（系统 GDD §0.4）。"""
        self.tick_index += 1
        # TODO(ENG-S1-01): 1 建造进度
        # TODO(ENG-S2-01): 2 资源生产与加工队列
        # TODO(ENG-S3-01): 3 人口增长
        # TODO(ENG-S6-02): 4 单位移动（侦察无人机）
        # TODO(ENG-S5-01): 5 战斗结算、6 袭扰波次调度、7 清理死亡实体并检查胜负

    def advance(self, ticks: int) -> None:
        """批量推进若干 tick，不设速度上限（无头快进用）。"""
        if ticks < 0:
            raise ValueError("推进的 tick 数不能为负")
        for _ in range(ticks):
            self.tick()

    # ---- 导出 / 导入 / 哈希 ----
    def export(self) -> dict[str, Any]:
        """导出为纯数据。与存档共用；渲染缓存、粒子、当前选择不在这里。"""
        return {
            "gen": WORLDGEN_VERSION,
            "seed": self.seed,
            "tick": self.tick_index,
            "speed": self.speed,
            "spawn": [self.spawn_tile[0], self.spawn_tile[1]],
            "rng": self.rng.export(),
            "resources": self.resources.export(),
            "fog": self.fog.to_rle(),
        }

    @classmethod
    def restore(cls, data: Mapping[str, Any], tunables: Tunables | None = None) -> "GameState":
        """从导出数据重建。任何不符都抛 ValueError，且不会返回半成品。"""
        if not isinstance(data, Mapping):
            raise ValueError("状态数据必须是一个对象")
        missing = [key for key in _EXPORT_KEYS if key not in data]
        if missing:
            raise ValueError(f"状态数据缺少字段：{missing}")
        if data["gen"] != WORLDGEN_VERSION:
            raise ValueError(f"地形生成算法版本不符：存档 {data['gen']!r}，当前 {WORLDGEN_VERSION}")
        tick = _as_int(data["tick"], "tick")
        seed = _as_int(data["seed"], "seed")
        spawn = data["spawn"]
        if not isinstance(spawn, (list, tuple)) or len(spawn) != 2:
            raise ValueError("出生点必须是两个整数")
        state = cls(seed, tunables, new_game=False)
        if state.tunables.speeds and data["speed"] not in state.tunables.speeds:
            raise ValueError(f"存档里的倍速 {data['speed']!r} 不合法")
        counters = data["rng"]
        if not isinstance(counters, Mapping) or any(
                isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in counters.values()):
            raise ValueError("随机源状态必须是「非负整数」的映射")
        fog = data["fog"]
        if not isinstance(fog, Mapping):
            raise ValueError("迷雾数据必须是一个对象")
        try:
            state.rng.load(dict(counters))
            state.resources.load(data["resources"])
            state.fog = FogMap.from_rle(dict(fog), state.tunables.fog_region_cells)
        except (KeyError, TypeError) as error:
            raise ValueError(f"状态数据不合法：{error}") from None
        state.tick_index = tick
        state.speed = data["speed"]
        state.spawn_tile = (_as_int(spawn[0], "spawn[0]"), _as_int(spawn[1], "spawn[1]"))
        return state

    def state_hash(self) -> str:
        """规范化状态哈希（SHA-256）。同种子同指令必得同值。"""
        return content_hash(self.export())

    # ---- 观测 ----
    def metrics(self) -> dict[str, Any]:
        """给指标文件用的计数（纯数据）。实体计数随对应系统的 Story 落地。"""
        return {
            "tick": self.tick_index,
            "speed": self.speed,
            "explored_cells": self.fog.explored_cells,
            "fog_bytes": self.fog.byte_size(),
            "chunks_cached": len(self.world),
            "chunks_generated": self.world.generated,
            "buildings": 0,
            "raiders": 0,
            "expeditions": 0,
            "scouts": 0,
            "particles": 0,
        }
