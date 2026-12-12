"""冻结就绪（PyInstaller）：资源根在冻结 / 非冻结下怎么解析、exe 旁不可写时存档与日志去哪、
无控制台时标准流为 None 的防护、运行期不导入只给开发用的包（pgzero / pytest / tools）。"""
import json
import os
import pathlib
import subprocess
import sys
import traceback

import pytest

from src import bootstrap
from src.core import paths

pytestmark = pytest.mark.unit
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _frozen(monkeypatch, tmp_path):
    """把当前进程伪装成冻结后的 exe（单文件夹包：exe 旁一个 _internal）：返回 (exe 目录, 解包目录)。"""
    app_dir = tmp_path / "ClamRepose"
    bundle = app_dir / "_internal"
    app_dir.mkdir()
    bundle.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app_dir / "ClamRepose.exe"))
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    for name in (paths.ENV_SAVE_DIR, paths.ENV_LOG_DIR):
        monkeypatch.delenv(name, raising=False)
    return app_dir, bundle


# ---- 资源根 ----
def test_resource_root_is_the_project_root_while_developing():
    assert paths.resource_root() == paths.project_root()


def test_resource_root_follows_the_bundle_dir_once_frozen(monkeypatch, tmp_path):
    app_dir, bundle = _frozen(monkeypatch, tmp_path)
    assert paths.resource_root() == str(bundle)                 # assets/ 在解包目录里
    assert paths.project_root() == str(app_dir)                 # 写文件仍以 exe 所在目录为准
    assert paths.resource_root() != paths.project_root()


# ---- 存档与日志 ----
def test_developing_dirs_stay_in_the_project_and_never_probe_the_disk(monkeypatch):
    def forbidden(directory):
        raise AssertionError("非冻结时不该试探可写性：" + directory)

    monkeypatch.setattr(paths, "_writable", forbidden)
    dirs = paths.resolve_dirs()
    assert dirs.save_dir == os.path.join(paths.project_root(), "save")
    assert dirs.log_dir == os.path.join(paths.project_root(), "logs")


def test_frozen_dirs_default_to_save_and_logs_beside_the_exe(monkeypatch, tmp_path):
    app_dir, _ = _frozen(monkeypatch, tmp_path)
    dirs = paths.resolve_dirs()
    assert dirs.save_dir == str(app_dir / "save") and dirs.log_dir == str(app_dir / "logs")
    assert os.listdir(app_dir) == ["_internal"]                 # 试写用的临时文件已清掉，目录也没有被顺手建出来


def test_frozen_dirs_fall_back_to_local_app_data_when_the_exe_dir_is_read_only(monkeypatch, tmp_path):
    app_dir, _ = _frozen(monkeypatch, tmp_path)
    monkeypatch.setattr(paths, "_writable", lambda directory: False)
    dirs = paths.resolve_dirs()
    base = str(tmp_path / "LocalAppData" / paths.USER_DATA_DIRNAME)
    assert dirs.save_dir == os.path.join(base, "save") and dirs.log_dir == os.path.join(base, "logs")
    assert dirs.project_root == str(app_dir)
    assert not os.path.exists(tmp_path / "LocalAppData")         # 只算路径，不在这里建目录


def test_command_line_and_environment_dirs_win_over_both_defaults(monkeypatch, tmp_path):
    _frozen(monkeypatch, tmp_path)
    monkeypatch.setattr(paths, "_writable", lambda directory: False)
    monkeypatch.setenv(paths.ENV_LOG_DIR, str(tmp_path / "env-logs"))
    dirs = paths.resolve_dirs(str(tmp_path / "my-save"))
    assert dirs.save_dir == str(tmp_path / "my-save") and dirs.log_dir == str(tmp_path / "env-logs")


def test_user_data_root_needs_no_local_app_data(monkeypatch, tmp_path):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    assert paths.user_data_root() == str(tmp_path / "home" / "ClamRepose")


def test_write_probe_really_probes_and_leaves_nothing_behind(tmp_path):
    assert paths._writable(str(tmp_path)) is True
    assert os.listdir(tmp_path) == []
    assert paths._writable(str(tmp_path / "no-such-dir")) is False
    (tmp_path / "file").write_bytes(b"")
    assert paths._writable(str(tmp_path / "file")) is False    # 上级是个文件：建不了临时文件


