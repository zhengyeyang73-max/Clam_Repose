"""背景音乐（P-PROTO-08）：没有音频设备 / 没有曲目时不抛异常、M 键开关生效、只在交互模式启用、
取证脚本不初始化 mixer。失败路径用替身 mixer 覆盖；另有一条在 dummy 音频驱动下走真实的 pygame.mixer。"""
import json
import math
import os
import pathlib
import struct
import subprocess
import sys
import wave

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pytest  # noqa: E402

from src.bootstrap import parse_args  # noqa: E402
from src.platform.proto_audio import (STATE_OFF, STATE_ON, STATE_UNAVAILABLE, Music, find_track,  # noqa: E402
                                      music_allowed)

pytestmark = pytest.mark.unit
ROOT = pathlib.Path(__file__).resolve().parents[1]


class FakeMixer:
    """pygame.mixer 的替身（自己兼作 mixer.music）：记录调用；列在 fail 里的步骤抛错。"""

    def __init__(self, *fail: str) -> None:
        self.calls: list[tuple] = []
        self.fail = set(fail)
        self.initialized = False
        self.music = self                          # Music 里既调 mixer.init() 也调 mixer.music.play()

    def _step(self, name: str, *values) -> None:
        self.calls.append((name, *values))
        if name in self.fail:
            raise RuntimeError(name + " failed")

    def get_init(self):
        return (44100, -16, 2) if self.initialized else None

    def init(self) -> None:
        self._step("init")
        self.initialized = True

    def quit(self) -> None:
        self._step("quit")
        self.initialized = False

    def load(self, path) -> None:
        self._step("load", path)

    def set_volume(self, value) -> None:
        self._step("volume", value)

    def play(self, loops=None) -> None:
        self._step("play", loops)

    def pause(self) -> None:
        self._step("pause")

    def unpause(self) -> None:
        self._step("unpause")

    def stop(self) -> None:
        self._step("stop")


def _names(mixer: FakeMixer) -> list[str]:
    return [call[0] for call in mixer.calls]


def _assets(tmp_path, *names: str) -> str:
    """建 assets/audio/ 并放上指定名字的空文件（替身 mixer 不读内容），返回 assets 目录。"""
    audio = tmp_path / "assets" / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    for name in names:
        (audio / name).write_bytes(b"")
    return str(tmp_path / "assets")


def _write_wav(path, seconds: float = 0.2) -> None:
    """一段 220 Hz 的正弦波：给真实 mixer 读。"""
    rate = 22050
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = (int(6000 * math.sin(2 * math.pi * 220 * index / rate)) for index in range(int(rate * seconds)))
        handle.writeframes(b"".join(struct.pack("<h", value) for value in samples))


# ---- 找曲目 ----
def test_track_is_found_under_assets_audio(tmp_path):
    assert find_track(_assets(tmp_path, "bgm_main.ogg")) == str(tmp_path / "assets" / "audio" / "bgm_main.ogg")


@pytest.mark.parametrize("names,expected", [
    (("bgm_main.wav", "bgm_main.mp3", "bgm_main.ogg"), "bgm_main.ogg"),       # 同名多扩展名：ogg → mp3 → wav
    (("bgm_main.MP3", "bgm_main.wav"), "bgm_main.MP3"),                       # 扩展名不分大小写
    (("bgm_ambience.wav", "bgm_title.mp3"), "bgm_ambience.wav"),              # 没有主题曲：bgm_* 里排序第一个
    (("bgm_a.txt", "bgm_b.ogg", "LICENSE.txt"), "bgm_b.ogg"),                 # 说明与许可证文件不是曲目
    (("bgm_main.flac",), None),                                              # 只认 .ogg / .mp3 / .wav
    (("readme.md",), None),
])
def test_track_priority_and_fallback(tmp_path, names, expected):
    track = find_track(_assets(tmp_path, *names))
    assert track == (str(tmp_path / "assets" / "audio" / expected) if expected else None)


@pytest.mark.parametrize("assets", [None, ""])
def test_no_assets_dir_means_no_track(assets):
    assert find_track(assets) is None


def test_unreadable_assets_dir_means_no_track(tmp_path):
    not_a_dir = tmp_path / "assets.txt"
    not_a_dir.write_bytes(b"")
    assert find_track(str(not_a_dir)) is None                 # assets/audio 打不开（这里是因为上级是文件）


# ---- 开局与开关 ----
def test_without_an_audio_device_the_game_goes_on(tmp_path):
    mixer = FakeMixer("init")
    music = Music(_assets(tmp_path, "bgm_main.ogg"), mixer=mixer)
    assert music.start() is False and music.state == STATE_UNAVAILABLE
    assert music.toggle() == STATE_UNAVAILABLE                 # 按 M 只提示不可用，不再碰 mixer
    assert music.start() is False
    music.shutdown()
    assert _names(mixer) == ["init", "quit"]                   # init 失败也把音频子系统关掉


def test_without_a_track_the_mixer_is_never_touched(tmp_path):
    mixer = FakeMixer()
    music = Music(str(tmp_path / "no-assets-here"), mixer=mixer)
    assert music.track is None and music.state == STATE_UNAVAILABLE
    assert music.start() is False and music.toggle() == STATE_UNAVAILABLE
    music.shutdown()
    assert mixer.calls == []


