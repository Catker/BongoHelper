"""Tests for PawPass auto-unlock bridge, planner, worker coordination, and GUI card."""
from datetime import datetime
from pathlib import Path
import queue
import struct
import sys
import unittest
from unittest.mock import Mock, patch

import bongo_pawpass as P
import test_engine as TE
import test_matchmaking as TM
import test_worker as TW


def _make_pass(*, season="2612", start="2026-12-01", end="2026-12-31",
               has_started=True, is_past=False, has_free=True, has_premium=False,
               is_active=True, can_be_active=True, taps=0, total_taps=150000,
               tpm=5000, total_milestones=30, eligible_total=30, eligible_claimed=0,
               eligible_claimable=0, eligible_locked=30, taps_needed_next=5000,
               taps_needed_all=150000, free_unclaimed=30, premium_unclaimed=0):
    return {
        "season": season,
        "start_date": start,
        "end_date": end,
        "has_started": has_started,
        "is_past": is_past,
        "has_free": has_free,
        "has_premium": has_premium,
        "is_joined": has_free or has_premium,
        "is_active": is_active,
        "can_be_active": can_be_active,
        "taps": taps,
        "total_taps": total_taps,
        "taps_per_milestone": tpm,
        "total_milestones": total_milestones,
        "eligible_total": eligible_total,
        "eligible_claimed": eligible_claimed,
        "eligible_claimable": eligible_claimable,
        "eligible_locked": eligible_locked,
        "taps_needed_next": taps_needed_next,
        "taps_needed_all": taps_needed_all,
        "free_unclaimed": free_unclaimed,
        "premium_unclaimed": premium_unclaimed,
        "eligible_unclaimed": free_unclaimed + premium_unclaimed,
    }


def _encode_pass_row(p: dict) -> str:
    return "\t".join([
        p["season"], p["start_date"], p["end_date"],
        "1" if p["has_started"] else "0",
        "1" if p["is_past"] else "0",
        "1" if p["has_free"] else "0",
        "1" if p["has_premium"] else "0",
        "1" if p["is_active"] else "0",
        "1" if p["can_be_active"] else "0",
        str(p["taps"]), str(p["total_taps"]), str(p["taps_per_milestone"]),
        str(p["total_milestones"]), str(p["eligible_total"]), str(p["eligible_claimed"]),
        str(p["eligible_claimable"]), str(p["eligible_locked"]),
        str(p["taps_needed_next"]), str(p["taps_needed_all"]),
        str(p["free_unclaimed"]), str(p["premium_unclaimed"]),
    ])


