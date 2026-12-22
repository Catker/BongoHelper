"""Exchange coordination, native result reconciliation and independent GUI logs."""
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import bongo_exchange as X
from bongo_log import RuntimeLog
import test_matchmaking as TM
import test_worker as TW
import test_engine as TE

G, shop = TW.G, TW.shop


class SnapshotTests(unittest.TestCase):
    def reader(self, state=X.IDLE):
        _, proc, instance, _ = TM.ManagedSnapshotTests().reader()
        proc.identity = lambda: (10, 20)
        reader = X.ManagedExchange(proc, Mock())
        base = proc.alloc(64)
        static = proc.alloc(24)
        reader.handles = {
            "Instance": {"static_data": static, "offset": 0},
            "Message": {"static_data": static, "offset": 8},
            "OutputName": {"static_data": static, "offset": 16},
        }
        proc.write(static, struct.pack("<Q", base) + bytes(16))
        for i, name in enumerate(("State", "Serial", "Completed", "CosmeticSpare",
                                   "EmoteSpare", "OutputId", "Submitted",
                                   "OutputOwnedBefore")):
            reader.handles[name] = {"offset": 16 + 4 * i}
        proc.write(base + 16, struct.pack("<8i", state, 4, 2, 11, 9, 42, 1, 0))
        return reader, proc, base

    def test_snapshot_retains_process_and_pinned_receiver_identity(self):
        reader, _, base = self.reader(X.SUCCESS)
        result = reader.snapshot()
        self.assertEqual(result["state"], X.SUCCESS)
        self.assertEqual(result["Completed"], 2)
        self.assertEqual(result["identity"], ((10, 20), base))
        self.assertEqual(result["CosmeticSpare"], 11)
        self.assertEqual(result["OutputOwnedBefore"], 0)
        self.assertEqual(result["output"], "")

    def test_snapshot_reads_owned_and_unknown_output_baselines(self):
        reader, proc, base = self.reader(X.SUCCESS)
        for owned in (1, -1):
            with self.subTest(owned=owned):
                proc.write(base + reader.handles["OutputOwnedBefore"]["offset"],
                           struct.pack("<i", owned))
                self.assertEqual(reader.snapshot()["OutputOwnedBefore"], owned)

    def test_changing_serial_or_state_is_not_a_terminal_receipt(self):
        reader, proc, base = self.reader()
        original = proc.read
        count = 0

        def read(address, size):
            nonlocal count
            if address == base + 20:
                count += 1
                if count > 1:
                    return struct.pack("<i", 5)
            return original(address, size)
        proc.read = read
        with self.assertRaises(OSError):
            reader.snapshot()

    def test_invalid_state_and_oversized_message_are_rejected(self):
        reader, _, _ = self.reader(99)
        with self.assertRaises(OSError):
            reader.snapshot()
        reader, proc, _ = self.reader()
        text = proc.alloc(24)
        proc.write(text + 16, struct.pack("<i", 4097))
        proc.write(reader._static_slot("Message"), struct.pack("<Q", text))
        with self.assertRaises(RuntimeError):
            reader.snapshot()

    def test_source_and_packaged_companion_paths_and_request(self):
        expected = Path(X.__file__).parent / "managed" / "BongoExchangeV5.dll"
        self.assertEqual(X.ManagedExchange.assembly_path(), expected)
        with patch.object(sys, "_MEIPASS", "bundle", create=True):
            self.assertEqual(X.ManagedExchange.assembly_path(),
                             Path("bundle/managed/BongoExchangeV5.dll"))
        self.assertEqual(X.ManagedExchange.CLASS, "DuplicateExchangeV5")
        reader, _, base = self.reader()
        reader.handles["Run"] = {"member": 123}
        self.assertEqual(reader.request(), (123, base))


