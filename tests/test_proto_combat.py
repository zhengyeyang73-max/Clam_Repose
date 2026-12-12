"""战斗结算：哨塔射程内自动攻击、士兵自动索敌、敌人打总督府、总督府被毁即结束。"""
import math

import pytest

from src.sim.proto_game import BARRACKS, RAIDER, SOLDIER_SIDE, TOWER, GUARD, ProtoGame

pytestmark = pytest.mark.integration


def _rich(game: ProtoGame) -> None:
    game.res["wood"] = 1000.0
    game.res["ore"] = 1000.0


def test_tower_shoots_enemies_in_range():
    game = ProtoGame(41)
    _rich(game)
    hq = game.hq
    assert game.build(TOWER, hq.x + 1, hq.y - 1)          # 总督府正北侧一格
    tower = game.buildings[-1]
    enemy = game._spawn_enemy(RAIDER, 1, hq.x - 1.5, hq.y + 3.5)   # 离塔 5 格，在射程内
    assert math.hypot(enemy.x - (tower.x + 0.5), enemy.y - (tower.y + 0.5)) <= game.rules.tower_range
    shots = enemy.max_hp / game.rules.tower_dmg          # 几发能打死
    ticks = 0
    while enemy.hp > 0 and ticks < 300:
        game.tick()
        ticks += 1
    assert enemy.hp <= 0 and game.kills == 1
    assert ticks <= shots * game.rules.tower_interval + 4 * game.rules.retarget
    assert hq.hp >= hq.max_hp - 2 * enemy.dmg                # 敌人贴到总督府前就被打死，最多挨一两下


def test_soldiers_auto_engage_and_kill_an_enemy():
    game = ProtoGame(42)
    _rich(game)
    hq = game.hq
    assert game.build(BARRACKS, hq.x + 1, hq.y + 3)       # 总督府正下方：占第 33–34 行，不压到总督府
    for _ in range(game.rules.buildings[BARRACKS].train_ticks + 2):
        game.tick()
    assert len(game.soldiers) == 1
    soldier = game.soldiers[0]
    enemy = game._spawn_enemy(RAIDER, 1, hq.x - 1.5, hq.y + 3.5)
    ticks = 0
    while enemy.hp > 0 and ticks < 900:
        game.tick()
        ticks += 1
    assert enemy.hp <= 0 and game.kills == 1
    assert soldier.hp > 0                                          # 一个士兵打得过一个掠袭者
    for _ in range(600):                                           # 打完归位
        game.tick()
    assert soldier.state == GUARD
    assert math.hypot(soldier.x - soldier.home_x, soldier.y - soldier.home_y) <= 0.4


def test_enemy_marches_to_and_damages_headquarters():
    game = ProtoGame(43)
    hq = game.hq
    enemy = game._spawn_enemy(RAIDER, 1, hq.x - 0.5, hq.y + 1.5)   # 贴着总督府西侧
    for _ in range(13):
        game.tick()
    assert hq.hp == hq.max_hp - 2 * enemy.dmg                      # 第 1、13 tick 各命中一次
    assert enemy.x == hq.x - 0.5                                   # 在射程内就站着打


def test_soldiers_defend_the_headquarters():
    game = ProtoGame(44)
    _rich(game)
    hq = game.hq
    assert game.build(BARRACKS, hq.x + 1, hq.y + 3)       # 总督府正下方：占第 33–34 行，不压到总督府
    for _ in range(game.rules.buildings[BARRACKS].train_ticks * 3):
        game.tick()
    foes = [game._spawn_enemy(RAIDER, 1, hq.x - 0.5 - index * 0.2, hq.y + 1.5 + index * 0.5)
            for index in range(3)]
    ticks = 0
    while game.kills < 3 and ticks < game.rules.first_ticks - 20:     # 在首波到来之前解决战斗
        game.tick()
        ticks += 1
    assert game.kills == 3 and all(foe.hp <= 0 for foe in foes)
    assert hq.hp > hq.max_hp * 0.5                                    # 总督府只掉了些皮


def test_headquarters_destruction_ends_the_game_and_freezes_the_sim():
    game = ProtoGame(45)
    hq = game.hq
    game.kills = 7
    hq.hp = 1
    game._spawn_enemy(RAIDER, 1, hq.x - 0.5, hq.y + 1.5)
    for _ in range(13):
        game.tick()
    assert game.over is True
    assert game.result["wave"] == game.wave and game.result["kills"] == 7
    assert game.result["seconds"] == pytest.approx(game.tick_no / game.rules.tick_hz)
    frozen = game.tick_no
    for _ in range(50):
        game.tick()
    assert game.tick_no == frozen
    assert game.count("hq") == 0 and ("game_over", game.wave, 7) in game.events


def test_events_queue_is_bounded_even_when_nobody_drains_it():
    game = ProtoGame(46)
    for _ in range(6000):
        game.tick()
    assert len(game.events) <= game.rules.events_max
