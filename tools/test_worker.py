"""Pure mock worker/UI regressions. Run explicitly: python -B tools/test_worker.py.

Imports replace the engine, pipe, process lookup and Tk modules before loading
bongo_gui. No GUI, named pipe, Mono resolver or host process is opened.
"""
import importlib.util
from pathlib import Path
import queue
import sys
import threading
import types
import unittest
from unittest.mock import Mock, patch


def shop(name="normal", instance=1, price=1000, ready=False):
    return {"name": name, "instance": instance, "price": price, "ready": ready,
            "opening": False, "stock": 10}


ALICE = "76561198000000001"
BOB = "76561198000000002"
CAROL = "76561198000000003"


def member(steam_id=ALICE, name="Alice"):
    return {"steam_id": steam_id, "name": name}


def button(obj=10, kind=0, clicked=False, steam_id=ALICE, name="Alice"):
    return {"object": obj, "type": kind, "clicked": clicked,
            "steam_id": steam_id, "name": name}


class FakeBridge:
    def __init__(self):
        self.attached = False
        self.last_error = ""
        self.waiting_for_game = False
        self.exited = False
        self.calls = []
        self.install_ok = True
        self.attach_ok = True
        self.members = [member(), member(BOB, "Bob")]
        self.snapshot = {"shops": [shop()], "balance": 5000, "spent": 100}
        self.token_counts = {"normal": 5, "emote": 90}
        self.open_stats = {}
        self.gift_result = {}
        self.buttons = []
        self.restored = []
        self.close_error = None
        self.hooks = {}
        self.room = 0
        self.lobby_ready = True
        self.room_loaded = True
        self.search_rooms = [123, 456, 789]
        self.join_targets = []
        self.scan_complete = True
        self.chest_flags = {(sid, kind): False
                            for sid in (ALICE, BOB) for kind in (0, 1)}

    def record(self, name, *args):
        self.calls.append((name, *args))
        hook = self.hooks.get(name)
        if hook:
            hook()

    def attach(self):
        self.record("attach")
        self.attached = self.attach_ok
        return self.attach_ok

    def teammate_ids(self):
        self.record("teammate_ids")
        return {m["steam_id"] for m in self.members if m["steam_id"]}

    def teammates(self):
        self.record("teammates")
        return [dict(m) for m in self.members]

    def state(self):
        self.record("state")
        return {**self.snapshot, "shops": [dict(s) for s in self.snapshot["shops"]]}

    def pets_state(self):
        self.record("pets_state")
        st = self.snapshot
        gained = st.get("gained", st["balance"] + st["spent"])
        return {"pets": st.get("pets", 0), "initialized": st.get("initialized", True),
                "gained": gained, "achievement": st.get("achievement", gained),
                "spent": st["spent"], "balance": max(gained - st["spent"], 0)}

    def chest_tokens(self):
        return dict(self.token_counts)

    def install(self):
        self.record("install")
        return self.install_ok

    def arm(self, instance):
        self.record("arm", instance)
        return True

    def stats(self):
        self.record("stats")
        return dict(self.open_stats)

    def cancel_open(self):
        self.record("cancel_open")

    def lobby_id(self):
        self.record("lobby_id")
        return self.room

    def lobby_loaded(self, lobby):
        self.record("lobby_loaded", lobby)
        return self.room_loaded and self.room == lobby

    def prepare_lobby(self):
        self.record("prepare_lobby")
        return self.lobby_ready

    def invalidate_lobby(self):
        self.record("invalidate_lobby")

    def arm_lobby(self, action, *, lobby=0):
        self.record("arm_lobby", action)
        if action == "join":
            assert lobby, "joining must use an independently selected room"
            self.join_targets.append(lobby)
        self.open_stats = {}
        return True

    def lobby_search_result(self):
        self.record("lobby_search_result")
        return self.search_rooms

    def cancel_lobby_search(self):
        self.record("cancel_lobby_search")

    def invalidate_gifts(self):
        self.record("invalidate_gifts")

    def gift_scan_complete(self):
        return self.scan_complete

    def lobby_chest_flags(self, lobby, members):
        self.record("lobby_chest_flags", lobby)
        return dict(self.chest_flags)

    def gift_buttons(self, max_age=30.0):
        self.record("gift_buttons")
        if max_age == 0:
            self.record("force_gift_scan")
        return self.buttons

    def arm_gift(self, obj, *, steam_id):
        self.record("arm_gift", obj, steam_id)
        return (steam_id in {m["steam_id"] for m in self.members}
                and any(b["object"] == obj and b["steam_id"] == steam_id for b in self.buttons))

    def gift_stats(self):
        self.record("gift_stats")
        return dict(self.gift_result)

    def cancel_gift(self):
        self.record("cancel_gift")

    def refresh_gift_flags(self):
        self.record("refresh_gift_flags")

    def clear_cooldown(self, shops=None):
        self.record("clear_cooldown", shops)

    def restore_cooldown(self):
        self.record("restore_cooldown")
        return self.restored

    def close(self):
        self.record("close")
        self.attached = False
        if self.close_error:
            raise self.close_error

    def process_exited(self):
        return self.exited


class FakePipe:
    def __init__(self):
        self.handle = None
        self.frames = 0
        self.calls = []
        self.connect_ok = True
        self.send_ok = True
        self.busy = False
        self.close_error = None
        self.amounts = []

    @property
    def ready(self):
        return self.handle is not None and not self.busy

    def connect(self):
        self.calls.append("connect")
        self.handle = 1 if self.connect_ok else None
        return self.connect_ok

    def send(self, taps=1):
        self.calls.append("send")
        self.amounts.append(taps)
        if self.busy:
            return False
        if not self.handle or not self.send_ok:
            self.handle = None
            return False
        self.frames += 1
        return True

    def close(self):
        self.calls.append("close")
        self.handle = None
        if self.close_error:
            raise self.close_error


def load_gui():
    engine = types.ModuleType("bongo_engine")
    engine.Bridge = FakeBridge
    pipe = types.ModuleType("bongo_pipe")
    pipe.TapPipe = FakePipe
    proc = types.ModuleType("bongo_proc")
    proc.find_pid = Mock(side_effect=AssertionError("process lookup forbidden"))
    tk = types.ModuleType("tkinter")
    tk.Canvas = type("Canvas", (), {})
    tk.ttk = types.ModuleType("tkinter.ttk")
    tk.Tk = Mock(side_effect=AssertionError("real Tk forbidden"))
    dependencies = {"bongo_engine": engine, "bongo_pipe": pipe,
                    "bongo_proc": proc, "tkinter": tk, "tkinter.ttk": tk.ttk}
    path = Path(__file__).with_name("bongo_gui.py")
    spec = importlib.util.spec_from_file_location("_bongo_gui_mock_test", path)
    gui = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, dependencies):
        spec.loader.exec_module(gui)
    return gui


G = load_gui()


