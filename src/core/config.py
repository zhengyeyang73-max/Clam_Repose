"""常量、缩放档、工程参数与用户设置。

`Tunables` 是运行期参数的单一入口：玩法数值取自 `params`（GDD 参数表），
工程参数（缓存上限、每帧预算等）在本文档里给出并注明依据。
"""
from dataclasses import dataclass
from typing import NamedTuple

from src.core.params import param

# ---- 画面与世界（美术圣经 v0.2：D2、D13）----
LOGICAL_WIDTH, LOGICAL_HEIGHT = 1280, 720
WORLD_TILE_PX = 64            # 100% 档的地块边长，也是"世界像素"的单位
BLOCK_CELLS = 8               # 地面缓存块与迷雾遮罩的边长（格）；4 × 4 块 = 1 个区块
FOG_REGION_CELLS = 16         # 迷雾位图与 RLE 压缩的区域边长（格）

# ---- 存档与生成算法版本 ----
SAVE_MAGIC = "CLAMREPOSE"
SAVE_VERSION = 1
WORLDGEN_VERSION = 1          # 地形生成算法一变就升版本（ADR-004）

# ---- 测试基线种子（QA 测试策略 §2.7）----
BASELINE_SEED = 20261211


class ZoomTier(NamedTuple):
    """一档缩放：屏幕缩放系数与该档的地块像素。两档资产各自预渲染，运行时不缩放。"""
    scale: float
    tile_px: int


ZOOM_TIERS: tuple[ZoomTier, ...] = (ZoomTier(1.0, 64), ZoomTier(0.75, 48))
TIER_100, TIER_75 = 0, 1

# ---- 语义动作名（键位映射只在 platform/pgzero_host.py）----
ACTIONS = (
    "pan_left", "pan_right", "pan_up", "pan_down",
    "zoom_in", "zoom_out",
    "pause", "confirm",
    "save", "load", "quit_to_desktop",
    "debug_hud", "debug_reveal",
)


@dataclass(frozen=True)
class Tunables:
    """运行期参数。带 P- 编号注释的字段取自 GDD 参数表，其余为工程参数。"""

    # 时间
    tick_hz: int = param("P-TICK-01")                 # P-TICK-01
    speeds: tuple[int, ...] = param("P-TIME-01")      # P-TIME-01
    max_catchup_ticks: int = param("P-TIME-02")       # P-TIME-02
    max_frame_dt: float = param("P-TIME-03")          # P-TIME-03：系统休眠恢复后不补算离线时间

    # 世界
    chunk_cells: int = param("P-WORLD-01")["chunk_cells"]          # P-WORLD-01
    chunk_cache_max: int = 256                         # 区块 LRU 上限：约 2 KB / 个
    fog_region_cells: int = FOG_REGION_CELLS
    spawn_reveal_radius: int = param("P-FOG-01")       # P-FOG-01

    # 渲染缓存与每帧预算（02-spike-report.md §2.4、§4.5）
    ground_block_max: int = 64                         # 每档地面缓存块上限：100% 档 64 MB、75% 档 36 MB
    ground_build_budget: int = 3                       # 每帧最多建 3 个缓存块
    chunk_gen_budget: int = 1                          # 每帧最多生成 1 个区块（系统 GDD §6.6）
    fog_mask_max: int = 24                             # 每档迷雾遮罩上限：100% 档 26 MB、75% 档 15 MB
    camera_pan_speed: float = 640.0                    # 相机平移速度（世界像素 / 秒，即 10 格 / 秒）

    # 稳定性与观测
    text_cache_max: int = 256                          # 每个字号的文字缓存条数
    crash_logs_keep: int = 10                          # 崩溃日志保留份数
    metrics_interval_s: float = 5.0                    # metrics.jsonl 写入间隔（QA §3.3）
    metrics_window_s: float = 60.0                     # frames.jsonl 的统计窗口（QA §3.3）
    autosave_interval_s: float = float(param("P-SAVE-01"))   # P-SAVE-01：按真实时间计
    save_throttle_s: float = 1.0                       # 任意两次写入至少间隔 1 秒（系统 GDD §7.6）
