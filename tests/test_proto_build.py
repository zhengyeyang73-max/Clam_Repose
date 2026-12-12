"""放置规则：任意选址，但不可与阻挡地形、建筑、单位重叠；资源不足不可放且有提示。"""
import dataclasses

import pytest

from src.sim.proto_game import HQ, LUMBER, MINE, BARRACKS, TOWER, BUILD_ORDER, SOLDIER, ProtoGame
from src.core.params import param

pytestmark = pytest.mark.unit


@pytest.fixture
def game() -> ProtoGame:
    game = ProtoGame(21)
    game.res["wood"] = 5000.0
    game.res["ore"] = 5000.0
    return game


def test_build_order_matches_digits_1_to_4():
    assert BUILD_ORDER == tuple(param("P-PROTO-03")["build_order"]) == (LUMBER, MINE, BARRACKS, TOWER)


def test_valid_spot_is_accepted(game):
    spot = next((tx, ty) for tx, ty in game.search_order(4) if game.can_build(LUMBER, tx, ty)[0])
    assert game.build(LUMBER, *spot)
    assert game.count(LUMBER) == 1


def test_cannot_overlap_headquarters(game):
    ok, why = game.can_build(TOWER, game.hq.x + 1, game.hq.y + 1)
    assert not ok and why == "blocked"


def test_cannot_overlap_another_building(game):
    spot = next((tx, ty) for tx, ty in game.search_order(4) if game.can_build(BARRACKS, tx, ty)[0])
    assert game.build(BARRACKS, *spot)
    ok, why = game.can_build(LUMBER, *spot)                 # 同一格再放一座 2×2
    assert not ok and why == "blocked"


def test_cannot_build_on_blocked_terrain(game):
    blocked = next((x, y) for y in range(game.cells) for x in range(game.cells)
                   if not game.map.passable(x, y))
    ok, why = game.can_build(TOWER, *blocked)
    assert not ok and why == "blocked"


def test_cannot_build_outside_the_map(game):
    last = game.cells - 1
    assert game.can_build(TOWER, last + 5, 3)[1] == "blocked"
    assert game.can_build(LUMBER, -3, -3)[1] == "blocked"


def test_cannot_build_on_a_unit(game):
    spot = next((tx, ty) for tx, ty in game.search_order(4) if game.can_build(TOWER, tx, ty)[0])
    game._spawn_soldier(spot[0] + 0.5, spot[1] + 0.5)       # 一个士兵正站在这里
    game.tick()
    ok, why = game.can_build(TOWER, *spot)
    assert not ok and why == "blocked"
    assert why != "no_res"


def test_insufficient_resources_are_refused_with_a_notice(game):
    game.res["wood"] = 0.0
    game.res["ore"] = 0.0
    spot = next((tx, ty) for tx, ty in game.search_order(4) if game.can_build(TOWER, tx, ty)[1] == "no_res")
    before = (len(game.buildings), game.res["wood"], game.res["ore"])
    assert not game.build(TOWER, *spot)
    assert game.notice == "no_res" and game.notice_ticks > 0
    assert (len(game.buildings), game.res["wood"], game.res["ore"]) == before   # 状态不变


def test_footprint_anchor_rule(game):
    spec = game.rules.buildings[LUMBER]
    assert game.anchor(LUMBER, 10, 20) == (10 - (spec.w - 1) // 2, 20 - (spec.h - 1) // 2)
    assert game.anchor(TOWER, 10, 20) == (10, 20)


def test_building_limit_is_enforced():
    rules = dataclasses.replace(ProtoGame(1).rules, buildings_max=3)   # 含总督府：最多再放 2 座
    game = ProtoGame(22, rules=rules)
    game.res["wood"] = 5000.0
    game.res["ore"] = 5000.0
    spots = [s for s in game.search_order(4) if game.can_build(TOWER, *s)[0]]
    assert len(spots) >= 2
    assert game.build(TOWER, *spots[0]) and game.build(TOWER, *spots[1])
    room = [s for s in game.search_order(6) if game.can_build(TOWER, *s)[1] == "limit"]
    assert room                                                # 明明还有空位，但数量到顶了
    assert not game.build(TOWER, *room[0])
    assert game.count(TOWER) == 2 and game.notice == "limit"


def test_hq_is_not_buildable(game):
    assert game.can_build(HQ, 10, 10) == (False, "unknown")
    assert game.can_build("nonsense", 10, 10) == (False, "unknown")


def test_placed_building_blocks_movement_cells(game):
    spot = next((tx, ty) for tx, ty in game.search_order(4) if game.can_build(BARRACKS, tx, ty)[0])
    ax, ay = game.anchor(BARRACKS, *spot)
    game.build(BARRACKS, *spot)
    n = game.cells
    for y in range(ay, ay + 2):
        for x in range(ax, ax + 2):
            assert game.solid[y * n + x] == 1
            assert game.bld[y * n + x] == game.buildings[-1].id