class FakeStop:
    def __init__(self):
        self.stopped = False
        self.waits = []
        self.on_wait = None

    def set(self):
        self.stopped = True

    def is_set(self):
        return self.stopped

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.on_wait:
            self.on_wait()
        return self.stopped


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.clock = 100.0
        self.timer = patch.object(G.time, "monotonic", side_effect=lambda: self.clock)
        self.timer.start()
        self.no_sleep = patch.object(G.time, "sleep",
                                     side_effect=AssertionError("blocking sleep forbidden"))
        self.no_sleep.start()
        self.addCleanup(self.timer.stop)
        self.addCleanup(self.no_sleep.stop)
        self.worker = G.Worker(queue.Queue())
        self.worker.stop_flag = FakeStop()
        self.bridge = self.worker.bridge
        self.pipe = self.worker.pipe
        self.worker.set_opt(taps=False, open=False, gift=False)

    def events(self):
        result = []
        while not self.worker.events.empty():
            result.append(self.worker.events.get_nowait())
        return result

    def names(self):
        return [call[0] for call in self.bridge.calls]

    def select(self, *ids, worker=None):
        worker = worker or self.worker
        worker._tick()  # Discover the current roster before the UI can select it.
        worker.set_opt(gift_members=frozenset(ids))

    def test_unready_install_retries_automatically_without_changing_switches(self):
        self.bridge.install_ok = False
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(taps=True, open=True, gift=True, no_cooldown=True)
        self.worker._tick()
        self.assertTrue(self.worker.opts["open"])
        self.assertTrue(self.worker.opts["gift"])
        self.assertNotIn("arm", self.names())
        self.assertNotIn("gift_buttons", self.names())
        self.assertIn("clear_cooldown", self.names())
        self.assertEqual(self.pipe.frames, 1)
        self.clock += 0.5
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 1)
        self.assertEqual(self.pipe.frames, 2)
        self.clock += 1.0
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 2)
        events = self.events()
        self.assertFalse(any(ev["kind"] == "opts" for ev in events))
        waiting = [ev for ev in events if ev["kind"] == "log" and "尚未就绪" in ev["text"]]
        self.assertEqual(len(waiting), 1)
        self.bridge.install_ok = True
        self.clock += 1.5
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 3)
        self.assertIn(("arm", 1), self.bridge.calls)
        self.assertIn("clear_cooldown", self.names())
        self.assertTrue(self.worker.open_pending)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("开箱功能已就绪" in text for text in logs))

    def test_install_is_revalidated_after_initial_success(self):
        self.worker.set_opt(taps=False, open=True)
        self.worker._tick()
        self.assertTrue(self.worker._open_ready)
        self.clock += 2
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 2)

    def test_token_reads_are_throttled_and_failure_does_not_disconnect(self):
        with patch.object(self.bridge, "chest_tokens",
                          side_effect=[{"normal": 0, "emote": 90},
                                       OSError("inventory is loading"),
                                       {"normal": 1, "emote": 91}]) as read:
            first = self.worker._chests_with_tokens([shop()])
            self.assertEqual(first[0]["tokens"], 0)
            self.clock += 0.5
            self.worker._chests_with_tokens([shop()])
            self.assertEqual(read.call_count, 1)
            self.clock += 0.5
            self.assertIsNone(self.worker._chests_with_tokens([shop()])[0]["tokens"])
            self.assertNotIn("close", self.names())
            self.clock += 1
            self.assertEqual(self.worker._chests_with_tokens([shop()])[0]["tokens"], 1)

    def test_token_increases_publish_history_and_one_log_without_game_actions(self):
        self.worker._chests_with_tokens([shop(), shop("emote", 2)])
        self.clock += 1
        self.bridge.token_counts = {"normal": 7, "emote": 91}
        shops = self.worker._chests_with_tokens([shop(), shop("emote", 2)])
        self.assertEqual(shops[0]["token_history"]["gain"], 2)
        self.assertEqual(shops[1]["token_history"]["gain"], 1)
        logs = [ev for ev in self.events() if ev["kind"] == "log"]
        self.assertEqual(len(logs), 2)
        self.assertIn("5 → 7", logs[0]["text"])
        self.assertIsNotNone(logs[0]["timestamp"])
        self.worker._chests_with_tokens([shop()])
        self.assertEqual(self.events(), [])
        self.assertEqual(self.bridge.calls, [])
        self.assertEqual(self.pipe.calls, [])

    def test_inventory_reload_does_not_log_restored_stock_or_train_forecast(self):
        counts = {"normal": 0, "emote": 90}
        with patch.object(self.bridge, "chest_tokens", return_value=counts) as read:
            shops = [shop(), shop("emote", 2)]
            self.worker._chests_with_tokens(shops)
            for _ in range(3):
                self.clock += 1
                read.side_effect = OSError("inventory is loading")
                loading = self.worker._chests_with_tokens(shops)
                self.assertTrue(all(s["tokens"] is None for s in loading))
                self.assertTrue(all(s["token_history"]["status"] == "loading" for s in loading))
                self.clock += 1
                read.side_effect = None
                restored = self.worker._chests_with_tokens(shops)
                self.assertEqual([s["tokens"] for s in restored], [0, 90])
                self.assertTrue(all(s["token_history"]["last_at"] is None for s in restored))
                self.assertTrue(all(s["token_history"]["samples"] == 0 for s in restored))
            self.assertEqual(self.events(), [])
            self.clock += 1
            read.return_value = {"normal": 1, "emote": 91}
            replenished = self.worker._chests_with_tokens(shops)
            self.assertEqual([s["token_history"]["gain"] for s in replenished], [1, 1])
            self.assertEqual(len(self.events()), 2)
        self.assertEqual(self.bridge.calls, [])
        self.assertEqual(self.pipe.calls, [])

    def test_reconnect_starts_token_history_without_inferring_offline_grants(self):
        self.worker._chests_with_tokens([shop()])
        self.clock += 1
        self.bridge.token_counts["normal"] += 1
        before = self.worker._chests_with_tokens([shop()])[0]["token_history"]
        self.assertIsNotNone(before["last_at"])
        self.worker._close_session()
        self.clock += 1
        self.bridge.token_counts["normal"] += 1
        after = self.worker._chests_with_tokens([shop()])[0]["token_history"]
        self.assertIsNone(after["last_at"])
        self.assertEqual(after["samples"], 0)

    def test_dispatch_timeout_reconnects_pipe_and_revalidates_entry(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(taps=False, open=True)
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.clock += G.DISPATCH_TIMEOUT + 0.1
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.assertFalse(self.worker._open_ready)
        self.assertIn("close", self.pipe.calls)
        self.clock += 4
        self.worker._tick()
        self.assertGreaterEqual(self.names().count("install"), 2)
        self.assertTrue(self.worker.open_pending)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("自动开箱未响应" in text for text in logs))
        self.assertFalse(any("游戏没响应" in text for text in logs))

    def test_switch_off_during_install_wait_prevents_retry_and_spending(self):
        self.bridge.install_ok = False
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.worker.set_opt(open=False)
        self.clock += 5
        self.bridge.install_ok = True
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 1)
        self.assertNotIn("arm", self.names())
        self.assertNotIn("send", self.pipe.calls)

    def test_session_cleanup_resets_install_delay_and_readiness(self):
        self.bridge.install_ok = False
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.assertTrue(self.worker._install_waiting)
        self.worker._close_session()
        self.assertEqual(self.worker._install_retry_at, 0)
        self.assertFalse(self.worker._open_ready or self.worker._install_waiting)
        self.bridge.install_ok = True
        self.worker._tick()
        self.assertEqual(self.names().count("install"), 2)
        self.assertTrue(self.worker._open_ready)
        self.worker._close_session()
        self.assertFalse(self.worker._open_ready)

    def test_loading_status_is_deduplicated_and_recovers_on_attach(self):
        self.bridge.attach_ok = False
        self.bridge.waiting_for_game = True
        self.bridge.last_error = "等待游戏加载运行环境"
        self.worker._tick()
        self.worker._tick()
        statuses = [ev for ev in self.events() if ev["kind"] == "status"]
        self.assertEqual(len(statuses), 1)
        self.assertTrue(statuses[0]["waiting"])
        self.assertFalse(statuses[0]["attached"])
        self.bridge.attach_ok = True
        self.bridge.waiting_for_game = False
        self.worker._tick()
        self.assertTrue(any(ev["kind"] == "status" and ev["attached"]
                            for ev in self.events()))

    def test_late_enable_installs_and_connects_without_continuous_taps(self):
        self.worker._tick()
        self.assertNotIn("install", self.names())
        self.assertFalse(self.pipe.calls)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.pipe.calls, ["connect", "send"])
        self.assertLess(self.names().index("install"), self.names().index("arm"))

    def test_open_filters_unaffordable_first_shop(self):
        self.bridge.snapshot.update(shops=[shop(price=2000, ready=True),
                                          shop("emote", 2, 1000, True)], balance=1500)
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.assertIn(("arm", 2), self.bridge.calls)
        self.assertNotIn(("arm", 1), self.bridge.calls)

    def test_open_pending_keeps_taps_and_finishes_after_switch_off(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(taps=True, open=True, gift=True)
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.pipe.calls, ["connect", "send"])
        self.assertNotIn("gift_buttons", self.names())
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot.update(spent=1100, balance=9000)
        self.worker.set_opt(open=False, gift=False)
        self.clock += 0.25
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.clock += 0.6
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 1)
        self.assertGreaterEqual(self.pipe.frames, 3)
        self.assertEqual(self.pipe.calls.count("connect"), 3)
        self.assertEqual(self.pipe.calls[1], "send")
        events = self.events()
        self.assertTrue(any(ev.get("count") == 1 and ev["kind"] == "opens" for ev in events))
        self.assertTrue(any(ev.get("spent") == 1100 for ev in events if ev["kind"] == "state"))

    def test_slow_open_waits_for_server_then_counts_once_after_switch_off(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(taps=True, open=True, gift=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0].update(opening=True, waiting_for_server=True)
        self.worker.set_opt(open=False)
        for delay in (0.25, 0.75, 5, 15, 30):
            self.clock += delay
            self.worker._tick()
            self.assertTrue(self.worker.open_pending)
            self.assertEqual(self.worker.opens, 0)
            self.assertNotIn("arm_gift", self.names())
        self.worker.set_opt(gift=False)
        self.bridge.snapshot["shops"][0].update(
            ready=False, opening=False, waiting_for_server=False)
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.clock += 3
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 1)
        self.assertEqual(self.names().count("arm"), 1)
        self.assertNotIn("arm_gift", self.names())
        self.assertGreater(self.pipe.frames, 5)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertEqual(sum("继续等待" in text for text in logs), 1)
        self.assertEqual(sum("开箱成功" in text for text in logs), 1)
        self.assertFalse(any("没扣费" in text for text in logs))

    def test_idle_snapshot_before_spend_does_not_end_request_early(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["ready"] = False
        for delay in (0.25, 0.6):
            self.clock += delay
            self.worker._tick()
            self.assertTrue(self.worker.open_pending)
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.worker.opens, 1)
        self.assertFalse(self.worker.open_pending)

    def test_slow_emote_result_uses_emote_state_independently(self):
        self.bridge.snapshot["shops"] = [shop(), shop("emote", 2, 1000, True)]
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.assertIn(("arm", 2), self.bridge.calls)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][1]["opening"] = True
        self.clock += 0.25
        self.worker._tick()
        self.clock += 5
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.bridge.snapshot["shops"][1].update(ready=False, opening=False)
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.worker.opens, 1)
        self.assertTrue(any("表情宝箱 开箱成功" in ev.get("text", "") for ev in self.events()))

    def test_server_wait_flag_blocks_completion_even_if_opening_flag_is_clear(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["waiting_for_server"] = True
        self.bridge.snapshot["spent"] += 1000
        for delay in (0.25, 2, 30):
            self.clock += delay
            self.worker._tick()
            self.assertTrue(self.worker.open_pending)
            self.assertEqual(self.worker.opens, 0)

    def test_settled_server_failure_is_reported_without_count_or_immediate_retry(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["opening"] = True
        self.clock += 0.25
        self.worker._tick()
        self.clock += 3
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.bridge.snapshot["shops"][0].update(ready=False, opening=False, stock=60)
        self.clock += 0.25
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.clock += 1.1
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 0)
        self.assertEqual(self.names().count("arm"), 1)
        self.assertTrue(any("未扣费" in ev.get("text", "") for ev in self.events()))

    def test_replaced_shop_cannot_confirm_old_request_from_other_spending(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.worker._tick()
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["instance"] = 99
        self.bridge.snapshot["spent"] += 1000
        self.clock += 1
        self.worker._tick()
        self.clock += 1
        self.worker._tick()
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 0)
        self.assertTrue(any("无法确认" in ev.get("text", "") for ev in self.events()))

    def test_gift_filters_price_by_type_and_uses_spent_increment(self):
        self.bridge.snapshot.update(shops=[shop(price=2000), shop("emote", 2, 500)],
                                    balance=1000)
        self.bridge.buttons = [button(), button(20, 1)]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertIn(("arm_gift", 20, ALICE), self.bridge.calls)
        self.assertNotIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.bridge.gift_result = {"done": 1}
        self.bridge.snapshot.update(spent=600, balance=2000)
        self.worker.set_opt(gift=False, open=True)
        self.clock += 0.25
        self.worker._tick()
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.worker.gifts, 1)
        self.assertNotIn("arm", self.names())

    def test_gift_expensive_type_cannot_use_other_shop_price(self):
        self.bridge.snapshot.update(shops=[shop(price=100), shop("emote", 2, 2000)],
                                    balance=1000)
        self.bridge.buttons = [button(20, 1)]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())

    def test_gift_default_empty_selection_never_scans_installs_or_sends(self):
        self.assertEqual(self.worker.opts["gift_members"], frozenset())
        self.bridge.buttons = [button()]
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("gift_buttons", self.names())
        self.assertNotIn("install", self.names())
        self.assertNotIn("arm_gift", self.names())
        self.assertFalse(self.pipe.calls)
        self.worker.set_opt(gift_members={"not-in-team"})
        self.assertEqual(self.worker.opts["gift_members"], frozenset())

    def test_multiple_selected_members_never_fall_back_to_unselected(self):
        self.bridge.members.append(member(CAROL, "Carol"))
        self.bridge.buttons = [button(30, steam_id=CAROL, name="Carol"),
                               button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.bridge.buttons[1]["clicked"] = True
        self.bridge.gift_result = {"done": 1}
        self.bridge.snapshot["spent"] += 1000
        self.worker._tick()
        self.clock += 4.1
        self.worker._tick()
        self.bridge.buttons[2]["clicked"] = True
        self.bridge.snapshot["spent"] += 1000
        self.worker._tick()
        self.clock += 4.1
        self.worker._tick()
        arms = [call for call in self.bridge.calls if call[0] == "arm_gift"]
        self.assertEqual(arms, [("arm_gift", 10, ALICE), ("arm_gift", 20, BOB)])
        self.assertEqual(self.worker.gifts, 2)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("Alice" in text and "送出" in text for text in logs))
        self.assertTrue(any("Bob" in text and "送出" in text for text in logs))

    def test_unaffordable_selected_never_uses_affordable_unselected_button(self):
        self.bridge.snapshot.update(shops=[shop(price=100), shop("emote", 2, 2000)],
                                    balance=1000)
        self.bridge.buttons = [button(20, 0, steam_id=BOB, name="Bob"), button(10, 1)]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())

    def test_rejected_first_button_does_not_block_next_selected_member(self):
        self.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        arm = self.bridge.arm_gift
        with patch.object(self.bridge, "arm_gift",
                          side_effect=lambda obj, **kw: False if obj == 10 else arm(obj, **kw)) as attempt:
            self.worker._tick()
        self.assertEqual([call.args[0] for call in attempt.call_args_list], [10, 20])
        self.assertTrue(self.worker.gift_pending)
        self.assertEqual(self.worker.gift_name, "Bob")
        self.assertEqual(self.pipe.calls.count("send"), 1)

    def test_unready_slots_do_not_queue_ahead_of_ready_selected_chest(self):
        self.bridge.buttons = [
            {**button(), "ready": False},
            {**button(11, 1), "ready": False},
            {**button(20, steam_id=BOB, name="Bob"), "ready": True},
        ]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertEqual([c for c in self.bridge.calls if c[0] == "arm_gift"],
                         [("arm_gift", 20, BOB)])
        self.assertEqual(self.pipe.calls.count("send"), 1)
        self.assertEqual(self.worker.gift_name, "Bob")
        self.assertNotIn(ALICE, self.worker.gift_member_attempts)

    def test_unready_selected_does_not_gift_ready_unselected_and_recovers_next_tick(self):
        self.bridge.buttons = [
            {**button(), "ready": False},
            {**button(20, steam_id=BOB, name="Bob"), "ready": True},
        ]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())
        self.assertFalse(self.worker.gift_attempts)
        self.bridge.buttons[0]["ready"] = True
        self.clock += 0.25
        self.worker._tick()
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)

    def test_guard_rejected_race_does_not_delay_another_ready_member_four_seconds(self):
        self.bridge.buttons = [
            {**button(), "ready": True},
            {**button(20, steam_id=BOB, name="Bob"), "ready": True},
        ]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.bridge.gift_result = {"done": 1, "invoked": 0}
        self.clock += 0.25
        self.worker._tick()
        self.assertFalse(self.worker.gift_pending)
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual([c for c in self.bridge.calls if c[0] == "arm_gift"],
                         [("arm_gift", 10, ALICE), ("arm_gift", 20, BOB)])
        self.assertEqual(self.worker.gifts, 0)

    def test_rejected_candidates_back_off_then_retry_without_clearing_selection(self):
        self.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        self.events()
        with patch.object(self.bridge, "arm_gift", return_value=False) as attempt:
            self.worker._tick()
            self.assertEqual(attempt.call_count, 2)
            self.clock += 0.25
            self.worker._tick()
            self.assertEqual(attempt.call_count, 2)
            self.clock += 4
            self.worker._tick()
            self.assertEqual(attempt.call_count, 2)
            self.clock += 4
            self.worker._tick()
            self.assertEqual(attempt.call_count, 4)
        self.assertEqual(self.worker.opts["gift_members"], frozenset({ALICE, BOB}))
        self.assertFalse(self.worker.gift_pending)
        self.assertNotIn("send", self.pipe.calls)
        self.assertFalse([ev for ev in self.events() if ev["kind"] == "log"])

    def test_unspent_or_exceptional_gift_yields_to_next_member(self):
        for exception in (0, 123):
            with self.subTest(exception=exception):
                worker = G.Worker(queue.Queue())
                worker.stop_flag = FakeStop()
                worker.set_opt(taps=False, open=False)
                worker.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
                self.select(ALICE, BOB, worker=worker)
                worker.set_opt(gift=True)
                worker._tick()
                worker.bridge.gift_result = {"done": 1, "exception": exception}
                worker._tick()
                self.assertEqual(worker.gifts, 0)
                logs = [ev for ev in list(worker.events.queue) if ev["kind"] == "log"]
                self.assertTrue(any(ev["level"] == ("bad" if exception else "warn")
                                    and ("送箱出错" if exception else "点了没扣费") in ev["text"]
                                    for ev in logs))
                self.clock += 4.1
                worker._tick()
                self.assertEqual([c for c in worker.bridge.calls if c[0] == "arm_gift"],
                                 [("arm_gift", 10, ALICE), ("arm_gift", 20, BOB)])

    def test_successful_member_without_clicked_update_yields_to_next_member(self):
        self.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE, BOB)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.bridge.gift_result = {"done": 1}
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.clock += 4.1
        self.worker._tick()
        self.assertEqual([c for c in self.bridge.calls if c[0] == "arm_gift"],
                         [("arm_gift", 10, ALICE), ("arm_gift", 20, BOB)])

    def test_balance_shortage_recovers_at_exact_price_without_retry_penalty(self):
        self.bridge.buttons = [button()]
        self.bridge.snapshot["balance"] = 999
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())
        self.assertFalse(self.worker.gift_attempts)
        self.assertEqual(self.worker.opts["gift_members"], frozenset({ALICE}))
        messages = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("Pets 不够" in text and "还差 1" in text for text in messages))
        self.bridge.snapshot["balance"] = 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.assertTrue(self.worker.gift_pending)

    def test_hidden_chest_with_stale_clicked_flag_can_recover_for_selected_member(self):
        self.bridge.buttons = [
            {**button(clicked=True), "ready": True, "reset_clicked": True},
            {**button(20, steam_id=BOB, clicked=True), "ready": True, "reset_clicked": True},
        ]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.assertNotIn(("arm_gift", 20, BOB), self.bridge.calls)
        self.assertTrue(self.worker.gift_pending)

    def test_claimed_hidden_chest_is_skipped_even_if_game_reset_its_clicked_flag(self):
        self.bridge.buttons = [{**button(), "ready": True, "gift_blocked": True}]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())

    def test_missing_price_and_no_slots_are_not_reported_as_balance_shortage(self):
        self.bridge.buttons = [button()]
        self.bridge.snapshot["shops"][0]["price"] = 0
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        messages = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("价格还没读到" in text for text in messages))
        self.assertFalse(any("Pets 不够" in text for text in messages))
        self.bridge.buttons[0]["clicked"] = True
        self.clock += 0.25
        self.worker._tick()
        messages = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertEqual(messages, [])
        self.assertNotIn("arm_gift", self.names())

    def test_no_teammate_chests_stays_silent_and_resumes_when_one_appears(self):
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.events()
        for buttons in ([], [button(clicked=True)],
                        [button(20, steam_id=BOB, name="Bob")]):
            with self.subTest(buttons=buttons):
                self.bridge.buttons = buttons
                for _ in range(3):
                    self.worker._tick()
                    self.clock += 61
                self.assertFalse([ev for ev in self.events() if ev["kind"] == "log"])
                self.assertNotIn("arm_gift", self.names())
                self.assertNotIn("send", self.pipe.calls)
                self.assertFalse(self.worker.gift_attempts)
                self.assertEqual(self.worker.opts["gift_members"], frozenset({ALICE}))
        self.bridge.buttons = [button()]
        self.worker._tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.worker.gifts, 1)
        logs = [ev for ev in self.events() if ev["kind"] == "log"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["level"], "good")
        self.assertIn("已送出普通箱给 Alice #1", logs[0]["text"])

    def test_latest_balance_read_prevents_arming_when_balance_drops(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.bridge.hooks["gift_buttons"] = lambda: self.bridge.snapshot.update(balance=999)
        self.worker._tick()
        self.assertNotIn("arm_gift", self.names())
        self.assertFalse(self.worker.gift_attempts)

    def test_roster_refresh_forces_button_scan_on_worker_and_resets_backoff(self):
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker.gift_attempts[(ALICE, 0, 10)] = self.clock + 100
        self.worker.request_teammates_refresh()
        self.assertNotIn("force_gift_scan", self.names())
        self.worker._tick()
        self.assertIn("force_gift_scan", self.names())
        self.assertFalse(self.worker.gift_attempts)
        self.assertEqual(self.worker.opts["gift_members"], frozenset({ALICE}))

    def test_manual_roster_refresh_never_scans_without_enabled_selected_gifts(self):
        self.select(ALICE)
        for gift, selected in ((False, {ALICE}), (True, set())):
            with self.subTest(gift=gift, selected=selected):
                self.bridge.calls.clear()
                self.worker.set_opt(gift=gift, gift_members=selected)
                self.worker.request_teammates_refresh()
                self.worker._tick()
                self.assertIn("teammates", self.names())
                self.assertNotIn("gift_buttons", self.names())
                self.assertNotIn("force_gift_scan", self.names())

    def test_forced_button_scan_failure_keeps_roster_and_auto_open_connected(self):
        self.select(ALICE)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, gift=True)
        self.bridge.hooks["gift_buttons"] = Mock(side_effect=OSError("scan failed"))
        self.worker.request_teammates_refresh()
        self.worker._tick()
        self.assertFalse(self.worker.members_error)
        self.assertTrue(self.worker.members_connected)
        self.assertTrue(self.worker.open_pending)
        self.assertNotIn("close", self.names())

    def test_duplicate_names_use_id_for_selection_and_log_unique_suffix(self):
        self.bridge.members = [member(ALICE, "Same"), member(BOB, "Same")]
        self.bridge.buttons = [button(name="Same"),
                               button(20, steam_id=BOB, name="Same")]
        self.select(BOB)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.assertIn(("arm_gift", 20, BOB), self.bridge.calls)
        self.assertNotIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.bridge.gift_result = {"done": 1}
        self.bridge.snapshot["spent"] += 1000
        self.worker._tick()
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("Same" in text and BOB[-6:] in text and "送出" in text for text in logs))
        labels = G.teammate_labels([member("111123456", "Same"), member("211123456", "Same")])
        self.assertEqual(len(set(labels.values())), 2)  # Even matching last 6 digits.

    def test_change_selection_during_blocked_scan_uses_latest_ids(self):
        self.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        entered, release = threading.Event(), threading.Event()
        errors = []

        def scan_hook():
            entered.set()
            if not release.wait(2):
                raise AssertionError("test did not release gift scan")

        def tick():
            try:
                self.worker._tick()
            except Exception as exc:
                errors.append(exc)

        self.bridge.hooks["gift_buttons"] = scan_hook
        thread = threading.Thread(target=tick)
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            self.worker.set_opt(gift_members={BOB})
        finally:
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertEqual([c for c in self.bridge.calls if c[0] == "arm_gift"],
                         [("arm_gift", 20, BOB)])

    def test_scan_and_balance_read_recheck_clear_or_switch_off(self):
        for step in ("gift_buttons", "state"):
            for change in ({"gift": False}, {"gift_members": frozenset()}):
                with self.subTest(step=step, change=change):
                    worker = G.Worker(queue.Queue())
                    worker.stop_flag = FakeStop()
                    worker.set_opt(taps=False, open=False)
                    self.select(ALICE, worker=worker)
                    worker.bridge.buttons = [button()]
                    worker.set_opt(gift=True)
                    reads = 0

                    def change_opt():
                        nonlocal reads
                        reads += 1
                        if step == "gift_buttons" or reads == 2:
                            worker.set_opt(**change)

                    worker.bridge.hooks[step] = change_opt
                    worker._tick()
                    self.assertFalse(worker.gift_pending)
                    self.assertNotIn("arm_gift", [c[0] for c in worker.bridge.calls])
                    self.assertNotIn("send", worker.pipe.calls)

    def test_balance_read_selection_change_can_choose_new_selected_id(self):
        self.bridge.buttons = [button(), button(20, steam_id=BOB, name="Bob")]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        reads = 0

        def change():
            nonlocal reads
            reads += 1
            if reads == 2:
                self.worker.set_opt(gift_members={BOB})

        self.bridge.hooks["state"] = change
        self.worker._tick()
        self.assertEqual([c for c in self.bridge.calls if c[0] == "arm_gift"],
                         [("arm_gift", 20, BOB)])

    def test_slow_arm_selection_change_or_switch_off_cancels_without_trigger(self):
        for change in ({"gift": False}, {"gift_members": {BOB}}):
            with self.subTest(change=change):
                worker = G.Worker(queue.Queue())
                worker.stop_flag = FakeStop()
                worker.set_opt(taps=False, open=False)
                self.select(ALICE, worker=worker)
                worker.bridge.buttons = [button()]
                worker.set_opt(gift=True)
                worker.bridge.hooks["arm_gift"] = lambda: worker.set_opt(**change)
                worker._tick()
                self.assertIn(("arm_gift", 10, ALICE), worker.bridge.calls)
                self.assertIn(("cancel_gift",), worker.bridge.calls)
                self.assertFalse(worker.gift_pending)
                self.assertNotIn("send", worker.pipe.calls)

    def test_cancel_after_slow_arm_suppresses_continuous_tap_in_same_tick(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(taps=True, gift=True)
        self.bridge.hooks["arm_gift"] = lambda: self.worker.set_opt(gift_members=frozenset())
        self.worker._tick()
        self.assertIn(("cancel_gift",), self.bridge.calls)
        self.assertNotIn("send", self.pipe.calls)
        self.assertFalse(self.worker.gift_pending)
        self.worker._tick()
        self.assertEqual(self.pipe.calls.count("send"), 1)  # Normal taps resume next tick.
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_live_identity_mismatch_rejects_reused_button_object(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.bridge.hooks["arm_gift"] = lambda: self.bridge.buttons[0].update(steam_id=BOB)
        self.worker._tick()
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.assertFalse(self.worker.gift_pending)
        self.assertNotIn("send", self.pipe.calls)

    def test_pending_gift_finishes_after_selection_cleared_without_new_request(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.worker.set_opt(gift_members=frozenset())
        self.bridge.gift_result = {"done": 1}
        self.bridge.snapshot["spent"] += 1000
        self.worker._tick()
        self.clock += 5
        self.worker._tick()
        self.assertEqual(self.worker.gifts, 1)
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_roster_periodic_changed_only_manual_refresh_and_pruning(self):
        self.worker._tick()
        first = [ev for ev in self.events() if ev["kind"] == "teammates"]
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0]["connected"])
        self.worker._tick()
        self.assertEqual(self.names().count("teammates"), 1)
        self.clock += 2
        self.worker._tick()
        self.assertEqual(self.names().count("teammates"), 2)
        self.assertFalse([ev for ev in self.events() if ev["kind"] == "teammates"])
        self.worker.set_opt(gift_members={ALICE, BOB})
        self.events()
        self.bridge.members = [member(ALICE), member(CAROL, "Carol")]
        self.worker.request_teammates_refresh()
        self.assertEqual(self.names().count("teammates"), 2)
        self.worker._tick()
        self.assertEqual(self.names().count("teammates"), 3)
        self.assertEqual(self.worker.opts["gift_members"], frozenset({ALICE}))
        update = next(ev for ev in self.events() if ev["kind"] == "teammates")
        self.assertEqual(update["selected"], frozenset({ALICE}))
        self.assertEqual({m["steam_id"] for m in update["members"]}, {ALICE, CAROL})
        self.bridge.members = []
        self.clock += 2
        self.worker._tick()
        update = next(ev for ev in self.events() if ev["kind"] == "teammates")
        self.assertEqual(update["members"], [])
        self.assertEqual(update["selected"], frozenset())
        self.assertTrue(update["connected"])
        self.assertFalse(self.pipe.calls)
        self.assertNotIn("install", self.names())

    def test_roster_rename_emits_and_reordering_does_not(self):
        self.worker._tick()
        self.events()
        self.bridge.members.reverse()
        self.clock += 2
        self.worker._tick()
        self.assertFalse([ev for ev in self.events() if ev["kind"] == "teammates"])
        self.bridge.members[0]["name"] = "Renamed"
        self.clock += 2
        self.worker._tick()
        self.assertTrue(any(ev["kind"] == "teammates" for ev in self.events()))

    def test_disconnect_clears_roster_selection_and_does_not_reselect_on_reconnect(self):
        self.select(ALICE)
        self.events()
        self.bridge.attached = False
        self.bridge.attach_ok = False
        self.bridge.last_error = "not running"
        self.worker._tick()
        update = next(ev for ev in self.events() if ev["kind"] == "teammates")
        self.assertFalse(update["connected"])
        self.assertEqual(update["members"], [])
        self.assertEqual(update["selected"], frozenset())
        self.bridge.attach_ok = True
        self.worker._tick()
        self.assertTrue(self.worker.members_connected)
        self.assertEqual(self.worker.opts["gift_members"], frozenset())
        self.worker.set_opt(gift_members={ALICE})
        self.worker._close_session()
        self.assertEqual(self.worker.opts["gift_members"], frozenset())
        self.assertFalse(self.worker.members)

    def test_roster_failure_blocks_gift_without_interrupting_auto_open_and_recovers(self):
        self.select(ALICE)
        self.bridge.hooks["teammates"] = Mock(side_effect=RuntimeError("roster unavailable"))
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.bridge.buttons = [button()]
        self.worker.set_opt(open=True, gift=True)
        self.worker.request_teammates_refresh()
        self.worker._tick()
        self.assertIn("arm", self.names())
        self.assertNotIn("gift_buttons", self.names())
        self.assertNotIn("close", self.names())
        update = [ev for ev in self.events() if ev["kind"] == "teammates"][-1]
        self.assertIn("roster unavailable", update["error"])
        self.assertEqual(self.worker._gift_selection(), frozenset())
        del self.bridge.hooks["teammates"]
        self.clock += 2
        self.worker._tick()
        self.assertFalse(self.worker.members_error)
        self.assertEqual(self.worker._gift_selection(), frozenset({ALICE}))

    def test_gift_scan_failure_does_not_reset_auto_open_connection(self):
        self.select(ALICE)
        self.worker.set_opt(open=True, gift=True)
        self.bridge.hooks["gift_buttons"] = Mock(side_effect=RuntimeError("scan failed"))
        self.worker._tick()
        self.assertNotIn("close", self.names())
        self.assertTrue(self.bridge.attached)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.clock += 4.25
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("scan failed" in text for text in logs))

    def test_partial_arm_failure_is_cancelled_before_later_continuous_taps(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(taps=True, gift=True)
        self.bridge.hooks["arm_gift"] = Mock(side_effect=OSError("partial write"))
        self.worker._tick()
        self.assertIn(("cancel_gift",), self.bridge.calls)
        self.assertFalse(self.worker.gift_pending)
        self.assertNotIn("send", self.pipe.calls)
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.pipe.calls.count("send"), 1)
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_roster_change_during_slow_scan_prunes_before_arm(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(gift=True)

        def leave():
            self.bridge.members = [member(BOB, "Bob")]
            self.clock += 3

        self.bridge.hooks["gift_buttons"] = leave
        self.worker._tick()
        self.assertEqual(self.worker.opts["gift_members"], frozenset())
        self.assertNotIn("arm_gift", self.names())

    def test_pending_reconnects_even_when_all_switches_off(self):
        for kind in ("open", "gift"):
            with self.subTest(kind=kind):
                self.worker.open_pending = kind == "open"
                self.worker.gift_pending = kind == "gift"
                self.worker.open_armed_at = self.worker.gift_armed_at = self.clock
                self.pipe.handle = None
                self.pipe.calls.clear()
                self.worker._tick()
                self.assertEqual(self.pipe.calls, ["connect"])
                self.assertIn("stats" if kind == "open" else "gift_stats", self.names())

    def test_disconnected_pipe_does_not_arm(self):
        self.pipe.connect_ok = False
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, gift=True)
        self.worker._tick()
        self.assertNotIn("arm", self.names())
        self.assertNotIn("arm_gift", self.names())

    def test_send_failure_cancels_and_defers_both_actions(self):
        for kind in ("open", "gift"):
            with self.subTest(kind=kind):
                worker = G.Worker(queue.Queue())
                worker.stop_flag = FakeStop()
                worker.set_opt(taps=False, open=False)
                self.select(ALICE, worker=worker)
                worker.set_opt(open=kind == "open", gift=kind == "gift")
                worker.bridge.snapshot["shops"][0]["ready"] = True
                worker.bridge.buttons = [button()]
                worker.pipe.send_ok = False
                worker._tick()
                self.assertIn(("cancel_" + kind,), worker.bridge.calls)
                self.assertFalse(worker.open_pending or worker.gift_pending)
                self.assertEqual(worker.opens + worker.gifts, 0)
                arm_count = sum(c[0] in ("arm", "arm_gift") for c in worker.bridge.calls)
                worker.set_opt(open=True, gift=True)
                self.clock += 0.25
                worker._tick()
                self.assertEqual(sum(c[0] in ("arm", "arm_gift") for c in worker.bridge.calls),
                                 arm_count)

    def test_timeout_cancels_without_immediate_rearm(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, gift=True)
        self.worker.open_pending = True
        self.worker.open_armed_at = self.clock - 5
        self.worker._tick()
        self.assertIn("cancel_open", self.names())
        self.clock += 0.25
        self.worker._tick()
        self.assertNotIn("arm", self.names())
        self.assertNotIn("arm_gift", self.names())
        self.worker.open_pending = False
        self.worker.gift_pending = True
        self.worker.gift_armed_at = self.clock - 5
        self.worker._tick()
        self.assertIn("cancel_gift", self.names())
        self.assertEqual(self.worker.opens + self.worker.gifts, 0)

    def test_completed_without_spend_or_with_exception_is_not_success(self):
        self.worker.open_pending = True
        self.worker.open_before = self.bridge.snapshot["spent"]
        self.worker.open_clicked_at = self.clock - 1
        self.bridge.open_stats = {"clicked": 1}
        self.worker._tick()
        self.assertEqual(self.worker.opens, 0)
        self.worker.gift_pending = True
        self.worker.gift_before = 0
        self.bridge.gift_result = {"done": 1, "exception": 123}
        self.worker._tick()
        self.assertEqual(self.worker.gifts, 0)

    def test_pin_delegates_and_restore_uses_actual_values(self):
        self.worker.set_opt(open=True, no_cooldown=True)
        self.worker._tick()
        cleared = next(c for c in self.bridge.calls if c[0] == "clear_cooldown")
        self.assertEqual(cleared[1], self.bridge.snapshot["shops"])
        self.bridge.restored = [{"name": "normal", "was_refresh": 0, "now_refresh": 90},
                                {"name": "emote", "was_refresh": 0, "now_refresh": 75}]
        self.worker.set_opt(no_cooldown=False)
        self.worker.request_cooldown_restore()
        self.worker._tick()
        messages = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("90 秒" in text and "75 秒" in text for text in messages))

    def test_cooldown_alone_works_without_installing_or_sending_taps(self):
        self.bridge.install_ok = False
        self.worker.set_opt(no_cooldown=True)
        self.worker._tick()
        self.assertIn("clear_cooldown", self.names())
        self.assertNotIn("install", self.names())
        self.assertNotIn("arm", self.names())
        self.assertFalse(self.pipe.calls)

    def test_disabling_cooldown_automatically_requests_restore(self):
        self.worker.set_opt(no_cooldown=True)
        self.worker._tick()
        self.worker.set_opt(no_cooldown=False)
        self.worker._tick()
        self.assertIn("restore_cooldown", self.names())
        self.assertFalse(self.worker.restore_pending)

    def test_reenabling_cooldown_pins_immediately_without_old_restore(self):
        self.worker.set_opt(no_cooldown=True)
        self.worker._tick()
        self.worker.set_opt(no_cooldown=False)
        self.worker._tick()
        self.worker.set_opt(no_cooldown=True)
        self.clock += 0.1
        self.worker._tick()
        self.assertEqual(self.names().count("clear_cooldown"), 2)
        self.assertEqual(self.names().count("restore_cooldown"), 1)
        self.assertFalse(self.worker.restore_pending)

    def test_disable_during_pin_restores_before_next_open(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.bridge.hooks["clear_cooldown"] = lambda: self.worker.set_opt(no_cooldown=False)
        self.worker._tick()
        self.assertIn("restore_cooldown", self.names())
        self.assertLess(self.names().index("restore_cooldown"), self.names().index("arm"))

    def test_pending_open_does_not_suspend_cooldown_maintenance(self):
        self.worker.set_opt(open=True, no_cooldown=True)
        self.worker.open_pending = True
        self.worker.open_armed_at = self.clock
        self.worker._tick()
        self.assertIn("clear_cooldown", self.names())
        self.assertTrue(self.worker.open_pending)

    def test_reenable_during_restore_failure_resumes_pin_and_clears_retry(self):
        self.worker.request_cooldown_restore()

        def fail():
            self.worker.set_opt(no_cooldown=True)
            raise OSError("temporary")

        self.bridge.hooks["restore_cooldown"] = fail
        self.worker._tick()
        self.assertFalse(self.worker.restore_pending)
        self.assertIn("clear_cooldown", self.names())

    def test_restore_failure_blocks_new_open_until_retry_succeeds(self):
        self.worker.set_opt(no_cooldown=True)
        self.worker._tick()
        self.worker.set_opt(open=True, no_cooldown=False)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.bridge.hooks["restore_cooldown"] = Mock(side_effect=OSError("temporary"))
        self.worker._tick()
        self.assertNotIn("arm", self.names())
        self.assertTrue(self.worker.restore_pending)
        self.bridge.hooks.clear()
        self.clock += 1.0
        self.worker._tick()
        self.assertIn("arm", self.names())
        self.assertFalse(self.worker.restore_pending)

    def test_disable_during_arm_cancels_until_cooldown_restores(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.bridge.hooks["arm"] = lambda: self.worker.set_opt(no_cooldown=False)
        self.worker._tick()
        self.assertIn("cancel_open", self.names())
        self.assertFalse(self.worker.open_pending)
        self.assertNotIn("send", self.pipe.calls)
        self.bridge.hooks.clear()
        self.worker._tick()
        self.assertIn("restore_cooldown", self.names())

    def test_stop_during_pin_prevents_more_state_reads_and_spending(self):
        self.worker.set_opt(open=True, no_cooldown=True)
        self.bridge.hooks["clear_cooldown"] = self.worker.shutdown
        self.worker._tick()
        self.assertEqual(self.names().count("state"), 1)
        self.assertNotIn("arm", self.names())
        self.assertNotIn("send", self.pipe.calls)

    def test_cooldown_reconnect_pins_immediately_in_new_session(self):
        self.worker.set_opt(no_cooldown=True)
        self.worker._tick()
        self.worker._close_session()
        self.clock += 0.1
        self.worker._tick()
        self.assertEqual(self.names().count("clear_cooldown"), 2)
        self.assertTrue(self.worker.opts["no_cooldown"])

    def test_open_switch_off_during_pin_does_not_submit(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.bridge.hooks["clear_cooldown"] = lambda: self.worker.set_opt(open=False)
        self.worker._tick()
        self.assertNotIn("arm", self.names())
        self.assertNotIn("send", self.pipe.calls)
        self.assertFalse(self.worker.open_pending)

    def test_open_switch_off_during_arm_cancels_and_suppresses_tap(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, taps=True)
        self.bridge.hooks["arm"] = lambda: self.worker.set_opt(open=False)
        self.worker._tick()
        self.assertIn("cancel_open", self.names())
        self.assertNotIn("send", self.pipe.calls)
        self.assertFalse(self.worker.open_pending)
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.pipe.calls.count("send"), 1)

    def test_restore_transient_failure_is_retried_with_backoff(self):
        self.worker.request_cooldown_restore()
        self.bridge.hooks["restore_cooldown"] = Mock(side_effect=OSError("temporary"))
        self.worker._tick()
        self.assertTrue(self.worker.restore_pending)
        self.bridge.hooks.clear()
        self.clock += 0.5
        self.worker._tick()
        self.assertEqual(self.names().count("restore_cooldown"), 1)
        self.clock += 0.5
        self.worker._tick()
        self.assertEqual(self.names().count("restore_cooldown"), 2)
        self.assertFalse(self.worker.restore_pending)

    def test_busy_healthy_pipe_defers_without_arming_or_penalty(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(open=True, gift=True)
        self.pipe.busy = True
        self.worker._tick()
        self.assertIsNotNone(self.pipe.handle)
        self.assertNotIn("arm", self.names())
        self.assertNotIn("arm_gift", self.names())
        self.assertEqual(self.worker.retry_after, 0)
        self.assertFalse(self.worker.gift_attempts)
        self.pipe.busy = False
        self.clock += 0.25
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)

    def test_simulation_pause_keeps_state_polling_and_trigger_immediate(self):
        self.worker.rhythm = Mock()
        self.worker.rhythm.delay.return_value = 5.0
        self.worker.set_opt(taps=True, simulate=True)
        self.worker._tick()
        self.assertEqual(self.pipe.calls.count("send"), 1)
        self.assertEqual(self.worker.stop_flag.waits[-1], 0.25)
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.names().count("state"), 2)
        self.assertEqual(self.pipe.calls.count("send"), 1)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.clock += 0.25
        self.worker._tick()
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.pipe.calls.count("send"), 2)

    def test_simulation_early_tap_does_not_add_state_reads(self):
        self.worker.rhythm = Mock()
        self.worker.rhythm.delay.return_value = 0.15
        self.worker.set_opt(taps=True, simulate=True)
        self.worker._tick()
        self.assertAlmostEqual(self.worker.stop_flag.waits[-1], 0.15)
        self.clock += 0.15
        self.worker._tick()
        self.assertEqual(self.names().count("state"), 1)
        self.assertEqual(self.names().count("teammates"), 1)
        self.assertEqual(self.pipe.calls.count("send"), 2)
        self.assertAlmostEqual(self.worker.stop_flag.waits[-1], 0.1)

    def test_simulation_pending_gift_is_polled_during_long_pause(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(taps=True, simulate=True)
        self.worker.rhythm = Mock()
        self.worker.rhythm.delay.return_value = 5.0
        self.worker._tick()
        self.worker.set_opt(gift=True)
        self.clock += 0.25
        self.worker._tick()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.worker.gifts, 1)
        logs = [e["text"] for e in self.events() if e["kind"] == "log"]
        self.assertTrue(any("已送出" in text and "（-1,000 Pets）" in text for text in logs))
        self.assertFalse(any("等对方接收" in text for text in logs))

    def test_default_fixed_rhythm_has_no_rng_or_extra_reads(self):
        self.worker.rhythm = Mock()
        self.worker.set_opt(taps=True)
        for _ in range(4):
            self.worker._tick()
            self.clock += 0.25
        self.worker.rhythm.delay.assert_not_called()
        self.assertEqual(self.pipe.calls.count("send"), 4)
        self.assertEqual(self.names().count("state"), 4)
        self.assertEqual(self.worker.stop_flag.waits, [0.25] * 4)

    def test_simulation_settings_reset_long_rest_without_delaying_new_tap(self):
        self.worker.rhythm = Mock()
        self.worker.rhythm.delay.return_value = 4.0
        self.worker.set_opt(taps=True, simulate=True)
        self.worker._tick()
        self.assertEqual(self.pipe.frames, 1)
        self.clock += 0.25
        self.worker.set_opt(rate=8.0)
        self.worker._tick()
        self.assertEqual(self.pipe.frames, 2)
        self.assertEqual(self.worker.rhythm.reset.call_count, 2)
        self.worker.set_opt(simulate=False)
        self.clock += 0.125
        self.worker._tick()
        self.assertEqual(self.pipe.frames, 3)
        self.assertEqual(self.worker.stop_flag.waits[-1], 0.125)

    def test_simulation_shutdown_during_rest_remains_immediate(self):
        self.worker.rhythm = Mock()
        self.worker.rhythm.delay.return_value = 4.0
        self.worker.set_opt(taps=True, simulate=True)
        self.worker._tick()
        self.worker.shutdown()
        reads = self.names().count("state")
        self.worker._tick()
        self.assertEqual(self.names().count("state"), reads)
        self.assertEqual(self.pipe.frames, 1)

    def test_simulation_preserves_poll_budget_and_long_term_rate(self):
        import random
        for rate in (4.0, 8.0, 12.0):
            with self.subTest(rate=rate):
                self.clock = 100.0
                worker = G.Worker(queue.Queue())
                worker.stop_flag = FakeStop()
                worker.set_opt(taps=True, simulate=True, rate=rate, open=False)
                worker.rhythm = G.TapRhythm(random.Random(913))
                worker.stop_flag.on_wait = lambda: setattr(
                    self, "clock", self.clock + worker.stop_flag.waits[-1])
                sent = []
                send = worker.pipe.send

                def record_send(taps=1):
                    sent.append(self.clock)
                    return send(taps)

                worker.pipe.send = record_send
                duration = 600
                until = self.clock + duration
                while self.clock < until:
                    worker._tick()
                names = [call[0] for call in worker.bridge.calls]
                self.assertLessEqual(names.count("state"), duration * rate + 1)
                self.assertLessEqual(names.count("teammates"), duration / 2 + 1)
                self.assertAlmostEqual(worker.pipe.frames / duration, rate, delta=rate * 0.05)
                intervals = [b - a for a, b in zip(sent, sent[1:])]
                self.assertGreaterEqual(min(intervals), 0.6 / rate - 1e-9)
                self.assertGreater(max(intervals), 1.3)
                pauses = [a for a, b in zip(sent, sent[1:]) if b - a > 1.35 / rate]
                gaps = [b - a for a, b in zip(pauses, pauses[1:])]
                self.assertLess(min(gaps), 2.0)
                self.assertGreater(max(gaps), 20.0)

    def test_unready_gift_is_silent_and_retries_without_false_success_count(self):
        self.bridge.buttons = [button()]
        self.select(ALICE)
        self.worker.set_opt(gift=True)
        self.worker._tick()
        self.events()
        self.bridge.gift_result = {"done": 1, "invoked": 0}
        self.bridge.snapshot["spent"] += 1000  # Another purchase is not this skipped gift.
        self.clock += 0.25
        self.worker._tick()
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.worker.gifts, 0)
        self.assertIn("refresh_gift_flags", self.names())
        self.assertIsNone(self.worker.gift_target)
        self.assertEqual(self.worker.gift_attempts[(ALICE, 0, 10)], self.clock + 8)
        for delay in (0.25, 4.0, 4.0):
            self.clock += delay
            self.worker._tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertEqual(self.names().count("arm_gift"), 2)
        self.assertFalse([ev for ev in self.events() if ev["kind"] == "log"])
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.clock += 0.25
        self.worker._tick()
        self.assertEqual(self.worker.gifts, 1)
        logs = [ev for ev in self.events() if ev["kind"] == "log"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["level"], "good")
        self.assertIn("已送出普通箱给 Alice #1", logs[0]["text"])

    def test_shutdown_only_sets_stop(self):
        self.worker.open_pending = True
        self.worker.shutdown()
        self.assertTrue(self.worker.stop_flag.is_set())
        self.assertNotIn("close", self.names())
        self.assertNotIn("close", self.pipe.calls)

    def test_stop_after_attach_state_install_scan_or_arm(self):
        for step in ("attach", "state", "teammates", "install", "gift_buttons", "arm", "arm_gift"):
            with self.subTest(step=step):
                worker = G.Worker(queue.Queue())
                worker.stop_flag = FakeStop()
                worker.set_opt(taps=False, open=False)
                if step in ("gift_buttons", "arm_gift"):
                    self.select(ALICE, worker=worker)
                worker.set_opt(open=step != "arm_gift", gift=True)
                worker.bridge.snapshot["shops"][0]["ready"] = step == "arm"
                worker.bridge.buttons = [button()]
                worker.bridge.hooks[step] = worker.shutdown
                worker._tick()
                self.assertEqual(worker.bridge.calls[-1][0], step)
                self.assertNotIn("send", worker.pipe.calls)

    def test_cleanup_failures_still_close_both_reset_pending_and_publish_status(self):
        self.worker.open_pending = self.worker.gift_pending = True
        self.bridge.close_error = RuntimeError("restore failed")
        self.pipe.close_error = RuntimeError("pipe close failed")
        self.worker.shutdown()
        self.worker.run()
        self.assertIn("close", self.names())
        self.assertIn("close", self.pipe.calls)
        self.assertFalse(self.worker.open_pending or self.worker.gift_pending)
        self.assertEqual(self.worker.retry_after, 0)
        events = self.events()
        logs = [ev["text"] for ev in events if ev["kind"] == "log"]
        self.assertTrue(any("restore failed" in text for text in logs))
        self.assertTrue(any("pipe close failed" in text for text in logs))
        self.assertTrue(any(ev["kind"] == "status" and not ev["attached"] for ev in events))

    def test_run_recovers_from_state_and_cleanup_errors(self):
        self.bridge.hooks["state"] = Mock(side_effect=RuntimeError("read failed"))
        self.bridge.close_error = RuntimeError("restore failed")
        self.worker.open_pending = self.worker.gift_pending = True
        self.worker.stop_flag.on_wait = self.worker.shutdown
        self.worker.run()
        self.assertIn(1.5, self.worker.stop_flag.waits)
        self.assertFalse(self.worker.open_pending or self.worker.gift_pending)
        self.assertGreaterEqual(self.names().count("close"), 1)
        self.assertIn("close", self.pipe.calls)

    def test_run_reports_process_exit_without_background_error(self):
        self.bridge.hooks["state"] = Mock(side_effect=OSError(299, "read failed"))
        self.bridge.exited = True
        self.worker.set_opt(open=True, gift=True)
        self.worker.stop_flag.on_wait = self.worker.shutdown
        self.worker.run()
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("游戏已退出" in text for text in logs))
        self.assertFalse(any("后台线程出错" in text for text in logs))
        self.assertTrue(self.worker.opts["open"] and self.worker.opts["gift"])
        self.assertIn("close", self.names())
        self.assertIn("close", self.pipe.calls)

    def test_worker_owns_final_cleanup_after_stop_during_attach(self):
        worker = G.Worker(queue.Queue())
        entered, release = threading.Event(), threading.Event()
        close_threads = []

        def attach_hook():
            entered.set()
            if not release.wait(2):
                raise AssertionError("test did not release attach")

        worker.bridge.hooks["attach"] = attach_hook
        worker.bridge.hooks["close"] = lambda: close_threads.append(threading.get_ident())
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            worker.shutdown()
            self.assertNotIn(("close",), worker.bridge.calls)
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(close_threads, [worker.ident])
        self.assertEqual([c[0] for c in worker.bridge.calls], ["attach", "close"])
        self.assertEqual(worker.pipe.calls, ["close"])

    def test_retry_wait_is_interruptible_by_shutdown(self):
        worker = G.Worker(queue.Queue())
        waiting = threading.Event()
        worker.bridge.hooks["state"] = Mock(side_effect=RuntimeError("read failed"))
        original_wait = worker.stop_flag.wait

        def wait(seconds):
            waiting.set()
            return original_wait(seconds)

        worker.stop_flag.wait = wait
        worker.start()
        try:
            self.assertTrue(waiting.wait(1))
            worker.shutdown()
            worker.join(0.5)
            self.assertFalse(worker.is_alive())
        finally:
            worker.shutdown()
            worker.join(2)


