"""Tests for consumable lock bridge, catalog parsing, worker sync, and GUI card."""
from pathlib import Path
import queue
import struct
import sys
import unittest
from unittest.mock import Mock, patch

import bongo_consumable as K
import test_engine as TE
import test_matchmaking as TM
import test_worker as TW


class ConsumableCatalogTests(unittest.TestCase):
    def test_labels_and_normalize_locked_ids(self):
        self.assertEqual(K.consumable_label(903, "Rocket Consumable"), "烟花")
        self.assertEqual(K.consumable_label(1850, "Snowball Consumable"), "雪球")
        self.assertEqual(K.consumable_label(2001, "Confetti Consumable"), "Confetti")
        self.assertEqual(K.consumable_label(2002, "  Party   Popper "), "Party Popper")
        self.assertEqual(K.consumable_label(2003, ""), "消耗品 #2003")
        self.assertEqual(K.consumable_label(0, ""), "未知消耗品")

        self.assertEqual(
            K.normalize_locked_ids([1850, 903, 903, 0, -5, True, "903", 1 << 32]),
            [903, 1850],
        )
        many = list(range(1, K.MAX_LOCKED_IDS + 20))
        self.assertEqual(len(K.normalize_locked_ids(many)), K.MAX_LOCKED_IDS)

    def test_parse_and_merge_catalog_sorting_and_defaults(self):
        raw = "\n".join([
            "2005\t0\t0\t0\tSparkler Consumable",
            "1850\t5\t0\t5\tSnowball Consumable",
            "903\t12\t1\t1\tRocket Consumable",
            "bad\tline",
            "-1\t10\t0\t0\tInvalid",
            "2006\t3\t1\t0\tParty\\tPopper\\nDeluxe",
        ]).encode("utf-8")
        parsed = K.parse_catalog(raw)
        # Equipped items come first (known 903 before unknown 2006), then owned unequipped, then unowned.
        self.assertEqual([i["id"] for i in parsed], [903, 2006, 1850, 2005])
        self.assertEqual(parsed[0]["name"], "烟花")
        self.assertTrue(parsed[0]["equipped"])
        self.assertEqual(parsed[0]["quantity"], 12)
        self.assertEqual(parsed[1]["name"], "Party Popper Deluxe")
        self.assertEqual(parsed[2]["name"], "雪球")
        self.assertFalse(parsed[2]["equipped"])
        self.assertEqual(parsed[3]["name"], "Sparkler")
        self.assertEqual(K.parse_catalog(b""), [])

        defaults = K.merge_catalog([], connected=False)
        self.assertEqual([i["id"] for i in defaults], [903, 1850])
        self.assertTrue(all(i["quantity"] is None for i in defaults))

        disconnected = K.merge_catalog(parsed, connected=False)
        self.assertTrue(all(i["quantity"] is None and not i["equipped"] for i in disconnected))

        connected = K.merge_catalog(parsed, connected=True)
        self.assertEqual(connected[0]["quantity"], 12)
        self.assertTrue(connected[0]["equipped"])


