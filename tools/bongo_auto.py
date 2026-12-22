"""BongoCat 自动打鼓 / 自动开箱命令行版。
By Lvv

点击走游戏自带的命名管道，开箱在主线程里请求；不移动鼠标、不抢键盘，
BongoCat 不需要在前台。

用法
-----
    bongo-auto.exe                     # 自动打鼓 + 自动开箱，一直运行
    bongo-auto.exe --no-open           # 只打鼓
    bongo-auto.exe --open-only         # 只在箱子可开时补点击
    bongo-auto.exe --rate 6 --duration 600
    bongo-auto.exe --dry-run           # 只看状态，不做操作
"""
from __future__ import annotations

import argparse
import math
import sys
import time

from bongo_engine import Bridge
from bongo_open import DISPATCH_TIMEOUT, IDLE_GRACE, WAIT_NOTICE_AFTER, open_outcome
from bongo_pipe import TapPipe
from bongo_proc import find_pid
from bongo_timing import TapRhythm, chest_name, wait_text
from bongo_version import __version__

PROCESS = "BongoCat.exe"


def run(args) -> int:
    bridge = Bridge()
    pipe = TapPipe()
    started = time.monotonic()
    deadline = started + args.duration if args.duration else math.inf
    next_state = next_tap = next_install = started
    next_open = started
    last_note = last_unaffordable = -math.inf
    last_attach_error = last_install_error = ""
    installed = False
    pending = None
    st = None
    opens = 0
    result = 0
    rate = args.rate if args.rate > 0 else 4.0
    rhythm = TapRhythm()

    def log(msg):
        if not args.quiet:
            print(msg, flush=True)

    def pause(seconds):
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(seconds, remaining))

    def cleanup():
        nonlocal result
        for resource, name in ((pipe, "点击通道"), (bridge, "游戏连接")):
            try:
                resource.close()
            except Exception as exc:
                print(f"{name}清理失败：{exc}", file=sys.stderr, flush=True)
                result = 1

    try:
        while time.monotonic() < deadline:
            if not bridge.attached:
                if not bridge.attach():
                    err = bridge.last_error or f"没找到 {PROCESS}"
                    if err != last_attach_error:
                        log(f"{err}，等待中")
                        last_attach_error = err
                    cleanup()
                    pause(args.retry)
                    continue
                log(f"已连接到 {PROCESS}")
                last_attach_error = last_install_error = ""
                installed = False
                pending = st = None
                next_state = next_tap = next_install = time.monotonic()

            try:
                now = time.monotonic()
                if now >= deadline:
                    break
                if args.open and not args.dry_run and not installed and now >= next_install:
                    try:
                        installed = bridge.install()
                        err = "" if installed else "开箱功能接不上，正在重试"
                    except Exception as exc:
                        err = f"开箱功能接不上（{exc}），正在重试"
                    if installed:
                        log("开箱功能已就绪")
                        last_install_error = ""
                    elif err != last_install_error:
                        log(err)
                        last_install_error = err
                    now = time.monotonic()
                    next_install = now + args.retry
                    if now >= deadline:
                        break

                if now >= next_state:
                    st = bridge.state()
                    now = time.monotonic()
                    next_state = now + args.interval
                    if now >= deadline:
                        break
                    if args.dry_run:
                        parts = []
                        for s in st["shops"]:
                            wait = ("正在开箱" if s["opening"] or s.get("waiting_for_server", False)
                                    else "可开" if s["ready"]
                                    else wait_text(s["stock"]) if s["stock"] > 0
                                    else "等待游戏就绪")
                            parts.append(f"{chest_name(s['name'])} {wait}，价格 {s['price']:,}")
                        log(f"余额 {st['balance']:,}  " + "  ".join(parts))
                    elif args.no_cooldown:
                        # Bridge records original values before the first write
                        # and restores only this session's changes on close().
                        bridge.clear_cooldown(st["shops"])

                if args.dry_run:
                    pause(max(0, next_state - time.monotonic()))
                    continue

                now = time.monotonic()
                if now >= deadline:
                    break
                if not args.open_only or args.open:
                    was_connected = pipe.handle is not None
                    if pipe.connect() and not was_connected:
                        log("点击通道已连接")
                    now = time.monotonic()
                    if now >= deadline:
                        break

                # Poll a previous request without holding up taps or shutdown.
                if pending is not None:
                    stats = bridge.stats()
                    now = time.monotonic()
                    if now >= deadline:
                        break
                    if stats.get("clicked") and pending["clicked_at"] is None:
                        pending["clicked_at"] = now
                    if stats.get("exception") or stats.get("clicked") or now >= pending["deadline"]:
                        target = pending["target"]
                        after = bridge.state()
                        now = time.monotonic()
                        if now >= deadline:
                            break
                        st = after
                        outcome = open_outcome(stats, after, target["instance"], pending["spent"])
                        if outcome == "dispatching":
                            outcome = "timeout"
                        elif outcome == "waiting":
                            pending["idle_since"] = None
                            if (not pending["waiting_noted"]
                                    and now - pending["clicked_at"] >= WAIT_NOTICE_AFTER):
                                pending["waiting_noted"] = True
                                log(f"{chest_name(target['name'])}：游戏处理较慢，继续等待开箱结果")
                        elif outcome == "unspent":
                            if pending["idle_since"] is None:
                                pending["idle_since"] = now
                            if now - pending["idle_since"] < IDLE_GRACE:
                                outcome = "waiting"
                        if outcome != "waiting":
                            bridge.cancel_open()
                            if time.monotonic() >= deadline:
                                break
                        spent = after["spent"] - pending["spent"]
                        if outcome == "exception":
                            log(f"{chest_name(target['name'])}：开箱指令出错（{stats['exception']:#x}）")
                        elif outcome == "success":
                            opens += 1
                            log(f"{chest_name(target['name'])} 开箱成功 #{opens}；"
                                f"花费 {spent:,}，余额 "
                                f"{pending['balance']:,} -> {after['balance']:,}")
                        elif outcome == "timeout":
                            installed = False
                            next_install = now
                            pipe.close()
                            log(f"{chest_name(target['name'])}：自动开箱未收到执行回执，正在重连触发通道")
                        elif outcome == "changed":
                            log(f"{chest_name(target['name'])}：宝箱状态已变化，本次结果无法确认")
                        elif outcome == "unspent":
                            log(f"{chest_name(target['name'])}：开箱未扣费，本次不计数"
                                f"（价格 {target['price']}，余额 {pending['balance']:,}）")
                        if outcome != "waiting":
                            pending = None
                            next_open = max(next_open, now + 0.8)

                now = time.monotonic()
                if now >= deadline:
                    break
                if args.open and installed and pending is None and now >= next_open:
                    ready = [s for s in st["shops"]
                             if s["instance"] and s["ready"] and not s["opening"]
                             and not s.get("waiting_for_server", False)]
                    target = next((s for s in ready if s["price"] <= st["balance"]), None)
                    if target and pipe.ready:
                        if bridge.arm(target["instance"]):
                            pending = {"target": target, "balance": st["balance"],
                                       "spent": st["spent"], "deadline": now + DISPATCH_TIMEOUT,
                                       "clicked_at": None, "pulsed": False,
                                       "idle_since": None, "waiting_noted": False}
                        next_open = now + max(1.0, args.open_cooldown)
                    elif ready and target is None and now - last_unaffordable >= 60:
                        log(f"有箱子可开，但余额 {st['balance']:,} 不够 "
                            f"{min(s['price'] for s in ready)}，等 Pets 攒够")
                        last_unaffordable = now
                    elif not ready and now - last_note >= 30:
                        blocked = ", ".join(
                            f"{s['name']}={'ready' if s['ready'] else str(s['stock']) + 's'}"
                            for s in st["shops"] if s["instance"])
                        log(f"暂时没有箱子可开（{blocked}），余额 {st['balance']:,}")
                        last_note = now

                now = time.monotonic()
                if now >= deadline:
                    break
                tap_due = not args.open_only and now >= next_tap
                pulse_due = pending is not None and not pending["pulsed"]
                if (tap_due or pulse_due) and pipe.ready:
                    if pipe.send(1) and pending is not None:
                        pending["pulsed"] = True
                if tap_due:
                    # Skip missed slots instead of bursting after a slow read.
                    next_tap = time.monotonic() + rhythm.delay(rate, args.simulate)

                wake = next_state
                if not args.open_only:
                    wake = min(wake, next_tap)
                if args.open:
                    # Poll connects and requests even with a long state interval.
                    wake = min(wake, time.monotonic() + 0.1)
                    if not installed:
                        wake = min(wake, next_install)
                pause(max(0, wake - time.monotonic()))
            except Exception as exc:
                log(f"连接中断（{exc}），正在重连")
                cleanup()
                pending = st = None
                installed = False
                pause(args.retry)
    except KeyboardInterrupt:
        log("已手动中断")
    finally:
        if pending is not None and pending["clicked_at"] is not None:
            log(f"{chest_name(pending['target']['name'])}：程序已停止等待，本次开箱结果尚未确认")
        # Bridge owns cancellation, cooldown restoration and trampoline cleanup.
        # In dry-run it has no recorded writes, so close() is read-only too.
        cleanup()
        print(f"结束：发送 {pipe.frames} 次点击，开箱 {opens} 个，"
              f"全程未动鼠标", flush=True)
    return result


