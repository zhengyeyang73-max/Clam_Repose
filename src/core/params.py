"""系统 GDD 附录 A 参数表的唯一代码来源（QA 接口 IF-13）。

取值方式：``param("P-TICK-01")``。测试引用参数编号而不是字面值，这样调参不破坏测试。

约定
----
- 键就是 GDD 的参数编号（``P-xxx-nn``），一个编号对应一项。
- **速率一律写成"毫单位 / 秒"的整数**（例：0.15 木 /（人·秒）记作 150），比例一律写成
  百分比整数（例：0.6 记作 60），保证模拟层全程整数运算（ADR-002）。
- 复合参数用只读字典表示；嵌套的字典同样不要修改。
- 这里的值是 GDD 的初稿值；调参只改本文件（或由数据表覆盖），不改规则代码。
"""
from types import MappingProxyType
from typing import Any, Mapping

# 资源标识（系统 GDD §0.3）
RES_WOOD, RES_ORE, RES_PARTS = "wood", "ore", "parts"
RESOURCE_KINDS = (RES_WOOD, RES_ORE, RES_PARTS)


def _ro(data: dict[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(data)


def _frozen(data: Any) -> Any:
    """递归只读：字典 → Mapping，列表 / 元组 → 元组。供嵌套较深的原型参数表使用。"""
    if isinstance(data, dict):
        return MappingProxyType({key: _frozen(value) for key, value in data.items()})
    if isinstance(data, (list, tuple)):
        return tuple(_frozen(value) for value in data)
    return data


# 七种建筑（系统 GDD §1.3 建筑表）。键名用 GDD §0.3 的标识符。
BLD_HOUSE = "BLD_HOUSE"
BLD_SENTRY = "BLD_SENTRY"
BLD_LUMBERJACK = "BLD_LUMBERJACK"
BLD_MINE = "BLD_MINE"
BLD_WORKSHOP = "BLD_WORKSHOP"
BLD_STORAGE = "BLD_STORAGE"
BLD_SCOUT_CAMP = "BLD_SCOUT_CAMP"


def _building(bid: str, w: int, h: int, wood: int, ore: int, parts: int, seconds: float, hp: int, slots: int) -> dict:
    return {"id": bid, "footprint": (w, h), "cost": _ro({RES_WOOD: wood, RES_ORE: ore, RES_PARTS: parts}),
            "build_time_s": seconds, "hp": hp, "worker_slots": slots}


_RAW: dict[str, Any] = {
    # ---- 时间 ----
    "P-TICK-01": 10,                                   # 逻辑步长 Hz
    "P-TIME-01": (0, 1, 3),                            # 倍速档位
    "P-TIME-02": 5,                                    # 单帧最大补 tick
    "P-TIME-03": 0.25,                                 # 单帧 dt 钳制上限（秒）：休眠唤醒后不补算离线时间
    "P-IDLE-01": False,                                # 挂机时阻止休眠：默认关（用户 2026-12-12 更正），只阻止空闲自动休眠
    # ---- 资源与生产 ----
    "P-RES-01": 400,                                   # 基础储量上限（单位 / 种）
    "P-RES-02": 400,                                   # 每座仓库增加的储量上限
    "P-RES-03": _ro({RES_WOOD: 60, RES_ORE: 0, RES_PARTS: 20}),   # 初始资源
    "P-PROD-01": 150,                                  # 伐木：毫木 /（人·秒）
    "P-PROD-02": 120,                                  # 采矿：毫矿 /（人·秒）
    "P-PROD-03": _ro({RES_ORE: 6, RES_PARTS: 3}),      # 单批：6 矿石 → 3 零件
    "P-PROD-04": 6.0,                                  # 单批基础时间：秒 / 人
    "P-PROD-05": 5,                                    # 队列上限（批）
    # ---- 人口 ----
    "P-POP-01": 4,                                     # 基础人口上限
    "P-POP-02": 4,                                     # 每座民居增加的人口上限
    "P-POP-03": 45,                                    # 人口增长间隔（秒 / 人）
    # ---- 建筑（造价为"木材 / 矿石 / 零件"的单位数） ----
    "P-BLD-01": _ro(_building(BLD_HOUSE, 1, 1, 25, 0, 0, 10, 200, 0)),
    "P-BLD-02": _ro(_building(BLD_SENTRY, 1, 1, 20, 0, 15, 12, 300, 0)),
    "P-BLD-03": _ro(_building(BLD_LUMBERJACK, 2, 2, 30, 0, 0, 20, 250, 4)),
    "P-BLD-04": _ro(_building(BLD_MINE, 2, 2, 30, 0, 0, 20, 250, 4)),
    "P-BLD-05": _ro(_building(BLD_WORKSHOP, 2, 2, 50, 20, 0, 25, 300, 4)),
    "P-BLD-06": _ro(_building(BLD_STORAGE, 2, 2, 40, 0, 0, 20, 350, 0)),
    "P-BLD-07": _ro(_building(BLD_SCOUT_CAMP, 2, 2, 30, 0, 10, 20, 250, 0)),
    # ---- 战斗 ----
    "P-RAID-01": 360,                                  # 首波时间（秒）
    "P-RAID-02": 180,                                  # 波次间隔（秒）
    "P-RAID-03": _ro({"base": 2, "per_wave": 1, "cap": 12}),      # 第 n 波数量 min(2 + n, 12)
    "P-RAID-04": _ro({"hp": 40, "dps": 6, "speed": 1.5}),         # 袭扰者；速度为格 / 秒
    "P-SEN-01": _ro({"range": 6, "dps": 8, "hp": 300}),           # 哨塔；射程为格
    "P-SCOUT-01": _ro({"hp": 40, "speed": 3, "vision": 7}),       # 侦察无人机
    "P-EXP-01": _ro({"cost_per_power": 1, "min_power": 10}),      # 组建远征队
    "P-EXP-02": _ro({"T1": 50, "T2": 120, "T3": 250, "BOSS": 600}),  # 营地防御值
    "P-EXP-03": _ro({"loss_percent": 60, "recover_percent": 50}), # 胜利损失与回收
    "P-EXP-04": 2.0,                                   # 远征队行军 / 返程速度（格 / 秒）
    "P-DEF-01": 6,                                     # 协防射程（格）
    "P-DEF-02": _ro({"hp_per_power": 4}),              # 协防 HP 与兵力换算
    "P-DEF-03": _ro({"dps_milli_per_power": 400, "attack_interval_s": 0.5}),  # 协防 DPS
    "P-DEF-04": _ro({"engaged_recover_percent": 50}),  # 协防收尾：已交战
    "P-DEF-05": _ro({"recover_percent": 100}),         # 集结解散回收
    # ---- 探索与世界 ----
    "P-FOG-01": 8,                                     # 初始视野（格）
    "P-FOG-02": _ro({"BLD_DEFAULT": 3, BLD_SENTRY: 8, BLD_SCOUT_CAMP: 6}),   # 建筑视野（格）
    "P-WORLD-01": _ro({"chunk_cells": 32, "terrain_kinds": 3}),
    "P-WORLD-02": _ro({"T1": (30, 45), "T2": (50, 70), "T3": (80, 110), "BOSS": (130, 160)}),  # 营地距离（格）
    # ---- 存档与性能 ----
    "P-SAVE-01": 120,                                  # 自动保存间隔（秒）
    "P-SAVE-02": _ro({"max_bytes": 2_000_000, "explored_cells": (200, 200)}),  # 存档体积预算
    "P-SAVE-03": True,                                 # 波次结束自动保存：启用，场上袭扰者清空时保存一次
    "P-PERF-01": _ro({"raiders": 40, "expeditions": 4, "scouts": 4, "particles": 200}),  # 实体上限
    # ---- 物品与遗物 ----
    "P-ITEM-01": _ro({"ITEM_SUPPLY_CACHE": 45, "ITEM_REPAIR_KIT": 35, "ITEM_GUARD_CORE": 20}),   # 遗迹掉落（%）
    "P-ITEM-02": _ro({"ITEM_GUARD_CORE": 50, "ITEM_SUPPLY_CACHE": 25, "ITEM_REPAIR_KIT": 25}),   # T3 营地掉落（%）
    "P-ITEM-03": _ro({"ITEM_SUPPLY_CACHE": 5, "ITEM_REPAIR_KIT": 3, "ITEM_GUARD_CORE": 2}),      # 堆叠上限
    "P-ITEM-04": _ro({RES_WOOD: 30, RES_ORE: 20, RES_PARTS: 10}),      # 应急物资箱收益
    "P-ITEM-05": _ro({"heal_percent": 40}),           # 纳米修复剂
    "P-ITEM-06": _ro({"hp_percent": 50, "invulnerable_s": 10}),        # 守护核心救场
    "P-ITEM-07": _ro({"normal": 20, "rare": 60}),     # 溢出转化（零件）
    "P-ITEM-08": _ro({"slots": 3, "slot_px": 44}),    # 物品栏

    # ==================================================================
    # 精简可玩原型（docs/prototype/00-proto-scope.md）。
    # 原型不读上面的 GDD 参数；它的全部数值集中在 P-PROTO-*，调参只改这一段。
    # 约定：速率"每秒"、距离"格"（1 格 = 16 px）、间隔"秒"、增长"百分比整数"。
    # ==================================================================
    # ---- 时间与画面 ----
    "P-PROTO-01": _frozen({
        "tick_hz": 20,                      # 逻辑步长 Hz
        "speeds": (1, 2, 4),                # 可切换的倍速（T 键循环）
        "max_catchup_ticks": 8,             # 单帧最多补的 tick 数
        "max_frame_dt": 0.25,               # 单帧 dt 钳制上限（秒）：休眠唤醒后不补算离线时间
        "logical_size": (256, 224),         # FF6 逻辑分辨率
        "tile_px": 16,                      # 图块边长（px）
        "min_scale": 2,                     # 窗口放大倍数下限
        "target_fps": 60,
        "scroll_cells_s": 7.0,              # 键盘滚屏速度（格 / 秒）
    }),
    # ---- 地图生成 ----
    # 地物比例按"分位数"划定：先算噪声，再取阈值，所以每个种子的水域 / 山岩占比都稳定，
    # 种子只决定它们长在哪里。
    "P-PROTO-02": _frozen({
        "cells": 64,                        # 地图边长（格）。可调范围 48–96
        "clearing": 7,                      # 总督府四周预留的空地边长（格，奇数）
        "elev_scale": 13.0, "elev_octaves": 4,      # 高程噪声：基础波长（格）与层数 → 水域 / 山岩
        "water_pct": 7,                     # 低洼处成水域（占全图 %）
        "rock_pct": 9,                      # 高处成山岩（占全图 %）
        "ore_scale": 9.0, "ore_pct": 4,             # 矿脉：长在旱地上（占非水域 %）
        "forest_scale": 7.0, "forest_pct": 24,      # 森林斑块（占其后的草地 %）
        "dirt_scale": 11.0, "dirt_pct": 12,         # 泥土空地（占其后的草地 %）
    }),
    # ---- 经济与建筑（造价：木材 / 矿石）----
    "P-PROTO-03": _frozen({
        "start": {"wood": 120, "ore": 0},   # 够建 1 座伐木场 + 1 座矿场，或 1 座矿场 + 1 座兵营 / 哨塔
        "hq_hp": 1500, "hq_cap": 0,         # 总督府生命；总督府自带的士兵上限
        "buildings": {
            "lumber": {"w": 2, "h": 2, "wood": 40, "ore": 0, "hp": 300, "wood_s": 0.5},
            "mine": {"w": 2, "h": 2, "wood": 40, "ore": 0, "hp": 300, "ore_s": 0.4},
            "barracks": {"w": 2, "h": 2, "wood": 60, "ore": 20, "hp": 400, "cap": 4, "train_s": 6.0},
            "tower": {"w": 1, "h": 1, "wood": 20, "ore": 30, "hp": 350},
        },
        "build_order": ("lumber", "mine", "barracks", "tower"),   # 对应数字键 1–4
    }),
    # ---- 战斗（伤害 / 次、间隔秒、射程格、速度格 / 秒、索敌半径格）----
    "P-PROTO-04": _frozen({
        "soldier": {"hp": 60, "dmg": 6, "interval_s": 0.5, "range": 1.05, "speed": 1.5, "aggro": 6.0},   # 射程 1.05：相邻格中心距 1.0 即可交战
        "soldier_leash": 9.0,               # 士兵离守卫点的最大追击距离（格）
        "tower": {"dmg": 10, "interval_s": 0.5, "range": 7.0},   # 射程 7：贴着总督府任意一侧都能覆盖整圈围墙
        "raider": {"hp": 30, "dmg": 3, "interval_s": 0.6, "range": 0.9, "speed": 1.1, "aggro": 2.0},
        "brute": {"hp": 110, "dmg": 9, "interval_s": 1.0, "range": 1.0, "speed": 0.75, "aggro": 1.6},
        "elite": {"hp": 450, "dmg": 24, "interval_s": 1.0, "range": 1.1, "speed": 0.85, "aggro": 1.8},
        "retarget_ticks": 10,               # 重新索敌的间隔（tick）
    }),
    # ---- 波次 ----
    "P-PROTO-05": _frozen({
        "first_s": 75.0,                    # 首波时间（秒）
        "interval_s": 45.0,                 # 波次间隔（秒）
        "spawn_gap_s": 0.6,                 # 同一波内相邻两只的刷出间隔（秒）
        "count_base": 3, "count_per_wave": 1, "count_cap": 24,   # 第 n 波数量 min(3 + n − 1, 24)
        "count_growth_after": 30, "count_growth_every": 3,       # 第 30 波后每 3 波再加 1 只（无尽后期继续加压）
        "brute_from_wave": 4, "brute_share": 20,        # 第 4 波起蛮兵占比（%）
        "elite_every": 10, "elites_per_cycle": 1,       # 每 10 波精英波：精英数 = 波数 / 10
        "hp_growth": 10, "dmg_growth": 6,    # 每波生命 / 伤害增长（%）
        "elite_hp_bonus": 30,               # 精英波额外生命（%）
    }),
    # ---- 稳定性上限 ----
    "P-PROTO-06": _frozen({
        "enemies_max": 200, "soldiers_max": 80, "buildings_max": 400,
        "events_max": 256,                  # 表现层事件队列上限（无人取用也不增长）
        "pending_max": 512,                 # 待刷出的敌人上限：战场满员时多出的按"已消灭"计，队列不会无限长
        "autosave_s": 60.0, "save_throttle_s": 1.0,
        "pause_on_focus_loss": True,        # 窗口失焦自动暂停
    }),
    # ---- 表现层（只影响画面：不进模拟、不进存档）----
    "P-PROTO-07": _frozen({
        "flash_on_s": 0.15,                 # 受击闪白每次亮多久（3 tick）
        "flash_gap_s": 0.45,                # 一次闪白结束后，至少隔多久才能再亮（9 tick）
                                            # → 持续受击时占空比 ≤ 0.15 / 0.60 = 25%，建筑与单位仍可辨认
        "floater_s": 0.7,                   # 伤害飘字停留
        "tracer_s": 0.09,                   # 哨塔弹道停留
    }),
    # ---- 音乐（表现层：不进模拟、不进存档；曲目见 assets/audio/bgm_main.*）----
    "P-PROTO-08": _frozen({
        "music_volume": 0.3,                # 背景音乐音量（0–1）。没有音效可平衡，先取偏安静的值；M 键开关
    }),
}

PARAMS: Mapping[str, Any] = MappingProxyType(_RAW)


def param(param_id: str) -> Any:
    """按 GDD 参数编号取值；编号不存在时给出明确的错误。"""
    try:
        return PARAMS[param_id]
    except KeyError:
        raise KeyError(f"未知参数编号 {param_id!r}；可用编号见 src/core/params.py") from None


def param_ids() -> tuple[str, ...]:
    """全部参数编号，按字典序。"""
    return tuple(sorted(PARAMS))
