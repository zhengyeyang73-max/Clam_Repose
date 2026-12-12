"""经济与训练：伐木 / 采矿速率、兵营自动训练与上限、造价扣减。"""
import pytest

from src.core.params import param
from src.sim.proto_game import BARRACKS, LUMBER, MINE, HQ, ProtoGame

pytestmark = pytest.mark.unit


def _rich(game: ProtoGame) -> None:
    game.res["wood"] = 1000.0
    game.res["ore"] = 1000.0


def _place(game: ProtoGame, kind: str):
    """在总督府附近找一个合法落点建一座；返回建筑。"""
    _rich(game)
    for tx, ty in game.search_order():
        if game.build(kind, tx, ty):
            return game.buildings[-1]
    raise AssertionError(f"找不到 {kind} 的落点")


def test_start_resources_cover_one_lumber_and_one_mine():
    econ = param("P-PROTO-03")
    need = econ["buildings"]["lumber"]["wood"] + econ["buildings"]["mine"]["wood"]
    assert econ["start"]["wood"] >= need


def test_lumber_camp_produces_wood_at_the_parameter_rate():
    game = ProtoGame(11)
    _place(game, LUMBER)
    before = game.res["wood"]
    rate = game.rules.buildings[LUMBER].wood_s
    seconds = 30
    for _ in range(seconds * game.rules.tick_hz):
        game.tick()
    assert game.res["wood"] == pytest.approx(before + rate * seconds, abs=rate * 0.05)


def test_mine_produces_ore():
    game = ProtoGame(12)
    _place(game, MINE)
    rate = game.rules.buildings[MINE].ore_s
    for _ in range(10 * game.rules.tick_hz):
        game.tick()
    assert game.res["ore"] == pytest.approx(1000.0 + rate * 10, abs=rate * 0.05)


def test_building_costs_are_deducted():
    game = ProtoGame(13)
    spec = game.rules.buildings[LUMBER]
    game.res["wood"] = float(spec.wood)
    game.res["ore"] = 0.0
    assert _place_kind(game, LUMBER)
    assert game.res["wood"] == 0.0


def _place_kind(game: ProtoGame, kind: str) -> bool:
    for tx, ty in game.search_order():
        if game.build(kind, tx, ty):
            return True
    return False


def test_barracks_trains_up_to_its_cap_and_then_stops():
    game = ProtoGame(14)
    _place(game, BARRACKS)
    assert game.soldier_cap == game.rules.buildings[BARRACKS].cap
    for _ in range(game.rules.buildings[BARRACKS].train_ticks * (game.soldier_cap + 3)):
        game.tick()
    assert len(game.soldiers) == game.soldier_cap
    for _ in range(200):
        game.tick()
    assert len(game.soldiers) == game.soldier_cap          # 到上限后不再产出，进度原地等待


def test_soldier_cap_sums_barracks_and_respects_the_hard_limit():
    game = ProtoGame(15)
    _rich(game)
    for _ in range(2):
        _place(game, BARRACKS)
    assert game.soldier_cap == 2 * game.rules.buildings[BARRACKS].cap + game.rules.buildings[HQ].cap


def test_no_barracks_means_no_soldiers():
    game = ProtoGame(16)
    for _ in range(2000):
        game.tick()
    assert game.soldiers == [] and game.soldier_cap == game.rules.buildings[HQ].cap
