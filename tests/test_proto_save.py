"""存档：导出 / 还原逐位一致、后续推进一致、损坏与版本不符不崩溃、历史最佳纪录。"""
import json
import os

import pytest

from src.sim.proto_bot import BuilderBot
from src.sim.proto_game import ProtoGame
from src.sim.proto_store import CORRUPT_NAME, LOAD_CORRUPT, LOAD_MISSING, LOAD_VERSION, RECORD_NAME, ProtoStore

pytestmark = pytest.mark.integration


def _played(seed: int = 51, ticks: int = 3000) -> ProtoGame:
    game = ProtoGame(seed)
    bot = BuilderBot()
    for _ in range(ticks):
        bot.act(game)
        game.tick()
    return game


def test_export_round_trip_restores_identical_state_and_identical_future():
    game = _played()
    payload = json.loads(json.dumps(game.export()))        # 走一遍真实的 JSON 文本
    restored = ProtoGame.from_save(payload)
    assert restored.state_hash() == game.state_hash()
    assert restored.rng.export() == game.rng.export()      # 随机源状态（计数器）随存档走
    assert len(restored.enemies) == len(game.enemies) and len(restored.buildings) == len(game.buildings)
    for _ in range(1500):
        game.tick()
        restored.tick()
    assert restored.state_hash() == game.state_hash()


def test_store_save_and_load(store: ProtoStore):
    game = _played(52, 800)
    assert store.load() == (None, LOAD_MISSING)
    store.save(game)
    assert store.has_save()
    loaded, status = store.load()
    assert status == "" and loaded is not None
    assert loaded.state_hash() == game.state_hash()


def test_store_reports_corruption_and_keeps_a_backup_of_the_bad_file(store: ProtoStore):
    store.save(_played(53, 400))
    with open(store.file.path, "w", encoding="utf-8") as handle:
        handle.write("{ this is not json")
    with open(store.file.backup_path, "w", encoding="utf-8") as handle:
        handle.write("backup is broken too")
    loaded, status = store.load()
    assert loaded is None and status == LOAD_CORRUPT
    assert os.path.exists(os.path.join(store.dirs.save_dir, CORRUPT_NAME))


def test_store_falls_back_to_the_backup_when_the_main_file_is_broken(store: ProtoStore):
    first = _played(54, 400)
    store.save(first)
    second = _played(54, 1200)
    store.save(second)                                     # 主档 = 第二次，.bak = 第一次
    with open(store.file.path, "w", encoding="utf-8") as handle:
        handle.write("broken")
    loaded, status = store.load()
    assert status == "" and loaded.state_hash() == first.state_hash()


def test_store_reports_version_mismatch(store: ProtoStore):
    os.makedirs(store.dirs.save_dir, exist_ok=True)
    with open(store.file.path, "w", encoding="utf-8") as handle:
        json.dump({"magic": "CLAMREPOSE", "version": 99, "sha256": "x", "payload": {}}, handle)
    loaded, status = store.load()
    assert loaded is None and status == LOAD_VERSION


def test_semantically_broken_save_is_rejected(store: ProtoStore):
    game = _played(55, 400)
    payload = game.export()
    payload["tick"] = -5                                   # 文件级校验能过，内容不合理
    store.file.save(payload)
    loaded, status = store.load()
    assert loaded is None and status == LOAD_CORRUPT


def test_restore_rejects_bad_payloads_without_leaving_half_a_state():
    game = _played(56, 400)
    before = game.state_hash()

    def break_hp(data):
        data["buildings"][0]["hp"] = 0

    def break_enemy(data):
        data["enemies"] = "not a list"

    def break_rng(data):
        data["rng"] = None

    def break_mapgen(data):
        data["mapgen"] = 999

    def break_seed(data):
        data["seed"] = data["seed"] + 1

    for mutate in (break_hp, break_enemy, break_rng, break_mapgen, break_seed):
        payload = game.export()
        mutate(payload)
        with pytest.raises(ValueError):
            game.restore(payload)
        assert game.state_hash() == before                 # 没有留下半成品
    for junk in ("junk", [], 42, None):
        with pytest.raises(ValueError):
            ProtoGame.from_save(junk)


def test_clear_and_best_record(store: ProtoStore):
    store.save(_played(57, 200))
    store.clear()
    assert not store.has_save() and store.load() == (None, LOAD_MISSING)
    assert store.best() == {"wave": 0, "kills": 0, "seconds": 0.0}
    assert store.update_best({"wave": 3, "kills": 10, "seconds": 12.5}) is True
    assert store.best() == {"wave": 3, "kills": 10, "seconds": 12.5}
    assert store.update_best({"wave": 2, "kills": 99, "seconds": 99.0}) is False     # 波数更低
    assert store.update_best({"wave": 3, "kills": 9, "seconds": 99.0}) is False      # 同波数击杀更少
    assert store.update_best({"wave": 3, "kills": 11, "seconds": 1.0}) is True       # 同波数击杀更多
    assert store.best()["kills"] == 11
    with open(os.path.join(store.dirs.save_dir, RECORD_NAME), "w", encoding="utf-8") as handle:
        handle.write("[1, 2")
    assert store.best() == {"wave": 0, "kills": 0, "seconds": 0.0}                   # 纪录坏了也不崩
