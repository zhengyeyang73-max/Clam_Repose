"""种子噪声地形：无限地图的"只读基底"（ADR-004）。

无状态：同一组 ``(ccx, ccy, seed, cells)`` 永远得到同一结果，所以区块可以随时丢弃再重算。
三种地形（系统 GDD §0.5）：草地、森林、岩地，全部可通行、可建造。

算法沿用技术验证里实测过的版本（生成一个 32 × 32 区块约 0.94 ms，
见 02-spike-report.md §2.1）：整数哈希 → 双线性值噪声 → 四个倍频叠加 → 阈值分类。
"""
from __future__ import annotations

import numpy as np

from src.core.rng import hash01, seed_stream

GRASS, FOREST, ROCK = 0, 1, 2
TERRAIN_KINDS = 3
TERRAIN_NAMES = {GRASS: "grass", FOREST: "forest", ROCK: "rock"}
VARIANTS = 4

ROCK_THRESHOLD = 0.63      # 海拔高于此为岩地
FOREST_THRESHOLD = 0.55    # 湿度高于此为森林
_OCTAVES = ((1 / 96, 1.0), (1 / 48, 0.5), (1 / 24, 0.25), (1 / 12, 0.125))
_U64 = np.uint64


def _value_noise(cx: np.ndarray, cy: np.ndarray, freq: float, seed: int) -> np.ndarray:
    """双线性值噪声；cx 形状 (1, n)，cy 形状 (n, 1)，广播成 (n, n)。"""
    fx, fy = cx * freq, cy * freq
    ixf, iyf = np.floor(fx), np.floor(fy)
    tx, ty = fx - ixf, fy - iyf
    tx = tx * tx * (3.0 - 2.0 * tx)
    ty = ty * ty * (3.0 - 2.0 * ty)
    ix, iy = ixf.astype(np.int64), iyf.astype(np.int64)
    v00 = hash01(ix, iy, seed)
    v10 = hash01(ix + 1, iy, seed)
    v01 = hash01(ix, iy + 1, seed)
    v11 = hash01(ix + 1, iy + 1, seed)
    top = v00 + (v10 - v00) * tx
    bottom = v01 + (v11 - v01) * tx
    return top + (bottom - top) * ty


def _fbm(cx: np.ndarray, cy: np.ndarray, seed: int) -> np.ndarray:
    total = None
    norm = 0.0
    for index, (freq, amp) in enumerate(_OCTAVES):
        term = amp * _value_noise(cx, cy, freq, seed + index * 7919)
        total = term if total is None else total + term
        norm += amp
    return total / norm


def generate_terrain(ccx: int, ccy: int, seed: int, cells: int) -> tuple[np.ndarray, np.ndarray]:
    """生成一个区块的地形与变体。

    返回两个 ``cells × cells`` 的 uint8 数组：地形（GRASS / FOREST / ROCK）与地块变体（0–3）。
    ``ccx, ccy`` 是区块坐标，``seed`` 是世界种子。
    """
    if cells <= 0:
        raise ValueError("区块边长必须为正")
    axis = np.arange(cells, dtype=np.int64)
    cxi = (ccx * cells + axis)[None, :]
    cyi = (ccy * cells + axis)[:, None]
    elevation = _fbm(cxi.astype(np.float64), cyi.astype(np.float64), seed_stream(seed, "terrain:elev") & 0xFFFFFFFF)
    moisture = _fbm(cxi.astype(np.float64), cyi.astype(np.float64), seed_stream(seed, "terrain:moist") & 0xFFFFFFFF)
    terrain = np.where(elevation > ROCK_THRESHOLD, ROCK,
                       np.where(moisture > FOREST_THRESHOLD, FOREST, GRASS)).astype(np.uint8)
    variant = (hash01(cxi, cyi, seed_stream(seed, "terrain:variant") & 0xFFFFFFFF) * VARIANTS).astype(np.uint8)
    return terrain, variant