class AutoAllGiftTests(unittest.TestCase):
    setUp = WorkerTests.setUp
    events = WorkerTests.events
    names = WorkerTests.names

    def refresh(self):
        self.clock += 2.1
        self.worker._refresh_teammates()

    def test_enabling_selects_current_team_and_enrolls_new_members_without_a_picker(self):
        self.worker.set_opt(gift=True, gift_all=True)
        self.refresh()
        self.assertEqual(self.worker._gift_selection(), {ALICE, BOB})
        self.bridge.members.append(member(CAROL, "Carol"))
        self.refresh()
        self.assertEqual(self.worker._gift_selection(), {ALICE, BOB, CAROL})
        event = [ev for ev in self.events() if ev["kind"] == "teammates"][-1]
        self.assertTrue(event["all_members"])
        self.assertEqual(event["selected"], {ALICE, BOB, CAROL})

    def test_new_member_can_receive_a_gift_without_enabling_hunt_or_switching_rooms(self):
        self.bridge.room = 123
        self.worker.set_opt(gift=True, gift_all=True)
        self.worker._tick()
        self.bridge.members.append(member(CAROL, "Carol"))
        self.bridge.buttons = [button(steam_id=CAROL, name="Carol")]
        self.clock += 2.1
        self.worker._tick()
        self.assertIn(("arm_gift", 10, CAROL), self.bridge.calls)
        self.assertFalse(self.worker.opts["hunt"])
        self.assertNotIn("arm_lobby", self.names())

    def test_disabling_restores_manual_selection_and_stops_enrolling_new_members(self):
        self.refresh()
        self.worker.set_opt(gift=True, gift_members={BOB}, gift_all=True)
        self.assertEqual(self.worker._gift_selection(), {ALICE, BOB})
        self.worker.set_opt(gift_all=False)
        self.bridge.members.append(member(CAROL, "Carol"))
        self.refresh()
        self.assertEqual(self.worker._gift_selection(), {BOB})
        self.assertEqual(self.worker.opts["gift_members"], {BOB})

    def test_departed_members_are_removed_and_new_room_members_enrolled_after_reconnect(self):
        self.worker.set_opt(gift=True, gift_all=True)
        self.refresh()
        self.bridge.members = [member(BOB, "Bob")]
        self.refresh()
        self.assertEqual(self.worker._gift_selection(), {BOB})
        self.worker._clear_teammates()
        self.assertFalse(self.worker._gift_selection())
        self.assertTrue(self.worker.opts["gift_all"])
        self.bridge.members = [member(CAROL, "Carol")]
        self.refresh()
        self.assertEqual(self.worker._gift_selection(), {CAROL})

    def test_gift_master_switch_and_roster_read_errors_block_automatic_gifts(self):
        self.worker.set_opt(gift_all=True)
        self.refresh()
        self.assertFalse(self.worker._gift_selection())
        self.worker.set_opt(gift=True)
        self.assertTrue(self.worker._gift_selection())
        self.worker.members_error = "read failed"
        self.assertFalse(self.worker._gift_selection())


