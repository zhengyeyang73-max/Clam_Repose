"""入口：解析参数、装崩溃钩子，再分流到无头模式或窗口模式。

无头模式全程不导入 pygame；窗口模式到 ``src.platform.host`` 里才导入。
未捕获异常：写 crashlog（``logs/crash-*.log``）→ 打印回溯 → 以非零码退出，绝不静默吞掉。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import traceback
from typing import Any

from src.core import crashlog
from src.core.paths import resolve_dirs

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTERRUPT = 130


def new_seed() -> int:
    """新种子的默认来源：操作系统的随机源。"""
    return int.from_bytes(os.urandom(6), "big")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="main.py", description="Clam Repose 精简原型：FF6 规格的单图守城 SLG。")
    parser.add_argument("--headless", action="store_true", help="不开窗口，只跑模拟并输出摘要 JSON")
    parser.add_argument("--minutes", type=float, default=10.0, help="无头模式：模拟多少分钟的游戏时间")
    parser.add_argument("--speed", type=float, default=1.0, help="无头模式：相当于多少倍速")
    parser.add_argument("--no-bot", action="store_true", help="无头模式：不自动建造")
    parser.add_argument("--seed", type=int, default=None, help="种子（缺省取系统随机源）")
    parser.add_argument("--scale", type=int, default=0,
                        help="窗口放大倍数；0 = 自动取适配屏幕的最大整数倍（下限 2）")
    parser.add_argument("--fullscreen", action="store_true", help="以全屏启动")
    parser.add_argument("--shots", metavar="DIR", default=None,
                        help="脚本化跑一局、把截图存到 DIR 后退出（取证据用）")
    parser.add_argument("--restarts", type=int, default=6,
                        help="配合 --shots：结算后在同一进程内重开几次")
    parser.add_argument("--shots-fullscreen", action="store_true",
                        help="配合 --shots：额外切一次真实全屏再截一张（会短暂占用整块屏幕；默认不切）")
    parser.add_argument("--save-dir", default=None, help="存档目录（缺省 save/，或环境变量 CLAM_SAVE_DIR）")
    parser.add_argument("--log-dir", default=None, help="日志目录（缺省 logs/，或环境变量 CLAM_LOG_DIR）")
    parser.add_argument("--no-crashlog", action="store_true", help="不写崩溃日志（崩溃仍以非零码退出）")
    parser.add_argument("--no-music", action="store_true", help="不播放背景音乐（本次启动完全不初始化音频）")
    # ---- 浸泡（只给无头与测试用；存档与日志不显式指定时一律进临时目录，不碰玩家的 save/ 与 logs/）----
    parser.add_argument("--soak", action="store_true",
                        help="配合 --headless：长时浸泡（总督府打不死的压力局），每个种子跑满 --soak-hours 小时模拟时间")
    parser.add_argument("--soak-hours", type=float, default=4.0, help="浸泡：每个种子跑多少小时模拟时间")
    parser.add_argument("--soak-segments", type=int, default=10, help="浸泡：把模拟时间等分成几段采样（对比趋势）")
    parser.add_argument("--soak-seeds", default="1,777,99999", help="浸泡：种子列表（逗号分隔），每个种子一个进程并行")
    parser.add_argument("--soak-render", action="store_true",
                        help="渲染路径浸泡（SDL dummy 驱动，不开窗口）：跑 --minutes 分钟等效的帧循环并采样")
    parser.add_argument("--soak-realtime", action="store_true",
                        help="配合 --soak-render：按真实帧率节奏跑（默认不限速，只省掉帧间等待）")
    parser.add_argument("--soak-out", metavar="DIR", default=None, help="浸泡：把结果 JSON 写到该目录")
    args = parser.parse_args(argv)
    if args.minutes <= 0:
        parser.error("--minutes 必须为正")
    if args.speed <= 0:
        parser.error("--speed 必须为正")
    if args.scale < 0:
        parser.error("--scale 不能为负")
    if args.seed is not None and not 0 <= args.seed < (1 << 63):
        parser.error("--seed 必须在 0 到 2^63-1 之间")
    if args.restarts < 0:
        parser.error("--restarts 不能为负")
    if args.soak and not args.headless:
        parser.error("--soak 需要同时给 --headless（浸泡不渲染）")
    if args.soak and args.soak_render:
        parser.error("--soak 与 --soak-render 只能选一个")
    if args.soak_hours <= 0:
        parser.error("--soak-hours 必须为正")
    if args.soak_segments < 1:
        parser.error("--soak-segments 至少为 1")
    if args.soak_realtime and not args.soak_render:
        parser.error("--soak-realtime 需要同时给 --soak-render")
    if (args.soak or args.soak_render) and (args.shots or args.fullscreen):
        parser.error("浸泡模式不能与 --shots / --fullscreen 同用")
    return args


def _isolate_soak_dirs(args) -> None:
    """浸泡只跑测试用的对局：存档与日志没显式指定就进临时目录，绝不读写玩家的 save/ 与 logs/。"""
    if not (args.soak or args.soak_render):
        return
    if not args.save_dir and not os.environ.get("CLAM_SAVE_DIR"):
        args.save_dir = tempfile.mkdtemp(prefix="clam-soak-save-")
    if not args.log_dir and not os.environ.get("CLAM_LOG_DIR"):
        args.log_dir = tempfile.mkdtemp(prefix="clam-soak-log-")


def _write_soak_report(out_dir: str | None, name: str, report: dict[str, Any]) -> None:
    if not out_dir:
        return
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
        handle.write("\n")


def _ensure_standard_streams() -> None:
    """PyInstaller ``--windowed``（无控制台）下 ``sys.stdin`` / ``sys.stdout`` / ``sys.stderr`` 是 None。

    ``print`` 遇到 None 会悄悄丢掉输出，直接调 ``.write()`` 则抛 AttributeError。这里统一改指到 os.devnull：
    窗口版出错时，回溯打印不会再添乱，未捕获异常照常写 crashlog 并以非零码退出。
    """
    for name, mode in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, mode, encoding="utf-8", errors="replace"))
            except OSError:
                pass                         # 连 devnull 都打不开：保持原样，后续流程各自兜底


def main(argv: list[str] | None = None) -> int:
    _ensure_standard_streams()
    args = parse_args(argv)
    _isolate_soak_dirs(args)
    dirs = resolve_dirs(args.save_dir, args.log_dir)
    log_dir = None if args.no_crashlog else dirs.log_dir
    context: dict[str, Any] = {"mode": "headless" if args.headless else "window"}
    # 第二道防线：漏网的异常也会先落盘再交回原钩子。主流程里的异常由下面的 try 自己写。
    crashlog.install(log_dir, lambda: dict(context))
    try:
        if args.headless:
            from src.sim.proto_headless import run_headless
            seed = new_seed() if args.seed is None else args.seed
            context["seed"] = seed
            if args.soak:
                from src.sim.proto_soak import parse_seeds, run_soak_suite
                seeds = [seed] if args.seed is not None else parse_seeds(args.soak_seeds)
                report = run_soak_suite(seeds, args.soak_hours, args.soak_segments, out_dir=args.soak_out)
                print(json.dumps(report, ensure_ascii=False, indent=1))
                return EXIT_OK if not report["max_invariant_violations"] else EXIT_ERROR
            summary = run_headless(seed, args.minutes, args.speed, bot=not args.no_bot)
            context.update(tick=summary["ticks"], wave=summary["wave"])
            print(json.dumps(summary, ensure_ascii=False, indent=1))
            return EXIT_OK
        if args.soak_render:
            # 渲染浸泡必须用 dummy 驱动：必须在任何人导入 pygame 之前设好
            os.environ["SDL_VIDEODRIVER"] = "dummy"
            os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
            os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")      # stdout 只输出报告 JSON
            from src.platform.render_soak import run_render_soak
            report = run_render_soak(new_seed() if args.seed is None else args.seed, args.minutes, dirs,
                                     speed=int(args.speed), segments=args.soak_segments,
                                     realtime=args.soak_realtime)
            _write_soak_report(args.soak_out,
                               "render-soak-realtime.json" if args.soak_realtime else "render-soak.json", report)
            print(json.dumps(report, ensure_ascii=False, indent=1))
            return EXIT_OK if not report["invariant_violations"] else EXIT_ERROR
        from src.platform.host import launch
        return launch(args, dirs, context)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (EXIT_OK if code is None else EXIT_ERROR)
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return EXIT_INTERRUPT
    except Exception:
        path = crashlog.write_crash(log_dir, *sys.exc_info(), context)
        traceback.print_exc()
        if path:
            print(f"崩溃现场已写入 {path}", file=sys.stderr)
        return EXIT_ERROR