class EngineBridgeTests(unittest.TestCase):
    def test_busy_dispatcher_cannot_be_overwritten_by_an_exchange(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge._marker = bridge.proc.alloc(TE.E.M_SIZE)
        bridge._exchange = Mock()
        bridge._exchange.request.return_value = (100, 200)
        self.assertFalse(bridge.arm_exchange())
        bridge._shop_installed = True
        for field in (TE.E.M_ARMED, TE.E.M_ACTIVE):
            bridge.proc.write(bridge._marker + field, struct.pack("<Q", 1))
            self.assertFalse(bridge.arm_exchange())
            bridge.proc.write(bridge._marker + field, bytes(8))
        bridge._exchange.request.assert_not_called()
        bridge._arm_call = Mock(return_value=True)
        self.assertTrue(bridge.arm_exchange())
        bridge._arm_call.assert_called_once_with(100, 200)

    def test_uncertain_result_reads_actual_native_busy_flag_without_a_game_call(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge._exchange = Mock()
        bridge._exchange.snapshot.return_value = {"state": X.UNKNOWN}
        slot, owner = bridge.proc.alloc(8), bridge.proc.alloc(32)
        bridge.proc.write(slot, struct.pack("<Q", owner))
        bridge.proc.write(owner + 16, b"\x01")
        bridge._h["native_exchange_status"] = {
            "instance": {"static_data": slot, "offset": 0},
            "busy": {"offset": 16},
        }
        self.assertTrue(bridge.exchange_state()["native_busy"])
        bridge.proc.write(owner + 16, b"\x00")
        self.assertFalse(bridge.exchange_state()["native_busy"])
        bridge._exchange.request.assert_not_called()

    def test_detaching_drops_python_receiver_without_canceling_native_watcher(self):
        bridge = TE.E.Bridge()
        receiver = Mock()
        bridge._exchange = receiver
        bridge.close()
        self.assertIsNone(bridge._exchange)
        receiver.cancel.assert_not_called()


class ExchangeWorkerTests(unittest.TestCase):
    setUp = TW.WorkerTests.setUp
    events = TW.WorkerTests.events
    names = TW.WorkerTests.names

    def start(self, initial=None, **opts):
        self.snapshot = {
            "state": X.IDLE, "serial": 0, "Completed": 0, "CosmeticSpare": 6,
            "EmoteSpare": 1, "OutputId": 0, "output": "", "message": "",
            "OutputOwnedBefore": -1,
            "identity": ((10, 20), 30),
        }
        self.snapshot.update(initial or {})
        self.bridge.exchange_state = Mock(side_effect=lambda: dict(self.snapshot))
        self.bridge.arm_exchange = Mock(
            side_effect=lambda: self.bridge.record("arm_exchange") or True)
        self.worker.set_opt(exchange=True, **opts)
        self.worker._tick()

    def receipt(self, state, **updates):
        self.bridge.open_stats = {"clicked": 1}
        self.snapshot.update(state=state, **updates)
        self.worker._tick()

    def test_feature_is_disabled_by_default(self):
        self.assertFalse(self.worker.opts["exchange"])
        self.worker._tick()
        self.assertNotIn("arm_exchange", self.names())

    def test_missing_reward_skips_exchange_and_allows_other_actions_during_backoff(self):
        self.start()
        self.receipt(X.BLOCKED, serial=1, Submitted=0, message="missing_exchange_item:1536")
        self.assertFalse(self.worker.exchange_pending)
        self.assertTrue(self.worker.opts["exchange"])
        self.assertTrue(any("缺少 #1536" in event["text"]
                            for event in self.events() if event["kind"] == "exchange_log"))
        self.assertFalse(self.worker._exchange_loop({"shops": []}))
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.clock += 30
        self.worker._exchange_loop({"shops": []})
        self.assertEqual(self.names().count("arm_exchange"), 2)

    def test_trash_mode_blocks_exchange_with_dedicated_status_and_retries(self):
        self.start()
        self.receipt(X.BLOCKED, serial=1, Submitted=0, message="user_trash")
        self.assertFalse(self.worker.exchange_pending)
        self.assertTrue(self.worker.opts["exchange"])
        self.assertTrue(any("回收站" in event["text"]
                            for event in self.events() if event["kind"] == "exchange_log"))
        self.clock += 5
        self.worker._exchange_loop({"shops": []})
        self.assertEqual(self.names().count("arm_exchange"), 2)

    def test_inflight_native_batch_blocks_chests_gifts_and_room_actions(self):
        self.start(open=True, hunt=True)
        self.receipt(X.PENDING)
        self.worker.set_opt(exchange=False, gift=True)
        self.clock += 40
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertNotIn("arm", self.names())
        self.assertNotIn("arm_gift", self.names())
        self.assertNotIn("arm_lobby", self.names())
        notes = [e["text"] for e in self.events() if e["kind"] == "exchange_log"]
        self.assertTrue(any("不重复提交" in note for note in notes))

    def test_two_minute_stall_is_visible_in_both_logs_and_disables_exchange(self):
        self.start(open=True, hunt=True, taps=True)
        self.receipt(X.PENDING, Submitted=1)
        self.clock += G.EXCHANGE_STALL_AFTER - 0.1
        self.worker._tick()
        self.assertTrue(self.worker.opts["exchange"])
        self.assertFalse(any(e["kind"] == "recovery" for e in self.events()))
        self.clock += 0.1
        self.worker._tick()
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(self.worker.exchange_pending)
        events = self.events()
        for kind in ("log", "exchange_log"):
            self.assertTrue(any(e["kind"] == kind and "Steam" in e["text"]
                                and "2 分 00 秒" in e["text"] for e in events))
        self.assertTrue(any(e["kind"] == "recovery" and e["active"] for e in events))
        self.assertEqual(self.names().count("arm_exchange"), 1)
        for name in ("arm", "arm_gift", "arm_lobby"):
            self.assertNotIn(name, self.names())

    def test_stall_reminders_are_bounded_and_continue_after_28_hours(self):
        self.start()
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.events()
        self.clock += G.EXCHANGE_STALL_REMINDER - 0.1
        self.worker._tick()
        self.assertFalse(any(e["kind"] in ("log", "exchange_log") for e in self.events()))
        self.clock += 0.1
        self.worker._tick()
        self.assertTrue(any(e["kind"] == "log" and "Steam" in e["text"]
                            for e in self.events()))
        self.clock = 100 + 28 * 3600 + 6 * 60 + 36
        self.worker._tick()
        events = self.events()
        self.assertTrue(any(e["kind"] == "recovery" and "1686 分 36 秒" in e["text"]
                            for e in events))
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertTrue(self.worker.exchange_pending)

    def test_late_success_clears_stall_once_and_restores_other_features(self):
        self.start(open=True, hunt=True)
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.events()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat")
        events = self.events()
        self.assertEqual(self.worker.exchanges, 1)
        self.assertFalse(self.worker.exchange_pending)
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(self.worker.opts["open"])
        self.assertTrue(self.worker.opts["hunt"])
        self.assertTrue(any(e["kind"] == "recovery" and not e["active"] for e in events))
        self.worker._tick()
        self.assertIn("prepare_lobby", self.names())
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertEqual(self.worker.exchanges, 1)

    def test_reconnect_reconciles_stalled_batch_with_all_switches_disabled(self):
        self.start()
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.worker._close_session()
        self.assertTrue(self.worker._exchange_reconcile)
        self.assertFalse(self.worker.opts["exchange"])
        self.events()
        self.clock += 10
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertTrue(any(e["kind"] == "recovery" and e["active"] for e in self.events()))
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat")
        self.assertFalse(self.worker.exchange_pending)
        self.assertFalse(self.worker._exchange_reconcile)
        self.assertEqual(self.worker.exchanges, 1)
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_new_game_releases_old_stall_without_replaying_original_batch(self):
        self.start(open=True, hunt=True)
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.worker._close_session()
        self.snapshot.update(state=X.IDLE, serial=0, identity=((11, 21), 31))
        self.worker._tick()
        self.assertFalse(self.worker.exchange_pending)
        self.assertFalse(self.worker._exchange_reconcile)
        self.assertFalse(self.worker._exchange_health_active)
        self.assertFalse(self.worker.opts["exchange"])
        self.worker._tick()
        self.assertIn("prepare_lobby", self.names())
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertEqual(self.worker.exchanges, 0)

    def test_unreadable_receipt_also_escalates_without_releasing_reservation(self):
        self.start()
        self.bridge.exchange_state.side_effect = OSError("inventory moved")
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(any(e["kind"] == "recovery" and e["active"] for e in self.events()))
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_hung_main_thread_escalates_without_replaying_dispatch(self):
        self.start()
        self.bridge.open_stats = {"active": 1}
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertTrue(self.worker.exchange_dispatch)
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(any(e["kind"] == "recovery" and e["active"] for e in self.events()))
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_unknown_busy_has_immediate_alert_until_native_work_finishes(self):
        self.start()
        self.receipt(X.UNKNOWN, native_busy=True)
        self.assertTrue(self.worker._exchange_health_active)
        self.assertTrue(self.worker.exchange_pending)
        self.snapshot["native_busy"] = False
        self.worker._tick()
        self.assertFalse(self.worker._exchange_health_active)
        self.assertFalse(self.worker.exchange_pending)
        self.assertFalse(self.worker.opts["exchange"])

    def test_reenabling_exchange_cannot_bypass_stalled_batch(self):
        self.start()
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.events()
        self.worker.set_opt(exchange=True)
        self.assertFalse(self.worker.opts["exchange"])
        self.worker._tick()
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(self.worker.exchange_pending)
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertTrue(any(e["kind"] == "opts" and not e["exchange"] for e in self.events()))

    def test_reenabling_during_recovery_stays_off_even_on_immediate_late_success(self):
        self.start()
        self.receipt(X.PENDING)
        self.clock += G.EXCHANGE_STALL_AFTER
        self.worker._tick()
        self.events()
        # User clicks auto-exchange switch during recovery, then next receipt is late SUCCESS.
        self.worker.set_opt(exchange=True)
        self.assertFalse(self.worker.opts["exchange"])
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat", OutputOwnedBefore=0)
        self.assertFalse(self.worker.opts["exchange"])
        self.assertFalse(self.worker.exchange_pending)
        # Advancing past the normal 2s cooldown must NOT arm a second batch.
        self.clock += 10
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.assertFalse(self.worker.opts["exchange"])

    def test_success_is_counted_once_and_includes_the_output_in_the_lower_log(self):
        self.start()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="New Hat")
        self.assertEqual(self.worker.exchanges, 1)
        self.assertFalse(self.worker.exchange_pending)
        self.clock += 6
        self.worker._tick()
        self.receipt(X.SUCCESS)
        self.assertEqual(self.worker.exchanges, 1)
        events = self.events()
        self.assertTrue(any("New Hat" in ev["text"] for ev in events
                            if ev["kind"] == "exchange_log"))
        self.assertFalse(any("New Hat" in ev["text"] for ev in events if ev["kind"] == "log"))

    def test_new_output_is_marked_from_its_pre_exchange_baseline(self):
        self.start()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat",
                     OutputOwnedBefore=0)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "exchange_log"]
        self.assertTrue(any("[新获得]" in text and "Hat" in text for text in logs))
        self.assertFalse(any("重复获得" in text for text in logs))

    def test_duplicate_output_is_marked_from_its_pre_exchange_baseline(self):
        self.start()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat",
                     OutputOwnedBefore=1)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "exchange_log"]
        self.assertTrue(any("[重复获得]" in text and "Hat" in text for text in logs))
        self.assertFalse(any("[新获得]" in text for text in logs))

    def test_new_and_duplicate_outputs_both_increment_the_same_total(self):
        self.start()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat",
                     OutputOwnedBefore=0)
        self.clock += 6
        self.worker._tick()
        self.receipt(X.SUCCESS, Completed=2, OutputId=42, output="Hat",
                     OutputOwnedBefore=1)
        self.assertEqual(self.worker.exchanges, 2)
        events = self.events()
        totals = [ev["count"] for ev in events if ev["kind"] == "exchange"]
        self.assertIn(1, totals)
        self.assertEqual(totals[-1], 2)
        logs = [ev["text"] for ev in events if ev["kind"] == "exchange_log"]
        self.assertEqual(sum("[新获得]" in text for text in logs), 1)
        self.assertEqual(sum("[重复获得]" in text for text in logs), 1)

    def test_missing_output_baseline_does_not_claim_a_new_item(self):
        self.start()
        self.snapshot.pop("OutputOwnedBefore")
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat")
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "exchange_log"]
        self.assertTrue(any("[新旧状态未知]" in text for text in logs))

    def test_unconfirmed_output_does_not_emit_an_acquisition_label(self):
        self.start()
        self.receipt(X.UNKNOWN, OutputId=42, output="Hat", OutputOwnedBefore=0,
                     message="inventory_result_uncertain")
        self.assertEqual(self.worker.exchanges, 0)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "exchange_log"]
        self.assertFalse(any("[新获得]" in text or "[重复获得]" in text for text in logs))

    def test_idle_logs_available_spares_and_polls_without_tight_submission_loop(self):
        self.start()
        self.receipt(X.IDLE)
        self.clock += 1
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 1)
        events = self.events()
        self.assertTrue(any("装饰 6" in ev["text"] for ev in events
                            if ev["kind"] == "exchange_log"))

    def test_existing_pending_batch_is_recovered_without_a_second_run(self):
        self.start()
        self.worker.exchange_pending = False
        self.worker.exchange_dispatch = False
        self.snapshot.update(state=X.PENDING)
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_fresh_helper_starts_at_zero_with_a_previously_used_receiver(self):
        self.start(initial={"state": X.SUCCESS, "Completed": 7, "OutputId": 42,
                            "output": "Hat", "OutputOwnedBefore": 1})
        self.assertEqual(self.worker.exchanges, 0)
        self.receipt(X.SUCCESS, Completed=8, OutputId=42, output="Hat",
                     OutputOwnedBefore=1)
        self.assertEqual(self.worker.exchanges, 1)
        totals = [ev["count"] for ev in self.events() if ev["kind"] == "exchange"]
        self.assertEqual(totals[-1], 1)

    def test_recovered_pending_batch_counts_only_its_next_completion(self):
        self.start(initial={"state": X.PENDING, "Completed": 7, "Submitted": 1})
        self.assertEqual(self.worker.exchanges, 0)
        self.assertNotIn("arm_exchange", self.names())
        self.receipt(X.SUCCESS, Completed=8, OutputId=42, output="Hat",
                     OutputOwnedBefore=0)
        self.assertEqual(self.worker.exchanges, 1)

    def test_unknown_and_native_failure_disable_new_submissions(self):
        for state in (X.FAILED, X.UNKNOWN):
            with self.subTest(state=state):
                self.worker.exchange_pending = self.worker.exchange_dispatch = False
                self.start()
                self.receipt(state, message="inventory_result_uncertain")
                self.assertFalse(self.worker.opts["exchange"])
                self.assertFalse(self.worker.exchange_pending)
                count = self.names().count("arm_exchange")
                self.clock += 60
                self.worker._tick()
                self.assertEqual(self.names().count("arm_exchange"), count)

    def test_confirmed_no_consumption_failure_can_be_retried_only_after_user_reenables(self):
        self.start()
        self.receipt(X.FAILED, message="native_exchange_failed", serial=1)
        self.clock += 10
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.worker.set_opt(exchange=True)
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 2)

    def test_unknown_receipt_stays_paused_when_reenabled(self):
        self.start()
        self.receipt(X.UNKNOWN, message="inventory_result_uncertain", serial=1)
        self.worker.set_opt(exchange=True)
        self.worker._tick()
        self.assertFalse(self.worker.opts["exchange"])
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_dispatch_timeout_cancels_and_pauses_without_counting_or_retrying(self):
        self.start()
        self.clock += G.DISPATCH_TIMEOUT + 1
        self.worker._tick()
        self.assertFalse(self.worker.opts["exchange"])
        self.assertEqual(self.worker.exchanges, 0)
        self.assertIn("cancel_open", self.names())
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_slow_main_thread_and_lost_receipt_cannot_trigger_a_duplicate(self):
        self.start()
        self.clock += G.DISPATCH_TIMEOUT + 1
        self.bridge.open_stats = {"active": 1}
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.bridge.open_stats = {}
        self.snapshot.update(state=X.PENDING)
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_switch_off_during_arm_cancels_before_a_trigger_frame(self):
        self.start()
        self.receipt(X.IDLE)
        self.clock += 6
        self.bridge.arm_exchange.side_effect = lambda: (
            self.worker.set_opt(exchange=False) or True)
        frames = self.pipe.frames
        self.worker._tick()
        self.assertIn("cancel_open", self.names())
        self.assertEqual(self.pipe.frames, frames)

    def test_unreadable_pending_inventory_does_not_release_other_actions(self):
        self.start()
        self.bridge.exchange_state.side_effect = OSError("inventory moved")
        self.worker._tick()
        self.assertTrue(self.worker.exchange_pending)
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_uncertain_receipt_with_native_work_inflight_keeps_other_actions_paused(self):
        self.start(open=True)
        self.receipt(X.UNKNOWN, native_busy=True, serial=1)
        self.assertFalse(self.worker.opts["exchange"])
        self.assertTrue(self.worker.exchange_pending)
        self.assertNotIn("arm", self.names())
        self.snapshot["native_busy"] = False
        self.worker._tick()
        self.assertFalse(self.worker.exchange_pending)

    def test_preparing_a_plan_does_not_claim_that_items_were_submitted(self):
        self.start()
        self.receipt(X.PENDING, Submitted=0)
        logs = [e["text"] for e in self.events() if e["kind"] == "exchange_log"]
        self.assertTrue(any("准备合成" in text for text in logs))
        self.assertFalse(any("已提交 10 件" in text for text in logs))

    def test_busy_chest_and_owned_room_dispatcher_take_precedence(self):
        self.start()
        self.receipt(X.IDLE)
        self.clock += 6
        self.bridge.snapshot["shops"] = [dict(shop(), opening=True)]
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 1)
        self.bridge.snapshot["shops"] = [shop()]
        self.worker.hunt_action = "leave"
        self.worker._tick()
        self.assertEqual(self.names().count("arm_exchange"), 1)

    def test_reconnect_preserves_confirmed_counts_and_reconciles_the_native_receiver(self):
        self.start()
        self.receipt(X.SUCCESS, Completed=1, OutputId=42, output="Hat",
                     OutputOwnedBefore=0)
        self.worker._close_session()
        self.worker._tick()
        self.assertEqual(self.worker.exchanges, 1)
        self.assertEqual(len(self.worker.exchange_totals), 1)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "exchange_log"]
        self.assertEqual(sum("[新获得]" in text for text in logs), 1)


    def test_exchange_pause_gates_cooldown_writes_and_rejects_pets_without_hanging(self):
        self.bridge.snapshot.update(pets=123, gained=5100, balance=5000, spent=100)
        self.start(no_cooldown=True)
        self.receipt(X.PENDING)
        self.bridge.calls.clear()
        # While exchange is pending: clear_cooldown must NOT run.
        self.clock += 2.0
        self.worker._tick()
        self.assertNotIn("clear_cooldown", self.names())
        # New Pets request is rejected immediately instead of hanging.
        with self.assertRaises(ValueError):
            self.worker.request_pets(100)
        # Turning no_cooldown OFF during pause still allows restore_cooldown.
        self.worker.set_opt(no_cooldown=False)
        self.clock += 1.0
        self.worker._tick()
        self.assertIn("restore_cooldown", self.names())
        # A pre-queued (unsubmitted) Pets request is cleanly rejected on next tick.
        self.worker._pets_request = {"amount": 50, "phase": "queued", "created": self.clock,
                                     "quiet_key": None, "quiet_since": 0.0}
        self.clock += 1.0
        self.worker._tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(any(e["kind"] == "pets" and e.get("outcome") == "rejected"
                            for e in self.events()))