class HuntTests(unittest.TestCase):
    setUp = WorkerTests.setUp
    events = WorkerTests.events
    names = WorkerTests.names

    def tick(self, elapsed=0.25):
        self.clock += elapsed
        self.worker._tick()

    def finish_action(self, action, room=None):
        self.assertEqual(self.worker.hunt_action, action)
        self.bridge.open_stats = {"clicked": 1, "exception": 0}
        if room is not None:
            self.bridge.room = room
        self.tick()

    def enter_room(self, room=123):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.finish_action("join", room)
        self.tick()
        self.assertEqual(self.worker.hunt_phase, "gifting")
        self.tick()
        self.tick(G.HUNT_SETTLE + 0.1)

    def assert_departure(self):
        if not self.worker.hunt_action:
            self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_stable_partial_roster_does_not_override_games_loading_state(self):
        self.bridge.room_loaded = False
        self.bridge.buttons = [button()]
        self.enter_room()
        self.tick(20)
        self.assertFalse(self.worker.hunt_action)
        self.assertNotIn("arm_gift", self.names())
        self.assertNotIn("gift_buttons", self.names())
        self.bridge.room_loaded = True
        self.tick()
        self.assertTrue(self.worker.gift_pending)

    def test_completed_empty_scan_leaves_without_observation_delay(self):
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.names().count("gift_buttons"), 1)
        self.assertEqual(self.names().count("invalidate_gifts"), 2)

    def test_unknown_chest_flags_do_not_block_actual_gifts(self):
        self.bridge.chest_flags = {}
        self.bridge.buttons = [dict(button(), ready=True)]
        self.enter_room()
        self.assertFalse(self.worker.hunt_action)
        self.assertTrue(self.worker.gift_pending)

    def test_never_completed_loading_has_a_bounded_explicit_timeout(self):
        self.bridge.room_loaded = False
        self.enter_room()
        self.tick(G.HUNT_LOAD_TIMEOUT + 0.1)
        self.assertEqual(self.worker.hunt_phase, "leave")
        self.assertNotIn("arm_gift", self.names())
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("加载等待超时" in text for text in logs))
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_unknown_chest_flags_do_not_add_an_empty_room_wait(self):
        self.bridge.chest_flags = {}
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("没有可送箱子，直接换房" in text for text in logs))
        self.assertFalse(any("复核" in text or "状态同步" in text for text in logs))

    def test_unavailable_slot_is_reconsidered_when_delayed_flags_arrive(self):
        self.bridge.scan_complete = False
        self.bridge.buttons = [dict(button(), ready=False)]
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.assertEqual(self.worker.gifts, 0)
        self.tick()
        self.assertEqual(self.names().count("arm_gift"), 1)
        self.bridge.chest_flags[(ALICE, 0)] = True
        self.tick()
        self.assertEqual(self.names().count("arm_gift"), 2)
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1, "ready": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertEqual(self.worker.gifts, 1)

    def test_chest_checks_are_not_logged_as_successful_gifts(self):
        self.bridge.buttons = [dict(button(), ready=False)]
        self.enter_room()
        events = self.events()
        hunts = [ev["text"] for ev in events if ev["kind"] == "hunt"]
        logs = [ev["text"] for ev in events if ev["kind"] == "log"]
        self.assertTrue(any("本房已送 0 箱" in text for text in hunts))
        self.assertFalse(any("正在给房内" in text or "已送出" in text for text in logs + hunts))

    def test_rejected_ready_slots_are_reported_without_an_extra_room_delay(self):
        self.bridge.buttons = [dict(button(), ready=True)]
        self.bridge.chest_flags[(ALICE, 0)] = True
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 0)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("房内 1 个箱子暂不可送" in text for text in logs))
        self.assertFalse(any("没有可送箱子" in text for text in logs))

    def test_random_join_precedes_any_gifting_to_old_room(self):
        self.bridge.room = 111
        self.bridge.buttons = [button()]
        self.worker.set_opt(hunt=True, gift=True, open=True)
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertNotIn("arm_gift", self.names())
        self.assertNotIn("arm", self.names())
        self.finish_action("leave", 0)
        self.tick()
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.assertEqual(self.worker.hunt_action, "search")
        self.assertIn(111, self.worker.hunt_picker.visited)
        self.finish_action("search")
        self.tick()
        self.tick()
        self.assertEqual(self.worker.hunt_action, "join")
        self.assertNotIn("arm_gift", self.names())

    def test_all_current_members_are_selected_without_manual_gift_switch(self):
        self.bridge.buttons = [button()]
        self.enter_room()
        self.assertFalse(self.worker.opts["gift"])
        self.assertEqual(self.worker.opts["gift_members"], frozenset())
        self.assertEqual(self.worker._gift_selection(), {ALICE, BOB})
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)

    def test_successful_slots_are_not_repeated_even_when_button_resets(self):
        self.bridge.buttons = [button(), button(obj=11, kind=1)]
        self.bridge.snapshot["shops"].append(shop("emote", 2))
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertIn((ALICE, 0), self.worker.hunt_seen)
        self.tick(4.1)
        self.assertEqual(self.bridge.calls[-1][0], "arm_gift")
        self.assertEqual(self.bridge.calls[-1][1], 11)
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick()
        self.assertEqual(self.worker.hunt_phase, "leave")
        self.assertFalse(self.worker.hunt_action)
        self.tick(G.HUNT_LEAVE_DWELL + 0.1)
        self.assert_departure()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 2)
        self.assertEqual(self.names().count("arm_gift"), 2)

    def test_no_chests_switches_rooms_on_the_first_completed_scan(self):
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.hunt_rooms, 1)
        self.assertNotIn("arm_gift", self.names())
        self.assertEqual(self.names().count("invalidate_gifts"), 2)

    def test_cached_no_chests_still_checks_the_actual_buttons(self):
        self.bridge.buttons = [button()]
        self.bridge.chest_flags = {(sid, kind): False
                                   for sid in (ALICE, BOB) for kind in (0, 1)}
        self.enter_room()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.hunt_action)
        self.assertIn("gift_buttons", self.names())
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)

    def test_partial_scans_do_not_mistake_loading_for_no_chests(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.assertEqual(self.worker.hunt_phase, "gifting")
        self.assertFalse(self.worker.hunt_action)
        self.tick(0.5)
        self.assertFalse(self.worker.hunt_action)
        self.bridge.scan_complete = True
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_empty_room_needs_no_gift_scan(self):
        self.bridge.members = []
        self.enter_room()
        self.assert_departure()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertNotIn("gift_buttons", self.names())

    def test_missing_prices_and_unaffordable_boxes_do_not_hold_room(self):
        for price, balance in ((0, 10000), (1000, 0)):
            with self.subTest(price=price, balance=balance):
                self.worker._hunt_reset()
                self.bridge.room = 0
                self.bridge.snapshot.update(balance=balance)
                self.bridge.snapshot["shops"][0]["price"] = price
                self.bridge.buttons = [button()]
                self.enter_room()
                self.assertEqual(self.worker.hunt_action, "leave")
        self.assertNotIn("arm_gift", self.names())

    def test_enabling_hunt_finishes_pending_self_open_and_server_wait(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["waiting_for_server"] = True
        self.worker.set_opt(hunt=True)
        self.tick()
        self.tick(G.WAIT_NOTICE_AFTER + 0.1)
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.worker.hunt_phase, "idle")
        self.assertNotIn("cancel_open", self.names())
        self.assertNotIn("arm_lobby", self.names())
        self.bridge.snapshot["shops"][0].update(waiting_for_server=False, ready=False)
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 1)
        self.assertNotIn("arm_lobby", self.names())
        self.tick()
        self.assertEqual(self.worker.hunt_action, "reset")
        self.assertEqual(self.names().count("arm"), 1)

    def test_enabling_auto_open_during_hunt_serializes_self_and_teammate_purchases(self):
        self.bridge.buttons = [button(), button(obj=11, steam_id=BOB, name="Bob")]
        self.enter_room()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.tick()
        self.assertNotIn("arm", self.names())
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot.update(spent=1100, balance=4000)
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        self.assertNotIn("arm", self.names())
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.worker.open_before, 1100)
        self.assertFalse(self.worker.gift_pending)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["ready"] = False
        self.bridge.snapshot.update(spent=2100, balance=3000)
        self.tick()
        self.assertEqual((self.worker.opens, self.worker.gifts), (1, 1))
        self.assertEqual(self.names().count("arm_gift"), 1)
        self.tick(4.1)
        self.assertTrue(self.worker.gift_pending)
        self.assertEqual(self.worker.gift_before, 2100)
        self.assertIn(("arm_gift", 11, BOB), self.bridge.calls)
        self.bridge.snapshot.update(spent=3100, balance=2000)
        self.tick()
        self.assertEqual((self.worker.opens, self.worker.gifts), (1, 2))
        self.assertEqual(self.names().count("arm"), 1)

    def test_pending_lobby_dispatch_is_acknowledged_before_self_open(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.assertEqual(self.worker.hunt_action, "reset")
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.tick()
        self.assertNotIn("arm", self.names())
        self.finish_action("reset")
        self.assertFalse(self.worker.hunt_action)
        self.assertNotIn("arm", self.names())
        self.bridge.open_stats = {}
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.assertEqual(self.names().count("arm_lobby"), 1)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["ready"] = False
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertEqual(self.worker.opens, 1)
        self.tick()
        self.assertEqual(self.worker.hunt_action, "search")

    def test_continuously_ready_self_chests_give_room_gifting_a_turn(self):
        self.bridge.buttons = [button(), button(obj=11, steam_id=BOB, name="Bob")]
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot.update(spent=1100, balance=20000)
        self.tick()
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True, rate=1.0)
        self.tick(2.1)
        self.assertTrue(self.worker.open_pending)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick(2.1)
        self.assertEqual(self.worker.opens, 1)
        self.tick(2.1)
        self.assertFalse(self.worker.open_pending)
        self.assertTrue(self.worker.gift_pending)
        self.assertIn(("arm_gift", 11, BOB), self.bridge.calls)
        self.assertEqual(self.names().count("arm"), 1)

    def test_auto_open_runs_during_hunt_retry_backoff(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.tick(4.1)
        self.assertEqual(self.worker.hunt_phase, "retry")
        deadline = self.worker.hunt_deadline
        lobby_attempts = self.names().count("arm_lobby")
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["ready"] = False
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick()
        self.assertEqual(self.worker.opens, 1)
        self.assertEqual(self.worker.hunt_phase, "retry")
        self.assertEqual(self.worker.hunt_deadline, deadline)
        self.assertEqual(self.names().count("arm_lobby"), lobby_attempts)

    def test_switching_off_auto_open_during_hunt_arm_cancels_the_request(self):
        self.bridge.scan_complete = False
        self.enter_room()
        frames = self.pipe.frames
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, taps=True)
        self.bridge.hooks["arm"] = lambda: self.worker.set_opt(open=False)
        self.tick()
        self.assertIn("arm", self.names())
        self.assertIn("cancel_open", self.names())
        self.assertFalse(self.worker.open_pending)
        self.assertFalse(self.worker.hunt_action)
        self.assertNotIn("arm_gift", self.names())
        self.assertEqual(self.pipe.frames, frames)

    def test_disabling_both_modes_finishes_self_open_once(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True)
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.worker.set_opt(open=False, hunt=False)
        self.bridge.open_stats = {"clicked": 1}
        self.bridge.snapshot["shops"][0]["waiting_for_server"] = True
        self.tick()
        self.assertTrue(self.worker.open_pending)
        self.assertNotIn("cancel_open", self.names())
        self.bridge.snapshot["shops"][0]["waiting_for_server"] = False
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick()
        self.assertEqual(self.worker.opens, 1)
        self.assertEqual(self.worker.hunt_phase, "idle")
        self.assertEqual(self.names().count("arm"), 1)
        self.assertNotIn("cancel_open", self.names())

    def test_disabled_mode_cancels_queued_lobby_action(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        frames = self.pipe.frames
        self.worker.set_opt(hunt=False)
        self.tick()
        self.assertIn("cancel_open", self.names())
        self.assertEqual(self.worker.hunt_phase, "idle")
        self.assertEqual(self.pipe.frames, frames)
        self.assertEqual(self.worker.opts["gift_members"], frozenset())

    def test_pending_gift_is_finished_before_changing_rooms(self):
        self.bridge.buttons = [button()]
        self.enter_room()
        self.bridge.buttons = []
        self.tick(1)
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.hunt_action)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick()
        self.assertEqual(self.worker.hunt_phase, "leave")
        self.assertFalse(self.worker.hunt_action)
        self.tick(G.HUNT_LEAVE_DWELL - 0.5)
        self.assertFalse(self.worker.hunt_action)
        self.tick(0.6)
        self.assert_departure()
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_failed_join_retries_with_backoff(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.finish_action("join")
        self.tick(G.HUNT_JOIN_TIMEOUT + 0.1)
        self.assertEqual(self.worker.hunt_phase, "retry")
        attempts = self.names().count("arm_lobby")
        self.tick(1)
        self.assertEqual(self.names().count("arm_lobby"), attempts)
        self.tick(G.HUNT_RETRY)
        self.assertEqual(self.worker.hunt_action, "reset")

    def test_dispatch_timeout_cancels_and_does_not_spam_join(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.tick(4.1)
        self.assertEqual(self.worker.hunt_phase, "retry")
        self.assertIn("cancel_open", self.names())
        self.assertEqual(self.names().count("arm_lobby"), 1)

    def test_game_exception_identifies_stage_and_rediscovers_ui_after_backoff(self):
        for action, stage in (("leave", "离开当前房间"), ("reset", "准备随机入房"),
                              ("search", "搜索房间"),
                              ("join", "进入随机房间")):
            with self.subTest(action=action):
                self.worker._hunt_reset()
                self.worker.set_opt(hunt=True)
                self.worker.hunt_phase = "join" if action == "search" else action
                if action == "join":
                    self.worker.hunt_picker.update([123], self.clock)
                    self.worker.hunt_target = 123
                self.tick()
                self.assertEqual(self.worker.hunt_action, action)
                invalidations = self.names().count("invalidate_lobby")
                self.bridge.open_stats = {"clicked": 1, "exception": 0xE11}
                self.tick()
                self.assertEqual(self.worker.hunt_phase, "retry")
                self.assertFalse(self.worker.hunt_action)
                self.assertEqual(self.names().count("invalidate_lobby"), invalidations + 1)
                logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
                self.assertTrue(any(stage in text and "0xE11" in text for text in logs))
                attempts = self.names().count("arm_lobby")
                self.tick(1)
                self.assertEqual(self.names().count("arm_lobby"), attempts)
                self.tick(G.HUNT_RETRY)
                self.assertEqual(self.worker.hunt_action, "reset")

    def test_room_change_invalidates_old_targets_and_per_room_deduplication(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.worker.hunt_seen.add((ALICE, 0))
        self.bridge.room = 456
        self.tick()
        self.assertEqual(self.worker.hunt_lobby, 456)
        self.assertEqual(self.worker.hunt_rooms, 2)
        self.assertFalse(self.worker.hunt_seen)
        self.assertEqual(self.names().count("invalidate_gifts"), 3)

    def start_search(self):
        self.worker.set_opt(hunt=True)
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.assertEqual(self.worker.hunt_action, "search")

    def test_global_search_must_complete_before_a_targeted_join(self):
        self.start_search()
        self.bridge.search_rooms = None
        self.finish_action("search")
        self.tick(2)
        self.assertEqual(self.worker.hunt_phase, "wait_search")
        self.assertFalse(self.bridge.join_targets)
        self.assertNotIn("arm_gift", self.names())
        self.bridge.search_rooms = [456]
        self.tick()
        self.tick()
        self.assertEqual(self.bridge.join_targets, [456])
        self.assertEqual(self.worker.hunt_action, "join")

    def test_global_search_timeout_cancels_and_backs_off_without_joining(self):
        self.start_search()
        self.bridge.search_rooms = None
        self.finish_action("search")
        self.tick(G.HUNT_JOIN_TIMEOUT + 0.1)
        self.assertEqual(self.worker.hunt_phase, "retry")
        self.assertIn("cancel_lobby_search", self.names())
        self.assertFalse(self.bridge.join_targets)

    def test_all_recent_results_wait_for_refresh_and_do_not_reenter(self):
        self.worker.hunt_picker.entered(123, self.clock)
        self.bridge.search_rooms = [123, 123]
        self.start_search()
        self.finish_action("search")
        self.tick()
        attempts = self.names().count("arm_lobby")
        self.tick(1)
        self.assertEqual(self.names().count("arm_lobby"), attempts)
        self.assertFalse(self.bridge.join_targets)
        self.tick(G.HUNT_RETRY)
        self.assertEqual(self.worker.hunt_action, "search")

    def test_new_candidate_is_selected_from_a_repeated_server_list(self):
        self.worker.hunt_picker.entered(123, self.clock)
        self.worker.hunt_picker.rejected(456, self.clock)
        self.bridge.search_rooms = [123, 123, 456, 789]
        self.start_search()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.assertEqual(self.bridge.join_targets, [789])
        self.assertEqual(self.worker.hunt_picker.skipped, 2)

    def test_room_history_survives_disabling_and_reconnecting(self):
        self.worker.hunt_picker.entered(123, self.clock)
        self.worker._hunt_reset()
        self.worker._close_session()
        self.assertIn(123, self.worker.hunt_picker.visited)
        self.bridge.search_rooms = [123, 789]
        self.start_search()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.assertEqual(self.bridge.join_targets, [789])

    def test_disabling_a_pending_search_cannot_join_from_its_late_result(self):
        self.start_search()
        self.finish_action("search")
        self.bridge.search_rooms = None
        self.tick()
        self.worker.set_opt(hunt=False)
        self.tick()
        self.bridge.search_rooms = [123]
        self.tick()
        self.assertFalse(self.bridge.join_targets)
        self.assertIn("cancel_lobby_search", self.names())
        self.assertEqual(self.worker.hunt_phase, "idle")

    def test_failed_target_is_avoided_when_the_server_returns_it_again(self):
        self.bridge.search_rooms = [123]
        self.start_search()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.finish_action("join")
        self.tick(G.HUNT_JOIN_TIMEOUT + 0.1)
        self.assertIn(123, self.worker.hunt_picker.failed)
        self.assertNotIn(123, self.worker.hunt_picker.visited)
        self.tick(G.HUNT_RETRY)
        self.finish_action("reset")
        self.tick()
        self.finish_action("search")
        self.bridge.search_rooms = [123, 456]
        self.tick()
        self.tick()
        self.assertEqual(self.bridge.join_targets, [123, 456])

    def test_empty_search_results_wait_without_spending_or_joining(self):
        self.bridge.search_rooms = []
        self.start_search()
        self.finish_action("search")
        self.tick()
        self.tick()
        self.assertFalse(self.bridge.join_targets)
        self.assertNotIn("arm_gift", self.names())
        self.assertNotIn("arm", self.names())
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("候选 0 间" in text for text in logs))

    def test_manual_entry_while_searching_is_recorded_and_never_immediately_rejoined(self):
        self.start_search()
        self.finish_action("search")
        self.bridge.room = 123
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.hunt_target, 0)
        self.assertIn(123, self.worker.hunt_picker.visited)
        self.assertFalse(self.bridge.join_targets)
        self.finish_action("leave", 0)
        self.tick()
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.finish_action("search")
        self.bridge.search_rooms = [123, 456]
        self.tick()
        self.tick()
        self.assertEqual(self.bridge.join_targets, [456])

    def test_selected_target_is_researched_if_dispatcher_was_unavailable_too_long(self):
        self.start_search()
        self.bridge.search_rooms = [123]
        self.finish_action("search")
        self.tick()
        self.assertEqual(self.worker.hunt_target, 123)
        self.tick(G.POOL_TTL + 0.1)
        self.assertEqual(self.worker.hunt_action, "search")
        self.assertFalse(self.bridge.join_targets)

    def test_reconnect_keeps_mode_enabled_but_resets_room_state(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.worker._close_session()
        self.assertTrue(self.worker.opts["hunt"])
        self.assertEqual(self.worker.hunt_phase, "idle")
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_pets_request_finishes_before_another_room_action(self):
        self.worker.set_opt(hunt=True)
        self.worker._pets_request = {"phase": "submitted", "amount": 1}
        with patch.object(self.worker, "_pets_loop") as pets:
            self.tick()
        pets.assert_called_once()
        self.assertNotIn("arm_lobby", self.names())

    def test_off_during_discovery_does_not_send_lobby_request(self):
        self.worker.set_opt(hunt=True)
        self.bridge.hooks["prepare_lobby"] = lambda: self.worker.set_opt(hunt=False)
        self.tick()
        self.assertNotIn("arm_lobby", self.names())

    def test_disabling_after_arm_cancels_before_triggering_the_game(self):
        self.worker.set_opt(hunt=True)
        self.bridge.hooks["arm_lobby"] = lambda: self.worker.set_opt(hunt=False)
        self.tick()
        self.assertIn("cancel_open", self.names())
        self.assertEqual(self.pipe.frames, 0)

    def test_repeated_empty_rooms_continue_the_random_join_cycle(self):
        self.enter_room(123)
        self.assert_departure()
        self.finish_action("leave", 0)
        self.tick()
        self.tick()
        self.finish_action("reset")
        self.tick()
        self.finish_action("join", 456)
        self.tick()
        self.tick()
        self.tick(G.HUNT_SETTLE + 0.1)
        self.assert_departure()
        self.assertEqual(self.worker.hunt_rooms, 2)
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_slow_scan_does_not_use_up_the_gifting_retry_window(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.tick(20)
        self.bridge.buttons = [button()]
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.hunt_action)

    def test_advertised_flags_do_not_add_a_wait_after_completed_scan(self):
        self.bridge.chest_flags = {(ALICE, 0): True}
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.names().count("invalidate_gifts"), 2)

    def test_false_readiness_is_checked_by_the_game_before_leaving(self):
        self.bridge.buttons = [dict(button(), ready=False)]
        self.bridge.chest_flags = {(ALICE, 0): False}
        self.enter_room()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1, "ready": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        self.assertIn((ALICE, 0), self.worker.hunt_seen)
        self.assertFalse(self.worker.hunt_action)

    def test_ready_chests_take_priority_over_false_and_unknown_readiness(self):
        self.bridge.buttons = [dict(button(), ready=False),
                               button(obj=11, kind=1),
                               dict(button(obj=12, steam_id=BOB), ready=True)]
        self.bridge.snapshot["shops"].append(shop("emote", 2))
        self.enter_room()
        self.assertIn(("arm_gift", 12, BOB), self.bridge.calls)
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_unavailable_guard_checks_do_not_count_as_gifts_or_hold_the_room(self):
        self.bridge.buttons = [dict(button(), ready=False)]
        self.enter_room()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.tick()
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 0)
        self.assertFalse(self.worker.hunt_seen)
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_stale_true_readiness_does_not_retry_a_rejected_guard(self):
        self.bridge.buttons = [dict(button(), ready=True)]
        self.bridge.chest_flags = {(ALICE, 0): True}
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 0)
        self.assertEqual(self.names().count("arm_gift"), 1)

    def test_partial_scan_continues_after_gifting_with_false_remaining_flags(self):
        self.bridge.scan_complete = False
        self.bridge.buttons = [dict(button(), ready=True)]
        self.bridge.chest_flags = {(sid, kind): False
                                   for sid in (ALICE, BOB) for kind in (0, 1)}
        self.bridge.chest_flags[(ALICE, 0)] = True
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick()
        self.assertFalse(self.worker.hunt_action)
        self.assertEqual(self.worker.hunt_phase, "gifting")
        self.bridge.buttons.append(dict(button(obj=12, steam_id=BOB), ready=True))
        self.bridge.scan_complete = True
        self.tick(4.1)
        self.assertIn(("arm_gift", 12, BOB), self.bridge.calls)

    def check_partial_scan_with_unpayable_first_box(self, first_price):
        self.bridge.scan_complete = False
        self.bridge.buttons = [dict(button(kind=1), ready=True)]
        self.bridge.snapshot["shops"].append(shop("emote", 2, price=first_price))
        self.enter_room()
        self.assertFalse(self.worker.hunt_action)
        self.assertNotIn("arm_gift", self.names())
        self.bridge.buttons.append(dict(button(obj=12, steam_id=BOB), ready=True))
        self.bridge.scan_complete = True
        self.tick()
        self.assertIn(("arm_gift", 12, BOB), self.bridge.calls)

    def test_partial_scan_does_not_leave_before_finding_a_cheaper_box(self):
        self.check_partial_scan_with_unpayable_first_box(10000)

    def test_partial_scan_does_not_leave_on_the_first_box_with_missing_price(self):
        self.check_partial_scan_with_unpayable_first_box(0)

    def test_empty_result_never_starts_a_second_discovery_pass(self):
        def delayed_buttons():
            if self.names().count("invalidate_gifts") >= 3:
                self.bridge.buttons = [button()]

        self.bridge.hooks["invalidate_gifts"] = delayed_buttons
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.names().count("invalidate_gifts"), 2)
        self.assertEqual(self.names().count("gift_buttons"), 1)

    def test_late_roster_does_not_restart_gifting_during_departure(self):
        self.bridge.members = []
        self.enter_room()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.bridge.members = [member()]
        self.bridge.buttons = [button()]
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertFalse(self.worker.gift_pending)
        self.assertNotIn("arm_gift", self.names())

    def test_first_scan_finishes_all_slices_before_leaving(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.tick(20)
        self.assertFalse(self.worker.hunt_action)
        self.bridge.buttons = [button()]
        self.bridge.scan_complete = True
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.hunt_action)

    def test_roster_churn_cannot_restart_initial_loading_timeout(self):
        self.bridge.room_loaded = False
        self.enter_room()
        for index in range(32):
            self.bridge.members = [member()] + ([member(BOB, "Bob")] if index % 2 else [])
            self.tick(2.1)
            if self.worker.hunt_phase == "leave":
                break
        self.assertEqual(self.worker.hunt_phase, "leave")
        self.assertNotIn("arm_gift", self.names())

    def test_thirteen_fourteen_member_churn_after_two_gifts_has_bounded_idle_time(self):
        base = [member(str(76561198000000001 + index), f"Member {index}")
                for index in range(13)]
        self.bridge.members = base
        self.bridge.buttons = [button(), button(obj=11, kind=1)]
        self.bridge.snapshot["shops"].append(shop("emote", 2))
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.tick(4.1)
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertEqual(self.worker.gifts, 2)
        self.bridge.buttons = []
        self.bridge.scan_complete = False
        for index in range(24):
            self.bridge.members = base + ([member("76561198000000014")] if index % 2 else [])
            self.tick(2.1)
            if self.worker.hunt_action:
                break
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 2)
        self.assertEqual(self.names().count("arm_gift"), 2)
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("无送箱进展" in text and "2 箱" in text for text in logs))

    def test_unfinished_scan_cannot_keep_room_forever(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.tick(46)
        self.assertEqual(self.worker.hunt_action, "leave")
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("无送箱进展" in text for text in logs))
        self.assertFalse(any("已复核当前可送箱子" in text for text in logs))

    def test_roster_read_failure_cannot_keep_loaded_room_forever(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.bridge.hooks["teammates"] = Mock(side_effect=OSError("roster unavailable"))
        self.tick(46)
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_chest_flag_churn_cannot_keep_scan_alive_without_paid_gifts(self):
        self.bridge.scan_complete = False
        self.enter_room()
        for index in range(24):
            self.bridge.chest_flags[(ALICE, 0)] = bool(index % 2)
            self.tick(2.1)
            if self.worker.hunt_action:
                break
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.gifts, 0)

    def test_missing_false_flag_does_not_restart_a_completed_scan(self):
        self.bridge.scan_complete = False
        self.enter_room()
        del self.bridge.chest_flags[(BOB, 0)]
        self.bridge.scan_complete = True
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.names().count("invalidate_gifts"), 2)

    def test_new_teammate_does_not_repeat_initial_settle_wait(self):
        self.bridge.scan_complete = False
        self.enter_room()
        observed_at = self.worker.hunt_loaded_at
        self.bridge.members.append(member(CAROL, "Carol"))
        self.bridge.buttons = [button(steam_id=CAROL, name="Carol")]
        self.tick(2.1)
        self.assertEqual(self.worker.hunt_loaded_at, observed_at)
        self.assertTrue(self.worker.gift_pending)
        self.assertIn(("arm_gift", 10, CAROL), self.bridge.calls)

    def test_other_members_flag_change_does_not_repeat_unavailable_guard(self):
        self.bridge.buttons = [dict(button(), ready=False)]
        self.enter_room()
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.bridge.chest_flags[(BOB, 0)] = True
        self.tick()
        self.assertFalse(self.worker.gift_pending)
        self.assertEqual(self.names().count("arm_gift"), 1)
        self.assertIn(self.worker._gift_key(self.bridge.buttons[0]), self.worker.hunt_unready)

    def test_pending_gift_finishes_and_resets_idle_timeout_only_on_paid_success(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.tick(44)
        self.bridge.buttons = [button()]
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.tick(2.5)
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.hunt_action)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        self.bridge.buttons = []
        self.tick(40)
        self.assertFalse(self.worker.hunt_action)
        self.tick(6)
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_new_room_gets_its_own_idle_deadline(self):
        self.bridge.scan_complete = False
        self.enter_room()
        self.tick(40)
        self.bridge.room = 456
        self.tick()
        self.assertIsNone(self.worker.hunt_idle_at)
        self.tick()
        self.tick(G.HUNT_SETTLE + 0.1)
        self.tick(40)
        self.assertFalse(self.worker.hunt_action)
        self.tick(6)
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.worker.hunt_rooms, 2)

    def test_manual_selection_survives_hunt_and_is_used_again_when_disabled(self):
        self.worker._tick()
        self.worker.set_opt(gift=True, gift_members={BOB})
        self.bridge.scan_complete = False
        self.enter_room()
        self.assertEqual(self.worker._gift_selection(), {ALICE, BOB})
        self.worker.set_opt(hunt=False)
        self.tick()
        self.assertEqual(self.worker._gift_selection(), {BOB})

    def test_gui_hunt_switch_queues_settings_without_game_access(self):
        app = G.App.__new__(G.App)
        app.worker = self.worker
        app.var_hunt = Mock(get=Mock(return_value=True))
        app.hunt_status_lbl = Mock()
        app._note = Mock()
        app._on_hunt()
        self.assertTrue(self.worker.opts["hunt"])
        self.assertIn("赛博活佛", app._note.call_args.args[0])
        self.assertFalse(self.bridge.calls)
        self.assertFalse(self.pipe.calls)
        app._handle({"kind": "hunt", "rooms": 3, "text": "正在随机入房"})
        self.assertIn("3", app.hunt_status_lbl.configure.call_args.kwargs["text"])


