"""Managed room-chat listener bridge, formatting, persistence, and export.
By Lvv
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import struct
import time

from bongo_matchmaking import ManagedMatchmaking

KIND_CHAT = 1
KIND_ENTER = 2
KIND_LEAVE = 3
KIND_MEMBER_JOIN = 4
KIND_MEMBER_LEAVE = 5
KIND_ROOM_NAME = 6
KIND_MEMBER_NAME = 7

VALID_KINDS = frozenset((
    KIND_CHAT, KIND_ENTER, KIND_LEAVE,
    KIND_MEMBER_JOIN, KIND_MEMBER_LEAVE,
    KIND_ROOM_NAME, KIND_MEMBER_NAME,
))
MEMBER_EVENT_KINDS = frozenset((KIND_MEMBER_JOIN, KIND_MEMBER_LEAVE))
METADATA_KINDS = frozenset((KIND_ROOM_NAME, KIND_MEMBER_NAME))

MAX_FEED_BYTES = 1024 * 1024
MAX_CHAT_RECORDS = 10000


def unescape_field(text: str) -> str:
    """Decode single-pass backslash escapes emitted by BongoChat.cs."""
    if "\\" not in text:
        return text
    out = []
    idx = 0
    length = len(text)
    escapes = {"\\": "\\", "t": "\t", "r": "\r", "n": "\n"}
    while idx < length:
        ch = text[idx]
        if ch == "\\" and idx + 1 < length and text[idx + 1] in escapes:
            out.append(escapes[text[idx + 1]])
            idx += 2
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def parse_feed(raw: bytes) -> list[dict]:
    """Parse UTF-8 tab-delimited chat feed emitted by RoomChatV2."""
    if not raw:
        return []
    text = raw.decode("utf-8", "replace")
    parsed: dict[int, dict] = {}
    for line in text.split("\n"):
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 9:
            continue
        try:
            seq = int(parts[0])
            kind = int(parts[1])
            ts_ms = int(parts[2])
            lobby_id = int(parts[3])
            sender_id_int = int(parts[4])
        except ValueError:
            continue
        if seq <= 0 or kind not in VALID_KINDS:
            continue
        if lobby_id < 0 or sender_id_int < 0:
            continue
        parsed[seq] = {
            "seq": seq,
            "kind": kind,
            "timestamp": (ts_ms / 1000.0) if ts_ms > 0 else None,
            "lobby_id": lobby_id,
            "sender_id": str(sender_id_int) if sender_id_int else "",
            "is_me": parts[5] == "1",
            "room_name": unescape_field(parts[6]),
            "sender_name": unescape_field(parts[7]),
            "message": unescape_field(parts[8]),
        }
    return [parsed[seq] for seq in sorted(parsed)]


def room_label(lobby_id: int, room_name: str = "") -> str:
    cleaned = " ".join((room_name or "").strip().split())
    if cleaned:
        return cleaned
    if lobby_id:
        return f"房间 #{str(lobby_id)[-6:]}"
    return "未知房间"


def sender_label(entry: dict) -> str:
    name = " ".join((entry.get("sender_name") or "").strip().split())
    if not name:
        sid = str(entry.get("sender_id") or "").strip()
        name = f"玩家({sid[-6:]})" if sid else "未知玩家"
    if entry.get("is_me"):
        return f"{name}（我）"
    return name


def format_room_banner(entry: dict) -> str:
    label = room_label(entry.get("lobby_id", 0), entry.get("room_name", ""))
    kind = entry.get("kind")
    if kind == KIND_LEAVE:
        return f"─── 你已离开房间：{label} ───"
    if entry.get("message") == "attached":
        return f"─── 当前所在房间：{label} ───"
    return f"─── 你已进入房间：{label} ───"


def member_event_action(entry: dict) -> str:
    if entry.get("kind") == KIND_MEMBER_JOIN:
        return "进入了房间"
    reason = str(entry.get("message") or "").strip().lower()
    if reason == "disconnected":
        return "断线离开了房间"
    if reason == "kicked":
        return "被移出了房间"
    if reason == "banned":
        return "被封禁移出了房间"
    return "离开了房间"


def format_member_event(entry: dict) -> str:
    return f"{sender_label(entry)} {member_event_action(entry)}"


def format_chat_body(entry: dict) -> str:
    kind = entry.get("kind")
    if kind == KIND_CHAT:
        raw = str(entry.get("message", ""))
        text = raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        return f"{sender_label(entry)}：{text}"
    if kind in MEMBER_EVENT_KINDS:
        return format_member_event(entry)
    return format_room_banner(entry)


def format_chat_record(entry: dict, *, include_date: bool = True) -> str:
    ts = entry.get("timestamp")
    stamp_struct = time.localtime(ts) if ts is not None else time.localtime()
    fmt = "%Y-%m-%d %H:%M:%S" if include_date else "%H:%M:%S"
    stamp = time.strftime(fmt, stamp_struct)
    return f"[{stamp}] {format_chat_body(entry)}"


def export_chat_text(entries: list[dict], *, exported_at: float | None = None,
                     include_member_events: bool = True) -> str:
    ts = time.time() if exported_at is None else exported_at
    visible = [
        item for item in entries
        if item.get("kind") not in METADATA_KINDS
        and (include_member_events or item.get("kind") not in MEMBER_EVENT_KINDS)
    ]
    chat_count = sum(1 for item in visible if item.get("kind") == KIND_CHAT)
    header = [
        "# BongoCat 房间聊天记录",
        f"# 导出时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}",
        f"# 共 {chat_count} 条聊天消息",
        "",
    ]
    lines = [format_chat_record(item, include_date=True) for item in visible]
    return "\n".join(header + lines) + "\n"


def export_chat_file(path: str | Path, entries: list[dict], *,
                     exported_at: float | None = None,
                     include_member_events: bool = True) -> int:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = export_chat_text(
        entries, exported_at=exported_at,
        include_member_events=include_member_events)
    target.write_text(content, encoding="utf-8")
    return sum(
        1 for item in entries
        if item.get("kind") == KIND_CHAT
    )


class ChatLog:
    """Bounded, dated room-chat journal saved alongside runtime logs."""

    def __init__(self, folder=None, *, max_bytes=5 * 1024 * 1024, backups=5):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        self.path = (Path(folder) if folder is not None else base / "BongoHelper/logs") / "bongo-chat.log"
        self.handler = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.handler = RotatingFileHandler(
                self.path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
            self.handler.setFormatter(logging.Formatter(
                "[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        except OSError:
            pass

    @property
    def available(self) -> bool:
        return self.handler is not None

    def write(self, entry: dict):
        if self.handler is None or entry.get("kind") in METADATA_KINDS:
            return
        ts = entry.get("timestamp")
        record = logging.LogRecord(
            "chat", logging.INFO, "", 0, format_chat_body(entry), (), None)
        record.created = time.time() if ts is None else ts
        try:
            self.handler.emit(record)
        except (OSError, ValueError):
            self.close()

    def close(self):
        if self.handler is not None:
            self.handler.close()
            self.handler = None


class ManagedChat(ManagedMatchmaking):
    """Read-only incremental bridge for BongoChatV2.dll (BongoHelper.RoomChatV2)."""

    ASSEMBLY = "BongoChatV2"
    NAMESPACE = "BongoHelper"
    CLASS = "RoomChatV2"
    FIELDS = (
        "Instance", "Active", "Serial", "HeadSeq",
        "DroppedCount", "CurrentLobbyId", "FeedUtf8",
    )
    STATIC_FIELDS = frozenset(("Instance", "FeedUtf8"))
    METHODS = ("Shutdown",)

    def load(self):
        if self.handles is not None:
            return
        if not self.assembly_path().is_file():
            raise RuntimeError("chat module is missing")
        super().load()

    def poll(self, last_seq: int = 0) -> dict:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("聊天监听模块实例不可用")

        def read_i32(name):
            return struct.unpack("<i", self.proc.read(
                instance + self.handles[name]["offset"], 4))[0]

        def read_u64(name):
            return self.proc.read_u64(instance + self.handles[name]["offset"])

        serial1 = read_i32("Serial")
        if serial1 & 1:
            raise OSError("聊天记录正在更新，稍后重试")
        active = read_i32("Active")
        head_seq = read_i32("HeadSeq")
        dropped = read_i32("DroppedCount")
        lobby_id = read_u64("CurrentLobbyId")

        if head_seq < 0:
            raise OSError("聊天序号无效，稍后重试")

        if head_seq == 0 or (last_seq > 0 and head_seq == last_seq):
            if read_i32("Serial") != serial1 or self.instance() != instance:
                raise OSError("聊天记录正在更新，稍后重试")
            return {
                "active": bool(active),
                "head_seq": head_seq,
                "dropped": dropped,
                "lobby_id": lobby_id,
                "entries": [],
                "receiver": instance,
                "identity": (self.proc.identity(), instance),
            }

        feed_slot = self._static_slot("FeedUtf8")
        array = self.proc.read_u64(feed_slot)
        raw = b""
        if array:
            count = self.proc.read_u64(array + 0x18)
            if count > MAX_FEED_BYTES:
                raise RuntimeError("聊天缓冲区大小无效")
            if count:
                raw = self.proc.read(array + 0x20, count)

        if (read_i32("Serial") != serial1
                or self.proc.read_u64(feed_slot) != array
                or self.instance() != instance):
            raise OSError("聊天记录正在更新，稍后重试")

        entries = [item for item in parse_feed(raw) if item["seq"] > last_seq]
        return {
            "active": bool(active),
            "head_seq": head_seq,
            "dropped": dropped,
            "lobby_id": lobby_id,
            "entries": entries,
            "receiver": instance,
            "identity": (self.proc.identity(), instance),
        }

    def shutdown(self):
        if self.handles is None:
            return
        from bongo_core import ShellcodeBuilder

        instance = self.instance()
        if not instance:
            return
        pages = []
        try:
            context = self.proc.alloc(32)
            pages.append(context)
            self.proc.write(context, bytes(32))
            builder = ShellcodeBuilder()
            builder.call(self.mono.addr("mono_runtime_invoke"),
                         self.handles["Shutdown"]["member"], instance, 0, context)
            payload = bytes(builder.build(self.mono.addr("mono_thread_attach"),
                                          self.mono.domain))
            code = self.proc.alloc(len(payload))
            pages.append(code)
            self.proc.write(code, payload)
            try:
                self.proc.run_thread(code, context)
            except TimeoutError:
                self.proc.retain_until_complete(pages)
                pages.clear()
                raise
            if self.proc.read_u64(context):
                raise RuntimeError("could not shut down room chat listener")
        finally:
            for address in reversed(pages):
                try:
                    self.proc.free(address)
                except Exception:
                    pass
