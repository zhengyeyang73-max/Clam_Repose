"""崩溃现场落盘（QA 接口 IF-11，ADR-007）。

未捕获异常时把以下内容写到日志目录的 ``crash-*.log``：脱敏后的回溯、种子与 tick、
最近 100 条指令、指标尾部。只写本地文件，保留最近若干份。

脱敏：项目目录内的路径改写成相对项目根的形式，其余路径、IP、MAC 一律替换成占位符。
不读取用户名、主机名或网卡地址——只按"路径长什么样"做替换。
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback
from datetime import datetime
from typing import Any, Callable

from src.core.paths import project_root

KEEP_DEFAULT = 10
CRASH_PREFIX = "crash-"

_WINDOWS_PATH = re.compile(r"[A-Za-z]:[\\/][^\s'\"<>|?*]+")
_POSIX_PATH = re.compile(r"(?<![\w:])/(?:home|Users|tmp|var|mnt|opt)/[^\s'\"<>|?*]*")
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")


def sanitize(text: str, root: str | None = None) -> str:
    """把文本里的环境标识替换成占位符。项目目录内的路径保留为相对形式。"""
    base = (root or project_root()).replace("\\", "/").rstrip("/").lower()

    def replace_windows(match: "re.Match[str]") -> str:
        raw = match.group(0)
        normalised = raw.replace("\\", "/")
        if normalised.lower().startswith(base):
            return "<root>" + normalised[len(base):]
        return "<path>"

    text = _WINDOWS_PATH.sub(replace_windows, text)
    text = _POSIX_PATH.sub("<path>", text)
    text = _IPV4.sub("<ip>", text)
    text = _MAC.sub("<mac>", text)
    return text


def prune(log_dir: str, keep: int = KEEP_DEFAULT) -> int:
    """只保留最近 keep 份崩溃日志，返回删除的份数。"""
    names = sorted(name for name in os.listdir(log_dir)
                   if name.startswith(CRASH_PREFIX) and name.endswith(".log"))
    removed = 0
    for name in names[:max(0, len(names) - keep)]:
        try:
            os.remove(os.path.join(log_dir, name))
            removed += 1
        except OSError:
            continue
    return removed


def write_crash(log_dir: str | None, exc_type: type[BaseException], exc_value: BaseException | None,
                exc_tb: Any, context: dict[str, Any] | None = None, keep: int = KEEP_DEFAULT) -> str | None:
    """写一份崩溃现场，返回文件路径；日志目录未启用或写入失败时返回 None。"""
    if log_dir is None:
        return None
    try:
        os.makedirs(log_dir, exist_ok=True)
        lines = [sanitize("".join(traceback.format_exception(exc_type, exc_value, exc_tb))).rstrip(), ""]
        if context:
            lines += ["== context ==", sanitize(json.dumps(context, ensure_ascii=False, indent=1, default=str)), ""]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(log_dir, f"{CRASH_PREFIX}{stamp}.log")
        suffix = 1
        while os.path.exists(path):
            path = os.path.join(log_dir, f"{CRASH_PREFIX}{stamp}-{suffix}.log")
            suffix += 1
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines))
        prune(log_dir, keep)
        return path
    except Exception:
        # 写崩溃日志是唯一允许静默失败的地方：不能再因为它抛出第二个异常，盖住真正的错误。
        return None


def install(log_dir: str | None, context: Callable[[], dict[str, Any] | None] | None = None,
            keep: int = KEEP_DEFAULT) -> Callable[..., None] | None:
    """接管 sys.excepthook：先落盘，再交回原来的钩子（控制台仍会打印回溯）。返回原钩子。"""
    previous = sys.excepthook

    def hook(exc_type: type[BaseException], exc_value: BaseException | None, exc_tb: Any) -> None:
        # write_crash 自己吞掉一切写入失败，所以这里不需要再包一层，原钩子一定会被调用。
        write_crash(log_dir, exc_type, exc_value, exc_tb, context() if context else None, keep)
        previous(exc_type, exc_value, exc_tb)

    sys.excepthook = hook
    return previous