class PawPassPlannerTests(unittest.TestCase):
    def test_labels_modes_and_date_window(self):
        self.assertEqual(P.normalize_mode("pets"), "pets")
        self.assertEqual(P.normalize_mode("taps"), "taps")
        self.assertEqual(P.normalize_mode("bad"), "pets")
        self.assertEqual(P.season_label("2612"), "2612 期")
        self.assertEqual(P.season_label(""), "未知赛季")
        self.assertEqual(P.track_label(True, True), "免费+高级")
        self.assertEqual(P.track_label(True, False), "免费")
        self.assertEqual(P.track_label(False, True), "高级")
        self.assertEqual(P.track_label(False, False), "未解锁")

        self.assertEqual(
            P.parse_season_window("2026-12-01", "2026-12-31", datetime(2026, 11, 30, 23, 59)),
            (False, False),
        )
        self.assertEqual(
            P.parse_season_window("2026-12-01", "2026-12-31", datetime(2026, 12, 31, 23, 59)),
            (True, False),
        )
        self.assertEqual(
            P.parse_season_window("2026-12-01", "2026-12-31", datetime(2027, 1, 1, 0, 0)),
            (True, True),
        )
        self.assertEqual(
            P.format_reward_log("2612", 5, False, "Cool Hat", claimed=5, total=30),
            "PawPass 2612 期：已领取免费第 5 档（Cool Hat）（5/30）",
        )
        self.assertEqual(
            P.format_reward_log("2612", 12, True, "2x Snowball", claimed=42, total=60),
            "PawPass 2612 期：已领取高级第 12 档（2x Snowball）（42/60）",
        )

    def test_parse_passes_valid_and_malformed_lines(self):
        p1 = _make_pass(season="2611", is_past=True, is_active=False, taps=150000,
                        eligible_claimed=30, eligible_locked=0, taps_needed_next=0,
                        taps_needed_all=0, free_unclaimed=0)
        p2 = _make_pass(season="2612", has_premium=True, taps=25000, eligible_total=60,
                        eligible_claimed=10, eligible_claimable=0, eligible_locked=50,
                        taps_needed_next=5000, taps_needed_all=125000,
                        free_unclaimed=25, premium_unclaimed=25)
        raw = "\n".join([
            _encode_pass_row(p1),
            "bad\tline",
            "2613\t2027-01-01\t2027-01-31\t1\t0\t1\t0\t0\t0\t-5\t150000\t5000\t30\t30\t0\t0\t30\t5000\t150000\t30\t0",
            _encode_pass_row(p2),
        ]).encode("utf-8")
        parsed = P.parse_passes(raw)
        self.assertEqual([p["season"] for p in parsed], ["2611", "2612"])
        self.assertEqual(parsed[0]["eligible_unclaimed"], 0)
        self.assertEqual(parsed[1]["eligible_unclaimed"], 50)
        self.assertTrue(parsed[1]["has_free"] and parsed[1]["has_premium"])
        self.assertEqual(P.parse_passes(b""), [])

    def test_plan_pawpass_all_states(self):
        self.assertEqual(P.plan_pawpass([])["action"], "no_passes")

        # Claimable takes priority over locked.
        claimable = _make_pass(season="2612", taps=10000, eligible_claimable=2,
                               eligible_locked=28, taps_needed_next=5000,
                               taps_needed_all=140000, free_unclaimed=30)
        plan = P.plan_pawpass([claimable])
        self.assertEqual(plan["action"], "claim")
        self.assertEqual(plan["claim_pass"]["season"], "2612")
        self.assertEqual(plan["total_claimable"], 2)
        self.assertEqual(plan["total_locked"], 28)

        # Need taps on active joined pass.
        locked = _make_pass(season="2612", taps=20000, eligible_claimed=4,
                            eligible_claimable=0, eligible_locked=26,
                            taps_needed_next=5000, taps_needed_all=130000,
                            free_unclaimed=26)
        plan = P.plan_pawpass([locked])
        self.assertEqual(plan["action"], "need_taps")
        self.assertEqual(plan["tap_pass"]["season"], "2612")
        self.assertEqual(plan["taps_needed_next"], 5000)
        self.assertEqual(plan["taps_needed_all"], 130000)

        # Locked pass exists, but ActivePass is not yet assigned to it -> tap_pass is None.
        inactive_locked = _make_pass(season="2611", is_past=True, is_active=False,
                                     taps=10000, eligible_locked=28, free_unclaimed=28)
        plan = P.plan_pawpass([inactive_locked])
        self.assertEqual(plan["action"], "need_taps")
        self.assertIsNone(plan["tap_pass"])

        # Unclaimed > 0 but neither claimable nor locked -> wait_inventory.
        unsynced = _make_pass(season="2612", taps=150000, eligible_claimed=29,
                              eligible_claimable=0, eligible_locked=0,
                              taps_needed_next=0, taps_needed_all=0, free_unclaimed=1)
        self.assertEqual(P.plan_pawpass([unsynced])["action"], "wait_inventory")

        # Unjoined current season with no joined unclaimed -> wait_join.
        done_past = _make_pass(season="2611", is_past=True, is_active=False, taps=150000,
                               eligible_claimed=30, eligible_locked=0, taps_needed_next=0,
                               taps_needed_all=0, free_unclaimed=0)
        unjoined_now = _make_pass(season="2612", has_free=False, has_premium=False,
                                  is_active=True, eligible_total=0, eligible_locked=0,
                                  taps_needed_next=0, taps_needed_all=0, free_unclaimed=0)
        plan = P.plan_pawpass([done_past, unjoined_now])
        self.assertEqual(plan["action"], "wait_join")
        self.assertEqual(plan["unjoined_current"]["season"], "2612")

        # All joined claimed, future pass exists -> wait_next with next_pass.
        done_now = _make_pass(season="2612", is_active=False, can_be_active=False,
                              taps=150000, eligible_claimed=30, eligible_locked=0,
                              taps_needed_next=0, taps_needed_all=0, free_unclaimed=0)
        future = _make_pass(season="2701", start="2027-01-01", end="2027-01-31",
                            has_started=False, has_free=False, is_active=False,
                            can_be_active=False, eligible_total=0, eligible_locked=0,
                            taps_needed_next=0, taps_needed_all=0, free_unclaimed=0)
        plan = P.plan_pawpass([done_now, future])
        self.assertEqual(plan["action"], "wait_next")
        self.assertEqual(plan["next_pass"]["season"], "2701")
        self.assertEqual(plan["latest_pass"]["season"], "2612")