class ManagedConsumableTests(unittest.TestCase):
    def _make_reader(self, catalog: bytes = b"", *, serial=2, active=1,
                     lock_all=0, locked_count=2, config_version=1,
                     shutdown_requested=0, hooked_entries=1, protected_count=0,
                     last_protected_id=0, last_protected_seq=0,
                     inventory_ready=1, watcher_running=1, message=""):
        _, proc, _, _ = TM.ManagedSnapshotTests().reader()
        proc.identity = Mock(return_value=(4321, 777))
        reader = K.ManagedConsumable(proc, Mock())
        base = proc.alloc(128)
        static = proc.alloc(32)
        locked_arr = proc.alloc(0x20 + K.MAX_LOCKED_IDS * 4)
        proc.write(locked_arr + 0x18, struct.pack("<Q", K.MAX_LOCKED_IDS))

        cat_arr = proc.alloc(0x20 + max(1, len(catalog)))
        proc.write(cat_arr + 0x18, struct.pack("<Q", len(catalog)))
        if catalog:
            proc.write(cat_arr + 0x20, catalog)

        msg_ptr = 0
        if message:
            encoded = message.encode("utf-16-le")
            msg_ptr = proc.alloc(20 + len(encoded))
            proc.write(msg_ptr + 16, struct.pack("<i", len(message)))
            proc.write(msg_ptr + 20, encoded)

        reader.handles = {
            "Instance": {"static_data": static, "offset": 0},
            "LockedIds": {"static_data": static, "offset": 8},
            "CatalogUtf8": {"static_data": static, "offset": 16},
            "Message": {"static_data": static, "offset": 24},
            "Active": {"offset": 16},
            "LockAll": {"offset": 20},
            "LockedCount": {"offset": 24},
            "ConfigVersion": {"offset": 28},
            "ShutdownRequested": {"offset": 32},
            "Serial": {"offset": 36},
            "HookedEntries": {"offset": 40},
            "ProtectedCount": {"offset": 44},
            "LastProtectedId": {"offset": 48},
            "LastProtectedSeq": {"offset": 52},
            "InventoryReady": {"offset": 56},
            "WatcherRunning": {"offset": 60},
            "Sync": {"member": 6001},
        }
        proc.write(static, struct.pack("<4Q", base, locked_arr, cat_arr, msg_ptr))
        proc.write(
            base + 16,
            struct.pack(
                "<12i",
                active, lock_all, locked_count, config_version,
                shutdown_requested, serial, hooked_entries, protected_count,
                last_protected_id, last_protected_seq, inventory_ready,
                watcher_running,
            ),
        )
        return reader, proc, base, static, locked_arr, cat_arr

    def test_companion_path_and_missing_dll_error(self):
        expected = Path(K.__file__).parent / "managed" / "BongoConsumable.dll"
        self.assertEqual(K.ManagedConsumable.assembly_path(), expected)
        with patch.object(sys, "_MEIPASS", "bundle", create=True):
            self.assertEqual(K.ManagedConsumable.assembly_path(),
                             Path("bundle/managed/BongoConsumable.dll"))
        reader = K.ManagedConsumable(Mock(), Mock())
        # Disabling when not loaded is a safe no-op.
        self.assertEqual(
            reader.configure(enabled=False),
            {"loaded": False, "watcher_running": False, "needs_sync": False},
        )
        self.assertFalse(reader.shutdown())
        with patch.object(K.ManagedConsumable, "assembly_path",
                          return_value=Path("__nonexistent__/BongoConsumable.dll")):
            with self.assertRaisesRegex(RuntimeError, "consumable lock module is missing"):
                reader.load()

    def test_configure_writes_ids_flags_and_shutdown(self):
        reader, proc, base, _, locked_arr, _ = self._make_reader(
            active=0, watcher_running=0, config_version=3)
        res = reader.configure(enabled=True, lock_all=False, locked_ids=[1850, 903, 903])
        self.assertTrue(res["loaded"])
        self.assertFalse(res["watcher_running"])
        self.assertTrue(res["needs_sync"])
        self.assertEqual(res["config_version"], 4)
        self.assertEqual(res["locked_ids"], [903, 1850])

        raw_ids = struct.unpack("<2i", proc.read(locked_arr + 0x20, 8))
        self.assertEqual(raw_ids, (903, 1850))
        active, lock_all, count, version, shut = struct.unpack("<5i", proc.read(base + 16, 20))
        self.assertEqual((active, lock_all, count, version, shut), (1, 0, 2, 4, 0))

        # When watcher is already running, needs_sync is False.
        proc.write(base + 60, struct.pack("<i", 1))
        res2 = reader.configure(enabled=True, lock_all=True, locked_ids=[])
        self.assertTrue(res2["watcher_running"])
        self.assertFalse(res2["needs_sync"])
        self.assertEqual(res2["config_version"], 5)

        # Shutdown clears Active and raises ShutdownRequested.
        self.assertTrue(reader.shutdown())
        active, _, _, version, shut = struct.unpack("<5i", proc.read(base + 16, 20))
        self.assertEqual((active, version, shut), (0, 6, 1))

    def test_snapshot_reads_catalog_and_detects_tearing(self):
        catalog = "903\t7\t1\t1\tRocket Consumable\n1850\t3\t1\t5\tSnowball Consumable".encode("utf-8")
        reader, proc, base, _, _, cat_arr = self._make_reader(
            catalog, serial=4, protected_count=5, last_protected_id=903,
            last_protected_seq=3, hooked_entries=2, message="ok")
        snap = reader.snapshot()
        self.assertTrue(snap["active"])
        self.assertTrue(snap["watcher_running"])
        self.assertEqual(snap["hooked_entries"], 2)
        self.assertEqual(snap["protected_count"], 5)
        self.assertEqual(snap["last_protected_id"], 903)
        self.assertEqual(snap["last_protected_seq"], 3)
        self.assertEqual(snap["message"], "ok")
        self.assertEqual([i["id"] for i in snap["items"]], [903, 1850])

        # Odd serial raises OSError.
        odd_reader, _, _, _, _, _ = self._make_reader(catalog, serial=5)
        with self.assertRaises(OSError):
            odd_reader.snapshot()

        # Changing serial mid-read raises OSError.
        tear_reader, tear_proc, tear_base, _, _, _ = self._make_reader(catalog, serial=4)
        orig_read = tear_proc.read
        hits = 0

        def tearing(address, size):
            nonlocal hits
            if address == tear_base + tear_reader.handles["Serial"]["offset"]:
                hits += 1
                if hits > 1:
                    return struct.pack("<i", 6)
            return orig_read(address, size)

        tear_proc.read = tearing
        with self.assertRaises(OSError):
            tear_reader.snapshot()

        # Oversized catalog array raises RuntimeError.
        proc.write(cat_arr + 0x18, struct.pack("<Q", K.MAX_CATALOG_BYTES + 1))
        with self.assertRaises(RuntimeError):
            reader.snapshot()