class GuiLogicTests(unittest.TestCase):
    def test_token_forecast_uses_observed_intervals_and_marks_game_timer_as_reference(self):
        history = {"last_at": 1_700_000_000, "gain": 1, "samples": 2,
                   "status": "estimating", "next_at": 1_700_000_060, "remaining": 60}
        recent, forecast = G.token_time_text(history, shop())
        self.assertIn("+1", recent)
        self.assertIn("预计", forecast)
        self.assertIn("补充", forecast)
        self.assertNotIn("参考补充约", forecast)
        for status in ("learning", "paused", "irregular"):
            with self.subTest(status=status):
                recent, forecast = G.token_time_text(dict(history, status=status), shop())
                self.assertIn("参考补充约", forecast)
                _, forecast = G.token_time_text(dict(history, status=status), shop(), True)
                self.assertNotIn("参考补充约", forecast)

    def test_unknown_stocked_and_overdue_forecasts_do_not_use_game_timer(self):
        for status in ("loading", "stocked", "overdue"):
            with self.subTest(status=status):
                recent, forecast = G.token_time_text({"status": status}, shop())
                self.assertEqual(recent, "")
                self.assertNotIn("参考补充约", forecast)
        _, forecast = G.token_time_text(
            {"status": "learning"}, dict(shop(), stock=60, tokens=0))
        self.assertIn("下次检查", forecast)

    def test_chest_history_updates_and_clears_with_the_connection(self):
        app = G.App.__new__(G.App)
        app.chest_widgets = {"normal": Mock()}
        recent, forecast = Mock(), Mock()
        app.chest_history_widgets = {"normal": (recent, forecast)}
        history = {"status": "learning", "last_at": 1_700_000_000, "gain": 2}
        app._handle({"kind": "state", "balance": 5000, "no_cooldown": True,
                     "shops": [dict(shop(), tokens=3, token_history=history)]})
        self.assertIn("+2", recent.configure.call_args.kwargs["text"])
        self.assertIn("解除冷却中", forecast.configure.call_args.kwargs["text"])
        app.dot, app.dot_id, app.status_lbl, app._append = Mock(), 1, Mock(), Mock()
        app._handle({"kind": "status", "attached": False})
        self.assertEqual(recent.configure.call_args.kwargs["text"], "")
        self.assertEqual(forecast.configure.call_args.kwargs["text"], "")

    def test_chest_token_balances_update_and_distinguish_unknown_from_zero(self):
        app = G.App.__new__(G.App)
        app.chest_widgets = {"normal": Mock(), "emote": Mock()}
        app.chest_token_widgets = {"normal": Mock(), "emote": Mock()}
        for normal in (0, 7, None):
            with self.subTest(normal=normal):
                app._handle({
                    "kind": "state", "balance": 5000,
                    "shops": [dict(shop(ready=True), tokens=normal),
                              dict(shop("emote", 2, ready=True), tokens=90)],
                })
                text = app.chest_token_widgets["normal"].configure.call_args.kwargs["text"]
                self.assertEqual(text, "余 — 箱" if normal is None
                                 else f"余 {normal} 箱")
                self.assertEqual(
                    app.chest_token_widgets["emote"].configure.call_args.kwargs["text"],
                    "余 90 箱")
                status = app.chest_widgets["normal"].configure.call_args.kwargs["text"]
                self.assertEqual("次数已用完" in status, normal == 0)

    def test_chest_token_balances_clear_when_game_disconnects(self):
        app = G.App.__new__(G.App)
        app.chest_widgets = {"normal": Mock(), "emote": Mock()}
        app.chest_token_widgets = {"normal": Mock(), "emote": Mock()}
        app.dot, app.dot_id, app.status_lbl, app._append = Mock(), 1, Mock(), Mock()
        app._handle({"kind": "status", "attached": False})
        for counter in app.chest_token_widgets.values():
            self.assertEqual(counter.configure.call_args.kwargs["text"], "余 — 箱")

    def test_chest_status_distinguishes_timer_from_actual_readiness(self):
        app = G.App.__new__(G.App)
        widget = Mock()
        app.chest_widgets = {"normal": widget}
        cases = [
            (dict(stock=0), 5000, False, "等待游戏就绪", G.DIM),
            (dict(stock=60), 5000, True, "等待游戏就绪", G.DIM),
            (dict(ready=True), 500, False, "Pets 不够", G.WARN),
            (dict(ready=True, opening=True), 5000, False, "正在开箱", G.ACCENT),
            (dict(instance=0), 5000, False, "等待宝箱加载", G.DIM),
            (dict(ready=True), 5000, False, "可开", G.GOOD),
            (dict(stock=90), 5000, False, "还剩 1 分 30 秒", G.FG_SOFT),
        ]
        for fields, balance, no_cooldown, text, color in cases:
            with self.subTest(fields=fields, no_cooldown=no_cooldown):
                app._handle({"kind": "state", "shops": [dict(shop(), **fields)],
                             "balance": balance, "no_cooldown": no_cooldown})
                rendered = widget.configure.call_args.kwargs
                self.assertIn(text, rendered["text"])
                self.assertEqual(rendered["fg"], color)

    def test_friendly_error_translates_technical_english_errors(self):
        self.assertIn("管理员", G.friendly_error("access denied opening the game (run as administrator)"))
        self.assertIn("启动游戏", G.friendly_error("BongoCat.exe is not running"))
        self.assertIn("Steam", G.friendly_error("Steam global room search failed"))
        self.assertEqual(G.friendly_error("普通提示"), "普通提示")

    def test_quick_gift_all_toggle_and_preset_buttons(self):
        app = self.make_members_app()
        app._note = Mock()
        # Rapid double-click BEFORE any event drain must toggle ON then OFF cleanly.
        app._toggle_gift_all_quick()
        self.assertTrue(app.worker.opts["gift_all"])
        self.assertTrue(app.worker.opts["gift"])
        self.assertTrue(app.gift_all)
        app._toggle_gift_all_quick()
        self.assertFalse(app.worker.opts["gift_all"])
        self.assertFalse(app.gift_all)
        app._pets_busy = False
        app.var_pets_amount = Mock(get=Mock(return_value="100000"))
        app.pets_entry = Mock()
        app.pets_preset_btns = {"10000": Mock(), "100000": Mock()}
        app._select_pets_preset("10000")
        app.var_pets_amount.set.assert_called_once_with("10000")

    def test_dark_scrollbar_auto_hides_and_rate_slider_snaps_to_half_steps(self):
        sb = G.DarkScrollbar.__new__(G.DarkScrollbar)
        sb._first, sb._last = 0.0, 1.0
        self.assertFalse(sb._visible())
        sb._first, sb._last = 0.0, 0.5
        self.assertTrue(sb._visible())
        slider = G.RateSlider.__new__(G.RateSlider)
        slider.from_, slider.to, slider.step = 1.0, 12.0, 0.5
        slider.var = Mock(get=Mock(return_value=4.0))
        slider.command = Mock()
        slider._draw = Mock()
        slider.winfo_width = Mock(return_value=218)
        slider._set_from_x(109)  # midpoint -> 6.5
        slider.var.set.assert_called_once_with(6.5)
        slider.command.assert_called_once_with(6.5)
        # Keyboard nudge moves by one step.
        slider.var.get.return_value = 6.5
        slider._nudge(1)
        slider.var.set.assert_called_with(7.0)
        slider.var.get.return_value = 7.0
        slider._nudge(-1)
        slider.var.set.assert_called_with(6.5)

    def test_log_tabs_switch_cleanly_and_reset_unread_severity_after_reading_error(self):
        app = G.App.__new__(G.App)
        app._active_log_tab = "run"
        app._exchange_count = 3
        app._exchange_unread = False
        app._exchange_unread_level = "muted"
        app._run_log_frame, app._exchange_log_frame = Mock(), Mock()
        app.tab_run_btn, app.tab_exchange_btn, app.follow_btn = Mock(), Mock(), Mock()
        app.log, app.exchange_log = Mock(), Mock()
        app.log.index.return_value = app.exchange_log.index.return_value = "10.0"
        app.log.yview.return_value = app.exchange_log.yview.return_value = (0.0, 1.0)
        app.var_follow_log = Mock(get=Mock(return_value=True))
        app.var_follow_exchange_log = Mock(get=Mock(return_value=True))
        # Error turns unread dot red.
        app._handle({"kind": "exchange_log", "text": "合成超时", "level": "bad"})
        self.assertTrue(app._exchange_unread)
        self.assertEqual(app.tab_exchange_btn.configure.call_args.kwargs["fg"], G.BAD)
        # Visiting exchange tab clears both unread flag and stale error severity.
        app._select_log_tab("exchange")
        self.assertFalse(app._exchange_unread)
        self.assertEqual(app._exchange_unread_level, "muted")
        app._run_log_frame.pack_forget.assert_called_once()
        app._exchange_log_frame.pack.assert_called_once_with(fill="both", expand=True)
        self.assertNotIn("●", app.tab_exchange_btn.configure.call_args.kwargs["text"])
        # Returning to run tab and receiving a success renders green, not red.
        app._select_log_tab("run")
        app._handle({"kind": "exchange_log", "text": "合成成功", "level": "good"})
        self.assertEqual(app.tab_exchange_btn.configure.call_args.kwargs["fg"], G.GOOD)

    def test_toggle_switch_destroy_cancels_pending_animation(self):
        switch = G.ToggleSwitch.__new__(G.ToggleSwitch)
        switch.var = Mock(get=Mock(return_value=False))
        switch.command = None
        switch._pos = 0.0
        switch._anim = "after#42"
        switch.after_cancel = Mock()
        switch._on_destroy()
        switch.after_cancel.assert_called_once_with("after#42")
        self.assertIsNone(switch._anim)

    def test_pets_waits_for_inflight_hunt_action_before_sending(self):
        worker = G.Worker(queue.Queue())
        bridge = FakeBridge()
        pipe = FakePipe()
        bridge.snapshot.update(pets=123, gained=5100, balance=5000, spent=100)
        worker.bridge, worker.pipe = bridge, pipe
        worker.stop_flag = FakeStop()
        clock = [100.0]
        with patch.object(G.time, "monotonic", side_effect=lambda: clock[0]):
            worker.set_opt(taps=False)
            worker._tick()
            worker.set_opt(hunt=True)
            worker.hunt_phase = "join"
            worker.hunt_action = "join"
            worker.hunt_armed_at = clock[0]
            pipe.amounts.clear()
            worker.request_pets(1)
            # First tick: hunt_action is still armed (no receipt yet) -> must NOT send Pets.
            worker._tick()
            self.assertEqual(pipe.amounts, [])
            self.assertEqual(worker.hunt_action, "join")
            # Next tick: hunt_action receipt arrives -> hunt_action clears; Pets still observes quiet window.
            bridge.open_stats = {"clicked": 1}
            clock[0] += 0.2
            worker._tick()
            self.assertEqual(worker.hunt_action, "")
            self.assertEqual(pipe.amounts, [])
            clock[0] += G.PETS_QUIET_TIME + 0.05
            worker._tick()
            self.assertEqual(pipe.amounts, [1])

    def test_cooldown_callback_updates_settings_without_game_access(self):
        app = G.App.__new__(G.App)
        app.worker = G.Worker(queue.Queue())
        app.var_cd = Mock()
        app._note = Mock()
        app.var_cd.get.return_value = True
        app._on_cd()
        self.assertTrue(app.worker.opts["no_cooldown"])
        app.var_cd.get.return_value = False
        app._on_cd()
        self.assertTrue(app.worker.restore_pending)
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)

    def make_members_app(self):
        app = G.App.__new__(G.App)
        app.worker = G.Worker(queue.Queue())
        app.worker.members = [member(), member(BOB, "Bob")]
        app.worker.members_connected = True
        app.teammates = [dict(m) for m in app.worker.members]
        app.gift_members = frozenset()
        app.gift_all = False
        app.teammates_connected = True
        app.teammates_error = ""
        app.members_window = None
        app.member_vars = {}
        app.members_summary = Mock()
        return app

    def test_select_current_is_snapshot_new_members_unselected_clear_and_refresh_are_safe(self):
        app = self.make_members_app()
        app._select_current_members()
        self.assertEqual(app.worker.opts["gift_members"], frozenset({ALICE, BOB}))
        app.worker.members.append(member(CAROL, "Carol"))
        self.assertNotIn(CAROL, app.worker.opts["gift_members"])
        app._clear_member_selection()
        self.assertEqual(app.worker.opts["gift_members"], frozenset())
        app.worker.request_teammates_refresh()
        self.assertTrue(app.worker.members_refresh_pending)
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)
        self.assertFalse(app.worker.opts["gift"])

    def test_auto_all_toggle_enables_gifting_and_restores_manual_selection_when_disabled(self):
        app = self.make_members_app()
        app.worker.set_opt(gift_members={BOB})
        app.var_gift_all = Mock(get=Mock(return_value=True))
        app._note = Mock()
        app._on_gift_all()
        self.assertTrue(app.worker.opts["gift"])
        self.assertEqual(app.worker._gift_selection(), {ALICE, BOB})
        self.assertFalse(app.worker.opts["hunt"])
        app.var_gift_all.get.return_value = False
        app._on_gift_all()
        self.assertFalse(app.worker.opts["gift_all"])
        self.assertEqual(app.worker._gift_selection(), {BOB})
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)

    def test_all_members_event_keeps_selection_and_switch_synchronized(self):
        app = self.make_members_app()
        app._handle({"kind": "teammates", "members": app.teammates,
                     "selected": {ALICE, BOB}, "all_members": True,
                     "connected": True, "error": ""})
        self.assertTrue(app.gift_all)
        self.assertEqual(app.gift_members, {ALICE, BOB})
        app.members_summary.configure.assert_called_with(text="全队自动（2 人）", fg=G.ACCENT)

    def test_rapid_individual_selection_uses_worker_ids_without_losing_pending_ui_changes(self):
        app = self.make_members_app()
        app.member_vars = {ALICE: Mock(), BOB: Mock()}
        app.member_vars[ALICE].get.return_value = True
        app.member_vars[BOB].get.return_value = True
        app._on_member(ALICE)
        app._on_member(BOB)
        self.assertEqual(app.worker.opts["gift_members"], frozenset({ALICE, BOB}))
        app.member_vars[ALICE].get.return_value = False
        app._on_member(ALICE)
        self.assertEqual(app.worker.opts["gift_members"], frozenset({BOB}))
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)

    def test_roster_event_synchronizes_summary_selection_empty_and_disconnected_states(self):
        app = self.make_members_app()
        app._handle({"kind": "teammates", "members": [member()], "selected": {ALICE},
                     "connected": True, "error": ""})
        app.members_summary.configure.assert_called_with(text="已选 1 / 1 人")
        self.assertEqual(app.gift_members, frozenset({ALICE}))
        app._handle({"kind": "teammates", "members": [], "selected": (),
                     "connected": True, "error": ""})
        app.members_summary.configure.assert_called_with(text="当前房间无队友")
        app._handle({"kind": "teammates", "members": [], "selected": (),
                     "connected": False, "error": ""})
        app.members_summary.configure.assert_called_with(text="未连接游戏")
        app._handle({"kind": "teammates", "members": [member()], "selected": {ALICE},
                     "connected": True, "error": "读取队友失败"})
        app.members_summary.configure.assert_called_with(text="队友读取失败", fg=G.BAD)

    def test_picker_renders_checkboxes_keyed_by_id_and_uses_scrollbar(self):
        app = self.make_members_app()
        app.root = Mock()
        app.teammates = [member(ALICE, "Same"), member(BOB, "Same")]
        app.gift_members = frozenset({BOB})
        window = Mock()
        frame = Mock()
        frame.winfo_children.return_value = []
        canvas = Mock()
        check = Mock()
        boolean = Mock(side_effect=lambda value: Mock(get=Mock(return_value=value)))
        with patch.multiple(G.tk, create=True, Toplevel=Mock(return_value=window),
                            Frame=Mock(return_value=frame), Label=Mock(), Button=Mock(),
                            Canvas=Mock(return_value=canvas), BooleanVar=boolean,
                            Checkbutton=check), patch.object(G, "ToggleSwitch") as toggle, \
                patch.object(G, "DarkScrollbar") as scroll:
            app._show_members()
            scroll.assert_called_once_with(frame, orient="vertical", bg=G.PANEL, command=canvas.yview)
            self.assertEqual(set(app.member_vars), {ALICE, BOB})
            self.assertFalse(app.member_vars[ALICE].get())
            self.assertTrue(app.member_vars[BOB].get())
            labels = [call.kwargs["text"] for call in check.call_args_list]
            self.assertTrue(any(ALICE[-6:] in text for text in labels))
            self.assertTrue(any(BOB[-6:] in text for text in labels))
            app._show_members()
            window.lift.assert_called_once()
            app._close_members()
        self.assertIsNone(app.members_window)
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)

    def test_opts_event_synchronizes_switches(self):
        app = G.App.__new__(G.App)
        app.switches = {key: Mock() for key in ("taps", "open", "gift", "no_cooldown")}
        app.worker = G.Worker(queue.Queue())
        app.worker.set_opt(open=False, gift=False)
        app._handle({"kind": "opts", "open": False, "gift": False, "taps": True})
        app.switches["open"].sync.assert_called_once_with(False)
        app.switches["gift"].sync.assert_called_once_with(False)
        app.switches["taps"].sync.assert_called_once_with(True)
        app.switches["no_cooldown"].sync.assert_not_called()

    def test_old_rollback_event_uses_current_worker_options(self):
        app = G.App.__new__(G.App)
        app.worker = G.Worker(queue.Queue())
        app.worker.stop_flag = FakeStop()
        old = {"kind": "opts", "open": False, "gift": False, "no_cooldown": False}
        app.worker.set_opt(gift=True, gift_members={ALICE}, no_cooldown=True)
        app.switches = {key: Mock() for key in ("open", "gift", "no_cooldown")}
        app._handle(old)
        app.switches["gift"].sync.assert_called_once_with(True)
        app.switches["no_cooldown"].sync.assert_called_once_with(True)
        self.assertTrue(app.worker.opts["gift"])

    def test_loading_status_uses_waiting_label_without_connection_failure(self):
        app = G.App.__new__(G.App)
        app.dot, app.dot_id = Mock(), 1
        app.status_lbl = Mock()
        app._append = Mock()
        app._handle({"kind": "status", "attached": False, "waiting": True,
                     "error": "等待游戏加载运行环境"})
        app.dot.itemconfigure.assert_called_once_with(1, fill=G.WARN)
        app.status_lbl.configure.assert_called_once_with(text="等待游戏加载…", fg=G.WARN)
        app._append.assert_called_once_with("等待游戏加载运行环境", "warn")

    def test_simulate_callback_only_updates_worker_settings(self):
        app = G.App.__new__(G.App)
        app.worker = G.Worker(queue.Queue())
        app.var_simulate = Mock(get=Mock(return_value=True))
        app.var_rate = Mock(get=Mock(return_value=4.0))
        app.rate_lbl = Mock()
        app._note = Mock()
        app._on_simulate()
        self.assertTrue(app.worker.opts["simulate"])
        app.rate_lbl.configure.assert_called_once_with(text="平均 4.0 次/秒")
        self.assertFalse(app.worker.bridge.calls)
        self.assertFalse(app.worker.pipe.calls)

    def test_close_polls_worker_before_destroy_and_drains_cleanup_logs(self):
        app = G.App.__new__(G.App)
        app.root = Mock()
        app.worker = Mock()
        app.worker.is_alive.side_effect = [True, False]
        app._drain = Mock()
        app.on_close()
        app.on_close()
        app.worker.shutdown.assert_called_once()
        app.root.destroy.assert_not_called()
        app._wait_for_worker()
        app.root.destroy.assert_not_called()
        app._wait_for_worker()
        app._drain.assert_called_once()
        app.root.destroy.assert_called_once()
        self.assertEqual(app.root.after.call_count, 2)

    def test_log_keeps_last_thousand_lines(self):
        app = G.App.__new__(G.App)
        app.log = Mock()
        app.var_follow_log = Mock()
        app.var_follow_log.get.return_value = True
        app.log.yview.return_value = (0.0, 1.0)
        app.log.index.return_value = "1002.0"
        app._append("message", "good")
        app.log.delete.assert_called_once_with("1.0", "2.0")
        app.log.index.return_value = "1001.0"
        app.log.delete.reset_mock()
        app._append("message", "good")
        app.log.delete.assert_not_called()
        app.log.configure.assert_called_with(state="disabled")

    def test_log_preserves_scroll_position_and_resumes_only_when_following(self):
        app = G.App.__new__(G.App)
        app.log, app.var_follow_log = Mock(), Mock()
        app.log.index.return_value = "10.0"
        app.var_follow_log.get.return_value = True
        app.log.yview.return_value = (0.2, 0.5)
        app._append("message", "good", timestamp=1_700_000_000)
        app.log.see.assert_not_called()
        app.log.yview.return_value = (0.6, 1.0)
        app._append("message", "good")
        app.log.see.assert_called_once_with("end")
        app.log.see.reset_mock()
        app.var_follow_log.get.return_value = False
        app._append("message", "good")
        app.log.see.assert_not_called()
        app.var_follow_log.get.return_value = True
        app._follow_log()
        app.log.see.assert_called_once_with("end")

    def test_toggle_animation_converges_and_sync_skips_command(self):
        switch = G.ToggleSwitch.__new__(G.ToggleSwitch)
        switch.var = Mock()
        switch.var.get.return_value = False
        switch.command = Mock()
        switch._pos = 0.0
        switch._anim = None
        switch._draw = Mock()
        callbacks = []
        switch.after = lambda _delay, callback: callbacks.append(callback) or len(callbacks)
        switch.after_cancel = Mock()
        switch.sync(True)
        for _ in range(20):
            if not callbacks:
                break
            callbacks.pop(0)()
        self.assertFalse(callbacks)
        self.assertEqual(switch._pos, 1.0)
        switch.command.assert_not_called()
        self.assertIsNone(switch._anim)

    def test_hover_between_row_children_keeps_highlight(self):
        app = G.App.__new__(G.App)
        app._hover = Mock()
        row, first, second = Mock(), Mock(), Mock()
        row.winfo_children.return_value = [first, second]
        first.winfo_children.return_value = second.winfo_children.return_value = []
        first.master = second.master = row
        row.winfo_pointerxy.return_value = (1, 2)
        row.winfo_containing.return_value = second
        switch = Mock()
        app._bind_hover(row, row, switch)
        handlers = {call.args[0]: call.args[1] for call in row.bind.call_args_list}
        handlers["<Enter>"]()
        handlers["<Leave>"]()
        app._hover.assert_called_once_with(row, switch, True)
        row.winfo_containing.return_value = None
        handlers["<Leave>"]()
        app._hover.assert_called_with(row, switch, False)