class IndependentLogTests(unittest.TestCase):
    def app(self):
        app = G.App.__new__(G.App)
        app.log, app.exchange_log = Mock(), Mock()
        app.var_follow_log, app.var_follow_exchange_log = Mock(), Mock()
        app.root = Mock()
        for widget in (app.log, app.exchange_log):
            widget.index.return_value = "1002.0"
            widget.yview.return_value = (0.0, 1.0)
        return app

    def test_exchange_events_never_enter_the_general_log(self):
        app = self.app()
        app._handle({"kind": "exchange_log", "text": "Upgrade", "level": "good"})
        app.exchange_log.insert.assert_any_call("end", "Upgrade\n", "good")
        app.log.insert.assert_not_called()
        app._handle({"kind": "log", "text": "Chest", "level": "muted"})
        app.log.insert.assert_any_call("end", "Chest\n", "muted")
        self.assertEqual(app.exchange_log.insert.call_count, 2)

    def test_recovery_banner_and_connection_status_follow_real_health(self):
        app = self.app()
        app._game_attached = True
        app.teammates_connected = True
        app.recovery_banner = Mock()
        app.exchange_status_lbl = Mock()
        app._exchange_status_packed = False
        app.dot, app.dot_id, app.status_lbl = Mock(), 1, Mock()
        app._handle({"kind": "recovery", "active": True, "text": "请退出游戏更新"})
        app.status_lbl.configure.assert_called_with(
            text="已暂停：合成结果未确认", fg=G.BAD)
        app.recovery_banner.pack.assert_called_once()
        # Inline card summary stays concise even when full recovery text arrives.
        app._handle({"kind": "exchange", "count": 5, "level": "bad",
                     "text": "合成等待超时（已等待 2 分 00 秒），已自动暂停全部操作且不会重复提交。"})
        self.assertEqual(
            app.exchange_status_lbl.configure.call_args.kwargs["text"],
            "已暂停：合成等待超时，请查看顶部提示")
        app._handle({"kind": "status", "attached": True})
        app.status_lbl.configure.assert_called_with(
            text="已暂停：合成结果未确认", fg=G.BAD)
        app._handle({"kind": "recovery", "active": False})
        app.recovery_banner.pack_forget.assert_called_once()
        app.status_lbl.configure.assert_called_with(text="已连接 BongoCat", fg=G.FG)

    def test_both_log_streams_are_persisted_independently_of_visible_limit(self):
        app = self.app()
        app._runtime_log = Mock()
        app._append("Chest", "good", timestamp=1234)
        app._append_exchange("Batch", "bad")
        self.assertEqual(app._runtime_log.write.call_args_list[0].args,
                         ("运行", "Chest", "good", 1234))
        self.assertEqual(app._runtime_log.write.call_args_list[1].args,
                         ("合成", "Batch", "bad", None))

    def test_scroll_follow_and_thousand_line_limits_are_independent(self):
        app = self.app()
        app.exchange_log.yview.return_value = (0.1, 0.5)
        app._append_exchange("Upgrade", "good")
        app.exchange_log.see.assert_not_called()
        app.exchange_log.delete.assert_called_once_with("1.0", "2.0")
        app.log.delete.assert_not_called()
        app._append("Chest", "good")
        app.log.see.assert_called_once_with("end")
        app.var_follow_exchange_log.get.return_value = False
        app._follow_exchange_log()
        app.exchange_log.see.assert_not_called()
        app.var_follow_exchange_log.get.return_value = True
        app._follow_exchange_log()
        app.exchange_log.see.assert_called_once_with("end")

    def test_clear_and_copy_only_target_the_requested_log(self):
        app = self.app()
        app._clear_exchange_log()
        app.exchange_log.delete.assert_called_once_with("1.0", "end")
        app.log.delete.assert_not_called()
        app.exchange_log.get.return_value = "Exchange"
        app._copy_exchange_log()
        app.root.clipboard_append.assert_called_once_with("Exchange")
        app.log.get.assert_not_called()

    def test_exchange_switch_queues_a_setting_and_lower_log_without_game_io(self):
        app = self.app()
        app.worker, app.events, app.exchange_status_lbl = Mock(), Mock(), Mock()
        app.var_exchange = Mock(get=Mock(return_value=True))
        app._on_exchange()
        app.worker.set_opt.assert_called_once_with(exchange=True)
        self.assertEqual(app.events.put.call_args.args[0]["kind"], "exchange_log")

    def test_exchange_switch_rejects_reenable_in_ui_while_recovery_banner_is_active(self):
        app = self.app()
        app._exchange_alert = "合成等待超时"
        app._exchange_status_packed = True
        app.worker, app.events, app.exchange_status_lbl = Mock(), Mock(), Mock()
        app.switches = {"exchange": Mock()}
        app.var_exchange = Mock(get=Mock(return_value=True))
        app._on_exchange()
        app.worker.set_opt.assert_not_called()
        app.switches["exchange"].sync.assert_called_once_with(False)
        app.events.put.assert_not_called()
        self.assertIn("合成等待超时", app.exchange_status_lbl.configure.call_args.kwargs["text"])


