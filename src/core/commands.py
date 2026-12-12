"""带 tick 戳的指令与指令日志（QA 接口 IF-03、IF-05）。

玩家的一切意图都是一条指令：它记录"在第几个 tick 之后发出、做什么、参数是什么"。
- 运行时：场景调用 ``state.issue(kind, **args)``，指令立即生效并写入 ``commands.jsonl``。
- 回放：读出日志，逐条先把状态推进到指令的 tick，再执行同一个处理器。

指令里的参数必须是纯数据（数字、字符串、布尔、由它们组成的列表或字典），才能落盘。
"""
from __future__ import annotations

import json
import os
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from time import time
from typing import Any

RECENT_COMMANDS = 100


@dataclass(frozen=True, slots=True)
class Command:
    """一条指令。``tick`` 是发出时已经完成的 tick 数（即"在第 tick 个 tick 之后生效"）。"""

    tick: int
    kind: str
    args: dict[str, Any]

    def to_record(self) -> dict[str, Any]:
        return {"tick": self.tick, "kind": self.kind, "args": dict(self.args)}

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Command":
        if not isinstance(record, dict):
            raise ValueError("指令记录必须是对象")
        tick, kind, args = record.get("tick"), record.get("kind"), record.get("args", {})
        if not isinstance(tick, int) or isinstance(tick, bool) or tick < 0:
            raise ValueError("指令的 tick 必须是非负整数")
        if not isinstance(kind, str) or not kind:
            raise ValueError("指令的 kind 必须是非空字符串")
        if not isinstance(args, dict):
            raise ValueError("指令的 args 必须是对象")
        return cls(tick, kind, dict(args))


def _line(command: Command) -> str:
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    record = {"t": stamp, **command.to_record()}
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


class CommandLog:
    """把指令逐行追加到 JSONL 文件；同时在内存里留最近 RECENT_COMMANDS 条供崩溃现场使用。

    ``path`` 为 None 时只保留内存环形缓冲，不写磁盘（无头测试用）。
    每次进程启动会重置文件，所以它不会随游玩次数无限增长。
    """

    def __init__(self, path: str | None) -> None:
        self._path = path
        self.count = 0
        self.recent: deque[Command] = deque(maxlen=RECENT_COMMANDS)
        if path is not None:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n"):
                pass

    @property
    def path(self) -> str | None:
        return self._path

    def append(self, command: Command) -> None:
        self.recent.append(command)
        self.count += 1
        if self._path is None:
            return
        with open(self._path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(_line(command) + "\n")

    def recent_records(self) -> list[dict[str, Any]]:
        return [command.to_record() for command in self.recent]


def read_commands(path: str) -> list[Command]:
    """读回一份指令日志。任何一行损坏都会抛 ValueError 并指出行号。"""
    commands: list[Command] = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
                commands.append(Command.from_record(record))
            except ValueError as error:
                raise ValueError(f"{os.path.basename(path)} 第 {number} 行不是合法指令：{error}") from None
    return commands


def wall_time_ms() -> int:
    """墙钟时间（毫秒）。只用于日志与指标，模拟代码禁止调用。"""
    return int(time() * 1000)