class ManagedPawPassTests(unittest.TestCase):
    def _make_reader(self, passes_bytes: bytes = b"", *, active=1, shutdown=0,
                     claim_req=0, refresh_req=0, serial=2, state=P.IDLE, ready=1,
                     watcher=1, handled_claim=0, handled_refresh=0, claimed_count=0,
                     last_ms=0, last_prem=0, last_id=0, last_qty=0, claim_seq=0,
                     last_season="", last_reward="", message=""):
        _, proc, _, _ = TM.ManagedSnapshotTests().reader()
        proc.identity = Mock(return_value=(4321, 999))
        reader = P.ManagedPawPass(proc, Mock())
        base = proc.alloc(128)
        static = proc.alloc(40)

        arr = proc.alloc(0x20 + max(1, len(passes_bytes)))
        proc.write(arr + 0x18, struct.pack("<Q", len(passes_bytes)))
        if passes_bytes:
            proc.write(arr + 0x20, passes_bytes)

        def make_str(text: str) -> int:
            if not text:
                return 0
            enc = text.encode("utf-16-le")
            addr = proc.alloc(20 + len(enc))
            proc.write(addr + 16, struct.pack("<i", len(text)))
            proc.write(addr + 20, enc)
            return addr

        s_ptr = make_str(last_season)
        r_ptr = make_str(last_reward)
        m_ptr = make_str(message)

        int_fields = (
            "Active", "ShutdownRequested", "ClaimRequestSeq", "RefreshRequestSeq",
            "Serial", "State", "Ready", "WatcherRunning", "HandledClaimSeq",
            "HandledRefreshSeq", "ClaimedCount", "LastClaimedMilestone",
            "LastClaimedPremium", "LastClaimedRewardId", "LastClaimedQuantity",
            "ClaimSeq",
        )
        reader.handles = {
            "Instance": {"static_data": static, "offset": 0},
            "PassesUtf8": {"static_data": static, "offset": 8},
            "LastClaimedSeason": {"static_data": static, "offset": 16},
            "LastClaimedReward": {"static_data": static, "offset": 24},
            "Message": {"static_data": static, "offset": 32},
            "Sync": {"member": 7001},
        }
        for idx, name in enumerate(int_fields):
            reader.handles[name] = {"offset": 16 + idx * 4}

        proc.write(static, struct.pack("<5Q", base, arr, s_ptr, r_ptr, m_ptr))
        proc.write(base + 16, struct.pack(
            "<16i",
            active, shutdown, claim_req, refresh_req, serial, state, ready,
            watcher, handled_claim, handled_refresh, claimed_count,
            last_ms, last_prem, last_id, last_qty, claim_seq,
        ))
        return reader, proc, base, static, arr

    def test_companion_path_and_missing_dll_error(self):
        expected = Path(P.__file__).parent / "managed" / "BongoPawPass.dll"
        self.assertEqual(P.ManagedPawPass.assembly_path(), expected)
        with patch.object(sys, "_MEIPASS", "bundle", create=True):
            self.assertEqual(P.ManagedPawPass.assembly_path(),
                             Path("bundle/managed/BongoPawPass.dll"))
        reader = P.ManagedPawPass(Mock(), Mock())
        self.assertEqual(
            reader.configure(enabled=False),
            {"loaded": False, "watcher_running": False, "needs_sync": False},
        )
        self.assertFalse(reader.shutdown())
        with patch.object(P.ManagedPawPass, "assembly_path",
                          return_value=Path("__nonexistent__/BongoPawPass.dll")):
            with self.assertRaisesRegex(RuntimeError, "pawpass module is missing"):
                reader.load()

    def test_configure_requests_and_snapshot_seqlock(self):
        row = _encode_pass_row(_make_pass(season="2612", taps=5000, eligible_claimable=1,
                                          eligible_locked=29, free_unclaimed=30)).encode("utf-8")
        reader, proc, base, _, arr = self._make_reader(
            row, active=0, watcher=0, claim_req=0x7FFFFFF0, refresh_req=2,
            state=P.CLAIMED, claimed_count=3, last_ms=3, last_prem=1,
            last_id=555, last_qty=2, claim_seq=3,
            last_season="2612", last_reward="2x Snowball", message="claimed")

        res = reader.configure(enabled=True)
        self.assertTrue(res["loaded"] and res["needs_sync"] and not res["watcher_running"])
        self.assertEqual(reader.request_claim(), 1)  # wraps safely at 0x7FFFFFF0
        self.assertEqual(reader.request_refresh(), 3)

        snap = reader.snapshot()
        self.assertTrue(snap["active"] and snap["ready"])
        self.assertEqual(snap["state"], P.CLAIMED)
        self.assertEqual(snap["claimed_count"], 3)
        self.assertEqual(snap["last_claimed_season"], "2612")
        self.assertEqual(snap["last_claimed_milestone"], 3)
        self.assertTrue(snap["last_claimed_premium"])
        self.assertEqual(snap["last_claimed_reward"], "2x Snowball")
        self.assertEqual(len(snap["passes"]), 1)
        self.assertEqual(snap["passes"][0]["taps"], 5000)

        self.assertTrue(reader.shutdown())
        act, shut = struct.unpack("<2i", proc.read(base + 16, 8))
        self.assertEqual((act, shut), (0, 1))

        # Odd serial raises OSError.
        odd, _, _, _, _ = self._make_reader(row, serial=3)
        with self.assertRaises(OSError):
            odd.snapshot()

        # Tearing serial raises OSError.
        tear, tproc, tbase, _, _ = self._make_reader(row, serial=4)
        orig_read = tproc.read
        hits = 0

        def tearing(address, size):
            nonlocal hits
            if address == tbase + tear.handles["Serial"]["offset"]:
                hits += 1
                if hits > 1:
                    return struct.pack("<i", 6)
            return orig_read(address, size)

        tproc.read = tearing
        with self.assertRaises(OSError):
            tear.snapshot()

        # Oversized passes buffer raises RuntimeError.
        proc.write(arr + 0x18, struct.pack("<Q", P.MAX_PASSES_BYTES + 1))
        with self.assertRaises(RuntimeError):
            reader.snapshot()