class RuntimeLogTests(unittest.TestCase):
    def test_unicode_dates_streams_and_original_event_time_survive_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = RuntimeLog(folder)
            journal.write("合成", "结果未确认：1536", "bad", timestamp=1000)
            journal.close()
            journal = RuntimeLog(folder)
            journal.write("运行", "重连成功")
            journal.close()
            text = journal.path.read_text(encoding="utf-8")
            self.assertIn("1970-01-01", text)
            self.assertIn("[合成] [ERROR] 结果未确认：1536", text)
            self.assertIn("[运行] [INFO] 重连成功", text)

    def test_rotation_bounds_disk_usage_and_preserves_newest_messages(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = RuntimeLog(folder, max_bytes=250, backups=2)
            for i in range(100):
                journal.write("合成", f"批次记录 {i}: " + "x" * 30)
            journal.close()
            paths = list(Path(folder).glob("bongo-gui.log*"))
            self.assertEqual(len(paths), 3)
            self.assertLessEqual(sum(p.stat().st_size for p in paths), 750)
            self.assertIn("批次记录 99", journal.path.read_text(encoding="utf-8"))

    def test_unwritable_log_does_not_prevent_startup(self):
        with tempfile.TemporaryDirectory() as folder:
            blocked = Path(folder) / "file"
            blocked.write_text("occupied", encoding="utf-8")
            journal = RuntimeLog(blocked)
            self.assertFalse(journal.available)
            journal.write("运行", "still running")
            journal.close()


if __name__ == "__main__":
    unittest.main()
