"""存档文件（ADR-007，QA 接口 IF-04、IF-07）。

信封格式::

    {"magic": "CLAMREPOSE", "version": 1, "sha256": "<payload 规范化 JSON 的 SHA-256>", "payload": {...}}

- 写入：``.tmp`` → flush + fsync → 旧主文件转 ``.bak`` → ``.tmp`` 替换主文件。
  任何一步失败都不会破坏现有的主文件或备份。
- 读取：主文件 → 依次校验 magic、version、sha256 → 损坏则读 ``.bak`` → 都不行抛异常。
  版本不符直接拒绝，**不回退备份**（备份可能来自另一个版本）。

故障注入不在这里留钩子：测试对 ``open``、``os.fsync``、``os.replace`` 打桩即可
（QA 的 IT-SAVE-04、IT-SAVE-05）。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable

from src.core.config import SAVE_MAGIC, SAVE_VERSION
from src.core.serialize import content_hash


class SaveError(Exception):
    """存档错误的基类。消息里只含文件名，不含绝对路径。"""


class SaveNotFound(SaveError):
    """主文件与备份都不存在。"""


class SaveCorrupted(SaveError):
    """文件存在但无法通过校验。"""


class SaveVersionMismatch(SaveError):
    """存档版本与当前程序不一致。MVP 不做迁移。"""


class SaveFile:
    __slots__ = ("_path", "_version", "_magic")

    def __init__(self, path: str, version: int = SAVE_VERSION, magic: str = SAVE_MAGIC) -> None:
        self._path = path
        self._version = version
        self._magic = magic

    @property
    def path(self) -> str:
        return self._path

    @property
    def backup_path(self) -> str:
        return self._path + ".bak"

    def exists(self) -> bool:
        return os.path.exists(self._path) or os.path.exists(self.backup_path)

    def save(self, payload: dict[str, Any]) -> str:
        """原子写入。返回主文件路径；失败时抛 OSError，且现有存档保持完好。"""
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        envelope = {"magic": self._magic, "version": self._version, "sha256": content_hash(payload),
                    "payload": payload}
        text = json.dumps(envelope, ensure_ascii=False, indent=1, sort_keys=True)
        tmp_path = self._path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.path.exists(self._path):
            os.replace(self._path, self.backup_path)
        os.replace(tmp_path, self._path)
        return self._path

    def load(self, validate: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """读取并校验；返回 payload（纯数据）。

        ``validate`` 可选：对 payload 做语义检查（例如"能否重建世界状态"）。主文件通过了
        文件级校验却过不了语义检查时，同样回退到备份——系统 GDD v0.3 §7.3 要求
        "随机源状态缺失或损坏"按存档损坏处理，**不得静默重新播种**。
        """
        found_any = False
        for candidate in (self._path, self.backup_path):
            try:
                payload = self._read(candidate)
            except FileNotFoundError:
                continue
            except SaveVersionMismatch:
                raise
            except SaveCorrupted:
                found_any = True          # 这一份坏了（不是 JSON / 文件头或校验和不符）：接着试备份
                continue
            found_any = True
            if validate is None or validate(payload):
                return payload
        if found_any:
            raise SaveCorrupted(f"{os.path.basename(self._path)} 及其备份都无法通过检查")
        raise SaveNotFound(f"存档不存在：{os.path.basename(self._path)}")

    def _read(self, path: str) -> dict[str, Any]:
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        try:
            envelope = json.loads(text)
        except ValueError:
            raise SaveCorrupted(f"{name} 不是合法的 JSON") from None
        if not isinstance(envelope, dict) or envelope.get("magic") != self._magic:
            raise SaveCorrupted(f"{name} 的文件头不对")
        if envelope.get("version") != self._version:
            raise SaveVersionMismatch(f"{name} 的存档版本是 {envelope.get('version')!r}，"
                                      f"当前程序只认 {self._version}")
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            raise SaveCorrupted(f"{name} 缺少 payload")
        if envelope.get("sha256") != content_hash(payload):
            raise SaveCorrupted(f"{name} 的校验和不符")
        return payload


class AutosaveTimer:
    """自动保存的"间隔触发"（系统 GDD v0.3 §7.3）。

    按**真实时间**计：暂停与倍速不影响；系统休眠期间同样计入（所以用墙钟，不用帧 dt），
    唤醒后若已满间隔，就在首个保存点保存一次。手动保存与读取成功也算一次"保存成功"。
    墙钟由 ``clock`` 注入，测试可以快进。
    """

    __slots__ = ("interval_s", "_clock", "_next_at")

    def __init__(self, interval_s: float = 120.0, clock: Callable[[], float] | None = None) -> None:
        if interval_s <= 0:
            raise ValueError("自动保存间隔必须为正")
        self.interval_s = interval_s
        self._clock = clock if clock is not None else time.time
        self._next_at = self._clock() + interval_s

    def mark_saved(self, now: float | None = None) -> None:
        """任何一次保存或读取成功之后调用：重新计一个完整间隔。"""
        self._next_at = (self._clock() if now is None else now) + self.interval_s

    def due(self, now: float | None = None) -> bool:
        return (self._clock() if now is None else now) >= self._next_at

    def remaining(self, now: float | None = None) -> float:
        return max(0.0, self._next_at - (self._clock() if now is None else now))