class BridgeConsumableTests(unittest.TestCase):
    def test_bridge_consumable_helpers_and_close_shutdown(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge.mono = Mock()
        bridge._consumable = Mock()
        bridge._consumable.handles = {"Instance": {"offset": 0}}
        bridge._consumable.configure.return_value = {"loaded": True, "needs_sync": False}
        bridge._consumable.snapshot.return_value = {"active": True, "items": []}
        bridge._consumable.request_sync.return_value = (7777, 8888)

        self.assertTrue(bridge.consumable_loaded())
        self.assertEqual(
            bridge.configure_consumable_lock(enabled=True, lock_all=False, locked_ids=[903]),
            {"loaded": True, "needs_sync": False},
        )
        self.assertEqual(bridge.consumable_state(), {"active": True, "items": []})
        # Not installed -> cannot arm.
        self.assertFalse(bridge.arm_consumable_sync())

        bridge._shop_installed = True
        bridge._marker = bridge.proc.alloc(TE.E.M_SIZE)
        bridge.proc.write(bridge._marker, bytes(TE.E.M_SIZE))
        self.assertTrue(bridge.arm_consumable_sync())

        receiver = bridge._consumable
        bridge.close()
        receiver.shutdown.assert_called_once_with()
        self.assertIsNone(bridge._consumable)
        self.assertFalse(bridge.consumable_loaded())

    def test_bridge_passive_consumable_inventory_reads_catalog_and_quantities(self):
        b, index, entries, _ = TE.inventory_bridge()
        # Add 903 (qty 7) and 2050 (qty 3) to _itemIndex alongside 98 and 90.
        items_spec = ((98, (2, 3)), (90, (1,)), (903, (4, 3)), (2050, (3,)))
        new_entries = b.proc.alloc(0x20 + len(items_spec) * 24)
        b.proc.write(new_entries + 0x18, struct.pack("<Q", len(items_spec)))
        for idx, (item_id, qtys) in enumerate(items_spec):
            lst = b.proc.alloc(32)
            arr = b.proc.alloc(0x20 + len(qtys) * 40)
            b.proc.write(arr + 0x18, struct.pack("<Q", len(qtys)))
            for n, q in enumerate(qtys):
                b.proc.write(arr + 0x20 + n * 40 + 8, struct.pack("<iH", item_id, q))
            b.proc.write(lst + 16, struct.pack("<Qii", arr, len(qtys), 1))
            b.proc.write(new_entries + 0x20 + idx * 24, struct.pack("<iii4xQ", 1, -1, item_id, lst))
        b.proc.write(index + 24, struct.pack("<Q", new_entries))
        b.proc.write(index + 64, struct.pack("<i", len(items_spec)))

        # Build CatInventory.Items with 1 hat (ignored) + 2 consumables (903 equipped, 2050 with Consumed=1).
        def make_str(text: str) -> int:
            raw = text.encode("utf-16-le")
            addr = b.proc.alloc(0x14 + len(raw))
            b.proc.write(addr + 0x10, struct.pack("<i", len(text)))
            b.proc.write(addr + 0x14, raw)
            return addr

        def make_item(item_id: int, slot_name: str, name: str, *, equipped: bool, consumed: int) -> int:
            data = b.proc.alloc(32)
            b.proc.write(data + 16, struct.pack("<i4xQ", item_id, make_str(name)))
            obj = b.proc.alloc(48)
            b.proc.write(obj + 16, struct.pack("<QQBi", make_str(slot_name), data, int(equipped), consumed))
            return obj

        status_slot = b._h["inventory_status"]["instance"]["static_data"]
        status = b.proc.read_u64(status_slot)
        items_list = b.proc.alloc(32)
        item_objs = [
            make_item(100, "hat", "Party Hat", equipped=True, consumed=0),
            make_item(903, "consumable", "Rocket Consumable", equipped=True, consumed=0),
            make_item(2050, "consumable", "Sparkler Consumable", equipped=False, consumed=1),
        ]
        items_arr = b.proc.alloc(0x20 + len(item_objs) * 8)
        b.proc.write(items_arr + 0x18, struct.pack("<Q", len(item_objs)))
        b.proc.write(items_arr + 0x20, struct.pack(f"<{len(item_objs)}Q", *item_objs))
        b.proc.write(items_list + 16, struct.pack("<Qii", items_arr, len(item_objs), 1))
        # Expand CatInventory status buffer at a fresh address so Items field fits cleanly.
        cat_inv = b.proc.alloc(48)
        b.proc.write(cat_inv + 16, b"\x00\x01")
        b.proc.write(cat_inv + 24, struct.pack("<Q", items_list))
        b.proc.write(status_slot, struct.pack("<Q", cat_inv))
        def fields(**offsets):
            return {k: {"member": 1, "offset": v} for k, v in offsets.items()}

        b._h["consumable_catalog"] = fields(
            items=24, slot=16, data=24, equipped=32, consumed=33, id=16, name=24,
        )
        b._h["consumable_items_list"] = fields(items=16, size=24, version=28)

        found = b.consumable_inventory()
        # 903 (equipped, qty 7) -> 2050 (owned, 3-1=2) -> 1850 (known default, qty 0).
        self.assertEqual([i["id"] for i in found], [903, 2050, 1850])
        self.assertEqual(found[0]["name"], "烟花")
        self.assertEqual(found[0]["quantity"], 7)
        self.assertTrue(found[0]["equipped"])
        self.assertEqual(found[1]["name"], "Sparkler")
        self.assertEqual(found[1]["quantity"], 2)
        self.assertFalse(found[1]["equipped"])
        self.assertEqual(found[2]["name"], "雪球")
        self.assertEqual(found[2]["quantity"], 0)
        # chest_tokens still works identically through shared _inventory_quantities().
        self.assertEqual(b.chest_tokens(), {"normal": 5, "emote": 1})


class WorkerConsumableTests(unittest.TestCase):
    setUp = TW.WorkerTests.setUp
    events = TW.WorkerTests.events

    def test_worker_syncs_updates_config_logs_first_protection_and_disables(self):
        self.worker.set_opt(taps=False, open=False)
        loaded = {"value": False}
        watcher = {"value": False}
        configs = []

        def fake_configure(*, enabled, lock_all=False, locked_ids=()):
            configs.append((enabled, lock_all, tuple(locked_ids)))
            if enabled:
                loaded["value"] = True
            return {
                "loaded": loaded["value"],
                "watcher_running": watcher["value"],
                "needs_sync": bool(enabled and not watcher["value"]),
            }

        self.bridge.consumable_loaded = lambda: loaded["value"]
        self.bridge.configure_consumable_lock = Mock(side_effect=fake_configure)
        self.bridge.arm_consumable_sync = Mock(return_value=True)
        self.bridge.consumable_state = Mock(return_value={
            "identity": (100, 900),
            "active": True,
            "watcher_running": True,
            "hooked_entries": 2,
            "protected_count": 0,
            "last_protected_id": 0,
            "last_protected_seq": 0,
            "inventory_ready": True,
            "shutdown_requested": False,
            "message": "",
            "items": [
                {"id": 903, "name": "烟花", "raw_name": "Rocket Consumable",
                 "quantity": 4, "equipped": True, "behavior": 1},
                {"id": 1850, "name": "雪球", "raw_name": "Snowball Consumable",
                 "quantity": 6, "equipped": True, "behavior": 5},
            ],
        })

        # Enable lock -> tick 1 writes config and dispatches Sync via trampoline.
        self.worker.set_consumable_lock(enabled=True, lock_all=False, locked_ids={903, 1850})
        self.worker._tick()
        self.assertEqual(configs, [(True, False, (903, 1850))])
        self.bridge.arm_consumable_sync.assert_called_once()
        self.assertEqual(self.pipe.amounts, [1])

        # Complete Sync dispatch -> watcher is now running and catalog is polled.
        watcher["value"] = True
        self.bridge.stats_value = {"clicked": 1, "active": 0, "exception": 0}
        self.worker._tick()
        evts = [e for e in self.events() if e["kind"] == "consumable"]
        self.assertTrue(evts)
        self.assertTrue(evts[-1]["watcher_running"])
        self.assertEqual(evts[-1]["hooked"], 2)
        self.assertEqual([i["id"] for i in evts[-1]["items"]], [903, 1850])

        # Changing selection while watcher runs updates pinned memory directly (no new arm_consumable_sync).
        self.worker.set_consumable_lock(locked_ids={1850})
        self.worker._tick()
        self.assertEqual(configs[-1], (True, False, (1850,)))
        self.assertEqual(self.bridge.arm_consumable_sync.call_count, 1)

        # Protected usage logs once per item without spamming on subsequent throws.
        self.bridge.consumable_state.return_value = dict(
            self.bridge.consumable_state.return_value,
            protected_count=1, last_protected_id=1850, last_protected_seq=1,
        )
        self.worker._consumable_last_poll = -float("inf")
        self.worker._poll_consumable()
        evts1 = self.events()
        self.assertTrue(any(e["kind"] == "log" and "雪球" in e["text"] for e in evts1))

        self.bridge.consumable_state.return_value = dict(
            self.bridge.consumable_state.return_value,
            protected_count=5, last_protected_id=1850, last_protected_seq=5,
        )
        self.worker._consumable_last_poll = -float("inf")
        self.worker._poll_consumable()
        evts2 = self.events()
        self.assertFalse(any(e["kind"] == "log" and "雪球" in e["text"] for e in evts2))
        consumable_evts = [e for e in evts2 if e["kind"] == "consumable"]
        self.assertEqual(consumable_evts[-1]["protected"], 5)

        # Turning off writes Active=0 / ShutdownRequested=1 without needing trampoline.
        self.worker.set_consumable_lock(enabled=False)
        self.worker._tick()
        self.assertEqual(configs[-1], (False, False, (1850,)))
        self.assertEqual(self.bridge.arm_consumable_sync.call_count, 1)

    def test_worker_disconnect_preserves_dirty_flag_for_reconnect(self):
        self.worker.set_consumable_lock(enabled=True, lock_all=True)
        self.worker._consumable_dirty = False
        self.worker._close_session()
        self.assertTrue(self.worker._consumable_dirty)
        self.assertIsNone(self.worker._consumable_sync_req)

    def test_worker_polls_passive_consumable_inventory_while_lock_off(self):
        self.worker.set_opt(taps=False, open=False)
        self.bridge.consumable_loaded = Mock(return_value=False)
        self.bridge.consumable_inventory = Mock(return_value=[
            {"id": 903, "name": "烟花", "raw_name": "Rocket Consumable",
             "quantity": 9, "equipped": True, "behavior": 1},
            {"id": 1850, "name": "雪球", "raw_name": "Snowball Consumable",
             "quantity": 4, "equipped": False, "behavior": 5},
        ])
        self.bridge.configure_consumable_lock = Mock()
        self.bridge.arm_consumable_sync = Mock()

        self.worker._tick()
        self.bridge.consumable_inventory.assert_called_once()
        self.bridge.configure_consumable_lock.assert_not_called()
        self.bridge.arm_consumable_sync.assert_not_called()
        evts = [e for e in self.events() if e["kind"] == "consumable"]
        self.assertEqual(len(evts), 1)
        self.assertFalse(evts[0]["active"])
        self.assertTrue(evts[0]["live"])
        self.assertEqual([(i["id"], i["quantity"]) for i in evts[0]["items"]], [(903, 9), (1850, 4)])


class GuiConsumableCardTests(unittest.TestCase):
    def test_real_tk_consumable_card_toggle_select_lock_all_and_live_updates(self):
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
            app._chat_log = Mock(available=False)
            app._game_attached = False
            app._exchange_alert = ""
            app._active_log_tab = "run"
            app._exchange_count = 0
            app._exchange_unread = False
            app._exchange_unread_level = "muted"
            app._chat_count = 0
            app._chat_unread = False
            app._chat_records = []
            app._chat_has_placeholder = False
            app._copy_reset_after = None
            app._export_reset_after = None
            app._root_titlebar_after = None
            app._members_titlebar_after = None
            app.events = queue.Queue()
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
            app._arrange_pattern = real_gui.PATTERN_HEART
            app._arrange_size = 1
            app._arrange_include_main = False
            app._arrange_auto_reflow = True
            app._arrange_busy = False
            app._arrange_can_undo = False
            app._build()
            root.update_idletasks()

            # Starts collapsed with always-visible stock bar showing default consumables.
            self.assertFalse(app._consumable_settings_packed)
            self.assertTrue(app._consumable_stock_packed)
            self.assertEqual(app.consumable_stock_bar.winfo_manager(), "pack")
            self.assertEqual(app.consumable_stock_total.cget("text"), "未连接游戏")
            self.assertEqual(app.consumable_stock_widgets[903][1].cget("text"), "—")
            self.assertEqual(app.consumable_stock_widgets[1850][1].cget("text"), "—")
            self.assertEqual(app._consumable_locked_ids, frozenset((903, 1850)))
            self.assertEqual(set(app.consumable_item_rows), {903, 1850})

            # Passive inventory updates populate stock bar even while lock stays OFF.
            app._handle({"kind": "status", "attached": True})
            app._handle({
                "kind": "consumable",
                "active": False,
                "watcher_running": False,
                "hooked": 0,
                "protected": 0,
                "inventory_ready": True,
                "live": True,
                "error": "",
                "items": [
                    {"id": 903, "name": "烟花", "raw_name": "Rocket Consumable",
                     "quantity": 12, "equipped": True, "behavior": 1},
                    {"id": 1850, "name": "雪球", "raw_name": "Snowball Consumable",
                     "quantity": 5, "equipped": False, "behavior": 5},
                ],
            })
            root.update_idletasks()
            self.assertTrue(app._consumable_stock_packed)
            self.assertEqual(app.consumable_stock_widgets[903][1].cget("text"), "12")
            self.assertEqual(app.consumable_stock_widgets[1850][1].cget("text"), "5")
            self.assertEqual(app.consumable_stock_total.cget("text"), "共 17 个")

            # Toggling ON hides compact stock bar, expands settings, and shows total count.
            app.var_consumable_lock.set(True)
            app._on_consumable_toggle()
            root.update_idletasks()
            self.assertTrue(app._consumable_settings_packed)
            self.assertFalse(app._consumable_stock_packed)
            self.assertIn("共 17 个", app.consumable_summary_lbl.cget("text"))
            app.worker.set_consumable_lock.assert_called_with(
                enabled=True, lock_all=False, locked_ids=frozenset((903, 1850)),
            )

            # Toggling 烟花 off leaves only 雪球 locked.
            app._toggle_consumable_item(903)
            self.assertEqual(app._consumable_locked_ids, frozenset((1850,)))
            self.assertIn("已选 1 / 2", app.consumable_summary_lbl.cget("text"))

            # Toggling 全部锁定 locks all items; clicking 雪球 then unlocks only 雪球.
            app._toggle_consumable_lock_all()
            self.assertTrue(app._consumable_lock_all)
            self.assertIn("已锁定全部", app.consumable_summary_lbl.cget("text"))
            app._toggle_consumable_item(1850)
            self.assertFalse(app._consumable_lock_all)
            self.assertEqual(app._consumable_locked_ids, frozenset((903,)))

            # Live game catalog event renders 3rd consumable and saved count.
            app._handle({
                "kind": "consumable",
                "active": True,
                "watcher_running": True,
                "hooked": 2,
                "protected": 7,
                "inventory_ready": True,
                "live": True,
                "error": "",
                "items": [
                    {"id": 903, "name": "烟花", "raw_name": "Rocket Consumable",
                     "quantity": 12, "equipped": True, "behavior": 1},
                    {"id": 1850, "name": "雪球", "raw_name": "Snowball Consumable",
                     "quantity": 5, "equipped": True, "behavior": 5},
                    {"id": 2099, "name": "Confetti", "raw_name": "Confetti Consumable",
                     "quantity": 2, "equipped": False, "behavior": 0},
                ],
            })
            root.update_idletasks()
            self.assertEqual(set(app.consumable_item_rows), {903, 1850, 2099})
            self.assertIn("共 19 个", app.consumable_summary_lbl.cget("text"))
            self.assertIn("累计省下 7 次", app.consumable_status_lbl.cget("text"))

            # Turning lock OFF brings back compact stock bar with all 3 live counts.
            app.var_consumable_lock.set(False)
            app._on_consumable_toggle()
            root.update_idletasks()
            self.assertFalse(app._consumable_settings_packed)
            self.assertTrue(app._consumable_stock_packed)
            self.assertEqual(app.consumable_stock_widgets[2099][1].cget("text"), "2")
            self.assertEqual(app.consumable_stock_total.cget("text"), "共 19 个")

            # Disconnect resets live state and compact stock bar cleanly.
            app._handle({"kind": "status", "attached": False})
            root.update_idletasks()
            self.assertFalse(app._consumable_watcher)
            self.assertEqual(app._consumable_protected, 0)
            self.assertEqual(app.consumable_stock_total.cget("text"), "未连接游戏")
            self.assertEqual(app.consumable_stock_widgets[903][1].cget("text"), "—")
        finally:
            for attr in ("_copy_reset_after", "_export_reset_after", "_root_titlebar_after"):
                timer = getattr(app, attr, None)
                if timer is not None:
                    try:
                        root.after_cancel(timer)
                    except Exception:
                        pass
            root.destroy()


if __name__ == "__main__":
    unittest.main()
