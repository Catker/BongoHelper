"""CLI scheduling tests with fake time, bridge and pipe only."""
import argparse
import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import bongo_auto as A


def options(**kw):
    values = dict(rate=4.0, interval=0.1, duration=1.0, open_only=False,
                  open=False, open_cooldown=3.0, retry=0.3,
                  no_cooldown=False, dry_run=False, quiet=False, simulate=False)
    values.update(kw)
    return argparse.Namespace(**values)


def shop(name="normal", instance=1, price=100, ready=False):
    return dict(name=name, instance=instance, price=price, ready=ready,
                opening=False, stock=0)


def state(shops=None, balance=1000, spent=0):
    return dict(shops=shops or [shop()], balance=balance, spent=spent)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("negative sleep")
        self.sleeps.append(seconds)
        if len(self.sleeps) > 5000:
            raise AssertionError("loop failed to advance")
        self.now += max(seconds, 1e-9)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.bridge = Mock(attached=False, last_error="")
        self.bridge.attach.side_effect = self.attach
        self.bridge.close.side_effect = lambda: setattr(self.bridge, "attached", False)
        self.bridge.state.return_value = state()
        self.bridge.install.return_value = True
        self.bridge.arm.return_value = True
        self.bridge.stats.return_value = {}
        self.pipe = Mock(handle=None, frames=0, ready=False)
        self.pipe.connect.side_effect = self.connect
        self.pipe.send.side_effect = self.send
        self.sent = []
        self.read_at = []
        self.output = io.StringIO()
        for p in (patch.object(A, "Bridge", return_value=self.bridge),
                  patch.object(A, "TapPipe", return_value=self.pipe),
                  patch.object(A.time, "monotonic", side_effect=lambda: self.clock.now),
                  patch.object(A.time, "sleep", side_effect=self.clock.sleep),
                  patch.object(A.time, "time", side_effect=AssertionError("use monotonic time"))):
            p.start()
            self.addCleanup(p.stop)

    def attach(self):
        self.bridge.attached = True
        return True

    def connect(self):
        self.pipe.handle = 1
        self.pipe.ready = True
        return True

    def send(self, taps):
        self.sent.append((self.clock.now, taps))
        if self.pipe.handle is None:
            return False
        self.pipe.frames += 1
        return True

    def run_cli(self, **kw):
        with contextlib.redirect_stdout(self.output):
            return A.run(options(**kw))

    def test_default_rate_is_four_not_state_poll_rate(self):
        self.run_cli(interval=0.01)
        self.assertEqual(len(self.sent), 4)
        self.assertGreater(self.bridge.state.call_count, 50)
        for (before, _), (after, _) in zip(self.sent, self.sent[1:]):
            self.assertGreaterEqual(after - before, 0.25 - 1e-8)
        self.assertAlmostEqual(self.clock.now, 1.0)

    def test_zero_rate_keeps_four_hz_fallback(self):
        self.run_cli(rate=0)
        self.assertEqual(len(self.sent), 4)

    def test_slow_state_poll_does_not_cap_tap_rate(self):
        self.run_cli(interval=10, rate=8)
        self.assertEqual(len(self.sent), 8)
        self.bridge.state.assert_called_once()

    def test_missed_tap_slots_do_not_burst(self):
        def slow_state():
            self.clock.now += 0.4
            return state()
        self.bridge.state.side_effect = slow_state
        self.run_cli(interval=0.01, duration=2)
        self.assertGreaterEqual(len(self.sent), 2)
        for (before, _), (after, _) in zip(self.sent, self.sent[1:]):
            self.assertGreaterEqual(after - before, 0.25)

    def test_pending_connection_is_polled_on_later_ticks(self):
        attempts = []
        def pending_connect():
            attempts.append(self.clock.now)
            if self.clock.now >= 0.3:
                self.pipe.handle = 1
            return self.pipe.handle is not None
        self.pipe.connect.side_effect = pending_connect
        self.run_cli(open=True, open_only=True)
        self.assertGreaterEqual(len(attempts), 4)
        self.assertGreater(attempts[1], attempts[0])
        self.assertEqual(self.sent, [])
        self.pipe.close.assert_called_once()
        self.bridge.close.assert_called_once()

    def test_affordable_candidate_is_selected_and_open_only_pulses_once(self):
        shops = [shop(price=5000, ready=True), shop("emote", 2, 100, True)]
        self.bridge.state.return_value = state(shops, balance=1000)
        self.run_cli(open=True, open_only=True, duration=0.8)
        self.bridge.arm.assert_called_once_with(2)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("点击通道已连接", self.output.getvalue())

    def test_open_only_retries_rejected_pulse_without_rearming(self):
        self.bridge.state.return_value = state([shop(ready=True)])
        accepted = []
        def send(taps):
            self.sent.append((self.clock.now, taps))
            ok = len(self.sent) >= 3
            if ok:
                accepted.append(taps)
            return ok
        self.pipe.send.side_effect = send
        self.run_cli(open=True, open_only=True, duration=0.8)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(accepted, [1])
        self.bridge.arm.assert_called_once()

    def test_pending_open_keeps_taps_and_confirms_spent_despite_balance_growth(self):
        def read_state():
            self.read_at.append(self.clock.now)
            purchased = self.bridge.arm.called and self.clock.now >= 0.2
            shops = [shop(ready=not purchased)]
            return state(shops, balance=1000 + int(self.clock.now * 1000),
                         spent=100 if purchased else 0)
        self.bridge.state.side_effect = read_state
        self.bridge.stats.side_effect = lambda: {"clicked": self.clock.now >= 0.2}
        self.run_cli(open=True, duration=1.1)
        self.assertEqual(len(self.sent), 5)
        self.assertGreaterEqual(self.bridge.stats.call_count, 2)
        self.bridge.cancel_open.assert_called_once()
        self.assertIn("开箱 1 个", self.output.getvalue())
        self.assertIn("花费 100", self.output.getvalue())
        self.assertTrue(all(s <= 0.25 for s in self.clock.sleeps))

    def test_slow_server_result_is_counted_once_even_with_long_poll_interval(self):
        for interval in (0.1, 10):
            with self.subTest(interval=interval):
                self.clock.now = 0
                self.bridge.arm.reset_mock()
                self.output.seek(0)
                self.output.truncate()
                def read():
                    target = shop(ready=self.clock.now < 2)
                    target.update(opening=self.bridge.arm.called and self.clock.now < 2,
                                  waiting_for_server=self.bridge.arm.called and self.clock.now < 2)
                    return state([target], spent=100 if self.clock.now >= 2 else 0)
                self.bridge.state.side_effect = read
                self.bridge.stats.return_value = {"clicked": 1}
                self.run_cli(open=True, open_only=True, interval=interval, duration=2.6)
                self.bridge.arm.assert_called_once()
                self.assertIn("开箱 1 个", self.output.getvalue())
                self.assertNotIn("没扣费", self.output.getvalue())

    def test_long_server_wait_does_not_rearm_or_repeat_notice(self):
        def read():
            target = shop(ready=True)
            target["waiting_for_server"] = self.bridge.arm.called
            return state([target])
        self.bridge.state.side_effect = read
        self.bridge.stats.return_value = {"clicked": 1}
        self.run_cli(open=True, open_only=True, duration=45, open_cooldown=0)
        self.bridge.arm.assert_called_once()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.output.getvalue().count("继续等待"), 1)
        self.assertNotIn("没扣费", self.output.getvalue())
        self.assertIn("开箱 0 个", self.output.getvalue())
        self.assertAlmostEqual(self.clock.now, 45)

    def test_completed_server_failure_is_not_counted_as_success(self):
        def read():
            target = shop(ready=self.clock.now < 2)
            target["opening"] = self.bridge.arm.called and self.clock.now < 2
            return state([target])
        self.bridge.state.side_effect = read
        self.bridge.stats.return_value = {"clicked": 1}
        self.run_cli(open=True, open_only=True, duration=3.5)
        self.bridge.arm.assert_called_once()
        self.assertIn("未扣费", self.output.getvalue())
        self.assertIn("开箱 0 个", self.output.getvalue())

    def test_open_timeout_cancels_before_next_attempt(self):
        self.bridge.state.return_value = state([shop(ready=True)])
        self.run_cli(open=True, open_only=True, duration=5.0, open_cooldown=0)
        self.assertGreaterEqual(self.bridge.arm.call_count, 2)
        self.bridge.cancel_open.assert_called_once()
        self.assertIn("未收到执行回执", self.output.getvalue())
        self.assertGreaterEqual(self.bridge.install.call_count, 2)
        self.assertGreaterEqual(self.pipe.close.call_count, 2)

    def test_spending_without_clicked_does_not_confirm_open(self):
        self.bridge.state.side_effect = lambda: state(
            [shop(ready=True)], spent=100 if self.clock.now > 0.2 else 0)
        self.run_cli(open=True, open_only=True, duration=4.2)
        self.assertIn("未收到执行回执", self.output.getvalue())
        self.assertIn("开箱 0 个", self.output.getvalue())

    def test_managed_exception_is_logged_without_claiming_an_open(self):
        self.bridge.state.return_value = state([shop(ready=True)])
        self.bridge.stats.return_value = {"clicked": 1, "exception": 0x123}
        self.run_cli(open=True, duration=0.4)
        self.assertIn("开箱指令出错（0x123）", self.output.getvalue())
        self.assertIn("开箱 0 个", self.output.getvalue())
        self.bridge.cancel_open.assert_called_once()

    def test_install_failure_retries_without_mutating_options_or_log_spam(self):
        self.bridge.install.side_effect = [False, False, True]
        self.bridge.state.return_value = state([shop(ready=True)])
        args = options(open=True)
        with contextlib.redirect_stdout(self.output):
            A.run(args)
        self.assertTrue(args.open)
        self.assertEqual(self.bridge.install.call_count, 3)
        self.bridge.arm.assert_called_once()
        self.assertEqual(self.output.getvalue().count("开箱功能接不上，正在重试"), 1)
        self.assertIn("开箱功能已就绪", self.output.getvalue())

    def test_cooldown_writes_go_through_bridge_with_snapshot(self):
        snapshot = state()
        self.bridge.state.return_value = snapshot
        self.run_cli(no_cooldown=True)
        self.assertGreater(self.bridge.clear_cooldown.call_count, 1)
        self.bridge.clear_cooldown.assert_called_with(snapshot["shops"])
        self.bridge.proc.write.assert_not_called()
        self.bridge.restore_cooldown.assert_not_called()  # close owns restoration
        self.bridge.close.assert_called_once()

    def test_cooldown_alone_does_not_install_or_trigger_a_chest(self):
        self.run_cli(no_cooldown=True, open=False, open_only=True)
        self.bridge.clear_cooldown.assert_called()
        self.bridge.install.assert_not_called()
        self.bridge.arm.assert_not_called()
        self.pipe.connect.assert_not_called()
        self.pipe.send.assert_not_called()

    def test_dry_run_zero_timer_does_not_claim_chest_is_ready(self):
        self.bridge.state.return_value = state([shop(ready=False)])
        self.run_cli(dry_run=True)
        self.assertIn("等待游戏就绪", self.output.getvalue())
        self.assertNotIn("普通宝箱 可开", self.output.getvalue())
        self.assert_read_only()

    def assert_read_only(self):
        for method in ("install", "arm", "cancel_open", "cancel_gift", "clear_cooldown",
                       "restore_cooldown"):
            getattr(self.bridge, method).assert_not_called()
        self.bridge.proc.write.assert_not_called()
        self.pipe.connect.assert_not_called()
        self.pipe.send.assert_not_called()

    def test_dry_run_duration_exit_never_requests_writes(self):
        self.run_cli(dry_run=True, no_cooldown=True, open=True)
        self.assert_read_only()
        self.bridge.close.assert_called_once()

    def test_dry_run_interrupt_exit_never_requests_writes(self):
        self.bridge.state.side_effect = KeyboardInterrupt
        self.run_cli(dry_run=True, no_cooldown=True, open=True)
        self.assert_read_only()
        self.bridge.close.assert_called_once()
        self.assertIn("已手动中断", self.output.getvalue())

    def test_dry_run_state_failure_cleanup_is_read_only_and_reported(self):
        self.bridge.state.side_effect = RuntimeError("read failed")
        self.run_cli(dry_run=True, no_cooldown=True, open=True)
        self.assert_read_only()
        self.assertIn("read failed", self.output.getvalue())
        self.assertGreater(self.bridge.close.call_count, 1)
        self.assertAlmostEqual(self.clock.now, 1.0)

    def test_state_failure_drops_pending_request_before_reattach(self):
        reads = iter([state([shop(ready=True)]), RuntimeError("lost process"), state()])
        def read():
            value = next(reads, state())
            if isinstance(value, Exception):
                raise value
            return value
        self.bridge.state.side_effect = read
        self.run_cli(open=True)
        self.assertEqual(self.bridge.attach.call_count, 2)
        self.assertEqual(self.bridge.arm.call_count, 1)
        self.assertIn("lost process", self.output.getvalue())
        self.assertGreaterEqual(self.pipe.close.call_count, 2)

    def test_duration_bounds_retry_sleep_and_attach_error_is_deduplicated(self):
        self.bridge.attach.side_effect = None
        self.bridge.attach.return_value = False
        self.bridge.last_error = "not running"
        self.run_cli(duration=0.5, retry=0.2)
        self.assertAlmostEqual(self.clock.now, 0.5)
        self.assertEqual(self.output.getvalue().count("not running，等待中"), 1)
        self.assertTrue(all(s <= 0.2 for s in self.clock.sleeps))

    def test_no_taps_or_opens_after_duration_expires_during_state_read(self):
        def slow_state():
            self.clock.now += 2
            return state([shop(ready=True)])
        self.bridge.state.side_effect = slow_state
        self.run_cli(open=True)
        self.pipe.send.assert_not_called()
        self.bridge.arm.assert_not_called()

    def test_deadline_after_slow_attach_prevents_install_and_writes(self):
        def attach():
            self.clock.now += 2
            return self.attach()
        self.bridge.attach.side_effect = attach
        self.run_cli(open=True, no_cooldown=True)
        self.bridge.install.assert_not_called()
        self.bridge.state.assert_not_called()
        self.bridge.clear_cooldown.assert_not_called()
        self.bridge.arm.assert_not_called()
        self.pipe.connect.assert_not_called()
        self.pipe.send.assert_not_called()
        self.bridge.close.assert_called_once()

    def test_deadline_after_slow_install_prevents_state_and_cooldown(self):
        def install():
            self.clock.now += 2
            return True
        self.bridge.install.side_effect = install
        self.run_cli(open=True, no_cooldown=True)
        self.bridge.install.assert_called_once()
        self.bridge.state.assert_not_called()
        self.bridge.clear_cooldown.assert_not_called()
        self.bridge.arm.assert_not_called()
        self.pipe.send.assert_not_called()

    def test_deadline_after_slow_state_prevents_cooldown_and_pipe(self):
        def read():
            self.clock.now += 2
            return state([shop(ready=True)])
        self.bridge.state.side_effect = read
        self.run_cli(open=True, no_cooldown=True)
        self.bridge.clear_cooldown.assert_not_called()
        self.bridge.arm.assert_not_called()
        self.pipe.connect.assert_not_called()
        self.pipe.send.assert_not_called()

    def test_deadline_after_slow_pipe_prevents_arm_and_send(self):
        def connect():
            self.clock.now += 2
            return self.connect()
        self.pipe.connect.side_effect = connect
        self.bridge.state.return_value = state([shop(ready=True)])
        self.run_cli(open=True)
        self.bridge.arm.assert_not_called()
        self.pipe.send.assert_not_called()

    def test_deadline_after_slow_stats_leaves_cancellation_to_cleanup(self):
        def stats():
            self.clock.now += 2
            return {"clicked": True}
        self.bridge.state.return_value = state([shop(ready=True)])
        self.bridge.stats.side_effect = stats
        self.run_cli(open=True)
        self.bridge.arm.assert_called_once()
        self.pipe.send.assert_called_once()
        self.bridge.cancel_open.assert_not_called()
        self.bridge.close.assert_called_once()

    def test_deadline_after_slow_arm_prevents_trigger(self):
        def arm(instance):
            self.clock.now += 2
            return True
        self.bridge.state.return_value = state([shop(ready=True)])
        self.bridge.arm.side_effect = arm
        self.run_cli(open=True)
        self.pipe.send.assert_not_called()
        self.bridge.close.assert_called_once()

    def test_busy_connected_pipe_waits_before_arm_and_send(self):
        def connect():
            self.pipe.handle = 1
            self.pipe.ready = self.clock.now >= 0.3
            return True
        self.pipe.connect.side_effect = connect
        self.bridge.state.return_value = state([shop(ready=True)])
        self.run_cli(open=True, open_only=True, duration=0.6)
        self.bridge.arm.assert_called_once()
        self.assertEqual(len(self.sent), 1)
        self.assertGreaterEqual(self.sent[0][0], 0.3)
        self.bridge.cancel_open.assert_not_called()

    def test_simulate_only_changes_continuous_tap_schedule(self):
        with patch.object(A, "TapRhythm") as rhythm:
            rhythm.return_value.delay.return_value = 0.4
            self.run_cli(simulate=True, rate=0, interval=10)
        self.assertEqual([round(t, 3) for t, _ in self.sent], [0.0, 0.4, 0.8])
        self.assertTrue(all(c.args == (4.0, True)
                            for c in rhythm.return_value.delay.call_args_list))

    def test_simulate_does_not_delay_necessary_chest_pulse(self):
        self.bridge.state.side_effect = lambda: state([shop(ready=self.clock.now >= 0.1)])
        with patch.object(A, "TapRhythm") as rhythm:
            rhythm.return_value.delay.return_value = 10
            self.run_cli(open=True, simulate=True, duration=0.4)
        self.assertEqual(len(self.sent), 2)
        self.assertAlmostEqual(self.sent[1][0], 0.1)
        rhythm.return_value.delay.assert_called_once_with(4.0, True)

    def test_open_only_does_not_use_rhythm(self):
        self.bridge.state.return_value = state([shop(ready=True)])
        with patch.object(A, "TapRhythm") as rhythm:
            self.run_cli(open=True, open_only=True, simulate=True, duration=0.4)
        rhythm.return_value.delay.assert_not_called()
        self.assertEqual(len(self.sent), 1)

    def test_cleanup_error_is_visible_and_other_cleanup_still_runs(self):
        self.pipe.close.side_effect = RuntimeError("close failed")
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = self.run_cli()
        self.assertEqual(result, 1)
        self.assertIn("点击通道清理失败：close failed", errors.getvalue())
        self.bridge.close.assert_called_once()

    def test_session_cleanup_failure_still_closes_bridge_and_retries(self):
        self.bridge.state.side_effect = [RuntimeError("lost process"), state()]
        self.pipe.close.side_effect = [RuntimeError("cancel failed"), None]
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = self.run_cli(duration=0.35)
        self.assertEqual(result, 1)
        self.assertEqual(self.bridge.attach.call_count, 2)
        self.assertEqual(self.bridge.close.call_count, 2)
        self.assertIn("cancel failed", errors.getvalue())

    def test_main_validates_numeric_options_before_process_lookup(self):
        invalid = [("--rate", "-1"), ("--rate", "nan"), ("--interval", "-1"),
                   ("--interval", "inf"), ("--retry", "0"), ("--duration", "-1"),
                   ("--open-cooldown", "-1")]
        with patch.object(A, "find_pid") as find, patch.object(A, "run") as run:
            for flag, value in invalid:
                with self.subTest(flag=flag, value=value), \
                        patch("sys.argv", ["bongo-auto", flag, value]), \
                        contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                    A.main()
                self.assertEqual(exc.exception.code, 2)
            find.assert_not_called()
            run.assert_not_called()

    def test_main_preserves_interval_and_defaults(self):
        with patch("sys.argv", ["bongo-auto", "--interval", "2"]), \
                patch.object(A, "find_pid", return_value=123), \
                patch.object(A, "run", return_value=0) as run:
            self.assertEqual(A.main(), 0)
        args = run.call_args.args[0]
        self.assertEqual(args.interval, 2.0)
        self.assertEqual(args.rate, 4.0)
        self.assertFalse(args.simulate)

    def test_main_accepts_optional_simulation(self):
        with patch("sys.argv", ["bongo-auto", "--simulate"]), \
                patch.object(A, "find_pid", return_value=123), \
                patch.object(A, "run", return_value=0) as run:
            self.assertEqual(A.main(), 0)
        self.assertTrue(run.call_args.args[0].simulate)


if __name__ == "__main__":
    unittest.main()