class PetsTests(unittest.TestCase):
    setUp = WorkerTests.setUp
    events = WorkerTests.events
    names = WorkerTests.names

    def ready(self):
        self.bridge.snapshot.update(pets=123, gained=5100, balance=5000, spent=100)
        self.worker._tick()
        self.events()

    def submit(self, amount=100):
        self.worker.request_pets(amount)
        self.worker._tick()
        self.clock += 0.5
        self.worker._tick()

    def result(self):
        return [ev for ev in self.events() if ev["kind"] == "pets" and not ev["busy"]]

    def test_amount_validation(self):
        for value in ("", "1.0", "-1", "+1", "1e6", "1,000", "\uff11", "9" * 100,
                      0, -1, True, 1.5, None, G.PETS_LIMIT + 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                G.parse_pets_amount(value)
        self.assertEqual(G.parse_pets_amount(" 100000 "), 100000)
        self.assertEqual(G.parse_pets_amount(G.PETS_LIMIT), G.PETS_LIMIT)

    def test_unconnected_request_and_duplicate_click_do_not_send(self):
        with self.assertRaises(ValueError):
            self.worker.request_pets(100)
        self.assertFalse(self.pipe.amounts)
        self.ready()
        self.worker.request_pets(100)
        with self.assertRaises(ValueError):
            self.worker.request_pets(200)
        self.assertFalse(self.pipe.amounts)

    def test_write_completion_is_not_success_and_exact_delta_confirms_once(self):
        self.ready()
        self.submit()
        self.assertEqual(self.pipe.amounts, [100])
        self.assertFalse(self.result())
        self.clock += 0.5
        self.worker._tick()
        self.assertFalse(self.result())
        self.bridge.snapshot.update(gained=5200, balance=5100)
        self.worker._tick()
        result = self.result()
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["outcome"], result[0]["before"], result[0]["balance"]),
                         ("confirmed", 5000, 5100))
        self.worker._tick()
        self.assertEqual(self.pipe.amounts, [100])

    def test_pending_increment_suppresses_new_automation_even_when_all_enabled(self):
        self.ready()
        self.worker.set_opt(taps=True, open=True, gift=True, simulate=True)
        self.worker.next_poll = self.clock + 100
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.submit()
        self.assertEqual(self.pipe.amounts, [100])
        self.assertNotIn("arm", self.names())
        self.assertNotIn("arm_gift", self.names())
        self.assertTrue(self.worker.opts["taps"])
        self.assertTrue(self.worker.opts["open"])

    def test_uninitialized_balance_and_counter_limit_reject_without_sending(self):
        self.ready()
        self.bridge.snapshot["initialized"] = False
        self.submit()
        self.assertEqual(self.result()[-1]["outcome"], "rejected")
        self.assertFalse(self.pipe.amounts)
        self.bridge.snapshot.update(initialized=True, gained=G.PETS_LIMIT - 50)
        self.submit()
        result = self.result()[-1]
        self.assertEqual(result["outcome"], "rejected")
        self.assertIn("50", result["text"])
        self.assertFalse(self.pipe.amounts)

    def test_exact_remaining_capacity_is_accepted(self):
        self.ready()
        self.bridge.snapshot["gained"] = G.PETS_LIMIT - 100
        self.submit()
        self.assertEqual(self.pipe.amounts, [100])

    def test_send_failure_and_confirmation_timeout_never_resend(self):
        for fail_send in (True, False):
            with self.subTest(fail_send=fail_send):
                self.setUp()
                self.ready()
                self.pipe.send_ok = not fail_send
                self.submit()
                self.clock += G.PETS_CONFIRM_TIMEOUT + 1
                self.worker._tick()
                self.assertEqual(self.result()[-1]["outcome"], "unknown")
                for _ in range(3):
                    self.worker._tick()
                self.assertEqual(self.pipe.amounts, [100])

    def test_other_receipts_spending_or_replaced_wallet_do_not_claim_success(self):
        for change in ({"gained": 5201}, {"spent": 1100}, {"pets": 456}):
            with self.subTest(change=change):
                self.setUp()
                self.ready()
                self.submit()
                self.bridge.snapshot.update(change)
                self.worker._tick()
                self.assertEqual(self.result()[-1]["outcome"], "unknown")
                self.assertEqual(self.pipe.amounts, [100])

    def test_exception_during_submission_is_not_replayed_after_reconnect(self):
        self.ready()
        self.worker.request_pets(100)
        self.worker._tick()
        self.clock += 0.5
        with patch.object(self.pipe, "send", side_effect=OSError("ambiguous write")) as send:
            with self.assertRaises(OSError):
                self.worker._tick()
            self.assertEqual(self.worker._pets_request["phase"], "submitted")
            self.worker._close_session()
            self.assertEqual(self.result()[-1]["outcome"], "unknown")
            self.worker._tick()
            send.assert_called_once_with(100)

    def test_disconnect_cancels_queued_or_submitted_work_without_replay(self):
        for submitted in (False, True):
            with self.subTest(submitted=submitted):
                self.setUp()
                self.ready()
                if submitted:
                    self.submit()
                else:
                    self.worker.request_pets(100)
                self.worker._close_session()
                self.assertEqual(self.result()[-1]["outcome"],
                                 "unknown" if submitted else "rejected")
                self.assertIsNone(self.worker._pets_request)
                self.assertFalse(self.worker.pets_available)
                self.worker._tick()
                self.assertEqual(self.pipe.amounts, [100] if submitted else [])

    def test_inflight_purchase_and_quiet_window_delay_submission(self):
        self.ready()
        self.worker.request_pets(100)
        self.worker.open_pending = True
        self.pipe.connect()
        self.worker._pets_loop(self.bridge.snapshot)
        self.assertFalse(self.pipe.amounts)
        self.worker.open_pending = False
        self.worker._pets_loop(self.bridge.snapshot)
        self.clock += 0.2
        self.bridge.snapshot["gained"] += 1
        self.worker._pets_loop(self.bridge.snapshot)
        self.clock += 0.2
        self.worker._pets_loop(self.bridge.snapshot)
        self.assertFalse(self.pipe.amounts)
        self.clock += 0.2
        self.worker._pets_loop(self.bridge.snapshot)
        self.assertEqual(self.pipe.amounts, [100])

    def test_queue_timeout_and_shutdown_do_not_send(self):
        self.ready()
        self.worker.request_pets(100)
        self.pipe.connect_ok = False
        self.clock += G.PETS_QUEUE_TIMEOUT + 1
        self.worker._tick()
        self.assertEqual(self.result()[-1]["outcome"], "rejected")
        self.assertFalse(self.pipe.amounts)
        self.worker.request_pets(100)
        self.bridge.hooks["pets_state"] = self.worker.shutdown
        self.pipe.connect_ok = True
        self.worker._tick()
        self.assertFalse(self.pipe.amounts)

    def test_ui_validates_and_queues_without_accessing_game_or_pipe(self):
        self.ready()
        app = G.App.__new__(G.App)
        app.worker = self.worker
        app._pets_busy, app._pets_ready = False, True
        app.var_pets_amount = Mock(get=Mock(return_value="100"))
        app.pets_result_lbl, app.pets_balance_lbl = Mock(), Mock()
        app.pets_entry, app.pets_add_btn = Mock(), Mock()
        before = list(self.bridge.calls)
        app._on_add_pets()
        app._on_add_pets()
        self.assertTrue(app._pets_busy)
        self.assertEqual(self.bridge.calls, before)
        self.assertFalse(self.pipe.amounts)
        self.assertEqual(self.worker._pets_request["amount"], 100)
        app._handle({"kind": "pets", "busy": False, "outcome": "confirmed",
                     "balance": 5100, "text": "confirmed", "level": "good"})
        self.assertFalse(app._pets_busy)
        app.pets_balance_lbl.configure.assert_called_with(text="5,100")
        app.pets_add_btn.configure.assert_called_with(state="normal", text="增加 Pets")


