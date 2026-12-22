"""Pure fake Win32 I/O and fake-clock coverage for the lightweight entrypoint."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

import bongo_autopick as A
import bongo_pipe as P


def error(code):
    return P.pywintypes.error(code, "mock", "mock failure")


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        if seconds <= 0:
            raise AssertionError("polling must allow time to advance")
        self.sleeps.append(seconds)
        if len(self.sleeps) > 1000:
            raise AssertionError("loop did not stop")
        self.now += seconds


class AutopickTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.pipe = P.TapPipe()
        self.sent = []
        self.output = io.StringIO()
        self.errors = io.StringIO()
        self.connect = Mock(return_value=0)
        self.wait = Mock(return_value=P.win32event.WAIT_OBJECT_0)
        self.cancel = Mock()
        self.close = Mock()
        self.write = Mock(side_effect=self.write_frame)
        self.result = Mock(side_effect=self.complete)
        patches = (
            patch.object(A, "TapPipe", return_value=self.pipe),
            patch.object(A, "cursor_pos", return_value=(10, 20)),
            patch.object(A, "game_running", side_effect=AssertionError("process lookup forbidden")),
            patch.object(A.time, "monotonic", side_effect=lambda: self.clock.now),
            patch.object(A.time, "sleep", side_effect=self.clock.sleep),
            # Logging uses wall time internally; keep it unrelated to the
            # scheduling clock so deadline tests still require monotonic().
            patch.object(A.time, "time", return_value=-1000000000),
            patch.object(P.win32pipe, "CreateNamedPipe", return_value=101),
            patch.object(P.win32pipe, "ConnectNamedPipe", self.connect),
            patch.object(P.pywintypes, "OVERLAPPED", side_effect=lambda: types.SimpleNamespace(hEvent=0)),
            patch.object(P.win32event, "CreateEvent", return_value=202),
            patch.object(P.win32event, "WaitForSingleObject", self.wait),
            patch.object(P.win32event, "ResetEvent"),
            patch.object(P.win32file, "WriteFile", self.write),
            patch.object(P.win32file, "GetOverlappedResult", self.result),
            patch.object(P.win32file, "CloseHandle", self.close),
            patch.object(P, "_cancel_io", self.cancel),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def write_frame(self, handle, buffer, ov):
        self.sent.append((self.clock.now, buffer))
        return 0, len(buffer)

    def complete(self, handle, ov, wait):
        if wait:
            raise error(P.ERROR_OPERATION_ABORTED)
        return len(self.pipe._buffer or b"")

    def serve(self, **kw):
        args = dict(taps=1, interval=0.25, duration=1.0, verbose=False)
        args.update(kw)
        with contextlib.redirect_stdout(self.output), contextlib.redirect_stderr(self.errors):
            return A.serve(**args)

    def test_fixed_mode_keeps_four_hz_and_completed_count(self):
        self.assertEqual(self.serve(), 0)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.pipe.frames, 4)
        for (before, _), (after, _) in zip(self.sent, self.sent[1:]):
            self.assertAlmostEqual(after - before, 0.25)
        self.assertAlmostEqual(self.clock.now, 1.0)
        self.cancel.assert_not_called()

    def test_no_client_expires_and_cancels_pending_connect(self):
        self.connect.return_value = P.ERROR_IO_PENDING
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertEqual(self.serve(duration=0.12), 0)
        self.assertAlmostEqual(self.clock.now, 0.12)
        self.write.assert_not_called()
        self.cancel.assert_called_once_with(101)
        self.result.assert_called_once()
        self.assertTrue(self.result.call_args.args[2])
        self.assertEqual(self.close.call_count, 2)
        self.assertIsNone(self.pipe._ov)

    def test_once_no_client_obeys_deadline_and_reports_no_completion(self):
        self.connect.return_value = P.ERROR_IO_PENDING
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertEqual(self.serve(duration=0.13, once=True), 1)
        self.assertAlmostEqual(self.clock.now, 0.13)
        self.write.assert_not_called()
        self.cancel.assert_called_once_with(101)
        self.assertIn("没能发出去", self.errors.getvalue())

    def test_write_backpressure_preserves_buffer_until_expiry(self):
        self.write.side_effect = None
        self.write.return_value = P.ERROR_IO_PENDING, 0
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertEqual(self.serve(duration=0.4), 0)
        self.write.assert_called_once()
        self.assertEqual(self.pipe.frames, 0)
        self.cancel.assert_called_once_with(101)
        self.assertAlmostEqual(self.clock.now, 0.4)
        self.assertIsNone(self.pipe._buffer)

    def test_once_waits_for_write_completion_without_queuing_second_frame(self):
        self.write.side_effect = None
        self.write.return_value = P.ERROR_IO_PENDING, 0
        self.wait.side_effect = lambda event, timeout: (
            P.win32event.WAIT_OBJECT_0 if self.clock.now >= 0.15 else P.win32event.WAIT_TIMEOUT)
        self.assertEqual(self.serve(once=True), 0)
        self.write.assert_called_once()
        self.assertEqual(self.pipe.frames, 1)
        self.assertAlmostEqual(self.clock.now, 0.15)
        self.cancel.assert_not_called()

    def test_once_pending_write_can_be_cancelled_at_deadline(self):
        self.write.side_effect = None
        self.write.return_value = P.ERROR_IO_PENDING, 0
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertEqual(self.serve(once=True, duration=0.12), 1)
        self.write.assert_called_once()
        self.cancel.assert_called_once_with(101)
        self.assertEqual(self.pipe.frames, 0)

    def test_reconnects_after_broken_write(self):
        self.write.side_effect = [error(109), (0, 4)]
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertEqual(self.serve(once=True), 0)
        self.assertEqual(self.write.call_count, 2)
        self.assertEqual(self.pipe.frames, 1)
        self.assertEqual(self.connect.call_count, 2)

    def test_simulation_only_changes_continuous_schedule(self):
        with patch.object(A, "TapRhythm") as rhythm:
            rhythm.return_value.delay.return_value = 0.4
            self.assertEqual(self.serve(simulate=True), 0)
        self.assertEqual(len(self.sent), 3)
        self.assertTrue(all(c.args == (4.0, True)
                            for c in rhythm.return_value.delay.call_args_list))
        for (before, _), (after, _) in zip(self.sent, self.sent[1:]):
            self.assertAlmostEqual(after - before, 0.4)

    def test_once_simulation_sends_immediately_without_rhythm(self):
        with patch.object(A, "TapRhythm") as rhythm:
            self.assertEqual(self.serve(once=True, simulate=True), 0)
        rhythm.return_value.delay.assert_not_called()
        self.assertEqual(self.sent[0][0], 0.0)

    def test_close_failure_is_reported_and_failed_reference_retained(self):
        self.close.side_effect = lambda handle: (
            (_ for _ in ()).throw(OSError("denied")) if handle == 101 else None)
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertEqual(self.serve(once=True), 1)
        self.assertEqual(self.pipe._pipe, 101)
        self.assertIsNone(self.pipe._ov)
        self.assertIn("清理失败", self.errors.getvalue())

    def test_interrupt_closes_pending_connection(self):
        self.connect.return_value = P.ERROR_IO_PENDING
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        with patch.object(A.time, "sleep", side_effect=KeyboardInterrupt):
            self.assertEqual(self.serve(), 0)
        self.cancel.assert_called_once_with(101)

    def test_invalid_serve_parameters_rejected_before_io(self):
        for kw in ({"taps": True}, {"taps": -1}, {"taps": 0x80000000},
                   {"interval": 0}, {"interval": float("nan")}, {"duration": -1}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.serve(**kw)
        self.connect.assert_not_called()
        self.write.assert_not_called()

    def test_main_validates_before_process_lookup(self):
        with patch.object(A, "game_running") as running, patch.object(A, "serve") as serve:
            for flag, value in (("--taps", "-1"), ("--taps", "2147483648"),
                                ("--rate", "-1"), ("--rate", "nan"),
                                ("--duration", "inf"), ("--duration", "-1")):
                with self.subTest(flag=flag, value=value), \
                        patch("sys.argv", ["autopick", flag, value]), \
                        contextlib.redirect_stderr(self.errors), self.assertRaises(SystemExit):
                    A.main()
            running.assert_not_called()
            serve.assert_not_called()

    def test_main_once_keeps_deadline_and_simulation_options(self):
        with patch("sys.argv", ["autopick", "--once", "--duration", "0.2", "--simulate"]), \
                patch.object(A, "serve", return_value=0) as serve:
            self.assertEqual(A.main(), 0)
        serve.assert_called_once_with(1, 0.25, 0.2, True, once=True, simulate=True)

    def test_main_default_and_zero_rate_keep_fixed_four_hz(self):
        for argv in (["autopick"], ["autopick", "--rate", "0"]):
            with self.subTest(argv=argv), patch("sys.argv", argv), \
                    patch.object(A, "game_running", return_value=True), \
                    patch.object(A, "serve", return_value=0) as serve:
                self.assertEqual(A.main(), 0)
            serve.assert_called_once_with(1, 0.25, 0, True, once=False, simulate=False)


class LightweightImportsTests(unittest.TestCase):
    def test_pipe_and_autopick_import_without_engine_tk_or_keystone(self):
        forbidden = {"bongo_engine": None, "bongo_proc": None, "bongo_core": None,
                     "keystone": None, "tkinter": None}
        pipe_spec = importlib.util.spec_from_file_location("_lightweight_pipe", Path(P.__file__))
        pipe = importlib.util.module_from_spec(pipe_spec)
        auto_spec = importlib.util.spec_from_file_location("_lightweight_autopick", Path(A.__file__))
        auto = importlib.util.module_from_spec(auto_spec)
        with patch.dict(sys.modules, forbidden):
            pipe_spec.loader.exec_module(pipe)
            with patch.dict(sys.modules, {"bongo_pipe": pipe}):
                auto_spec.loader.exec_module(auto)
        self.assertEqual(pipe.PIPE_PATH, r"\\.\pipe\BongoCatxTheFarmerWasReplaced")
        self.assertIs(auto.TapPipe, pipe.TapPipe)


if __name__ == "__main__":
    unittest.main()