class BridgePawPassTests(unittest.TestCase):
    def test_bridge_pawpass_helpers_and_close_shutdown(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge.mono = Mock()
        bridge._pawpass = Mock()
        bridge._pawpass.handles = {"Instance": {"offset": 0}}
        bridge._pawpass.configure.return_value = {"loaded": True, "needs_sync": False}
        bridge._pawpass.snapshot.return_value = {"active": True, "passes": []}
        bridge._pawpass.request_sync.return_value = (7777, 8888)
        bridge._pawpass.request_claim.return_value = 4
        bridge._pawpass.request_refresh.return_value = 9

        self.assertTrue(bridge.pawpass_loaded())
        self.assertEqual(bridge.configure_pawpass(enabled=True), {"loaded": True, "needs_sync": False})
        self.assertEqual(bridge.pawpass_state(), {"active": True, "passes": []})
        self.assertEqual(bridge.request_pawpass_claim(), 4)
        self.assertEqual(bridge.request_pawpass_refresh(), 9)
        self.assertFalse(bridge.arm_pawpass_sync())

        bridge._shop_installed = True
        bridge._marker = bridge.proc.alloc(TE.E.M_SIZE)
        bridge.proc.write(bridge._marker, bytes(TE.E.M_SIZE))
        self.assertTrue(bridge.arm_pawpass_sync())

        receiver = bridge._pawpass
        bridge.close()
        receiver.shutdown.assert_called_once_with()
        self.assertIsNone(bridge._pawpass)
        self.assertFalse(bridge.pawpass_loaded())

    def test_bridge_passive_pawpass_summary_reads_keys_and_unclaimed(self):
        b, index, _, _ = TE.inventory_bridge()
        # Add FreeKey=1619 (qty 1), free ClaimTokens 1621 (qty 0 - claimed), 1622 (qty 1 - unclaimed),
        # PremiumKey=1620 (qty 0), prem ClaimTokens 1651 (qty 1), 1652 (qty 1).
        items_spec = ((98, (2,)), (90, (1,)), (1619, (1,)), (1622, (1,)), (1651, (1,)), (1652, (1,)))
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

        def make_str(text: str) -> int:
            raw = text.encode("utf-16-le")
            addr = b.proc.alloc(0x14 + len(raw))
            b.proc.write(addr + 0x10, struct.pack("<i", len(text)))
            b.proc.write(addr + 0x14, raw)
            return addr

        def make_item(item_id: int) -> int:
            obj = b.proc.alloc(24)
            b.proc.write(obj + 16, struct.pack("<i", item_id))
            return obj

        def make_ms_list(token_ids) -> int:
            ms_objs = []
            for tid in token_ids:
                ms = b.proc.alloc(24)
                b.proc.write(ms + 16, struct.pack("<Q", make_item(tid)))
                ms_objs.append(ms)
            arr = b.proc.alloc(0x20 + len(ms_objs) * 8)
            b.proc.write(arr + 0x18, struct.pack("<Q", len(ms_objs)))
            b.proc.write(arr + 0x20, struct.pack(f"<{len(ms_objs)}Q", *ms_objs))
            lst = b.proc.alloc(32)
            b.proc.write(lst + 16, struct.pack("<Qii", arr, len(ms_objs), 1))
            return lst

        pass_obj = b.proc.alloc(128)
        b.proc.write(pass_obj + 16, struct.pack(
            "<QQQi4xQQQQQQ",
            make_str("2612"), make_str("2026-12-01"), make_str("2026-12-31"),
            5000,
            make_item(992), make_item(1619), make_item(1620), make_item(1700),
            make_ms_list((1621, 1622)), make_ms_list((1651, 1652)),
        ))
        passes_arr = b.proc.alloc(0x28)
        b.proc.write(passes_arr + 0x18, struct.pack("<QQ", 1, pass_obj))
        passes_list = b.proc.alloc(32)
        b.proc.write(passes_list + 16, struct.pack("<Qii", passes_arr, 1, 1))

        mgr = b.proc.alloc(48)
        b.proc.write(mgr + 16, struct.pack("<B7xQQ", 1, passes_list, pass_obj))
        mgr_static = b.proc.alloc(8)
        b.proc.write(mgr_static, struct.pack("<Q", mgr))

        def fields(**offsets):
            return {k: {"member": 1, "offset": v} for k, v in offsets.items()}

        b._h["pawpass_passive"] = {
            "instance": {"member": 1, "static_data": mgr_static, "offset": 0},
            **fields(
                init=16, passes=24, active=32,
                code=16, start=24, end=32, tpm=40,
                pass_token=48, free_key=56, prem_key=64, unlock=72,
                free_ms=80, prem_ms=88,
                claim_token=16, item_id=16,
            ),
        }
        b._h["pawpass_list"] = fields(items=16, size=24, version=28)
        b._h["pawpass_ms_list"] = fields(items=16, size=24, version=28)

        summary = b.pawpass_passive_summary()
        self.assertEqual(len(summary), 1)
        row = summary[0]
        self.assertEqual(row["season"], "2612")
        self.assertTrue(row["has_free"] and not row["has_premium"])
        self.assertTrue(row["is_active"])
        self.assertEqual(row["total_milestones"], 2)
        self.assertEqual(row["eligible_total"], 2)
        self.assertEqual(row["eligible_claimed"], 1)
        self.assertEqual(row["free_unclaimed"], 1)
        self.assertEqual(row["premium_unclaimed"], 0)
        self.assertIsNone(row["taps"])


class WorkerPawPassTests(unittest.TestCase):
    setUp = TW.WorkerTests.setUp
    events = TW.WorkerTests.events

    def _wire_pawpass(self, snap_ref, *, loaded=True):
        state = {"loaded": loaded, "watcher": bool(snap_ref.get("watcher_running", False)),
                 "claim_seq": 0, "refresh_seq": 0}

        def fake_configure(*, enabled):
            if enabled:
                state["loaded"] = True
            return {
                "loaded": state["loaded"],
                "watcher_running": state["watcher"],
                "needs_sync": bool(enabled and not state["watcher"]),
            }

        def fake_claim():
            state["claim_seq"] += 1
            return state["claim_seq"]

        def fake_refresh():
            state["refresh_seq"] += 1
            return state["refresh_seq"]

        self.bridge.pawpass_loaded = lambda: state["loaded"]
        self.bridge.configure_pawpass = Mock(side_effect=fake_configure)
        self.bridge.arm_pawpass_sync = Mock(return_value=True)
        self.bridge.request_pawpass_claim = Mock(side_effect=fake_claim)
        self.bridge.request_pawpass_refresh = Mock(side_effect=fake_refresh)
        self.bridge.pawpass_state = Mock(side_effect=lambda: dict(snap_ref))
        return state

    def test_passive_summary_runs_while_off_without_loading_dll(self):
        self.worker.set_opt(taps=False, open=False)
        self.bridge.pawpass_loaded = Mock(return_value=False)
        self.bridge.pawpass_passive_summary = Mock(return_value=[
            _make_pass(season="2612", taps=None, eligible_claimed=30, eligible_locked=0,
                       taps_needed_next=0, taps_needed_all=0, free_unclaimed=0),
        ])
        self.bridge.configure_pawpass = Mock()
        self.bridge.arm_pawpass_sync = Mock()

        self.worker._tick()
        self.bridge.pawpass_passive_summary.assert_called_once()
        self.bridge.configure_pawpass.assert_not_called()
        self.bridge.arm_pawpass_sync.assert_not_called()
        self.assertEqual(self.pipe.amounts, [])
        evts = [e for e in self.events() if e["kind"] == "pawpass"]
        self.assertEqual(len(evts), 1)
        self.assertFalse(evts[0]["active"])
        self.assertTrue(evts[0]["live"])
        self.assertEqual(evts[0]["action"], "wait_next")

    def test_pets_mode_tops_up_shortfall_refreshes_claims_and_waits_for_next_season(self):
        self.worker.set_opt(taps=False, open=False)
        self.bridge.snapshot["pets"] = 1
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "last_claimed_season": "",
            "last_claimed_milestone": 0,
            "last_claimed_premium": False,
            "last_claimed_reward": "",
            "claim_seq": 0,
            "message": "",
            "passes": [_make_pass(season="2612", taps=10000, eligible_claimed=2,
                                  eligible_claimable=0, eligible_locked=1,
                                  total_milestones=3, total_taps=15000,
                                  eligible_total=3, taps_needed_next=5000,
                                  taps_needed_all=5000, free_unclaimed=1)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_PETS)

        # Tick 1: sees 5,000 tap deficit and queues pawpass Pets top-up.
        self.worker._tick()
        self.assertIsNotNone(self.worker._pets_request)
        self.assertEqual(self.worker._pets_request["source"], "pawpass")
        self.assertEqual(self.worker._pets_request["amount"], 5000)

        # Complete Pets quiet window and confirm +5,000 Pets.
        self.worker._pets_request["quiet_since"] = -10.0
        self.worker._tick()
        self.assertEqual(self.pipe.amounts, [5000])
        self.bridge.snapshot["balance"] += 5000
        self.worker._tick()
        self.assertIsNone(self.worker._pets_request)
        self.bridge.request_pawpass_refresh.assert_called_once()
        self.assertIsNotNone(self.worker._pawpass_refresh_req)

        # Post-topup refresh arrives with taps=15,000 and 1 claimable reward -> dispatches ClaimOne!
        snap["handled_refresh_seq"] = 1
        snap["passes"] = [_make_pass(season="2612", taps=15000, eligible_claimed=2,
                                     eligible_claimable=1, eligible_locked=0,
                                     total_milestones=3, total_taps=15000,
                                     eligible_total=3, taps_needed_next=0,
                                     taps_needed_all=0, free_unclaimed=1)]
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertIsNone(self.worker._pawpass_refresh_req)
        self.bridge.request_pawpass_claim.assert_called_once()

        # Claim completes -> logs reward, enters wait_next for next season!
        snap["handled_claim_seq"] = 1
        snap["state"] = P.CLAIMED
        snap["claimed_count"] = 1
        snap["last_claimed_season"] = "2612"
        snap["last_claimed_milestone"] = 3
        snap["last_claimed_reward"] = "Party Hat"
        snap["passes"] = [_make_pass(season="2612", taps=15000, is_active=False,
                                     can_be_active=False, eligible_claimed=3,
                                     eligible_claimable=0, eligible_locked=0,
                                     total_milestones=3, total_taps=15000,
                                     eligible_total=3, taps_needed_next=0,
                                     taps_needed_all=0, free_unclaimed=0)]
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        evts = self.events()
        self.assertTrue(any(e["kind"] == "log" and "Party Hat" in e["text"] for e in evts))
        self.assertTrue(any(e["kind"] == "log" and "等待下一期" in e["text"] for e in evts))
        pp_evts = [e for e in evts if e["kind"] == "pawpass"]
        self.assertEqual(pp_evts[-1]["action"], "wait_next")
        self.assertEqual(pp_evts[-1]["claimed_session"], 1)

        # Next season arrives -> wakes up automatically!
        snap["passes"].append(_make_pass(
            season="2701", start="2027-01-01", end="2027-01-31", taps=5000,
            total_milestones=1, total_taps=5000, eligible_total=1,
            eligible_claimed=0, eligible_claimable=1, eligible_locked=0,
            taps_needed_next=0, taps_needed_all=0, free_unclaimed=1))
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._pawpass_claim_cooldown_until = 0.0
        self.worker._tick()
        self.assertEqual(self.bridge.request_pawpass_claim.call_count, 2)

    def test_pets_stall_guard_blocks_repeat_topups_if_taps_do_not_move(self):
        self.worker.set_opt(taps=False, open=False)
        self.bridge.snapshot["pets"] = 1
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "passes": [_make_pass(season="2612", taps=0, eligible_locked=1,
                                  taps_needed_next=5000, taps_needed_all=5000, free_unclaimed=1)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_PETS)

        self.worker._tick()
        self.worker._pets_request["quiet_since"] = -10.0
        self.worker._tick()
        self.bridge.snapshot["balance"] += 5000
        self.worker._tick()

        # Refresh arrives, but taps are STILL 0!
        snap["handled_refresh_seq"] = 1
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(self.worker._pawpass_pets_blocked)
        self.assertIsNone(self.worker._pets_request)
        # Subsequent tick must NOT send another Pets top-up!
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [5000])

    def test_taps_mode_engages_auto_tap_respects_manual_off_and_restores_when_done(self):
        self.worker.set_opt(taps=False, open=False)
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "passes": [_make_pass(season="2612", taps=0, eligible_locked=2,
                                  total_milestones=2, total_taps=10000, eligible_total=2,
                                  taps_needed_next=5000, taps_needed_all=10000, free_unclaimed=2)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_TAPS)

        # Engages auto-tap automatically since it was OFF.
        self.worker._tick()
        self.assertTrue(self.worker.opts["taps"])
        self.assertTrue(self.worker._pawpass_forced_taps)
        evts = self.events()
        self.assertTrue(any(e["kind"] == "opts" and e.get("taps") is True for e in evts))

        # Mid-way: 1 milestone unlocks while 1 is still locked -> claims WITHOUT turning off auto-tap!
        snap["passes"] = [_make_pass(season="2612", taps=5000, eligible_claimable=1,
                                     eligible_locked=1, total_milestones=2, total_taps=10000,
                                     eligible_total=2, taps_needed_next=5000,
                                     taps_needed_all=5000, free_unclaimed=2)]
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(self.worker.opts["taps"])
        self.assertTrue(self.worker._pawpass_forced_taps)
        self.bridge.request_pawpass_claim.assert_called_once()

        # All milestones unlocked by taps (total_locked == 0) -> auto-tap is restored to OFF!
        snap["handled_claim_seq"] = 1
        snap["state"] = P.CLAIMED
        snap["claimed_count"] = 1
        snap["passes"] = [_make_pass(season="2612", taps=10000, eligible_claimed=1,
                                     eligible_claimable=1, eligible_locked=0,
                                     total_milestones=2, total_taps=10000, eligible_total=2,
                                     taps_needed_next=0, taps_needed_all=0, free_unclaimed=1)]
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertFalse(self.worker.opts["taps"])
        self.assertFalse(self.worker._pawpass_forced_taps)
        evts2 = self.events()
        self.assertTrue(any(e["kind"] == "opts" and e.get("taps") is False for e in evts2))

    def test_taps_mode_respects_user_manual_taps_disable_and_preserves_preexisting_taps(self):
        # Case 1: user already had taps ON -> PawPass must NOT turn it off when done.
        self.worker.set_opt(taps=True, open=False)
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "passes": [_make_pass(season="2612", taps=0, eligible_locked=1,
                                  taps_needed_next=5000, taps_needed_all=5000, free_unclaimed=1)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_TAPS)
        self.worker._tick()
        self.assertFalse(self.worker._pawpass_forced_taps)
        snap["passes"] = [_make_pass(season="2612", taps=5000, eligible_claimed=1,
                                     eligible_locked=0, taps_needed_next=0,
                                     taps_needed_all=0, free_unclaimed=0)]
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(self.worker.opts["taps"])

        # Case 2: user manually turns OFF taps while forced -> does not fight user.
        self.worker.set_pawpass(enabled=False)
        self.worker.set_opt(taps=False)
        snap["passes"] = [_make_pass(season="2612", taps=0, eligible_locked=1,
                                     taps_needed_next=5000, taps_needed_all=5000, free_unclaimed=1)]
        self.worker.set_pawpass(enabled=True, mode=P.MODE_TAPS)
        self.worker._tick()
        self.assertTrue(self.worker.opts["taps"] and self.worker._pawpass_forced_taps)
        self.worker.set_opt(taps=False)
        self.assertFalse(self.worker._pawpass_forced_taps)
        self.assertTrue(self.worker._pawpass_taps_user_paused)
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertFalse(self.worker.opts["taps"])

    def test_sync_dispatch_disconnect_and_session_counter_across_reconnect(self):
        self.worker.set_opt(taps=False, open=False)
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": False,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 5,
            "passes": [_make_pass(season="2612", taps=5000, eligible_claimed=1,
                                  eligible_locked=0, taps_needed_next=0,
                                  taps_needed_all=0, free_unclaimed=0)],
        }
        state = self._wire_pawpass(snap, loaded=False)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_TAPS)
        self.worker._tick()
        self.bridge.arm_pawpass_sync.assert_called_once()
        self.assertEqual(self.pipe.amounts, [1])

        # Complete Sync dispatch -> watcher running.
        state["watcher"] = True
        snap["watcher_running"] = True
        self.bridge.open_stats = {"clicked": 1, "active": 0, "exception": 0}
        self.worker._tick()
        self.assertIsNone(self.worker._pawpass_sync_req)

        # Simulate claiming 2 more before disconnect, then 1 more after reconnect to same process.
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        snap["claimed_count"] = 7
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertEqual(self.worker._pawpass_claimed_session, 2)

        # Disconnect releases forced taps & marks dirty for reconnect.
        self.worker._pawpass_forced_taps = True
        self.worker.opts["taps"] = True
        self.worker._close_session()
        self.assertTrue(self.worker._pawpass_dirty)
        self.assertFalse(self.worker.opts["taps"])
        self.assertFalse(self.worker._pawpass_forced_taps)

        # Reconnect to same process -> 1 more claim increments session total from 2 -> 3.
        snap["claimed_count"] = 8
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._poll_pawpass({"balance": 0, "spent": 0, "shops": []})
        self.assertEqual(self.worker._pawpass_claimed_session, 3)

    def test_serialization_with_exchange_loop(self):
        self.worker.set_opt(taps=False, open=False, exchange=True)
        self.worker._pawpass_claim_req = {"seq": 1, "sent_at": 100.0}
        self.bridge.exchange_state = Mock()
        self.assertFalse(self.worker._exchange_loop({"shops": [], "balance": 0, "spent": 0}))
        self.bridge.exchange_state.assert_not_called()

    def test_pets_limit_unknown_and_mode_switch_cancellation(self):
        self.worker.set_opt(taps=False, open=False)
        self.bridge.snapshot["pets"] = 1
        self.bridge.snapshot["gained"] = TW.G.PETS_LIMIT - 1000
        self.bridge.snapshot["balance"] = TW.G.PETS_LIMIT - 1100
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "passes": [_make_pass(season="2612", taps=0, eligible_locked=1,
                                  taps_needed_next=5000, taps_needed_all=5000, free_unclaimed=1)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_PETS)

        # Near PETS_LIMIT (< needed_next) -> fails closed and suggests 联动自动点击.
        self.worker._tick()
        self.assertTrue(self.worker._pawpass_pets_blocked)
        self.assertIsNone(self.worker._pets_request)
        self.assertTrue(any(
            e["kind"] == "log" and "接近上限" in e["text"] and "联动自动点击" in e["text"]
            for e in self.events()
        ))

        # Switching to MODE_TAPS clears block and engages auto-tap (sends a tap).
        self.worker.set_pawpass(mode=P.MODE_TAPS)
        self.assertFalse(self.worker._pawpass_pets_blocked)
        self.worker._tick()
        self.assertTrue(self.worker.opts["taps"] and self.worker._pawpass_forced_taps)
        self.assertEqual(self.pipe.amounts, [1])
        self.pipe.amounts.clear()

        # Switching back to MODE_PETS releases forced taps immediately.
        self.bridge.snapshot["gained"] = 5100
        self.bridge.snapshot["balance"] = 5000
        self.worker.set_pawpass(mode=P.MODE_PETS)
        self.assertFalse(self.worker.opts["taps"])
        self.assertFalse(self.worker._pawpass_forced_taps)

        # Queued Pets top-up is cancelled if PawPass is turned off before submit.
        self.worker._tick()
        self.assertIsNotNone(self.worker._pets_request)
        self.worker.set_pawpass(enabled=False)
        self.worker._tick()
        self.assertIsNone(self.worker._pets_request)
        self.assertEqual(self.pipe.amounts, [])

    def test_claim_blocked_failed_and_unknown_backoff(self):
        self.worker.set_opt(taps=False, open=False)
        snap = {
            "identity": (100, 900),
            "active": True,
            "shutdown_requested": False,
            "state": P.IDLE,
            "ready": True,
            "watcher_running": True,
            "handled_claim_seq": 0,
            "handled_refresh_seq": 0,
            "claimed_count": 0,
            "message": "",
            "passes": [_make_pass(season="2612", taps=5000, eligible_claimable=1,
                                  eligible_locked=0, total_milestones=1, total_taps=5000,
                                  eligible_total=1, taps_needed_next=0,
                                  taps_needed_all=0, free_unclaimed=1)],
        }
        self._wire_pawpass(snap, loaded=True)
        self.worker.set_pawpass(enabled=True, mode=P.MODE_PETS)

        self.worker._tick()
        self.assertEqual(self.bridge.request_pawpass_claim.call_count, 1)

        # Blocked by user_claiming -> logs friendly message and backs off.
        snap["handled_claim_seq"] = 1
        snap["state"] = P.BLOCKED
        snap["message"] = "user_claiming"
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(any(e["kind"] == "log" and "手动领取" in e["text"] for e in self.events()))
        self.assertEqual(self.bridge.request_pawpass_claim.call_count, 1)

        # Retry after cooldown -> FAILED backs off cleanly.
        self.worker._pawpass_claim_cooldown_until = 0.0
        self.worker._pawpass_last_poll = -float("inf")
        snap["state"] = P.IDLE
        self.worker._tick()
        self.assertEqual(self.bridge.request_pawpass_claim.call_count, 2)
        snap["handled_claim_seq"] = 2
        snap["state"] = P.FAILED
        snap["message"] = "claim_failed"
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(any(e["kind"] == "log" and "未成功" in e["text"] for e in self.events()))

        # Retry -> UNKNOWN timeout logs verification warning.
        self.worker._pawpass_claim_cooldown_until = 0.0
        self.worker._pawpass_last_poll = -float("inf")
        snap["state"] = P.IDLE
        self.worker._tick()
        self.assertEqual(self.bridge.request_pawpass_claim.call_count, 3)
        snap["handled_claim_seq"] = 3
        snap["state"] = P.UNKNOWN
        snap["message"] = "claim_timeout"
        self.worker._pawpass_last_poll = -float("inf")
        self.worker._tick()
        self.assertTrue(any(e["kind"] == "log" and "响应超时" in e["text"] for e in self.events()))