def test_toggle_pauses_and_resumes_without_reloading(tmp_path):
    mixer = FakeMixer()
    music = Music(_assets(tmp_path, "bgm_main.ogg"), volume=0.3, mixer=mixer)
    assert music.start() is True and music.state == STATE_ON
    assert mixer.calls == [("init",), ("load", music.track), ("volume", 0.3), ("play", -1)]
    assert music.toggle() == STATE_OFF and _names(mixer)[-1] == "pause"
    assert music.toggle() == STATE_ON and _names(mixer)[-1] == "unpause"
    assert _names(mixer).count("load") == 1
    music.shutdown()
    assert _names(mixer)[-2:] == ["stop", "quit"]


def test_an_error_while_playing_disables_music_for_the_rest_of_the_run(tmp_path):
    mixer = FakeMixer("pause")
    music = Music(_assets(tmp_path, "bgm_main.ogg"), mixer=mixer)
    assert music.start() is True
    assert music.toggle() == STATE_UNAVAILABLE                # pause 抛错：不往外抛，只记为不可用
    assert music.on is False and music.broken is True
    assert _names(mixer)[-2:] == ["stop", "quit"]
    calls = list(mixer.calls)
    assert music.toggle() == STATE_UNAVAILABLE and music.start() is False
    music.shutdown()
    assert mixer.calls == calls                               # 出过错之后不再有任何 mixer 调用


def test_a_broken_track_file_is_not_fatal(tmp_path):
    mixer = FakeMixer("load")
    music = Music(_assets(tmp_path, "bgm_main.ogg"), mixer=mixer)
    assert music.start() is False and music.state == STATE_UNAVAILABLE
    assert _names(mixer) == ["init", "load", "stop", "quit"]


def test_shutdown_only_quits_a_mixer_it_initialised(tmp_path):
    mixer = FakeMixer()
    mixer.initialized = True                                   # 别人（比如测试）已经开了 mixer
    music = Music(_assets(tmp_path, "bgm_main.ogg"), mixer=mixer)
    assert music.start() is True
    music.shutdown()
    assert "init" not in _names(mixer) and "quit" not in _names(mixer)
    assert _names(mixer)[-1] == "stop"


def test_volume_is_clamped_to_the_mixer_range(tmp_path):
    mixer = FakeMixer()
    assert Music(_assets(tmp_path, "bgm_main.ogg"), volume=5.0, mixer=mixer).volume == 1.0
    assert Music(_assets(tmp_path, "bgm_main.ogg"), volume=-1.0, mixer=mixer).volume == 0.0


# ---- 只在交互模式启用 ----
@pytest.mark.parametrize("argv", [
    ["--headless"], ["--headless", "--soak"], ["--headless", "--soak-render"], ["--soak-render"],
    ["--shots", "out"], ["--no-music"],
])
def test_music_is_off_for_headless_soak_shots_and_no_music(argv):
    assert music_allowed(parse_args(argv)) is False


@pytest.mark.parametrize("argv", [[], ["--fullscreen"], ["--seed", "7"], ["--no-crashlog"]])
def test_music_is_on_for_an_interactive_window(argv):
    assert music_allowed(parse_args(argv)) is True


# ---- 真实 pygame.mixer：dummy 音频驱动下不出声，但走的是真代码 ----
@pytest.mark.smoke
def test_real_mixer_loads_loops_and_shuts_down(tmp_path):
    import pygame
    assets = tmp_path / "游戏 资源" / "assets"
    (assets / "audio").mkdir(parents=True)
    _write_wav(assets / "audio" / "bgm_main.wav")
    music = Music(str(assets), volume=float(0.3))
    try:
        assert music.start() is True and music.state == STATE_ON
        assert pygame.mixer.get_init() is not None
        assert pygame.mixer.music.get_busy() is True
        assert abs(pygame.mixer.music.get_volume() - 0.3) < 0.01
        assert music.toggle() == STATE_OFF and music.toggle() == STATE_ON
    finally:
        music.shutdown()
    assert pygame.mixer.get_init() is None


@pytest.mark.smoke
def test_capture_script_never_opens_the_mixer(tmp_path, child_env):
    """--shots 取证脚本走的是窗口路径，但不该初始化音频（取证与浸泡绝不能出声）。"""
    script = (
        "import json, runpy, sys\n"
        "import pygame\n"
        "main, sys.argv = sys.argv[1], sys.argv[1:]      # python -c 下 sys.argv[0] 是 '-c'\n"
        "code = None\n"
        "try:\n"
        "    runpy.run_path(main, run_name='__main__')\n"
        "except SystemExit as exc:\n"
        "    code = exc.code\n"
        "print(json.dumps({'code': code, 'mixer': pygame.mixer.get_init()}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "main.py"), "--shots", str(tmp_path / "evidence"),
         "--restarts", "0", "--save-dir", str(tmp_path / "save"), "--log-dir", str(tmp_path / "logs")],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=300,
        env={**child_env, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
             "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
    assert proc.returncode == 0, proc.stderr[-2000:]
    report = json.loads(proc.stdout.strip().splitlines()[-1])
    assert report == {"code": 0, "mixer": None}