def main() -> int:
    # Chinese help and status text must survive a non-UTF-8 console code page.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--rate", type=float, default=4.0,
                    help="每秒点击次数（默认 4；填 0 时按 4 处理）")
    ap.add_argument("--simulate", action="store_true",
                    help="仿真点击：节奏时快时慢、偶尔停顿，--rate 表示长期平均")
    ap.add_argument("--interval", type=float, default=0.1, help="读取游戏状态的间隔（秒）")
    ap.add_argument("--duration", type=float, default=0, help="运行多少秒后自动停止（0 表示一直运行）")
    ap.add_argument("--open-only", action="store_true", help="只补发开箱所需的点击，不让猫持续打鼓")
    ap.add_argument("--no-open", dest="open", action="store_false", help="只打鼓，不自动开箱")
    ap.add_argument("--open-cooldown", type=float, default=3.0,
                    help="两次开箱尝试之间的最短间隔（秒，默认 3）")
    ap.add_argument("--retry", type=float, default=3.0, help="游戏退出后多久重连（秒）")
    ap.add_argument("--no-cooldown", action="store_true",
                    help="跳过开箱等待（可独立使用；仍需游戏开箱资格和足够 Pets）")
    ap.add_argument("--dry-run", action="store_true", help="只读取并显示状态，不做任何操作")
    ap.add_argument("--quiet", action="store_true", help="少打印一些输出")
    ap.set_defaults(open=True)
    args = ap.parse_args()

    for name in ("rate", "interval", "retry", "duration", "open_cooldown"):
        value = getattr(args, name)
        if not math.isfinite(value) or (value <= 0 if name in ("interval", "retry")
                                        else value < 0):
            ap.error(f"--{name.replace('_', '-')} must be finite and "
                     + ("positive" if name in ("interval", "retry") else "non-negative"))
    try:
        find_pid(PROCESS)
    except LookupError:
        if not args.dry_run:
            print(f"没找到 {PROCESS}，请先启动游戏", file=sys.stderr)
            return 2
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
