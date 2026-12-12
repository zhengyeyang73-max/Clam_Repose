"""窗口模式的背景音乐（表现层：不进模拟、不进存档、不影响确定性）。

约定
----
- **只在交互模式启用**。无头、浸泡、取证脚本（``--shots``）与 ``--no-music`` 都不建 ``Music``
  （见 ``music_allowed``）：这些路径不出声，浸泡的内存与句柄口径里也不会混进 mixer。
- **尽力而为**。没有声卡、远程桌面、驱动缺失、曲目损坏、播放途中设备丢失，一律只记为
  "本局不可用"：不抛出、不写日志、不影响帧循环。
- **帧循环里不碰 mixer**：不轮询、不淡入淡出、不起线程。只有开局、按 M、退出三处会调用它。
- pygame 到第一次用 mixer 时才导入，所以无头路径 import 本模块不会带进 pygame。

曲目文件在资源根的 ``assets/audio/`` 下：``bgm_main.*``（同名多扩展名按 ogg → mp3 → wav 取），
没有就取 ``bgm_*.*`` 里排序第一个，都没有则静默。只认 .ogg / .mp3 / .wav（许可证、说明文件不算曲目）。
"""
from __future__ import annotations

import fnmatch
import os
from typing import Any

TRACK_FORMATS = (".ogg", ".mp3", ".wav")     # 曲目扩展名；同时是同名多扩展名时的优先级
MAIN_TRACK = "bgm_main"                      # assets/audio/bgm_main.*
ANY_TRACK = "bgm_*"                          # 没有主题曲时退而取排序第一个

STATE_ON = "on"
STATE_OFF = "off"
STATE_UNAVAILABLE = "unavailable"


def music_allowed(args: Any) -> bool:
    """这次启动要不要音乐：只有交互模式（正常带窗口）才要。

    ``--headless``、``--soak``、``--soak-render``、``--shots``、``--no-music`` 一律不要。
    参数对象缺字段按"没开"算，方便只带一部分字段的调用方与测试。
    """
    switches = ("headless", "soak", "soak_render", "shots", "no_music")
    return not any(bool(getattr(args, name, False)) for name in switches)


def _candidates(audio_dir: str, pattern: str) -> list[str]:
    """audio_dir 下文件名匹配 pattern 且扩展名可解码的文件，按文件名排序。目录不存在返回空表。"""
    try:
        with os.scandir(audio_dir) as entries:
            names = [entry.name for entry in entries
                     if entry.is_file() and fnmatch.fnmatch(entry.name.lower(), pattern)
                     and entry.name.lower().endswith(TRACK_FORMATS)]
    except OSError:
        return []
    return [os.path.join(audio_dir, name) for name in sorted(names)]


def find_track(assets_dir: str | None) -> str | None:
    """找曲目文件：``bgm_main.*``（ogg → mp3 → wav），没有再取 ``bgm_*.*`` 里排序第一个；都没有返回 None。"""
    if not assets_dir:
        return None
    audio_dir = os.path.join(assets_dir, "audio")
    main = _candidates(audio_dir, MAIN_TRACK + ".*")
    if main:
        return min(main, key=lambda path: (TRACK_FORMATS.index(os.path.splitext(path)[1].lower()), path))
    others = _candidates(audio_dir, ANY_TRACK + ".*")
    return others[0] if others else None


class Music:
    """一局会话的背景音乐。``mixer`` 只给测试注入替身；缺省在第一次用时才取 ``pygame.mixer``。"""

    def __init__(self, assets_dir: str | None, volume: float = 0.3, mixer: Any = None) -> None:
        self.track = find_track(assets_dir)
        self.volume = max(0.0, min(1.0, float(volume)))
        self.on = self.track is not None        # 玩家的开关
        self.broken = False                     # 音频输出出过错：本局不再碰 mixer
        self._mixer = mixer
        self._owns = False                      # mixer 是本对象初始化的，退出时要关
        self._started = False                   # 已经成功调过 play

    @property
    def state(self) -> str:
        """``"on"`` / ``"off"`` / ``"unavailable"``：给提示文字用。"""
        if self.broken or self.track is None:
            return STATE_UNAVAILABLE
        return STATE_ON if self.on else STATE_OFF

    def start(self) -> bool:
        """开局：初始化音频输出并循环播放。返回现在是否在播；失败只记为不可用。"""
        if not self.on or self.broken:
            return False
        try:
            mixer = self._get_mixer()
            if mixer.get_init() is None:
                self._owns = True                # 即使 init 失败也要关：SDL 的音频子系统可能已经起来了一半
                mixer.init()
            mixer.music.load(self.track)
            mixer.music.set_volume(self.volume)
            mixer.music.play(loops=-1)
            self._started = True
            return True
        except Exception:
            self._abandon()
            return False

    def toggle(self) -> str:
        """按 M：开关音乐并返回新状态。不可用时什么都不做。"""
        if self.broken or self.track is None:
            return STATE_UNAVAILABLE
        self.on = not self.on
        try:
            if not self._started:
                self.start()
            elif self.on:
                self._mixer.music.unpause()
            else:
                self._mixer.music.pause()
        except Exception:
            self._abandon()
        return self.state

    def shutdown(self) -> None:
        """退出：停播，并关掉自己初始化的 mixer。绝不抛出。"""
        try:
            self._release()
        except Exception:
            pass
        self._mixer = None

    def _get_mixer(self) -> Any:
        if self._mixer is None:
            import pygame
            self._mixer = pygame.mixer
        return self._mixer

    def _release(self) -> None:
        """停播；只关自己初始化的 mixer，每一步单独保护。"""
        mixer = self._mixer
        if mixer is None:
            return
        try:
            if mixer.get_init() is not None:
                mixer.music.stop()
        except Exception:
            pass
        if self._owns:
            self._owns = False
            try:
                mixer.quit()
            except Exception:
                pass

    def _abandon(self) -> None:
        """音频出了错：本局关掉音乐，并尽量把输出收掉。这里不能再抛任何东西。"""
        self.broken = True
        self.on = False
        try:
            self._release()
        except Exception:
            pass


__all__ = ["Music", "STATE_OFF", "STATE_ON", "STATE_UNAVAILABLE", "find_track", "music_allowed"]
