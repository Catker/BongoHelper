"""Tests for creative cat formations, text rasterization, worker dispatch, and GUI controls."""
import math
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, patch

import bongo_arrange as A
import test_engine as TE
import test_matchmaking as TM
import test_worker as TW

G, shop = TW.G, TW.shop


class TextTemplateTests(unittest.TestCase):
    def test_ascii_vector_template_bounds_and_aspect(self):
        for text in ("CAT", "cat", "666", "HI!", "♥", "★", "A B"):
            with self.subTest(text=text):
                pts, aspect = A.text_to_template(text)
                self.assertGreaterEqual(len(pts), 10)
                self.assertLessEqual(len(pts), A.MAX_TEMPLATE_POINTS)
                self.assertGreater(aspect, 0.1)
                for x, y in pts:
                    self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0, (x, y))
                    self.assertFalse(math.isnan(x) or math.isnan(y))

    def test_exclamation_dot_survives_subsampling(self):
        pts, _ = A.text_to_template("HI!")
        sampled = [pts[min(int(math.floor((i + 0.5) * len(pts) / 20)), len(pts) - 1)]
                   for i in range(20)]
        self.assertTrue(any(x > 0.85 and y < 0.15 for x, y in sampled))

    def test_empty_and_overlong_text_are_rejected(self):
        for bad in ("", "   ", "A" * (A.MAX_TEXT_LENGTH + 1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                A.text_to_template(bad)

    @unittest.skipUnless(sys.platform == "win32", "Windows GDI test")
    def test_gdi_unicode_text_renders_clean_chinese_skeleton(self):
        pts1, aspect1 = A.text_to_template("猫")
        pts2, aspect2 = A.text_to_template("发财")
        self.assertGreaterEqual(len(pts1), 20)
        self.assertLessEqual(len(pts1), A.MAX_TEMPLATE_POINTS)
        self.assertGreater(aspect2, aspect1 * 1.4)
        for x, y in pts1 + pts2:
            self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)
        # Supplementary Unicode (surrogate pair in UTF-16) must not truncate trailing chars.
        _, aspect_cat = A.text_to_template("🐱")
        _, aspect_cat_a = A.text_to_template("🐱A")
        self.assertGreater(aspect_cat_a, aspect_cat * 1.3)

    def test_thin_bitmap_reduces_thick_bar_and_traces_strokes(self):
        grid = [[0] * 12 for _ in range(12)]
        for r in range(4, 8):
            for c in range(2, 10):
                grid[r][c] = 1
        thinned = A._thin_bitmap(grid)
        self.assertLess(sum(sum(r) for r in thinned), sum(sum(r) for r in grid))
        strokes = A._trace_skeleton_strokes(thinned)
        self.assertTrue(strokes)


class ManagedArrangeTests(unittest.TestCase):
    def reader(self, state=A.IDLE):
        _, proc, _, _ = TM.ManagedSnapshotTests().reader()
        reader = A.ManagedArrange(proc, Mock())
        base = proc.alloc(128)
        static = proc.alloc(24)
        template_arr = proc.alloc(0x20 + A.MAX_TEMPLATE_POINTS * 8)
        proc.write(template_arr + 0x18, struct.pack("<Q", A.MAX_TEMPLATE_POINTS * 2))
        reader.handles = {
            "Instance": {"static_data": static, "offset": 0},
            "TemplateXY": {"static_data": static, "offset": 8},
            "Message": {"static_data": static, "offset": 16},
            "Run": {"member": 1001},
            "Undo": {"member": 1002},
            "SyncAuto": {"member": 1003},
        }
        proc.write(static, struct.pack("<3Q", base, template_arr, 0))
        int_fields = (
            "State", "Serial", "Pattern", "Size", "IncludeMainCat",
            "AutoReflow", "ActiveLayout", "TemplateCount", "TemplateAspect",
            "ArrangedCount", "HiddenCount", "CanUndo", "AppliedPattern",
            "ReflowCount",
        )
        for i, name in enumerate(int_fields):
            reader.handles[name] = {"offset": 16 + 4 * i}
        proc.write(base + 16, struct.pack(
            "<8if5i", state, 3, A.PATTERN_HEART, 1, 0, 1, 1, 0, 1.0, 12, 2, 1, 0, 4))
        return reader, proc, base, template_arr

    def test_companion_paths_and_request_writes_fields_and_template(self):
        expected = Path(A.__file__).parent / "managed" / "BongoArrange.dll"
        self.assertEqual(A.ManagedArrange.assembly_path(), expected)
        with patch.object(sys, "_MEIPASS", "bundle", create=True):
            self.assertEqual(A.ManagedArrange.assembly_path(),
                             Path("bundle/managed/BongoArrange.dll"))

        reader, proc, base, arr = self.reader()
        template = ([(0.1, 0.2), (0.8, 0.9)], 2.5)
        method, inst = reader.request(
            pattern=A.PATTERN_TEXT, size=2, include_main=True,
            auto_reflow=False, template=template, action="Run")
        self.assertEqual((method, inst), (1001, base))
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["Pattern"]["offset"], 4))[0],
                         A.PATTERN_TEXT)
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["Size"]["offset"], 4))[0], 2)
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["IncludeMainCat"]["offset"], 4))[0], 1)
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["AutoReflow"]["offset"], 4))[0], 0)
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["TemplateCount"]["offset"], 4))[0], 2)
        self.assertAlmostEqual(
            struct.unpack("<f", proc.read(base + reader.handles["TemplateAspect"]["offset"], 4))[0], 2.5, places=4)
        coords = struct.unpack("<4f", proc.read(arr + 0x20, 16))
        for actual, wanted in zip(coords, (0.1, 0.2, 0.8, 0.9)):
            self.assertAlmostEqual(actual, wanted, places=5)

    def test_undo_sync_auto_and_direct_auto_reflow_toggle(self):
        reader, proc, base, _ = self.reader()
        self.assertEqual(reader.request(action="Undo"), (1002, base))
        self.assertEqual(reader.request(action="SyncAuto", auto_reflow=True), (1003, base))
        self.assertTrue(reader.set_auto_reflow(False))
        self.assertEqual(struct.unpack("<i", proc.read(base + reader.handles["AutoReflow"]["offset"], 4))[0], 0)
        unloaded = A.ManagedArrange(proc, Mock())
        self.assertFalse(unloaded.set_auto_reflow(False))

    def test_snapshot_reads_fields_and_rejects_tearing_or_bad_state(self):
        reader, proc, base, _ = self.reader(A.SUCCESS)
        snap = reader.snapshot()
        self.assertEqual(snap["state"], A.SUCCESS)
        self.assertEqual(snap["arranged"], 12)
        self.assertEqual(snap["hidden"], 2)
        self.assertTrue(snap["can_undo"])
        self.assertEqual(snap["reflow_count"], 4)

        orig_read = proc.read
        hits = 0

        def tearing(address, size):
            nonlocal hits
            if address == base + reader.handles["Serial"]["offset"]:
                hits += 1
                if hits > 1:
                    return struct.pack("<i", 99)
            return orig_read(address, size)

        proc.read = tearing
        with self.assertRaises(OSError):
            reader.snapshot()

        bad_reader, _, _, _ = self.reader(99)
        with self.assertRaises(OSError):
            bad_reader.snapshot()


