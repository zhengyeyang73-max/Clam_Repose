"""pytest 公共夹具：把项目根加进 sys.path（`pytest` 与 `python -m pytest` 两种启动方式都能跑），提供临时存档目录。"""
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.paths import RuntimeDirs  # noqa: E402
from src.sim.proto_store import ProtoStore  # noqa: E402


def make_dirs(tmp_path) -> RuntimeDirs:
    return RuntimeDirs(project_root=str(ROOT), save_dir=str(tmp_path / "save"), log_dir=str(tmp_path / "logs"))


@pytest.fixture
def dirs(tmp_path) -> RuntimeDirs:
    return make_dirs(tmp_path)


@pytest.fixture
def store(tmp_path) -> ProtoStore:
    return ProtoStore(make_dirs(tmp_path))


@pytest.fixture
def child_env() -> dict:
    """起子进程用的环境：输出编码固定为 UTF-8，与测试里 ``subprocess.run(encoding="utf-8")`` 配套。

    不这样做的话，子进程按控制台代码页（GBK）输出、测试按 UTF-8 读（或反过来，随 PYTHONIOENCODING 是否设置而变），
    读线程会抛 UnicodeDecodeError，让结果凭环境时好时坏。
    """
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}
