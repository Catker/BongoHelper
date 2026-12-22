r"""BongoCat 自动打鼓命令行版（不含开箱）。
By Lvv

点击通过游戏自带的命名管道送入，不移动鼠标、不抢键盘，也不往游戏里注入
代码。管道断开后会自动重连。

用法
-----
    python tools/bongo_autopick.py                 # 稳定 4 次/秒
    python tools/bongo_autopick.py --rate 8 --simulate
    python tools/bongo_autopick.py --once --taps 5 --duration 10
"""
import argparse
import ctypes
import math
import sys
import time

from bongo_pipe import TapPipe
from bongo_timing import TapRhythm
from bongo_version import __version__

PROCESS_NAME = "BongoCat.exe"


def game_running() -> bool:
    import subprocess
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {PROCESS_NAME}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, timeout=3).stdout
    return PROCESS_NAME.lower() in out.lower()


def cursor_pos():
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    p = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def serve(taps: int, interval: float, duration: float, verbose: bool,
          *, once: bool = False, simulate: bool = False) -> int:
    if isinstance(taps, bool) or not isinstance(taps, int) or not 0 <= taps <= 0x7fffffff:
        raise ValueError("taps must be a non-negative int32")
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be finite and positive")
    if not math.isfinite(duration) or duration < 0:
        raise ValueError("duration must be finite and non-negative")
    started = time.monotonic()
    deadline = started + duration if duration else math.inf
    next_tap = started
    pipe = TapPipe()
    rhythm = TapRhythm()
    before = cursor_pos()
    accepted = False
    result = 0
    reported = 0
    try:
        while time.monotonic() < deadline:
            connected = pipe.handle is not None
            pipe.connect()  # polls pending connect/write; never waits for the peer
            now = time.monotonic()
            if now >= deadline:
                break
            if pipe.frames and once:
                break
            if pipe.handle is None:
                accepted = False
            elif not connected and verbose:
                print(f"已连接，鼠标位置 {before}", flush=True)
            if pipe.ready and now >= next_tap and not (once and accepted):
                accepted = pipe.send(taps)
                if not once:
                    # Only continuous taps use the optional rhythm; a single
                    # requested frame is sent as soon as the pipe is available.
                    next_tap = time.monotonic() + rhythm.delay(1.0 / interval, simulate)
            if once and pipe.frames:
                break
            if verbose and pipe.frames // 10 > reported:
                reported = pipe.frames // 10
                print(f"  已发送 {pipe.frames} 次，{time.monotonic() - started:.1f} 秒，"
                      f"鼠标位置 {cursor_pos()}", flush=True)
            now = time.monotonic()
            wake = now + 0.05  # keep connections, writes and cancellation responsive
            if not once and next_tap > now:
                wake = min(wake, next_tap)
            remaining = min(wake, deadline) - now
            if remaining > 0:
                time.sleep(remaining)
    except KeyboardInterrupt:
        if verbose:
            print("已手动中断", flush=True)
    except Exception as exc:
        print(f"点击通道出错：{exc}", file=sys.stderr, flush=True)
        result = 1
    finally:
        try:
            pipe.close()
        except Exception as exc:
            print(f"点击通道清理失败：{exc}", file=sys.stderr, flush=True)
            result = 1
        if once and pipe.frames == 0:
            print("这一次点击没能发出去", file=sys.stderr, flush=True)
            result = 1
        after = cursor_pos()
        print(f"结束：{time.monotonic() - started:.1f} 秒内发送 {pipe.frames} 次，"
              f"鼠标位置 {before} -> {after}", flush=True)
    return result


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--taps", type=int, default=1, help="每次点击叠加的次数（非负整数）")
    ap.add_argument("--rate", type=float, default=4.0,
                    help="每秒点击次数（默认 4；填 0 时按 4 处理）")
    ap.add_argument("--duration", type=float, default=0, help="运行多少秒后停止，0 表示一直运行")
    ap.add_argument("--simulate", action="store_true",
                    help="仿真点击：节奏时快时慢、偶尔停顿，--rate 表示长期平均"
                         "（--once 时立即发送）")
    ap.add_argument("--once", action="store_true", help="只发送一次点击就退出")
    ap.add_argument("--quiet", action="store_true", help="不打印进度")
    args = ap.parse_args()
    for name in ("rate", "duration"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0:
            ap.error(f"--{name} 必须是有限的非负数")
    if not 0 <= args.taps <= 0x7fffffff:
        ap.error("--taps 必须是非负整数")
    interval = 1.0 / args.rate if args.rate > 0 else 0.25
    if not args.once and not game_running():
        print(f"没找到 {PROCESS_NAME}，请先启动游戏", file=sys.stderr)
        return 2
    return serve(args.taps, interval, args.duration, not args.quiet,
                 once=args.once, simulate=args.simulate)


if __name__ == "__main__":
    raise SystemExit(main())
