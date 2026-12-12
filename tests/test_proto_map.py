"""地图：同种子必得同地图、中央空地、地物比例稳定、出生点可达、距离场。"""
import pytest

from src.sim.proto_map import (DIRT, FOREST, GRASS, HQ_SIZE, ORE, ROCK, WATER, GridMap,  # noqa: F401
                               flow_field)

pytestmark = pytest.mark.unit

SEEDS = (1, 2, 3, 777, 20261212)


def _band(value: float, lo: float, hi: float) -> bool:
    return lo <= value <= hi


def test_same_seed_gives_same_map():
    first = GridMap(12345)
    second = GridMap(12345)
    assert first.tiles == second.tiles
    assert first.signature == second.signature
    assert first.spawn_cells == second.spawn_cells
    assert GridMap(12346).tiles != first.tiles


@pytest.mark.parametrize("seed", SEEDS)
def test_central_clearing_is_open(seed):
    world = GridMap(seed)
    n = world.cells
    assert world.hq_x == (n - HQ_SIZE) // 2
    for y in range(world.hq_y - 2, world.hq_y + HQ_SIZE + 2):      # 7×7
        for x in range(world.hq_x - 2, world.hq_x + HQ_SIZE + 2):
            assert world.tile(x, y) == GRASS
            assert world.passable(x, y)


@pytest.mark.parametrize("seed", SEEDS)
def test_terrain_proportions_are_stable(seed):
    counts = GridMap(seed).terrain_counts()
    total = float(sum(counts.values()))
    share = {name: value / total for name, value in counts.items()}
    assert _band(share["water"], 0.03, 0.10), counts
    assert _band(share["rock"], 0.05, 0.13), counts
    assert _band(share["ore"], 0.015, 0.06), counts
    assert _band(share["forest"], 0.12, 0.30), counts
    assert _band(share["grass"], 0.35, 0.75), counts
    assert share["grass"] + share["dirt"] > 0.45            # 通行地面足够展开


def test_blocked_terrain_is_not_passable():
    world = GridMap(3)
    seen = set()
    for y in range(world.cells):
        for x in range(world.cells):
            kind = world.tile(x, y)
            seen.add(kind)
            assert world.passable(x, y) == (kind in (GRASS, DIRT))
    assert seen == {GRASS, DIRT, FOREST, ROCK, WATER, ORE}    # 六种地形都出现


@pytest.mark.parametrize("seed", SEEDS)
def test_spawn_cells_are_on_border_and_reachable(seed):
    world = GridMap(seed)
    last = world.cells - 1
    assert len(world.spawn_cells) >= 8
    for x, y in world.spawn_cells:
        assert x == 0 or y == 0 or x == last or y == last
        assert world.passable(x, y)
    assert len(set(world.spawn_cells)) == len(world.spawn_cells)


def test_distance_field_reaches_headquarters_from_every_spawn():
    from src.sim.proto_game import HQ, ProtoGame
    game = ProtoGame(4321)
    n = game.cells
    for x, y in game.map.spawn_cells:
        assert game.flow[y * n + x] >= 0


def test_map_size_is_adjustable():
    for cells in (48, 64, 96):
        world = GridMap(9, cells=cells)
        assert world.cells == cells
        assert len(world.tiles) == cells * cells
    with pytest.raises(ValueError):
        GridMap(9, cells=8)


def test_flow_field_counts_steps_and_respects_walls():
    cells = 7
    solid = [0] * (cells * cells)
    dist = flow_field(solid, cells, [(3, 3)])
    assert dist[3 * cells + 3] == 0
    assert dist[3 * cells + 4] == 1
    assert dist[4 * cells + 4] == 1          # 斜向一步
    assert dist[0] == 3                      # 角落：三步斜线
    # 一堵横墙把上下隔开，只留一个豁口
    for x in range(cells):
        if x != 5:
            solid[3 * cells + x] = 1
    dist = flow_field(solid, cells, [(3, 0)])
    assert dist[3 * cells + 5] == 3           # (0)→(1,0)… 绕到豁口
    assert dist[6 * cells + 3] == dist[3 * cells + 5] + 3
    solid[3 * cells + 5] = 1                  # 墙合拢：下面全部不可达
    dist = flow_field(solid, cells, [(3, 0)])
    assert dist[6 * cells + 3] == -1


def test_flow_field_does_not_cut_corners():
    cells = 5
    solid = [0] * (cells * cells)
    solid[2 * cells + 2] = 1                  # 只封住中心格
    dist = flow_field(solid, cells, [(1, 1)])
    assert dist[3 * cells + 3] == 4           # 只能绕开中心格：4 步；若允许从角上斜穿会是 3 步