class BridgeArrangeTests(unittest.TestCase):
    def test_busy_dispatcher_blocks_arm_arrange_and_close_stops_auto_reflow(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge._marker = bridge.proc.alloc(TE.E.M_SIZE)
        bridge._arrange = Mock()
        bridge._arrange.handles = {"AutoReflow": {"offset": 36}}
        bridge._arrange.request.return_value = (101, 202)

        self.assertTrue(bridge.arrange_loaded())
        self.assertFalse(bridge.arm_arrange(pattern=A.PATTERN_HEART))
        bridge._shop_installed = True
        for field in (TE.E.M_ARMED, TE.E.M_ACTIVE):
            bridge.proc.write(bridge._marker + field, struct.pack("<Q", 1))
            self.assertFalse(bridge.arm_arrange(pattern=A.PATTERN_HEART))
            bridge.proc.write(bridge._marker + field, bytes(8))
        bridge._arrange.request.assert_not_called()

        bridge._arm_call = Mock(return_value=True)
        self.assertTrue(bridge.arm_arrange(pattern=A.PATTERN_CAT_FACE, size=2, include_main=True))
        bridge._arm_call.assert_called_once_with(101, 202)

        receiver = bridge._arrange
        bridge.close()
        receiver.set_auto_reflow.assert_called_once_with(False)
        self.assertIsNone(bridge._arrange)
        self.assertFalse(bridge.arrange_loaded())


class WorkerArrangeTests(unittest.TestCase):
    setUp = TW.WorkerTests.setUp
    events = TW.WorkerTests.events

    def _wire_arrange(self, snapshot=None):
        self.snap = {
            "state": A.SUCCESS, "serial": 1, "pattern": A.PATTERN_HEART, "size": 1,
            "include_main": False, "auto_reflow": True, "active_layout": True,
            "arranged": 14, "hidden": 1, "can_undo": True, "applied_pattern": A.PATTERN_HEART,
            "reflow_count": 0, "message": "arranged", "receiver": 777,
        }
        if snapshot:
            self.snap.update(snapshot)
        self._loaded = False

        def arm(**kw):
            self._loaded = True
            self.bridge.record("arm_arrange", kw)
            return True

        self.bridge.snapshot["pets"] = 1
        self.bridge.arrange_loaded = Mock(side_effect=lambda: self._loaded)
        self.bridge.arrange_state = Mock(side_effect=lambda: dict(self.snap))
        self.bridge.arm_arrange = Mock(side_effect=arm)
        self.bridge.set_arrange_auto_reflow = Mock(return_value=True)
        self.worker.set_opt(taps=False, open=False)

    def test_arrange_happy_path_undo_and_auto_reflow_notification(self):
        self._wire_arrange()
        self.worker._tick()  # attach + mark arrange_available
        self.events()

        self.worker.request_arrange(pattern=A.PATTERN_CAT_FACE, size=2,
                                    include_main=True, auto_reflow=True)
        self.worker._tick()  # dispatch
        self.assertEqual(self.pipe.amounts, [1])
        self.bridge.open_stats = {"clicked": 1}
        self.snap["applied_pattern"] = A.PATTERN_CAT_FACE
        self.worker._tick()  # receipt + snapshot
        evts = self.events()
        arr = [e for e in evts if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertTrue(arr["can_undo"])
        self.assertIn("猫头轮廓", arr["text"])
        self.assertIn("14 只猫", arr["text"])

        # Simulate background Unity coroutine reflow when a teammate joins
        self.snap.update(arranged=15, reflow_count=1)
        self.worker._arrange_last_poll = -float("inf")
        self.worker._tick()
        evts = self.events()
        arr = [e for e in evts if e["kind"] == "arrange"][-1]
        self.assertIn("自动重排", arr["text"])
        self.assertIn("15 只猫", arr["text"])

        # Toggle auto-reflow OFF directly without sending a pipe tap
        sent_before = len(self.pipe.amounts)
        self.worker.set_arrange_auto_reflow(False)
        self.worker._tick()
        self.bridge.set_arrange_auto_reflow.assert_called_with(False)
        self.assertEqual(len(self.pipe.amounts), sent_before)

        # Toggle auto-reflow back ON while active_layout=True dispatches SyncAuto
        self.bridge.open_stats = {}
        self.worker.set_arrange_auto_reflow(True)
        self.worker._tick()
        self.assertEqual(self.bridge.arm_arrange.call_args.kwargs["action"], "SyncAuto")
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()

        # Undo restores previous positions and disables can_undo
        self.bridge.open_stats = {}
        self.worker.request_arrange(undo=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.snap.update(state=A.SUCCESS, arranged=15, can_undo=False, active_layout=False, message="restored")
        self.worker._tick()
        evts = self.events()
        arr = [e for e in evts if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["can_undo"])
        self.assertIn("恢复", arr["text"])

    def test_empty_blocked_and_disconnect_outcomes(self):
        self._wire_arrange({"state": A.EMPTY, "arranged": 0, "can_undo": False, "message": "all_hidden"})
        self.worker._tick()
        self.worker.request_arrange(pattern=A.PATTERN_STAR)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertIn("均已隐藏", arr["text"])

        self.bridge.open_stats = {}
        self.snap.update(state=A.BLOCKED, message="lobby_loading")
        self.worker.request_arrange(pattern=A.PATTERN_RING)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertIn("加载中", arr["text"])

        self.bridge.open_stats = {}
        self.worker.request_arrange(pattern=A.PATTERN_ARCH)
        self.worker._close_session()
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertIn("断开", arr["text"])

    def test_custom_text_arrange_passes_template_and_rejects_empty_text(self):
        self._wire_arrange()
        self.worker._tick()
        with self.assertRaises(ValueError):
            self.worker.request_arrange(pattern=A.PATTERN_TEXT, text="   ")
        self.worker.request_arrange(pattern=A.PATTERN_TEXT, text="CAT")
        self.worker._tick()
        kwargs = self.bridge.arm_arrange.call_args.kwargs
        self.assertEqual(kwargs["pattern"], A.PATTERN_TEXT)
        self.assertIsNotNone(kwargs["template"])
        self.assertGreater(len(kwargs["template"][0]), 10)

    def test_arrange_waits_for_pets_quiet_window_without_sending_tap(self):
        self._wire_arrange()
        self.worker._tick()
        self.worker.request_pets(10000)
        self.worker.request_arrange(pattern=A.PATTERN_HEART)
        self.worker._tick()
        # Pets owns the tick; arrange must NOT arm or send a +1 tap while Pets is queued.
        self.bridge.arm_arrange.assert_not_called()

    def test_arrange_rejected_when_disconnected_or_in_recovery(self):
        self._wire_arrange()
        with self.assertRaises(ValueError):
            self.worker.request_arrange(pattern=A.PATTERN_HEART)
        self.worker._tick()
        self.worker._exchange_health_active = True
        with self.assertRaises(ValueError):
            self.worker.request_arrange(pattern=A.PATTERN_HEART)

    def test_sync_auto_never_overwrites_concurrent_manual_arrange(self):
        self._wire_arrange()
        self._loaded = True
        self.worker._tick()
        self.events()

        def enqueue_during_snapshot():
            self.worker.request_arrange(pattern=A.PATTERN_STAR)
            return dict(self.snap)

        self.bridge.arrange_state = Mock(side_effect=enqueue_during_snapshot)
        self.worker.set_arrange_auto_reflow(True)
        self.assertFalse(self.worker._sync_arrange_auto())
        with self.worker.lock:
            self.assertIsNotNone(self.worker._arrange_request)
            self.assertEqual(self.worker._arrange_request["action"], "Run")
            self.assertEqual(self.worker._arrange_request["pattern"], A.PATTERN_STAR)

    def test_housekeeping_stops_auto_reflow_and_expires_queue_during_exchange(self):
        self._wire_arrange()
        self._loaded = True
        self.worker._tick()
        self.events()
        self.worker.exchange_pending = True
        self.worker.set_arrange_auto_reflow(False)
        self.worker._service_arrange_housekeeping()
        self.bridge.set_arrange_auto_reflow.assert_called_once_with(False)

        self.worker.request_arrange(pattern=A.PATTERN_HEART)
        with self.worker.lock:
            self.worker._arrange_request["created"] -= G.ARRANGE_QUEUE_TIMEOUT + 1.0
        self.worker._service_arrange_housekeeping()
        with self.worker.lock:
            self.assertIsNone(self.worker._arrange_request)
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertIn("超时", arr["text"])

    def test_dispatch_timeout_waits_while_unity_call_is_active(self):
        self._wire_arrange()
        self.worker._tick()
        self.events()
        self.worker.request_arrange(pattern=A.PATTERN_HEART)
        self.worker._tick()  # dispatch
        with self.worker.lock:
            self.worker._arrange_request["armed_at"] -= G.DISPATCH_TIMEOUT + 1.0
        self.bridge.open_stats = {"clicked": 0, "active": 1}
        self.worker._tick()
        # Still in-flight: must NOT drop the request yet.
        with self.worker.lock:
            self.assertIsNotNone(self.worker._arrange_request)
            self.assertEqual(self.worker._arrange_request["phase"], "dispatched")
        # Once the active call finishes, receipt completes normally.
        self.bridge.open_stats = {"clicked": 1, "active": 0}
        self.worker._tick()
        with self.worker.lock:
            self.assertIsNone(self.worker._arrange_request)
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertIn("已摆好", arr["text"])

    def test_master_toggle_off_pauses_reflow_cancels_queued_and_resumes_on_reopen(self):
        self._wire_arrange()
        self.worker._tick()
        self.events()

        # Run an arrange with auto_reflow=True.
        self.worker.set_arrange_enabled(True)
        self.worker.request_arrange(pattern=A.PATTERN_HEART, auto_reflow=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        self.events()

        # Turning master switch OFF stops auto-reflow with zero pipe taps and keeps preference.
        sent_before = len(self.pipe.amounts)
        self.worker.set_arrange_enabled(False)
        self.worker._tick()
        self.assertFalse(self.worker.opts["arrange"])
        self.assertTrue(self.worker._arrange_auto_reflow)
        self.bridge.set_arrange_auto_reflow.assert_called_with(False)
        self.assertEqual(len(self.pipe.amounts), sent_before)

        # Turning master switch back ON resumes auto-reflow via SyncAuto.
        self.bridge.open_stats = {}
        self.worker.set_arrange_enabled(True)
        self.worker._tick()
        self.assertEqual(self.bridge.arm_arrange.call_args.kwargs["action"], "SyncAuto")
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        logs = [e["text"] for e in self.events() if e["kind"] == "log"]
        self.assertTrue(any("已恢复人数变动自动重排" in t for t in logs))

        # Turning master switch OFF while a request is still queued cancels it cleanly.
        self.worker.request_arrange(pattern=A.PATTERN_STAR)
        self.worker.set_arrange_enabled(False)
        with self.worker.lock:
            self.assertIsNone(self.worker._arrange_request)
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])

    def test_master_toggle_off_during_in_flight_run_disables_auto_reflow_on_completion(self):
        self._wire_arrange()
        self.worker._tick()
        self.events()
        self.worker.set_arrange_enabled(True)
        self.worker.request_arrange(pattern=A.PATTERN_HEART, auto_reflow=True)
        self.worker._tick()  # dispatched
        self.worker.set_arrange_enabled(False)
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()  # receipt completes while master switch is OFF
        self.bridge.set_arrange_auto_reflow.assert_called_with(False)
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertNotIn("变动自动重排", arr["text"])

    def test_replacement_request_during_arm_is_not_clobbered_by_cancelled_request(self):
        self._wire_arrange()
        self.worker._tick()
        self.events()
        self.worker.set_arrange_enabled(True)
        self.worker.request_arrange(pattern=A.PATTERN_HEART)

        orig_arm = self.bridge.arm_arrange.side_effect
        interleaved = False

        def arm_with_replacement(**kw):
            nonlocal interleaved
            if not interleaved:
                interleaved = True
                self.worker.set_arrange_enabled(False)
                self.worker.set_arrange_enabled(True)
                self.worker.request_arrange(pattern=A.PATTERN_STAR)
            return orig_arm(**kw)

        self.bridge.arm_arrange = Mock(side_effect=arm_with_replacement)
        self.worker._tick()  # Heart arming is cancelled instead of dispatching over Star
        self.assertEqual(self.pipe.amounts, [])
        with self.worker.lock:
            self.assertEqual(self.worker._arrange_request["pattern"], A.PATTERN_STAR)
            self.assertEqual(self.worker._arrange_request["phase"], "queued")

        # Next tick dispatches Star and completes Star cleanly.
        self.worker._tick()
        self.assertEqual(self.pipe.amounts, [1])
        self.assertEqual(self.bridge.arm_arrange.call_args.kwargs["pattern"], A.PATTERN_STAR)
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        arr = [e for e in self.events() if e["kind"] == "arrange"][-1]
        self.assertFalse(arr["busy"])
        self.assertIn("五角星", arr["text"])

    def test_auto_reflow_off_cancels_queued_sync_auto(self):
        self._wire_arrange()
        self.worker._tick()
        self.worker.set_arrange_enabled(True)
        self.worker.request_arrange(pattern=A.PATTERN_HEART, auto_reflow=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        self.worker.set_arrange_enabled(False)
        self.worker._tick()
        self.events()
        self.bridge.open_stats = {}

        # Queue SyncAuto while pipe cannot connect, then turn auto_reflow OFF before pipe recovers.
        self.pipe.connect_ok = False
        self.worker.set_arrange_enabled(True)
        self.worker._tick()
        with self.worker.lock:
            self.assertEqual(self.worker._arrange_request["action"], "SyncAuto")
            self.assertEqual(self.worker._arrange_request["phase"], "queued")
        sent_before = len(self.pipe.amounts)
        self.worker.set_arrange_auto_reflow(False)
        with self.worker.lock:
            self.assertIsNone(self.worker._arrange_request)
        self.pipe.connect_ok = True
        self.worker._tick()
        self.assertEqual(len(self.pipe.amounts), sent_before)

    def test_reflow_poll_does_not_emit_busy_false_over_new_request(self):
        self._wire_arrange()
        self.worker._tick()
        self.worker.set_arrange_enabled(True)
        self.worker.request_arrange(pattern=A.PATTERN_HEART, auto_reflow=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        self.events()

        def snapshot_with_concurrent_request():
            self.worker.request_arrange(pattern=A.PATTERN_STAR)
            return dict(self.snap, reflow_count=1)

        self.bridge.arrange_state = Mock(side_effect=snapshot_with_concurrent_request)
        self.worker._arrange_last_poll = -float("inf")
        self.worker._poll_arrange_reflow()
        busy_events = [e["busy"] for e in self.events() if e["kind"] == "arrange"]
        self.assertEqual(busy_events, [True])


class GuiArrangeTests(unittest.TestCase):
    def _mock_app(self):
        app = G.App.__new__(G.App)
        app.worker = Mock()
        app.events = Mock()
        app._game_attached = False
        app._exchange_alert = ""
        app._arrange_pattern = A.PATTERN_HEART
        app._arrange_size = 1
        app._arrange_include_main = False
        app._arrange_auto_reflow = True
        app._arrange_busy = False
        app._arrange_can_undo = False
        app._arrange_settings_packed = False
        app._arrange_text_packed = False
        app._arrange_status_packed = False
        app.var_arrange = Mock()
        app.var_arrange.get.return_value = False
        app.arrange_card = Mock()
        app.arrange_settings = Mock()
        app.arrange_btn = Mock()
        app.arrange_undo_btn = Mock()
        app.arrange_pattern_btns = {pid: Mock() for pid, _, _ in A.PATTERNS}
        app.arrange_size_btns = {sid: Mock() for sid, _, _ in A.SIZES}
        app.arrange_main_btn = Mock()
        app.arrange_auto_btn = Mock()
        app.arrange_text_bar = Mock()
        app.arrange_opts_bar = Mock()
        app.arrange_text_entry = Mock()
        app.arrange_text_chip_btns = {chip: Mock() for chip in G.ARRANGE_TEXT_PRESETS}
        app.arrange_status_lbl = Mock()
        app.var_arrange_text = Mock()
        app.var_arrange_text.get.return_value = "CAT"
        app.dot = Mock()
        app.dot_id = 1
        app.status_lbl = Mock()
        app.log = Mock()
        app.var_follow_log = Mock(get=Mock(return_value=True))
        app.log.yview.return_value = (0.0, 1.0)
        app.log.index.return_value = "1.0"
        app.teammates_connected = False
        app._runtime_log = None
        return app

    def test_arrange_card_controls_text_toggle_and_status_sync(self):
        app = self._mock_app()
        app._sync_arrange_visibility()
        app._refresh_arrange_controls()
        self.assertFalse(app._arrange_settings_packed)
        app.arrange_settings.pack.assert_not_called()
        self.assertEqual(app.arrange_btn.configure.call_args.kwargs["state"], "disabled")
        self.assertEqual(app.arrange_undo_btn.configure.call_args.kwargs["state"], "disabled")

        # While switched OFF, even when attached, arrange/undo actions are ignored.
        app._handle({"kind": "status", "attached": True})
        self.assertEqual(app.arrange_btn.configure.call_args.kwargs["state"], "disabled")
        app._on_arrange()
        app.worker.request_arrange.assert_not_called()

        # Turning the master switch ON reveals settings and enables arrange button.
        app.var_arrange.get.return_value = True
        app._on_arrange_toggle()
        self.assertTrue(app._arrange_settings_packed)
        app.arrange_settings.pack.assert_called_once_with(fill="x")
        app.worker.set_arrange_enabled.assert_called_once_with(True)
        self.assertEqual(app.arrange_btn.configure.call_args.kwargs["state"], "normal")

        # Selecting Aa 摆字 packs the text bar; preset updates text.
        app._select_arrange_pattern(A.PATTERN_TEXT)
        self.assertTrue(app._arrange_text_packed)
        app.arrange_text_bar.pack.assert_called_once()
        app._select_arrange_text_preset("666")
        app.var_arrange_text.set.assert_called_once_with("666")
        app.var_arrange_text.get.return_value = "666"

        # Clicking arrange dispatches with selected options.
        app._select_arrange_size(2)
        app._toggle_arrange_main()
        app._on_arrange()
        app.worker.request_arrange.assert_called_once_with(
            pattern=A.PATTERN_TEXT, size=2, include_main=True,
            auto_reflow=True, text="666", undo=False)

        # Arrange completion enables Undo button and shows status text.
        app._handle({"kind": "arrange", "busy": False, "can_undo": True,
                     "text": "已摆好 摆字「666」（18 只猫）", "level": "good"})
        self.assertEqual(app.arrange_undo_btn.configure.call_args.kwargs["state"], "normal")
        self.assertIn("666", app.arrange_status_lbl.configure.call_args.kwargs["text"])

        # Toggling auto-reflow updates worker directly.
        app._toggle_arrange_auto()
        app.worker.set_arrange_auto_reflow.assert_called_once_with(False)

        # Switching back to Heart unpacks text bar.
        app._select_arrange_pattern(A.PATTERN_HEART)
        self.assertFalse(app._arrange_text_packed)
        app.arrange_text_bar.pack_forget.assert_called_once()

        # Turning the master switch OFF hides settings and notifies worker.
        app.var_arrange.get.return_value = False
        app._on_arrange_toggle()
        self.assertFalse(app._arrange_settings_packed)
        app.arrange_settings.pack_forget.assert_called_once()
        app.worker.set_arrange_enabled.assert_called_with(False)
        self.assertEqual(app.arrange_btn.configure.call_args.kwargs["state"], "disabled")
        self.assertEqual(app.arrange_undo_btn.configure.call_args.kwargs["state"], "disabled")
        app._on_arrange_undo()
        self.assertEqual(app.worker.request_arrange.call_count, 1)

        # Disconnect keeps both buttons disabled and clears undo.
        app._handle({"kind": "status", "attached": False})
        self.assertEqual(app.arrange_btn.configure.call_args.kwargs["state"], "disabled")
        self.assertEqual(app.arrange_undo_btn.configure.call_args.kwargs["state"], "disabled")

        # opts event with "arrange" syncs switch visibility as well.
        app.switches = {"arrange": Mock()}
        app.worker.lock = TW.threading.Lock()
        app.worker.opts = {"arrange": True}
        app.var_arrange.get.return_value = True
        app._handle({"kind": "opts", "arrange": True})
        app.switches["arrange"].sync.assert_called_once_with(True)
        self.assertTrue(app._arrange_settings_packed)

    def test_real_tk_arrange_card_hidden_by_default_and_toggles_visibility(self):
        import tkinter as tk
        import bongo_gui as real_gui
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        try:
            app = real_gui.App.__new__(real_gui.App)
            app.root = root
            app._started_at = 0.0
            app._runtime_seconds = 0
            app._runtime_log = Mock(available=False)
            app._game_attached = False
            app._exchange_alert = ""
            app._active_log_tab = "run"
            app._exchange_count = 0
            app._exchange_unread = False
            app._exchange_unread_level = "muted"
            app._copy_reset_after = None
            app._root_titlebar_after = None
            app._members_titlebar_after = None
            app.events = real_gui.queue.Queue()
            app.worker = Mock()
            app.teammates = []
            app.gift_members = frozenset()
            app.gift_all = False
            app.teammates_connected = False
            app.teammates_error = ""
            app.members_window = None
            app.member_vars = {}
            app.member_widgets = {}
            app._member_roster_key = None
            app._pets_busy = False
            app._pets_ready = False
            app._arrange_pattern = A.PATTERN_HEART
            app._arrange_size = 1
            app._arrange_include_main = False
            app._arrange_auto_reflow = True
            app._arrange_busy = False
            app._arrange_can_undo = False
            app._build()
            root.update_idletasks()

            self.assertIn("arrange", app.switches)
            self.assertFalse(app.var_arrange.get())
            self.assertFalse(app._arrange_settings_packed)
            self.assertEqual(app.arrange_settings.winfo_manager(), "")
            collapsed_h = app.arrange_card.winfo_reqheight()

            # Toggle ON via ToggleSwitch._toggle(): settings become packed & taller.
            app.switches["arrange"]._toggle()
            root.update_idletasks()
            self.assertTrue(app.var_arrange.get())
            self.assertTrue(app._arrange_settings_packed)
            self.assertEqual(app.arrange_settings.winfo_manager(), "pack")
            expanded_h = app.arrange_card.winfo_reqheight()
            self.assertGreater(expanded_h, collapsed_h + 60)
            app.worker.set_arrange_enabled.assert_called_with(True)

            # Showing status text while anchored reveals the bottom status line too.
            app._select_arrange_pattern(A.PATTERN_TEXT)
            app._handle({"kind": "arrange", "busy": False, "can_undo": True,
                         "text": "已摆好 摆字「CAT」（14 只猫）", "level": "good"})
            root.update()
            self.assertTrue(app._arrange_status_packed)
            self.assertEqual(app.controls_canvas.yview()[1], 1.0)

            # Toggle OFF via ToggleSwitch._toggle(): settings hide again.
            app.switches["arrange"]._toggle()
            root.update_idletasks()
            self.assertFalse(app.var_arrange.get())
            self.assertFalse(app._arrange_settings_packed)
            self.assertEqual(app.arrange_settings.winfo_manager(), "")
            self.assertEqual(app.arrange_card.winfo_reqheight(), collapsed_h)
            app.worker.set_arrange_enabled.assert_called_with(False)
        finally:
            if getattr(app, "_root_titlebar_after", None):
                try:
                    root.after_cancel(app._root_titlebar_after)
                except Exception:
                    pass
            root.destroy()


if __name__ == "__main__":
    unittest.main()
