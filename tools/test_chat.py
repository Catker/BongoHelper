"""Tests for room chat listener bridge, persistence/export, worker polling, and GUI chat tab."""
from pathlib import Path
import queue
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import bongo_chat as C
import test_engine as TE
import test_matchmaking as TM
import test_worker as TW

G = TW.G


class ChatCodecAndFormatTests(unittest.TestCase):
    def test_unescape_and_parse_feed_handles_special_chars_and_skips_malformed(self):
        self.assertEqual(C.unescape_field(r"a\tb\nc\rd\\e\\n\x"), "a\tb\nc\rd\\e\\n\\x")
        raw = "\n".join([
            "2\t1\t1766370002500\t109775241000012345\t76561198000000001\t0\tCat\\tRoom\tAlice\\nOne\t你好\\\\世界\\n加油\\t!",
            "1\t2\t1766370001000\t109775241000012345\t0\t0\tCat\\tRoom\t\tattached",
            "bad\tline",
            "3\t99\t1766370003000\t1\t2\t0\tR\tU\tinvalid_kind",
            "4\t1\t1766370004000\t109775241000012345\t76561198000000002\t1\tCat\\tRoom\tMe\t喵~",
            "5\t4\t1766370005000\t109775241000012345\t76561198000000003\t0\tCat\\tRoom\tBob\t",
            "6\t5\t1766370006000\t109775241000012345\t76561198000000003\t0\tCat\\tRoom\tBob\tdisconnected",
            "7\t6\t1766370007000\t109775241000012345\t0\t0\t喵喵窝\t\t",
            "8\t7\t1766370008000\t109775241000012345\t76561198000000004\t0\t喵喵窝\t新猫猫\t",
        ]).encode("utf-8")
        entries = C.parse_feed(raw)
        self.assertEqual([e["seq"] for e in entries], [1, 2, 4, 5, 6, 7, 8])
        self.assertEqual(entries[0]["kind"], C.KIND_ENTER)
        self.assertEqual(entries[0]["room_name"], "Cat\tRoom")
        self.assertEqual(entries[0]["message"], "attached")
        self.assertEqual(entries[1]["sender_name"], "Alice\nOne")
        self.assertEqual(entries[1]["message"], "你好\\世界\n加油\t!")
        self.assertFalse(entries[1]["is_me"])
        self.assertTrue(entries[2]["is_me"])
        self.assertEqual(entries[2]["sender_id"], "76561198000000002")
        self.assertEqual(entries[3]["kind"], C.KIND_MEMBER_JOIN)
        self.assertEqual(entries[3]["sender_name"], "Bob")
        self.assertEqual(entries[4]["kind"], C.KIND_MEMBER_LEAVE)
        self.assertEqual(entries[4]["message"], "disconnected")
        self.assertEqual(entries[5]["kind"], C.KIND_ROOM_NAME)
        self.assertEqual(entries[5]["room_name"], "喵喵窝")
        self.assertEqual(entries[6]["kind"], C.KIND_MEMBER_NAME)
        self.assertEqual(entries[6]["sender_name"], "新猫猫")
        self.assertEqual(C.parse_feed(b""), [])

    def test_labels_banners_and_single_line_formatting(self):
        self.assertEqual(C.room_label(109775241000012345, "  猫猫屋  "), "猫猫屋")
        self.assertEqual(C.room_label(109775241000012345, ""), "房间 #012345")
        self.assertEqual(C.room_label(0, ""), "未知房间")

        self.assertEqual(C.sender_label({"sender_name": "Alice", "is_me": False}), "Alice")
        self.assertEqual(C.sender_label({"sender_name": "Me", "is_me": True}), "Me（我）")
        self.assertEqual(C.sender_label({"sender_name": "", "sender_id": "76561198000099999", "is_me": False}),
                         "玩家(099999)")
        self.assertEqual(C.sender_label({"sender_name": "", "sender_id": "", "is_me": True}), "未知玩家（我）")

        self.assertIn("当前所在房间：客厅", C.format_room_banner(
            {"kind": C.KIND_ENTER, "lobby_id": 123456, "room_name": "客厅", "message": "attached"}))
        self.assertIn("你已进入房间：客厅", C.format_room_banner(
            {"kind": C.KIND_ENTER, "lobby_id": 123456, "room_name": "客厅", "message": ""}))
        self.assertIn("你已离开房间：客厅", C.format_room_banner(
            {"kind": C.KIND_LEAVE, "lobby_id": 123456, "room_name": "客厅", "message": ""}))

        self.assertEqual(C.format_chat_body({
            "kind": C.KIND_MEMBER_JOIN,
            "sender_name": "Alice",
            "sender_id": "76561198000000001",
            "is_me": False,
            "message": "",
        }), "Alice 进入了房间")
        self.assertEqual(C.format_chat_body({
            "kind": C.KIND_MEMBER_LEAVE,
            "sender_name": "Bob",
            "sender_id": "76561198000000002",
            "is_me": False,
            "message": "",
        }), "Bob 离开了房间")
        self.assertEqual(C.format_chat_body({
            "kind": C.KIND_MEMBER_LEAVE,
            "sender_name": "Bob",
            "sender_id": "76561198000000002",
            "is_me": False,
            "message": "disconnected",
        }), "Bob 断线离开了房间")
        self.assertEqual(C.format_chat_body({
            "kind": C.KIND_MEMBER_LEAVE,
            "sender_name": "Bob",
            "sender_id": "76561198000000002",
            "is_me": False,
            "message": "kicked",
        }), "Bob 被移出了房间")
        self.assertEqual(C.format_chat_body({
            "kind": C.KIND_MEMBER_LEAVE,
            "sender_name": "",
            "sender_id": "76561198000000009",
            "is_me": False,
            "message": "banned",
        }), "玩家(000009) 被封禁移出了房间")

        body = C.format_chat_body({
            "kind": C.KIND_CHAT,
            "sender_name": "Bob",
            "is_me": False,
            "message": "第一行\r\n第二行\n第三行",
        })
        self.assertEqual(body, "Bob：第一行 第二行 第三行")

    def test_chat_log_rotates_and_export_writes_utf8_file(self):
        entries = [
            {"seq": 1, "kind": C.KIND_ENTER, "timestamp": 1766370000.0,
             "lobby_id": 100001, "sender_id": "", "is_me": False,
             "room_name": "测试房间", "sender_name": "", "message": ""},
            {"seq": 2, "kind": C.KIND_MEMBER_JOIN, "timestamp": 1766370002.0,
             "lobby_id": 100001, "sender_id": "76561198000000001", "is_me": False,
             "room_name": "测试房间", "sender_name": "小猫", "message": ""},
            {"seq": 3, "kind": C.KIND_CHAT, "timestamp": 1766370005.0,
             "lobby_id": 100001, "sender_id": "76561198000000001", "is_me": False,
             "room_name": "测试房间", "sender_name": "小猫", "message": "晚上好！"},
            {"seq": 4, "kind": C.KIND_CHAT, "timestamp": 1766370010.0,
             "lobby_id": 100001, "sender_id": "76561198000000002", "is_me": True,
             "room_name": "测试房间", "sender_name": "房主", "message": "你好呀"},
            {"seq": 5, "kind": C.KIND_ROOM_NAME, "timestamp": 1766370011.0,
             "lobby_id": 100001, "sender_id": "", "is_me": False,
             "room_name": "测试房间", "sender_name": "", "message": ""},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            journal = C.ChatLog(folder, max_bytes=300, backups=2)
            self.assertTrue(journal.available)
            for _ in range(4):
                for entry in entries:
                    journal.write(entry)
            journal.close()
            self.assertTrue((folder / "bongo-chat.log").is_file())
            self.assertTrue((folder / "bongo-chat.log.1").is_file())
            content = (folder / "bongo-chat.log").read_text(encoding="utf-8")
            self.assertIn("小猫：晚上好！", content)

            out_file = folder / "export" / "room.txt"
            count = C.export_chat_file(out_file, entries, exported_at=1766370060.0)
            self.assertEqual(count, 2)
            exported = out_file.read_text(encoding="utf-8")
            self.assertIn("共 2 条聊天消息", exported)
            self.assertIn("你已进入房间：测试房间", exported)
            self.assertIn("小猫 进入了房间", exported)
            self.assertIn("小猫：晚上好！", exported)
            self.assertIn("房主（我）：你好呀", exported)

            filtered_file = folder / "export" / "room_no_members.txt"
            C.export_chat_file(
                filtered_file, entries, exported_at=1766370060.0,
                include_member_events=False)
            exported_no_members = filtered_file.read_text(encoding="utf-8")
            self.assertNotIn("小猫 进入了房间", exported_no_members)
            self.assertIn("小猫：晚上好！", exported_no_members)

            # Read-only / invalid folder path degrades cleanly without raising.
            blocked = folder / "not-a-dir"
            blocked.write_text("file", encoding="utf-8")
            broken = C.ChatLog(blocked)
            self.assertFalse(broken.available)
            broken.write(entries[1])
            broken.close()


class ManagedChatTests(unittest.TestCase):
    def _make_reader(self, payload: bytes = b"", *, serial=2, active=1,
                     head_seq=2, dropped=0, lobby_id=109775241000012345):
        _, proc, _, _ = TM.ManagedSnapshotTests().reader()
        proc.identity = Mock(return_value=(4321, 999))
        reader = C.ManagedChat(proc, Mock())
        base = proc.alloc(64)
        static = proc.alloc(16)
        feed_arr = proc.alloc(0x20 + max(1, len(payload)))
        proc.write(feed_arr + 0x18, struct.pack("<Q", len(payload)))
        if payload:
            proc.write(feed_arr + 0x20, payload)
        reader.handles = {
            "Instance": {"static_data": static, "offset": 0},
            "FeedUtf8": {"static_data": static, "offset": 8},
            "Active": {"offset": 16},
            "Serial": {"offset": 20},
            "HeadSeq": {"offset": 24},
            "DroppedCount": {"offset": 28},
            "CurrentLobbyId": {"offset": 32},
            "Shutdown": {"member": 5001},
        }
        proc.write(static, struct.pack("<2Q", base, feed_arr))
        proc.write(base + 16, struct.pack("<4iQ", active, serial, head_seq, dropped, lobby_id))
        return reader, proc, base, static, feed_arr

    def test_companion_path_and_missing_dll_error(self):
        expected = Path(C.__file__).parent / "managed" / "BongoChatV2.dll"
        self.assertEqual(C.ManagedChat.assembly_path(), expected)
        with patch.object(sys, "_MEIPASS", "bundle", create=True):
            self.assertEqual(C.ManagedChat.assembly_path(),
                             Path("bundle/managed/BongoChatV2.dll"))
        reader = C.ManagedChat(Mock(), Mock())
        with patch.object(C.ManagedChat, "assembly_path",
                          return_value=Path("__nonexistent__/BongoChatV2.dll")):
            with self.assertRaisesRegex(RuntimeError, "chat module is missing"):
                reader.load()

    def test_poll_incremental_fast_path_and_seqlock_tearing_detection(self):
        feed = "\n".join([
            "1\t2\t1766370001000\t109775241000012345\t0\t0\tLobby\t\tattached",
            "2\t1\t1766370002000\t109775241000012345\t76561198000000001\t0\tLobby\tCat\tHi",
        ]).encode("utf-8")
        reader, proc, base, static, _ = self._make_reader(feed, serial=4, head_seq=2)

        snap0 = reader.poll(0)
        self.assertTrue(snap0["active"])
        self.assertEqual(snap0["head_seq"], 2)
        self.assertEqual([e["seq"] for e in snap0["entries"]], [1, 2])

        snap1 = reader.poll(1)
        self.assertEqual([e["seq"] for e in snap1["entries"]], [2])

        # Fast path when head_seq == last_seq does not read the feed buffer.
        proc.write(static + 8, struct.pack("<Q", 0))
        snap2 = reader.poll(2)
        self.assertEqual(snap2["entries"], [])
        self.assertEqual(snap2["head_seq"], 2)

        # Odd serial (mid-write) raises OSError.
        odd_reader, _, _, _, _ = self._make_reader(feed, serial=5, head_seq=2)
        with self.assertRaises(OSError):
            odd_reader.poll(0)

        # Tearing during feed read (serial changes between start and end) raises OSError.
        tear_reader, tear_proc, tear_base, _, _ = self._make_reader(feed, serial=4, head_seq=2)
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
            tear_reader.poll(0)

        # Oversized array length is rejected.
        bad_reader, bad_proc, _, _, bad_arr = self._make_reader(feed, serial=4, head_seq=2)
        bad_proc.write(bad_arr + 0x18, struct.pack("<Q", C.MAX_FEED_BYTES + 1))
        with self.assertRaises(RuntimeError):
            bad_reader.poll(0)


class BridgeChatTests(unittest.TestCase):
    def test_bridge_poll_chat_and_close_calls_shutdown(self):
        bridge = TE.E.Bridge()
        bridge.proc = TE.FakeProc()
        bridge.mono = Mock()
        bridge._chat = Mock()
        bridge._chat.handles = {"Instance": {"offset": 0}}
        bridge._chat.poll.return_value = {"head_seq": 3, "entries": []}

        self.assertTrue(bridge.chat_loaded())
        self.assertEqual(bridge.poll_chat(2), {"head_seq": 3, "entries": []})
        bridge._chat.poll.assert_called_once_with(2)

        receiver = bridge._chat
        bridge.close()
        receiver.shutdown.assert_called_once_with()
        self.assertIsNone(bridge._chat)
        self.assertFalse(bridge.chat_loaded())


class WorkerChatTests(unittest.TestCase):
    setUp = TW.WorkerTests.setUp
    events = TW.WorkerTests.events

    def test_worker_polls_chat_suppresses_empty_hunt_churn_and_recovers_from_errors(self):
        self.worker.set_opt(taps=False, open=False)
        snapshots = [
            {
                "identity": (100, 500),
                "head_seq": 2,
                "entries": [
                    {"seq": 1, "kind": C.KIND_ENTER, "timestamp": 1000.0,
                     "lobby_id": 111, "sender_id": "", "is_me": False,
                     "room_name": "猫咪客厅", "sender_name": "", "message": "attached"},
                    {"seq": 2, "kind": C.KIND_MEMBER_JOIN, "timestamp": 1000.5,
                     "lobby_id": 111, "sender_id": "10", "is_me": False,
                     "room_name": "猫咪客厅", "sender_name": "Alice", "message": ""},
                    {"seq": 3, "kind": C.KIND_CHAT, "timestamp": 1001.0,
                     "lobby_id": 111, "sender_id": "10", "is_me": False,
                     "room_name": "猫咪客厅", "sender_name": "Alice", "message": "hello"},
                ],
            },
            {
                "identity": (100, 500),
                "head_seq": 8,
                "entries": [
                    {"seq": 4, "kind": C.KIND_LEAVE, "timestamp": 1002.0,
                     "lobby_id": 111, "sender_id": "", "is_me": False,
                     "room_name": "猫咪客厅", "sender_name": "", "message": ""},
                    {"seq": 5, "kind": C.KIND_ENTER, "timestamp": 1003.0,
                     "lobby_id": 222, "sender_id": "", "is_me": False,
                     "room_name": "空房间", "sender_name": "", "message": ""},
                    {"seq": 6, "kind": C.KIND_MEMBER_JOIN, "timestamp": 1003.5,
                     "lobby_id": 222, "sender_id": "19", "is_me": False,
                     "room_name": "空房间", "sender_name": "路人", "message": ""},
                    {"seq": 7, "kind": C.KIND_ROOM_NAME, "timestamp": 1003.6,
                     "lobby_id": 222, "sender_id": "", "is_me": False,
                     "room_name": "空房间", "sender_name": "", "message": ""},
                    {"seq": 8, "kind": C.KIND_ENTER, "timestamp": 1004.0,
                     "lobby_id": 333, "sender_id": "", "is_me": False,
                     "room_name": "热闹房间", "sender_name": "", "message": ""},
                ],
            },
            {
                "identity": (100, 500),
                "head_seq": 9,
                "entries": [
                    {"seq": 9, "kind": C.KIND_CHAT, "timestamp": 1005.0,
                     "lobby_id": 333, "sender_id": "20", "is_me": False,
                     "room_name": "热闹房间", "sender_name": "Bob", "message": "谢谢送箱！"},
                ],
            },
        ]
        self.bridge.poll_chat = Mock(side_effect=snapshots)

        self.worker._tick()
        chat_evts = [e["entry"] for e in self.events() if e["kind"] == "chat"]
        self.assertEqual([e["kind"] for e in chat_evts], [C.KIND_ENTER, C.KIND_MEMBER_JOIN, C.KIND_CHAT])
        self.assertEqual(chat_evts[1]["sender_name"], "Alice")
        self.assertEqual(chat_evts[2]["message"], "hello")

        # Enable cyber-buddha hunt: empty room enter/leave and member churn are suppressed.
        self.worker.set_opt(hunt=True)
        self.worker._chat_last_poll = -float("inf")
        self.worker._poll_chat()
        self.assertEqual([e for e in self.events() if e["kind"] == "chat"], [])

        # When someone speaks in room 333 during hunt, a room header is emitted right before the message.
        self.worker._chat_last_poll = -float("inf")
        self.worker._poll_chat()
        chat_evts = [e["entry"] for e in self.events() if e["kind"] == "chat"]
        self.assertEqual([e["kind"] for e in chat_evts], [C.KIND_ENTER, C.KIND_CHAT])
        self.assertEqual(chat_evts[0]["room_name"], "热闹房间")
        self.assertEqual(chat_evts[1]["message"], "谢谢送箱！")

        # Transient OSError (seqlock retry) stays silent; persistent RuntimeError logs once and recovers.
        self.bridge.poll_chat = Mock(side_effect=OSError("tearing"))
        self.worker._chat_last_poll = -float("inf")
        self.worker._poll_chat()
        self.assertEqual(self.events(), [])

        self.bridge.poll_chat = Mock(side_effect=RuntimeError("chat module is missing"))
        self.worker._chat_last_poll = -float("inf")
        self.worker._poll_chat()
        logs = [e["text"] for e in self.events() if e["kind"] == "log"]
        self.assertTrue(any("房间聊天监听" in t for t in logs))

        # Recovery after backoff logs recovery and handles new game identity cleanly.
        self.bridge.poll_chat = Mock(side_effect=[
            {"identity": (200, 600), "head_seq": 1, "entries": []},
            {"identity": (200, 600), "head_seq": 1, "entries": [
                {"seq": 1, "kind": C.KIND_CHAT, "timestamp": 2000.0,
                 "lobby_id": 444, "sender_id": "30", "is_me": True,
                 "room_name": "新房", "sender_name": "Me", "message": "回来了"},
            ]},
        ])
        self.worker._chat_retry_at = 0.0
        self.worker._chat_last_poll = -float("inf")
        self.worker._poll_chat()
        evts = self.events()
        self.assertTrue(any(e["kind"] == "log" and "已恢复" in e["text"] for e in evts))
        chat_evts = [e["entry"] for e in evts if e["kind"] == "chat"]
        self.assertEqual([e["kind"] for e in chat_evts], [C.KIND_ENTER, C.KIND_CHAT])
        self.assertEqual(chat_evts[1]["message"], "回来了")


class GuiChatTabTests(unittest.TestCase):
    def test_real_tk_chat_tab_unread_export_copy_and_clear(self):
        import tkinter as tk
        import bongo_gui as real_gui

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            chat_journal = C.ChatLog(folder)
            try:
                app = real_gui.App.__new__(real_gui.App)
                app.root = root
                app._started_at = 0.0
                app._runtime_seconds = 0
                app._runtime_log = Mock(available=False)
                app._chat_log = chat_journal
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

                # Starts on run tab; export button is hidden and placeholder is present.
                self.assertEqual(app._active_log_tab, "run")
                self.assertFalse(app._export_btn_packed)
                self.assertTrue(app._chat_has_placeholder)

                # Room enter with empty room name, then member join with empty name; neither raises unread.
                app._handle({"kind": "chat", "entry": {
                    "seq": 1, "kind": C.KIND_ENTER, "timestamp": 1766370000.0,
                    "lobby_id": 109775241000511234, "sender_id": "", "is_me": False,
                    "room_name": "", "sender_name": "", "message": "attached",
                }})
                app._handle({"kind": "chat", "entry": {
                    "seq": 2, "kind": C.KIND_MEMBER_JOIN, "timestamp": 1766370002.0,
                    "lobby_id": 109775241000511234, "sender_id": "76561198000000009", "is_me": False,
                    "room_name": "", "sender_name": "", "message": "",
                }})
                self.assertFalse(app._chat_unread)
                self.assertEqual(app._chat_count, 0)
                self.assertFalse(app._chat_has_placeholder)
                before_backfill = app.chat_log.get("1.0", "end-1c")
                self.assertIn("当前所在房间：房间 #511234", before_backfill)
                self.assertIn("玩家(000009) 进入了房间", before_backfill)

                # Delayed room-name and member-name metadata backfills both UI and records in place.
                app._handle({"kind": "chat", "entry": {
                    "seq": 3, "kind": C.KIND_ROOM_NAME, "timestamp": 1766370003.0,
                    "lobby_id": 109775241000511234, "sender_id": "", "is_me": False,
                    "room_name": "大厅A", "sender_name": "", "message": "",
                }})
                app._handle({"kind": "chat", "entry": {
                    "seq": 4, "kind": C.KIND_MEMBER_NAME, "timestamp": 1766370004.0,
                    "lobby_id": 109775241000511234, "sender_id": "76561198000000009", "is_me": False,
                    "room_name": "大厅A", "sender_name": "小橘", "message": "",
                }})
                app._handle({"kind": "chat", "entry": {
                    "seq": 5, "kind": C.KIND_CHAT, "timestamp": 1766370005.0,
                    "lobby_id": 109775241000511234, "sender_id": "76561198000000009", "is_me": False,
                    "room_name": "大厅A", "sender_name": "小橘", "message": "开箱啦",
                }})
                self.assertTrue(app._chat_unread)
                self.assertEqual(app._chat_count, 1)
                self.assertIn("●", app.tab_chat_btn.cget("text"))
                self.assertIn("1", app.tab_chat_btn.cget("text"))

                # Switching to chat tab clears unread, reveals export button, and enables export.
                app._select_log_tab("chat")
                root.update_idletasks()
                self.assertFalse(app._chat_unread)
                self.assertTrue(app._export_btn_packed)
                self.assertEqual(str(app.export_btn.cget("state")), "normal")
                self.assertNotIn("●", app.tab_chat_btn.cget("text"))
                displayed = app.chat_log.get("1.0", "end-1c")
                self.assertIn("当前所在房间：大厅A", displayed)
                self.assertNotIn("房间 #511234", displayed)
                self.assertIn("小橘 进入了房间", displayed)
                self.assertNotIn("玩家(000009)", displayed)
                self.assertIn("小橘：开箱啦", displayed)

                # Toggling member join/leave off hides those lines without losing chat, and toggling back restores them.
                app._toggle_chat_members()
                self.assertEqual(app.chat_members_btn.cget("text"), "成员进出：关")
                hidden = app.chat_log.get("1.0", "end-1c")
                self.assertNotIn("小橘 进入了房间", hidden)
                self.assertIn("小橘：开箱啦", hidden)
                app._toggle_chat_members()
                self.assertEqual(app.chat_members_btn.cget("text"), "成员进出：开")
                restored = app.chat_log.get("1.0", "end-1c")
                self.assertIn("小橘 进入了房间", restored)

                # Receiving an exchange log while on chat tab still lights up exchange unread dot.
                app._handle({"kind": "exchange_log", "text": "合成成功", "level": "good"})
                self.assertTrue(app._exchange_unread)
                self.assertIn("●", app.tab_exchange_btn.cget("text"))

                # Export writes UTF-8 text file via save dialog with backfilled room & member names.
                export_path = folder / "saved_chat.txt"
                with patch("tkinter.filedialog.asksaveasfilename",
                           return_value=str(export_path)):
                    app._export_chat_log()
                self.assertTrue(export_path.is_file())
                saved_text = export_path.read_text(encoding="utf-8")
                self.assertIn("当前所在房间：大厅A", saved_text)
                self.assertIn("小橘 进入了房间", saved_text)
                self.assertIn("小橘：开箱啦", saved_text)
                self.assertIn("共 1 条聊天消息", saved_text)

                # Copy copies chat text; clear empties UI and disables export.
                app._copy_active_log()
                self.assertIn("小橘：开箱啦", root.clipboard_get())
                app._clear_active_log()
                self.assertEqual(app.chat_log.get("1.0", "end-1c"), "")
                self.assertEqual(app._chat_count, 0)
                self.assertEqual(str(app.export_btn.cget("state")), "disabled")

                # Switching back to run hides export button again.
                app._select_log_tab("run")
                self.assertFalse(app._export_btn_packed)

                # Auto-persisted bongo-chat.log also recorded the chat line.
                chat_journal.close()
                persisted = (folder / "bongo-chat.log").read_text(encoding="utf-8")
                self.assertIn("小橘：开箱啦", persisted)
            finally:
                for attr in ("_copy_reset_after", "_export_reset_after", "_root_titlebar_after"):
                    timer = getattr(app, attr, None)
                    if timer is not None:
                        try:
                            root.after_cancel(timer)
                        except Exception:
                            pass
                chat_journal.close()
                root.destroy()


if __name__ == "__main__":
    unittest.main()