# ---- 无控制台（--windowed）下标准流为 None ----
def test_missing_standard_streams_are_pointed_at_devnull(monkeypatch):
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, None)
    bootstrap._ensure_standard_streams()
    assert sys.stdout is not None and sys.stderr is not None and sys.stdin is not None
    print("没有控制台时的输出")
    traceback.print_exc()                                       # 回溯打印不能再添乱
    sys.stderr.write("错误输出\n")
    opened = (sys.stdin, sys.stdout, sys.stderr)
    bootstrap._ensure_standard_streams()                        # 再调一次不会重复打开
    assert (sys.stdin, sys.stdout, sys.stderr) == opened
    monkeypatch.undo()
    for stream in opened:
        stream.close()


@pytest.mark.smoke
@pytest.mark.parametrize("crashes", [False, True])
def test_windowed_build_without_a_console_still_reports_crashes(tmp_path, child_env, crashes):
    """标准流是 None 时：正常运行以 0 退出；未捕获异常照样写 crashlog 并以非零码退出。"""
    script = (
        "import sys\n"
        "real_out = sys.stdout\n"
        "sys.stdin = sys.stdout = sys.stderr = None            # 模拟 PyInstaller --windowed\n"
        "from src import bootstrap\n"
        "import src.sim.proto_headless as headless\n"
        "if sys.argv[4] == 'crash':\n"
        "    def boom(*args, **kwargs):\n"
        "        raise RuntimeError('simulated crash')\n"
        "    headless.run_headless = boom\n"
        "code = bootstrap.main(['--headless', '--minutes', '1', '--seed', '5',\n"
        "                       '--save-dir', sys.argv[2], '--log-dir', sys.argv[3]])\n"
        "sys.stdout = real_out\n"
        "print(code)\n"
    )
    log_dir = tmp_path / "logs"
    proc = subprocess.run(
        [sys.executable, "-c", script, "x", str(tmp_path / "save"), str(log_dir), "crash" if crashes else "ok"],
        capture_output=True, text=True, encoding="utf-8", env=child_env, cwd=str(ROOT), timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert proc.stdout.strip() == ("1" if crashes else "0")
    if crashes:
        logs = [name for name in os.listdir(log_dir) if name.startswith("crash-") and name.endswith(".log")]
        assert len(logs) == 1
        assert "RuntimeError: simulated crash" in (log_dir / logs[0]).read_text(encoding="utf-8")
    else:
        assert not log_dir.exists()                             # 正常运行不写崩溃日志


# ---- 运行期只带发行需要的模块 ----
@pytest.mark.smoke
@pytest.mark.parametrize("mode", ["headless", "shots"])
def test_runtime_never_imports_development_only_packages(tmp_path, child_env, mode):
    """运行期不 import pgzero（它只是 pygame-ce 的安装来源）、pytest、tools；无头模式连 pygame 都不 import。"""
    script = (
        "import json, runpy, sys\n"
        "blocked = set(sys.argv[1].split(','))\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.partition('.')[0] in blocked:\n"
        "            raise ImportError('运行期不该导入 ' + name)\n"
        "        return None\n"
        "sys.meta_path.insert(0, Block())\n"
        "main, sys.argv = sys.argv[2], sys.argv[2:]\n"
        "code = None\n"
        "try:\n"
        "    runpy.run_path(main, run_name='__main__')\n"
        "except SystemExit as exc:\n"
        "    code = exc.code\n"
        "leaked = sorted(name for name in sys.modules if name.partition('.')[0] in blocked)\n"
        "print(json.dumps({'code': code, 'leaked': leaked}))\n"
    )
    blocked = "pgzero,pytest,tools" + (",pygame" if mode == "headless" else "")
    argv = (["--headless", "--minutes", "1", "--seed", "5"] if mode == "headless"
            else ["--shots", str(tmp_path / "evidence"), "--restarts", "0"])
    proc = subprocess.run(
        [sys.executable, "-c", script, blocked, str(ROOT / "main.py"), *argv,
         "--save-dir", str(tmp_path / "save"), "--log-dir", str(tmp_path / "logs")],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=300,
        env={**child_env, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
             "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"code": 0, "leaked": []}
