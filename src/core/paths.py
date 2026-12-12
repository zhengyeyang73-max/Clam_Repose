"""运行期目录（QA 接口 IF-07）。

游戏只写两个目录：存档目录与日志目录。两者都可以用命令行或环境变量覆盖，
这样测试与浸泡运行不会碰到玩家真实的存档。

优先级：命令行 > 环境变量（CLAM_SAVE_DIR、CLAM_LOG_DIR）> 缺省位置。
缺省位置：项目目录下的 save/ 与 logs/；打包成便携文件夹后是 exe 旁的 save/ 与 logs/，
exe 所在目录不可写（装在 Program Files、光盘、网络共享）时退到 %LOCALAPPDATA%\\ClamRepose\\。

只读资源（assets/）不在上面的约定里：冻结后它们在 PyInstaller 的解包目录，见 ``resource_root``。
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass

ENV_SAVE_DIR = "CLAM_SAVE_DIR"
ENV_LOG_DIR = "CLAM_LOG_DIR"
USER_DATA_DIRNAME = "ClamRepose"


def project_root() -> str:
    """项目根目录。打包后（PyInstaller）取可执行文件所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resource_root() -> str:
    """只读资源（assets/）所在的目录：冻结后是 PyInstaller 的解包目录 ``sys._MEIPASS``，否则是项目根。

    单文件包里它是临时目录，单文件夹包里是 exe 旁的 ``_internal``；两种都不等于 exe 所在目录，
    所以读 assets/ 一律走这里，写存档与日志一律走 ``project_root()`` 或下面的回退目录。
    """
    return getattr(sys, "_MEIPASS", None) or project_root()


def user_data_root() -> str:
    """exe 所在目录不可写时的落脚点：%LOCALAPPDATA%\\ClamRepose（没有该环境变量时用用户主目录）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, USER_DATA_DIRNAME)


def _writable(directory: str) -> bool:
    """能不能在 directory 里建文件：真建一个临时文件试。os.access 在 Windows 上只看只读属性，不可靠。"""
    try:
        handle, path = tempfile.mkstemp(prefix=".clam-write-probe-", dir=directory)
    except OSError:
        return False
    try:
        os.close(handle)
    except OSError:
        pass
    try:
        os.remove(path)
    except OSError:
        pass
    return True


def default_write_root(root: str) -> str:
    """缺省往哪写 save/ 与 logs/：开发时就是项目根；冻结后 exe 旁不可写就退到用户目录。"""
    if not getattr(sys, "frozen", False):
        return root
    return root if _writable(root) else user_data_root()


@dataclass(frozen=True)
class RuntimeDirs:
    project_root: str
    save_dir: str
    log_dir: str

    def save_path(self, name: str = "slot0.json") -> str:
        return os.path.join(self.save_dir, name)

    def log_path(self, name: str) -> str:
        return os.path.join(self.log_dir, name)


def resolve_dirs(save_dir: str | None = None, log_dir: str | None = None) -> RuntimeDirs:
    root = project_root()
    base = default_write_root(root)
    save = save_dir or os.environ.get(ENV_SAVE_DIR) or os.path.join(base, "save")
    log = log_dir or os.environ.get(ENV_LOG_DIR) or os.path.join(base, "logs")
    return RuntimeDirs(root, os.path.abspath(save), os.path.abspath(log))
