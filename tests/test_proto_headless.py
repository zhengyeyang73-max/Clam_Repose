"""无头冒烟：机器人守过 10 波、同种子两次运行逐位一致、两种极简打法守得住前 5 波、CLI 不导入 pygame。"""
import json
import pathlib
import subprocess
import sys

import pytest

from src.core.params import param
from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import BARRACKS, MINE, TOWER, ProtoGame
from src.sim.proto_headless import run_headless

pytestmark = pytest.mark.smoke
ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_same_seed_twice_gives_the_same_state_hash():
    first = run_headless(9001, minutes=5)
    second = run_headless(9001, minutes=5)
    assert first["state_hash"] == second["state_hash"]
    assert first["wave"] == second["wave"] >= 4
    assert first["ticks_per_second"] > 2000                 # 无头远快于实时（20 tick / 秒）


def test_bot_survives_ten_waves_and_respects_entity_caps():
    limits = param("P-PROTO-06")
    summary = run_headless(9002, minutes=9)
    assert summary["status"] == "alive" and summary["wave"] >= 10
    assert summary["peak"]["enemies"] <= limits["enemies_max"]
    assert summary["peak"]["soldiers"] <= limits["soldiers_max"]
    assert summary["peak"]["buildings"] <= limits["buildings_max"]
    assert summary["kills"] > 0 and summary["memory_peak_mb"] is not None


def test_unattended_headquarters_fall_within_the_first_five_waves():
    summary = run_headless(9003, minutes=10, bot=False)
    assert summary["status"] == "defeat" and summary["kills"] == 0
    assert 1 <= summary["wave"] <= 5                        # 什么都不建：撑不过前 5 波
    assert summary["result"]["wave"] == summary["wave"]


@pytest.mark.parametrize("label,plan,caps", [
    ("tower", (MINE, TOWER), {MINE: 1, TOWER: 1}),            # 1 座矿场 + 1 座哨塔
    ("soldiers", (MINE, BARRACKS), {MINE: 1, BARRACKS: 1}),   # 1 座矿场 + 1 座兵营（上限 4 名士兵）
])
@pytest.mark.parametrize("seed", (11, 22, 33))
def test_one_tower_or_a_few_soldiers_hold_the_first_five_waves(label, plan, caps, seed):
    game = ProtoGame(seed)
    bot = BuilderBot(plan=plan, caps=caps)
    sixth = game.rules.first_ticks + 5 * game.rules.interval_ticks
    while not game.over and game.tick_no < sixth:
        bot.act(game)
        game.tick()
    assert not game.over                                     # 第 6 波开始时总督府还在


def test_headless_cli_does_not_import_pygame(tmp_path, child_env):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--headless", "--minutes", "9", "--seed", "4242",
         "--save-dir", str(tmp_path / "save"), "--log-dir", str(tmp_path / "logs")],
        capture_output=True, text=True, encoding="utf-8", env=child_env, cwd=str(ROOT), timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    summary = json.loads(proc.stdout)
    assert summary["pygame_imported"] is False
    assert summary["wave"] >= 10 and summary["status"] == "alive"


def test_cli_rejects_bad_arguments(child_env):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--headless", "--minutes", "0"],
        capture_output=True, text=True, encoding="utf-8", env=child_env, cwd=str(ROOT), timeout=60)
    assert proc.returncode == 2                              # argparse 的用法错误
