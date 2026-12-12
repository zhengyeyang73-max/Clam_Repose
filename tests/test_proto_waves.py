"""波次：数量与强度递增、精英波、蛮兵出场、从边缘刷出、实体上限、波次收尾。"""
import dataclasses

import pytest

from src.core.params import param
from src.sim.proto_game import BRUTE, ELITE, RAIDER, ProtoGame

pytestmark = pytest.mark.unit


def test_first_wave_timing_and_interval():
    wave = param("P-PROTO-05")
    assert 60 <= wave["first_s"] <= 90                  # 首波约 60–90 秒
    assert wave["interval_s"] > 0
    assert wave["count_per_wave"] > 0 and wave["hp_growth"] > 0


def test_wave_size_grows_then_caps_then_grows_again():
    game = ProtoGame(1)
    sizes = [len(game.wave_plan(n)[0]) for n in range(1, 31)]
    assert sizes == sorted(sizes)
    assert sizes[0] == game.rules.count_base
    assert sizes[-1] == game.rules.count_cap
    assert len(game.wave_plan(33)[0]) == game.rules.count_cap + 1     # 第 30 波后每 3 波再加 1
    with pytest.raises(ValueError):
        game.wave_plan(0)


def test_elites_every_ten_waves():
    game = ProtoGame(2)
    assert ELITE not in game.wave_plan(9)[0] and game.wave_plan(9)[1] is False
    assert game.wave_plan(10)[0].count(ELITE) == 1 and game.wave_plan(10)[1] is True
    assert game.wave_plan(20)[0].count(ELITE) == 2
    assert game.wave_plan(10)[0][-1] == ELITE                        # 精英压轴


def test_brutes_appear_from_their_wave_and_are_spread_out():
    game = ProtoGame(3)
    first = game.rules.brute_from_wave
    assert BRUTE not in game.wave_plan(first - 1)[0]
    plan = game.wave_plan(max(first, 8))[0]
    assert BRUTE in plan and plan[0] == RAIDER


def test_strength_grows_with_wave_number():
    game = ProtoGame(4)
    first, fifth = game.wave_scaling(1), game.wave_scaling(5)
    assert fifth[0] > first[0] and fifth[1] > first[1]
    assert game.wave_scaling(10)[0] >= game.wave_scaling(9)[0] + game.rules.hp_growth   # 精英波额外加成


def test_enemies_spawn_on_the_map_border():
    game = ProtoGame(31)
    n = game.cells
    while not game.enemies and game.tick_no < game.rules.first_ticks + 400:
        game.tick()
    assert game.wave == 1 and game.enemies
    for unit in game.enemies:
        assert int(unit.x) in (0, n - 1) or int(unit.y) in (0, n - 1)
        assert unit.side == 1 and unit.wave == 1


def test_enemy_count_never_exceeds_the_cap():
    rules = dataclasses.replace(ProtoGame(1).rules, enemies_max=5)
    game = ProtoGame(33, rules=rules)
    while (not game.over and game.tick_no < game.rules.first_ticks + 3 * game.rules.interval_ticks):
        game.tick()
    assert len(game.enemies) <= 5 and game.peak["enemies"] <= 5
    assert len(game.pending) > 0                         # 放不下的排队，等有空位再刷


def test_wave_ends_only_once_all_its_enemies_are_dead():
    game = ProtoGame(34)
    total = len(game.wave_plan(1)[0])
    while len(game.enemies) < total and game.tick_no < 4000:
        game.tick()
    assert game.wave_total[1] == total and game.wave_left[1] == total
    for unit in game.enemies:
        unit.hp = 0
    game.drain_events()
    game.tick()
    assert 1 not in game.wave_left and 1 not in game.wave_total
    assert ("wave_end", 1) in game.events
    assert game.kills == total


def test_waves_keep_coming_on_schedule_even_if_not_cleared():
    game = ProtoGame(35)
    while game.wave < 3 and game.tick_no < 100000:
        game.tick()
    assert game.wave == 3
    assert game.tick_no >= game.rules.first_ticks + 2 * game.rules.interval_ticks
