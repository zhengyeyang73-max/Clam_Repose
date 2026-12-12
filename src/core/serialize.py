"""规范化序列化与内容哈希（QA 接口 IF-04）。

存档的校验和与"状态哈希"共用这里的同一个函数，所以
"读档后的状态哈希等于保存前的哈希"等价于"存档内容没有被改动"。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(data: Any) -> str:
    """规范化 JSON：键排序、无多余空白、不允许 NaN / Infinity。"""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def content_hash(data: Any) -> str:
    """纯数据的 SHA-256（十六进制）。"""
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()