class GuiPawPassCardTests(unittest.TestCase):
    def test_real_tk_pawpass_card_toggle_modes_and_live_updates(self):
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

            # Starts collapsed with compact bar.
            self.assertFalse(app._pawpass_settings_packed)
            self.assertTrue(app._pawpass_compact_packed)
            self.assertEqual(app.pawpass_compact_badge.cget("text"), "未连接游戏")

            # Passive update populates compact bar even while switch stays OFF.
            app._handle({"kind": "status", "attached": True})
            app._handle({
                "kind": "pawpass",
                "active": False,
                "mode": P.MODE_PETS,
                "watcher_running": False,
                "ready": True,
                "live": True,
                "claiming": False,
                "claimed_session": 0,
                "action": "wait_next",
                "status_text": "",
                "status_level": "muted",
                "error": "",
                "passes": [_make_pass(season="2612", taps=None, eligible_claimed=30,
                                      eligible_locked=0, taps_needed_next=0,
                                      taps_needed_all=0, free_unclaimed=0)],
            })
            root.update_idletasks()
            self.assertIn("2612 期", app.pawpass_compact_title.cget("text"))
            self.assertIn("已全部领完", app.pawpass_compact_badge.cget("text"))

            # Toggle ON hides compact bar and expands settings with Pets mode selected.
            app.var_pawpass.set(True)
            app._on_pawpass_toggle()
            root.update_idletasks()
            self.assertTrue(app._pawpass_settings_packed)
            self.assertFalse(app._pawpass_compact_packed)
            app.worker.set_pawpass.assert_called_with(enabled=True, mode=P.MODE_PETS)

            # Switch click-supplement mode to 联动自动点击.
            app._select_pawpass_mode(P.MODE_TAPS)
            self.assertEqual(app._pawpass_mode, P.MODE_TAPS)
            app.worker.set_pawpass.assert_called_with(mode=P.MODE_TAPS)

            # Live active event displays tap progress, count, and inline status.
            app._handle({
                "kind": "pawpass",
                "active": True,
                "mode": P.MODE_TAPS,
                "watcher_running": True,
                "ready": True,
                "live": True,
                "claiming": False,
                "claimed_session": 5,
                "action": "need_taps",
                "status_text": "已联动自动点击补点中 · 距下一档还差 2,500 次（总差 122,500 次）",
                "status_level": "accent",
                "error": "",
                "passes": [_make_pass(season="2612", taps=27500, eligible_claimed=5,
                                      eligible_locked=25, taps_needed_next=2500,
                                      taps_needed_all=122500, free_unclaimed=25)],
            })
            root.update_idletasks()
            self.assertIn("27,500 / 150,000", app.pawpass_progress_lbl.cget("text"))
            self.assertEqual(app.pawpass_count_lbl.cget("text"), "已领 5/30")
            self.assertIn("本次已领 5 档", app.pawpass_status_lbl.cget("text"))

            # Turning OFF collapses settings and restores compact bar.
            app.var_pawpass.set(False)
            app._on_pawpass_toggle()
            root.update_idletasks()
            self.assertFalse(app._pawpass_settings_packed)
            self.assertTrue(app._pawpass_compact_packed)

            # Disconnect resets status cleanly.
            app._handle({"kind": "status", "attached": False})
            root.update_idletasks()
            self.assertEqual(app.pawpass_compact_badge.cget("text"), "未连接游戏")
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