class HuntAutoPetsTests(unittest.TestCase):
    setUp = WorkerTests.setUp
    events = WorkerTests.events
    names = WorkerTests.names
    tick = HuntTests.tick
    finish_action = HuntTests.finish_action
    enter_room = HuntTests.enter_room

    def setup_low_balance_room(self, *, balance=200, spent=100, price=1000,
                               gained=None, amount=100000, buttons=None,
                               auto_pets=True):
        if gained is None:
            gained = balance + spent
        self.bridge.snapshot.update(pets=123, balance=balance, spent=spent, gained=gained)
        self.bridge.snapshot["shops"][0]["price"] = price
        self.bridge.buttons = [button()] if buttons is None else buttons
        self.worker.set_opt(taps=True, hunt_auto_pets=auto_pets, hunt_pets_amount=amount)
        self.enter_room()

    def run_pets_send(self):
        # First tick observes initial quiet_key; second tick after quiet window sends.
        self.tick()
        self.tick(G.PETS_QUIET_TIME + 0.05)

    def confirm_pets(self, added):
        self.bridge.snapshot["gained"] += added
        self.bridge.snapshot["balance"] += added
        self.tick()

    def test_disabled_by_default_still_leaves_without_adding_pets(self):
        self.setup_low_balance_room(auto_pets=False)
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertNotIn("arm_gift", self.names())
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))

    def test_auto_top_up_stays_in_room_confirms_and_gifts(self):
        self.setup_low_balance_room(balance=200, price=1000, amount=100000)
        self.assertEqual(self.worker.hunt_phase, "gifting")
        self.assertFalse(self.worker.hunt_action)
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["source"], "hunt")
        self.assertEqual(self.worker._pets_request["amount"], 100000)
        self.pipe.amounts.clear()
        self.events()

        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [100000])
        self.assertEqual(self.worker._pets_request["phase"], "submitted")

        self.confirm_pets(100000)
        self.assertIsNone(self.worker._pets_request)
        events = self.events()
        self.assertTrue(any(ev["kind"] == "pets" and not ev["busy"]
                            and ev.get("outcome") == "confirmed"
                            and ev.get("balance") == 100200 for ev in events))
        self.assertTrue(any(ev["kind"] == "log" and "Pets 已自动增加 +100,000" in ev["text"]
                            for ev in events))

        # Next tick gifts Alice in the same room without leaving.
        self.tick()
        self.assertEqual(self.worker.hunt_lobby, 123)
        self.assertTrue(self.worker.gift_pending)
        self.assertIn(("arm_gift", 10, ALICE), self.bridge.calls)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] -= 1000
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        self.assertEqual(self.worker.hunt_pets_streak, 0)

    def test_top_up_respects_preset_and_covers_shortfall_for_small_amounts(self):
        cases = (
            ("preset_10k", 0, [shop("normal", 1, price=1000)], [button()], 10000, 10000),
            ("small_below_shortfall", 200, [shop("normal", 1, price=1000)], [button()], 500, 800),
            ("mixed_prices_covers_max", 0,
             [shop("normal", 1, price=1000), shop("emote", 2, price=2000)],
             [button(), button(obj=11, kind=1)], 1000, 2000),
        )
        for label, balance, shops, buttons, configured, expected in cases:
            with self.subTest(label=label):
                self.setUp()
                self.bridge.snapshot["shops"] = shops
                self.setup_low_balance_room(balance=balance, price=shops[0]["price"],
                                            amount=configured, buttons=buttons)
                self.assertIsNotNone(self.worker._pets_request)
                self.assertEqual(self.worker._pets_request["amount"], expected)
                self.pipe.amounts.clear()
                self.run_pets_send()
                self.assertEqual(self.pipe.amounts, [expected])

    def test_multiple_top_ups_in_same_room_allowed_after_gift_progress(self):
        buttons = [button(), button(obj=11, steam_id=BOB, name="Bob")]
        self.setup_low_balance_room(balance=0, price=1000, amount=1000, buttons=buttons)
        self.pipe.amounts.clear()
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertEqual(self.pipe.amounts, [1000])

        # Gift #1 spends the 1000 Pets and resets the streak.
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 1)

        # Remaining teammate triggers a second top-up in the same room.
        self.tick(4.1)
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["amount"], 1000)
        before_second = len(self.pipe.amounts)
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertEqual(self.pipe.amounts[before_second:], [1000])
        self.assertEqual([a for a in self.pipe.amounts if a > 1], [1000, 1000])

        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 2)

    def test_anti_loop_streak_prevents_repeated_top_ups_without_gifting(self):
        self.setup_low_balance_room(balance=0, price=1000, amount=1000)
        self.pipe.amounts.clear()
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertEqual(self.pipe.amounts, [1000])
        self.assertEqual(self.worker.hunt_pets_streak, 1)

        # Simulate external spend draining balance before any gift can occur.
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.worker.hunt_action, "leave")
        self.assertEqual(self.pipe.amounts, [1000, 1])

    def test_confirmed_auto_top_up_yields_self_open_turn_to_room_gift(self):
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.setup_low_balance_room(balance=0, price=1000, amount=1000)
        self.pipe.amounts.clear()
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertFalse(self.worker.hunt_open_turn)
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.open_pending)
        self.assertNotIn("arm", self.names())

    def test_near_limit_clamps_when_affordable_and_disables_when_exhausted(self):
        # Case A: remaining (2500) < configured (100000), but >= needed (1000) -> clamps to 2500.
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 2500,
                                    gained=G.PETS_LIMIT - 2500, price=1000, amount=100000)
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["amount"], 2500)
        self.pipe.amounts.clear()
        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [2500])

        # Case B: remaining (500) < needed (1000) -> disables switch without sending and leaves.
        self.setUp()
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 500,
                                    gained=G.PETS_LIMIT - 500, price=1000, amount=100000)
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.worker.hunt_action, "leave")
        events = self.events()
        self.assertTrue(any(ev["kind"] == "opts" and ev.get("hunt_auto_pets") is False
                            for ev in events))
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))

    def test_manual_taps_shrinking_remaining_capacity_clamp_or_disable_in_pets_loop(self):
        # Clamps when remaining shrinks to 50000 (>= needed 1000).
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 100000,
                                    gained=G.PETS_LIMIT - 100000, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.snapshot["gained"] = G.PETS_LIMIT - 50000
        self.bridge.snapshot["spent"] = G.PETS_LIMIT - 50000
        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [50000])

        # Rejects and disables when remaining shrinks below needed (500 < 1000).
        self.setUp()
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 100000,
                                    gained=G.PETS_LIMIT - 100000, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.events()
        self.bridge.snapshot["gained"] = G.PETS_LIMIT - 500
        self.bridge.snapshot["spent"] = G.PETS_LIMIT - 500
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])
        events = self.events()
        self.assertTrue(any(ev["kind"] == "opts" and ev.get("hunt_auto_pets") is False
                            for ev in events))

    def test_unknown_outcome_always_disables_auto_pets_and_never_retries(self):
        scenarios = ("send_fail", "timeout", "concurrent_gain", "wallet_replaced", "disconnect")
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                self.setUp()
                self.setup_low_balance_room(balance=0, price=1000, amount=100000)
                self.pipe.amounts.clear()
                self.events()
                if scenario == "send_fail":
                    self.pipe.send_ok = False
                    self.run_pets_send()
                elif scenario == "timeout":
                    self.run_pets_send()
                    self.tick(G.PETS_CONFIRM_TIMEOUT + 1)
                elif scenario == "concurrent_gain":
                    self.run_pets_send()
                    self.bridge.snapshot["gained"] += 100001
                    self.bridge.snapshot["balance"] += 100001
                    self.tick()
                elif scenario == "wallet_replaced":
                    self.run_pets_send()
                    self.bridge.snapshot["pets"] = 999
                    self.tick()
                elif scenario == "disconnect":
                    self.run_pets_send()
                    self.worker._close_session()
                self.assertFalse(self.worker.opts["hunt_auto_pets"])
                events = self.events()
                self.assertTrue(any(ev["kind"] == "opts" and ev.get("hunt_auto_pets") is False
                                    for ev in events))
                # Subsequent ticks must never send another auto top-up.
                sent_large = [a for a in self.pipe.amounts if a > 1]
                self.assertEqual(sent_large, [100000])
                self.pipe.send_ok = True
                for _ in range(3):
                    self.tick()
                self.assertEqual([a for a in self.pipe.amounts if a > 1], [100000])

    def test_transient_rejections_keep_auto_pets_enabled_without_tight_loop(self):
        # Queue timeout backs off and leaves room, keeping hunt_auto_pets True.
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.pipe.connect_ok = False
        self.pipe.handle = None
        self.tick(G.PETS_QUEUE_TIMEOUT + 1)
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])
        self.pipe.connect_ok = True
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

        # Uninitialized wallet backs off and keeps hunt_auto_pets True.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.snapshot["initialized"] = False
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])
        self.bridge.snapshot["initialized"] = True
        self.tick()
        self.assertEqual(self.worker.hunt_action, "leave")

        # Disconnect BEFORE submission keeps hunt_auto_pets True and sends nothing.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.worker._close_session()
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])

        # Exchange pending cancels queued auto-pets and keeps hunt_auto_pets True.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.worker.exchange_pending = True
        with patch.object(self.worker, "_exchange_loop"):
            self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])

    def test_disabling_hunt_or_auto_pets_while_queued_cancels_without_sending(self):
        for opt_off in ({"hunt_auto_pets": False}, {"hunt": False}):
            with self.subTest(opt_off=opt_off):
                self.setUp()
                self.setup_low_balance_room(balance=0, price=1000, amount=100000)
                self.pipe.amounts.clear()
                self.worker.set_opt(**opt_off)
                self.tick()
                self.assertIsNone(self.worker._pets_request)
                self.assertFalse(any(a > 1 for a in self.pipe.amounts))

        # Even if turned off during pets_state() right before send.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # sets quiet_key
        self.bridge.hooks["pets_state"] = lambda: self.worker.set_opt(hunt_auto_pets=False)
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

    def test_invalid_amount_leaves_room_without_disabling_or_sending_stale_value(self):
        self.setup_low_balance_room(balance=0, price=1000, amount=None)
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.worker.hunt_action, "leave")
        logs = [ev["text"] for ev in self.events() if ev["kind"] == "log"]
        self.assertTrue(any("顶部增加数量无效" in text for text in logs))
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))

    def test_partial_scan_does_not_top_up_before_checking_cheaper_box(self):
        self.bridge.scan_complete = False
        self.bridge.snapshot["shops"].append(shop("emote", 2, price=2000))
        self.setup_low_balance_room(balance=1000, price=1000, amount=100000,
                                    buttons=[dict(button(kind=1), ready=True)])
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.hunt_action)
        self.bridge.buttons.append(dict(button(obj=12, steam_id=BOB), ready=True))
        self.bridge.scan_complete = True
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertIn(("arm_gift", 12, BOB), self.bridge.calls)

    def test_ui_auto_pets_toggle_and_amount_sync(self):
        app = G.App.__new__(G.App)
        app.worker = G.Worker(queue.Queue())
        app._pets_busy = False
        app._note = Mock()
        app.var_hunt = Mock(get=Mock(return_value=False))
        app.var_hunt_auto_pets = Mock(get=Mock(return_value=True))
        app.var_pets_amount = Mock(get=Mock(return_value="bad"))
        app.pets_result_lbl = Mock()
        app.pets_entry = Mock()
        app.pets_preset_btns = {"10000": Mock(), "100000": Mock()}
        app.switches = {"hunt_auto_pets": Mock()}

        # Invalid amount rejects turning on and rolls switch back.
        app._on_hunt_auto_pets()
        self.assertFalse(app.worker.opts["hunt_auto_pets"])
        self.assertIsNone(app.worker.opts["hunt_pets_amount"])
        app.switches["hunt_auto_pets"].sync.assert_called_once_with(False)

        # Selecting preset syncs amount to worker; valid toggle succeeds.
        app._select_pets_preset("10000")
        self.assertEqual(app.worker.opts["hunt_pets_amount"], 10000)
        app.var_pets_amount.get.return_value = "10000"
        app._on_hunt_auto_pets()
        self.assertTrue(app.worker.opts["hunt_auto_pets"])
        self.assertEqual(app.worker.opts["hunt_pets_amount"], 10000)

        # Typing invalid text later clears hunt_pets_amount without crashing.
        app.var_pets_amount.get.return_value = ""
        app._on_pets_amount_changed()
        self.assertIsNone(app.worker.opts["hunt_pets_amount"])

        # Worker rollback event syncs the switch back to False.
        app.worker.set_opt(hunt_auto_pets=False)
        app._handle({"kind": "opts", "hunt_auto_pets": False})
        self.assertEqual(app.switches["hunt_auto_pets"].sync.call_count, 2)
        app.switches["hunt_auto_pets"].sync.assert_called_with(False)

    def test_manual_pets_unknown_outcome_disables_hunt_auto_pets_to_prevent_double_credit(self):
        self.bridge.snapshot.update(pets=123, balance=0, spent=100, gained=100)
        self.bridge.buttons = [button()]
        self.worker.set_opt(hunt_auto_pets=True, hunt_pets_amount=100000)
        self.tick()  # attach and mark pets_available
        self.worker.request_pets(100000)
        self.pipe.amounts.clear()
        self.events()
        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [100000])
        self.tick(G.PETS_CONFIRM_TIMEOUT + 1)
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.opts["hunt_auto_pets"])
        events = self.events()
        self.assertTrue(any(ev["kind"] == "opts" and ev.get("hunt_auto_pets") is False
                            for ev in events))
        # Entering a low-balance room afterward must NOT send a second automatic credit.
        self.enter_room()
        self.assertEqual([a for a in self.pipe.amounts if a > 1], [100000])
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_quick_off_change_amount_on_and_edit_cancel_stale_queued_top_up(self):
        # Quick off -> change amount to 10,000 -> on before next tick cancels stale +100,000.
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.worker.set_opt(hunt_auto_pets=False)
        self.worker.set_opt(hunt_auto_pets=True, hunt_pets_amount=10000)
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])
        # Next tick queues fresh request with the new 10,000 amount.
        self.tick()
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["amount"], 10000)
        self.run_pets_send()
        self.assertEqual([a for a in self.pipe.amounts if a > 1], [10000])

        # Amount invalidated before busy event locks UI cancels queued +100,000.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.worker.set_opt(hunt_pets_amount=None)
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

    def test_queued_top_up_cancels_when_balance_recovers_or_room_or_roster_changes(self):
        # Subtest A: balance increases from 999 to 1,000 before send -> cancels and gifts.
        self.setup_low_balance_room(balance=999, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.snapshot["gained"] += 1
        self.bridge.snapshot["balance"] = 1000
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))

        # Subtest B: player leaves room (lobby -> 0) while queued -> cancels without sending.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.room = 0
        self.tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

        # Subtest C: roster becomes empty while queued -> cancels without sending.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.members = []
        self.tick(2.5)
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

    def test_auto_open_waits_across_gift_cooldown_for_second_teammate_after_top_up(self):
        buttons = [button(), button(obj=11, steam_id=BOB, name="Bob")]
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.setup_low_balance_room(balance=0, price=1000, amount=1000, buttons=buttons)
        self.pipe.amounts.clear()

        # First top-up + gift Alice.
        self.run_pets_send()
        self.confirm_pets(1000)
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.assertFalse(self.worker.open_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 1)

        # Second top-up triggers and confirms while the 4s gift cooldown still applies.
        self.tick(0.25)
        self.assertIsNotNone(self.worker._pets_request)
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertTrue(self.worker.hunt_pets_reserved)

        # Across multiple ticks inside the 4s cooldown, auto-open must NOT spend the 1,000 Pets.
        self.tick(1.0)
        self.tick(1.2)
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 0)
        self.assertEqual(self.bridge.snapshot["balance"], 1000)

        # Once the 4s gift cooldown expires, Bob receives the gift and reservation clears on spend.
        self.tick(2.0)
        self.assertTrue(self.worker.gift_pending)
        self.assertTrue(self.worker.hunt_pets_reserved)
        self.assertIn(("arm_gift", 11, BOB), self.bridge.calls)
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 2)
        self.assertFalse(self.worker.hunt_pets_reserved)

    def test_departed_target_or_empty_live_roster_within_quiet_window_cancels_top_up(self):
        # Subtest A: Bob is gifted, top-up queued for Alice only; Alice leaves leaving Bob.
        buttons = [button(obj=11, steam_id=BOB, name="Bob"), button(obj=10, steam_id=ALICE, name="Alice")]
        self.setup_low_balance_room(balance=1000, price=1000, amount=100000, buttons=buttons)
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        remaining_target = ALICE if (BOB, 0) in self.worker.hunt_seen else BOB
        stayed = BOB if remaining_target == ALICE else ALICE
        self.tick()
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["target_costs"], ((remaining_target, 1000),))
        self.pipe.amounts.clear()
        # Departing target leaves the same lobby (only already-gifted teammate remains).
        self.bridge.members = [member(stayed, "Stayed")]
        self.run_pets_send()
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))
        self.assertEqual(self.worker.hunt_phase, "leave")
        self.assertFalse(self.worker.hunt_action)
        self.tick(G.HUNT_LEAVE_DWELL)
        self.assertEqual(self.worker.hunt_action, "leave")

        # Subtest B: all teammates leave within the normal 0.6s quiet window (before 2s cache expires).
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.bridge.members = []
        self.run_pets_send()  # total elapsed ~0.60s (< 2.0s _refresh_teammates interval)
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_live_balance_drop_while_queued_recomputes_shortfall_before_sending(self):
        self.bridge.snapshot["shops"].append(shop("emote", 2, price=5000))
        self.setup_low_balance_room(balance=1000, price=1000, amount=1000,
                                    buttons=[button(obj=11, kind=1)])
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["amount"], 4000)
        self.pipe.amounts.clear()
        # Manual 1,000-Pets spend drops balance from 1,000 to 0 while queued.
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [5000])
        self.confirm_pets(5000)
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1}
        self.bridge.snapshot["spent"] += 5000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 1)

    def test_rejected_gift_attempt_keeps_reservation_until_second_teammate_is_gifted(self):
        buttons = [dict(button(obj=10, steam_id=ALICE, name="Alice"), ready=True),
                   dict(button(obj=11, steam_id=BOB, name="Bob"), ready=True)]
        self.bridge.snapshot["shops"][0]["ready"] = True
        self.worker.set_opt(open=True, no_cooldown=True)
        self.setup_low_balance_room(balance=0, price=1000, amount=1000, buttons=buttons)
        self.pipe.amounts.clear()
        self.run_pets_send()
        self.confirm_pets(1000)
        self.assertTrue(self.worker.hunt_pets_reserved)

        # First guard check rejects (invoked=0, 0 Pets spent) -> reservation must hold.
        self.tick()
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 0, "ready": 0}
        self.tick()
        self.assertEqual(self.worker.gifts, 0)
        self.assertTrue(self.worker.hunt_pets_reserved)

        # Next tick must try the second teammate instead of letting Auto-Open steal the 1,000 Pets.
        self.tick(2.1)
        self.assertFalse(self.worker.open_pending)
        self.assertEqual(self.worker.opens, 0)
        self.assertTrue(self.worker.gift_pending)
        self.bridge.gift_result = {"done": 1, "invoked": 1, "ready": 1}
        self.bridge.snapshot["spent"] += 1000
        self.bridge.snapshot["balance"] = 0
        self.tick()
        self.assertEqual(self.worker.gifts, 1)
        self.assertFalse(self.worker.hunt_pets_reserved)

    def test_partial_departure_recomputes_costs_from_surviving_recipients(self):
        # Subtest A: 5,000-Pets recipient (Bob) leaves, 1,000-Pets recipient (Alice) stays -> sends 1,000.
        self.bridge.snapshot["shops"].append(shop("emote", 2, price=5000))
        buttons = [button(obj=10, steam_id=ALICE, name="Alice", kind=0),
                   button(obj=11, steam_id=BOB, name="Bob", kind=1)]
        self.setup_low_balance_room(balance=0, price=1000, amount=1000, buttons=buttons)
        self.assertEqual(self.worker._pets_request["amount"], 5000)
        self.pipe.amounts.clear()
        self.bridge.members = [member(ALICE, "Alice")]
        self.run_pets_send()
        self.assertEqual(self.pipe.amounts, [1000])

        # Subtest B: 1,000-Pets recipient (Alice) leaves, 5,000-Pets recipient (Bob) stays with 1,500 cap left
        # -> must reject as limit and disable instead of wasting the last 1,500 Pets.
        self.setUp()
        self.bridge.snapshot["shops"].append(shop("emote", 2, price=5000))
        buttons = [button(obj=10, steam_id=ALICE, name="Alice", kind=0),
                   button(obj=11, steam_id=BOB, name="Bob", kind=1)]
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 1500,
                                    gained=G.PETS_LIMIT - 1500, price=1000,
                                    amount=100000, buttons=buttons)
        self.assertEqual(self.worker._pets_request["amount"], 1500)
        self.pipe.amounts.clear()
        self.bridge.members = [member(BOB, "Bob")]
        self.run_pets_send()
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.opts["hunt_auto_pets"])
        self.assertFalse(any(a > 1 for a in self.pipe.amounts))
        self.assertEqual(self.worker.hunt_action, "leave")

    def test_wallet_change_during_roster_check_restarts_quiet_window_and_never_uses_stale_snapshot(self):
        # Subtest A: manual +1 during teammate_ids() lifts balance 999 -> 1,000 -> cancels without sending.
        self.setup_low_balance_room(balance=999, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # records quiet_key at 999
        injected = [False]

        def tap_during_roster():
            if not injected[0]:
                injected[0] = True
                self.bridge.snapshot["gained"] += 1
                self.bridge.snapshot["balance"] += 1

        self.bridge.hooks["teammate_ids"] = tap_during_roster
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

        # Subtest B: manual +1 during teammate_ids() drops remaining capacity 1,000 -> 999 -> rejects as limit.
        self.setUp()
        self.setup_low_balance_room(balance=0, spent=G.PETS_LIMIT - 1000,
                                    gained=G.PETS_LIMIT - 1000, price=1000, amount=1000)
        self.pipe.amounts.clear()
        self.tick()  # records quiet_key
        injected = [False]

        def tap_exhausts_limit():
            if not injected[0]:
                injected[0] = True
                self.bridge.snapshot["gained"] += 1
                self.bridge.snapshot["spent"] += 1

        self.bridge.hooks["teammate_ids"] = tap_exhausts_limit
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertIsNone(self.worker._pets_request)
        self.assertFalse(self.worker.opts["hunt_auto_pets"])
        self.assertEqual(self.pipe.amounts, [])

        # Subtest C: manual +1 during teammate_ids() while still unaffordable (200 -> 201) restarts quiet window.
        self.setUp()
        self.setup_low_balance_room(balance=200, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # records quiet_key at 200
        injected = [False]

        def small_tap():
            if not injected[0]:
                injected[0] = True
                self.bridge.snapshot["gained"] += 1
                self.bridge.snapshot["balance"] += 1

        self.bridge.hooks["teammate_ids"] = small_tap
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertEqual(self.pipe.amounts, [])  # quiet window restarted, did NOT send stale wallet
        self.assertEqual(self.worker._pets_request["phase"], "queued")
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertEqual(self.pipe.amounts, [100000])
        self.confirm_pets(100000)
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])

    def test_slow_roster_or_wallet_reads_use_fresh_monotonic_time_for_all_pets_timers(self):
        # Subtest A: 5.2s slow read on submission tick must NOT cause immediate confirm timeout 0.25s later.
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # sets quiet_key
        slow_once = [False]

        def slow_roster_submit():
            if not slow_once[0]:
                slow_once[0] = True
                self.clock += 5.2

        self.bridge.hooks["teammate_ids"] = slow_roster_submit
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertEqual(self.pipe.amounts, [100000])
        self.assertEqual(self.worker._pets_request["phase"], "submitted")
        self.tick(0.25)  # 0.25s after actual send must still wait, not time out as unknown
        self.assertIsNotNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])
        self.confirm_pets(100000)
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(self.worker.opts["hunt_auto_pets"])

        # Subtest B: slow read before observing wallet change uses fresh quiet_since (must wait full 0.30s).
        self.setUp()
        self.setup_low_balance_room(balance=200, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # initial quiet_key at 200
        slow_once = [False]

        def slow_change():
            if not slow_once[0]:
                slow_once[0] = True
                self.clock += 0.25
                self.bridge.snapshot["gained"] += 1
                self.bridge.snapshot["balance"] += 1

        self.bridge.hooks["teammate_ids"] = slow_change
        self.tick(0.10)  # records new quiet_since AFTER the 0.25s slow read
        self.assertEqual(self.pipe.amounts, [])
        self.tick(0.10)  # only 0.10s since fresh quiet_since (< 0.30s) -> must NOT send yet
        self.assertEqual(self.pipe.amounts, [])
        self.tick(G.PETS_QUIET_TIME)
        self.assertEqual(self.pipe.amounts, [100000])

        # Subtest C: slow read pushing request past PETS_QUEUE_TIMEOUT rejects without sending.
        self.setUp()
        self.setup_low_balance_room(balance=0, price=1000, amount=100000)
        self.pipe.amounts.clear()
        self.tick()  # records quiet_key
        slow_once = [False]

        def slow_past_deadline():
            if not slow_once[0]:
                slow_once[0] = True
                self.clock += G.PETS_QUEUE_TIMEOUT + 0.5

        self.bridge.hooks["teammate_ids"] = slow_past_deadline
        self.tick(G.PETS_QUIET_TIME + 0.05)
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])
        self.assertTrue(self.worker.opts["hunt_auto_pets"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
