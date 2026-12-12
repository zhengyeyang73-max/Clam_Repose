"""证据脚本 ``main.py --shots`` 的真实窗口版本（无窗口版本见 test_proto_render.py 的 dummy 驱动用例）。

这两条都需要真实显示器，标了 ``window``，手动执行：

    .venv\\Scripts\\python.exe -m pytest -q -m window tests/test_window_shots.py
"""
import json
import os
import pathlib
import subprocess
import sys

pytestmark = __import__("pytest").mark.window
ROOT = pathlib.Path(__file__).resolve().parents[1]
SHOT_NAMES = ["00-title.png", "01-start.png", "02-built.png", "03-combat.png", "04-gameover.png",
              "06-pause.png", "07-pause-menu.png", "08-flash-duty.png"]


def _check(summary, restarts):
    assert sorted(os.path.basename(path) for path in summary["shots"]) == sorted(SHOT_NAMES)
    assert "05-fullscreen.png" not in summary["shots"]                    # 默认不切全屏
    assert summary["window"]["fullscreen"] is False
    assert summary["fullscreen"] == {"skipped": "需要 --shots-fullscreen"}
    for path in summary["shots"]:
        assert os.path.getsize(path) > 2000
    assert summary["result"]["wave"] >= 1 and summary["result"]["kills"] > 0
    combat = summary["combat"]
    assert combat["visible_enemies"] >= 3 and combat["floaters"] >= 2 and combat["shots"] >= 1
    assert sum(summary["flash_duty"]["hq_white_in_sampled_frame"]) <= 1     # 持续挨打也最多一帧是白的
    assert summary["flash_duty"]["hq_hits_taken"] > 0
    assert summary["font_chain"] == ["assets/fonts/fusion-pixel-12px-proportional-zh_hans.ttf"]
    samples = summary["restarts"]
    assert len(samples) == restarts and all(sample["proto_games_alive"] == 1 for sample in samples)
    private = [sample["private_mb"] for sample in samples]
    assert max(private) - min(private) < 32
    assert len({sample["handles"] for sample in samples}) <= 2


def test_shots_script_produces_all_screenshots_and_survives_restarts(tmp_path):
    out = tmp_path / "evidence"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--shots", str(out), "--restarts", "5",
         "--save-dir", str(tmp_path / "save"), "--log-dir", str(tmp_path / "logs")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT), timeout=300)
    assert proc.returncode == 0, (proc.stderr or "")[-2000:]
    summary = json.loads(proc.stdout[proc.stdout.index("{"):])
    _check(summary, 5)
    assert summary["window"]["scale"] >= 2 and not summary["window"]["dpi_stretched"]


def test_shots_script_takes_a_fullscreen_shot_only_when_asked(tmp_path):
    out = tmp_path / "evidence"
    common = [sys.executable, str(ROOT / "main.py"), "--shots", str(out), "--restarts", "1",
              "--save-dir", str(tmp_path / "save"), "--log-dir", str(tmp_path / "logs")]
    proc = subprocess.run(common + ["--shots-fullscreen"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=str(ROOT), timeout=300)
    assert proc.returncode == 0, (proc.stderr or "")[-2000:]
    summary = json.loads(proc.stdout[proc.stdout.index("{"):])
    names = [os.path.basename(path) for path in summary["shots"]]
    assert "05-fullscreen.png" in names and summary["fullscreen"]["supported"]
    assert sorted(names) == sorted(SHOT_NAMES + ["05-fullscreen.png"])
