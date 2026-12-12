"""用户设置：跨存档保留的玩家偏好，不属于世界状态（系统 GDD v0.3 §4.3）。

- 存放在存档目录下的 ``settings.json``，与任何一局游戏无关；新游戏与读档都不重置它。
- 不进状态哈希，不影响模拟与回放。
- 文件缺失或损坏时回退默认值，**不按存档损坏处理**。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from typing import Any

from src.core.params import param

OPTIONS_FILE = "settings.json"


@dataclass(frozen=True)
class UserOptions:
    # 挂机时阻止系统休眠（P-IDLE-01，默认关：像《我的世界》一样由玩家自己管理休眠）。
    # 开启后只阻止"因空闲而自动休眠"，不改电源计划，不影响手动休眠、合盖与锁屏；退出游戏即失效。
    # 系统调用的接入（SetThreadExecutionState，失败时静默降级）归 ENG-S4-01。
    # TODO(ENG-S4-01): 开关开启且模拟推进时调用 SetThreadExecutionState，暂停与退出时释放
    prevent_idle_sleep: bool = bool(param("P-IDLE-01"))


def options_path(save_dir: str) -> str:
    return os.path.join(save_dir, OPTIONS_FILE)


def load_user_options(save_dir: str) -> UserOptions:
    """读取设置。缺失、不是合法 JSON、字段类型不对，都用默认值代替，绝不抛异常。"""
    options = UserOptions()
    try:
        with open(options_path(save_dir), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return options
    if not isinstance(data, dict):
        return options
    changes: dict[str, Any] = {}
    for name, default in options.__dict__.items():
        value = data.get(name)
        if isinstance(value, bool) and isinstance(default, bool):
            changes[name] = value
    return replace(options, **changes)


def save_user_options(save_dir: str, options: UserOptions) -> str:
    """写入设置；返回文件路径。失败时抛 OSError，由调用方决定是否提示。"""
    os.makedirs(save_dir, exist_ok=True)
    path = options_path(save_dir)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(options.__dict__, handle, ensure_ascii=False, indent=1, sort_keys=True)
    return path
