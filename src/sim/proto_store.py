"""原型的单槽存档与历史最佳纪录（不依赖 pygame）。

- 存档：``save/proto-slot0.json``。沿用 core.save 的信封（magic / 版本 / SHA-256）、原子写入与 ``.bak`` 回退。
- 读档先过文件级校验，再过"能否重建对局"的语义校验。两者都不过时把坏档另存为
  ``proto-slot0.corrupt.json`` 并返回"已损坏"，由标题界面提示新建——不崩溃，也不静默重播随机序列。
- 历史最佳单独放在 ``proto-record.json``：败北后存档槽清空，纪录仍跨局保留。
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Any, Mapping

from src.core.paths import RuntimeDirs
from src.core.save import SaveCorrupted, SaveFile, SaveNotFound, SaveVersionMismatch
from src.sim.proto_game import ProtoGame

SLOT_NAME = "proto-slot0.json"
RECORD_NAME = "proto-record.json"
CORRUPT_NAME = "proto-slot0.corrupt.json"
SAVE_VERSION = 1

LOAD_OK = ""                  # 读档结果：成功
LOAD_MISSING = "missing"      # 没有存档
LOAD_CORRUPT = "corrupt"      # 存档损坏（主档与备份都过不了校验）
LOAD_VERSION = "version"      # 存档版本与当前程序不符


def _valid(payload: dict[str, Any]) -> bool:
    """语义校验：这份存档能否完整重建一局。任何异常都算不通过。"""
    try:
        ProtoGame.from_save(payload)
    except Exception:
        return False
    return True


def _clean_best(data: Any) -> dict[str, Any]:
    best: dict[str, Any] = {"wave": 0, "kills": 0, "seconds": 0.0}
    if isinstance(data, dict):
        for key in ("wave", "kills"):
            value = data.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                best[key] = value
        seconds = data.get("seconds")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds >= 0:
            best["seconds"] = float(seconds)
    return best


class ProtoStore:
    """单槽存档 + 历史最佳。目录来自 RuntimeDirs（测试可指向临时目录）。"""

    def __init__(self, dirs: RuntimeDirs) -> None:
        self.dirs = dirs
        self.file = SaveFile(dirs.save_path(SLOT_NAME), version=SAVE_VERSION)

    def has_save(self) -> bool:
        return self.file.exists()

    def load(self) -> tuple[ProtoGame | None, str]:
        """读档。返回 (对局或 None, 结果代码)；损坏与版本不符都会先把坏档另存一份。"""
        try:
            payload = self.file.load(validate=_valid)
        except SaveNotFound:
            return None, LOAD_MISSING
        except SaveVersionMismatch:
            self.keep_corrupt()
            return None, LOAD_VERSION
        except SaveCorrupted:
            self.keep_corrupt()
            return None, LOAD_CORRUPT
        except (OSError, ValueError):
            # 读不出来（被占用、不是 UTF-8 文本……）：同样按存档损坏处理，不让标题界面崩掉
            self.keep_corrupt()
            return None, LOAD_CORRUPT
        try:
            return ProtoGame.from_save(payload), LOAD_OK
        except Exception:
            self.keep_corrupt()
            return None, LOAD_CORRUPT

    def save(self, game: ProtoGame) -> None:
        """保存。失败抛 OSError，由调用方提示（存档本身的完整性由 SaveFile 保证）。"""
        self.file.save(game.export())

    def clear(self) -> None:
        """败北后清空存档槽：已结束的一局不能再"继续"。"""
        for path in (self.file.path, self.file.backup_path, self.file.path + ".tmp"):
            try:
                os.remove(path)
            except OSError:
                pass

    def keep_corrupt(self) -> None:
        """把打不开的主档另存一份，方便排查；之后开新游戏也不会让它无声消失。"""
        source = self.file.path
        if not os.path.exists(source):
            return
        try:
            os.makedirs(self.dirs.save_dir, exist_ok=True)
            shutil.copyfile(source, os.path.join(self.dirs.save_dir, CORRUPT_NAME))
        except OSError:
            pass

    def best(self) -> dict[str, Any]:
        try:
            with open(os.path.join(self.dirs.save_dir, RECORD_NAME), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = None
        return _clean_best(data)

    def update_best(self, result: Mapping[str, Any]) -> bool:
        """破纪录则落盘并返回 True（波数高者胜，其次击杀）。写失败不影响本局。"""
        candidate = _clean_best(result)
        best = self.best()
        if (candidate["wave"], candidate["kills"]) <= (best["wave"], best["kills"]):
            return False
        try:
            os.makedirs(self.dirs.save_dir, exist_ok=True)
            path = os.path.join(self.dirs.save_dir, RECORD_NAME)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(candidate, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except OSError:
            pass
        return True
