"""Managed consumable-lock bridge, catalog parser, and item display helpers.
By Lvv
"""
from __future__ import annotations

import struct

from bongo_chat import unescape_field
from bongo_matchmaking import ManagedMatchmaking

MAX_LOCKED_IDS = 128
MAX_CATALOG_BYTES = 256 * 1024
MAX_MESSAGE_CHARS = 4096

BEHAVIOR_NONE = 0
BEHAVIOR_ROCKET = 1
BEHAVIOR_SNOWBALL = 5

# Built-in BongoCat consumables (id, Chinese display name, raw Steam name, behavior).
KNOWN_CONSUMABLES = (
    (903, "烟花", "Rocket Consumable", BEHAVIOR_ROCKET),
    (1850, "雪球", "Snowball Consumable", BEHAVIOR_SNOWBALL),
)
KNOWN_CONSUMABLE_MAP = {
    item_id: {"id": item_id, "name": label, "raw_name": raw_name, "behavior": behavior}
    for item_id, label, raw_name, behavior in KNOWN_CONSUMABLES
}
DEFAULT_LOCKED_IDS = frozenset(item_id for item_id, _, _, _ in KNOWN_CONSUMABLES)


def consumable_label(item_id: int, raw_name: str = "") -> str:
    """Return a concise Chinese-friendly display name for a consumable item."""
    known = KNOWN_CONSUMABLE_MAP.get(item_id)
    if known is not None:
        return known["name"]
    cleaned = " ".join((raw_name or "").strip().split())
    if cleaned:
        low = cleaned.lower()
        if low.endswith(" consumable") and len(cleaned) > len(" consumable"):
            cleaned = cleaned[:-len(" consumable")].strip()
        return cleaned
    if item_id > 0:
        return f"消耗品 #{item_id}"
    return "未知消耗品"


def normalize_locked_ids(ids) -> list[int]:
    """Return sorted, deduplicated positive 32-bit item IDs capped at MAX_LOCKED_IDS."""
    unique = set()
    for value in ids or ():
        if type(value) is int and 0 < value <= 0x7FFFFFFF:
            unique.add(value)
    return sorted(unique)[:MAX_LOCKED_IDS]


def parse_catalog(raw: bytes) -> list[dict]:
    """Parse UTF-8 tab-delimited consumable catalog emitted by ConsumableLockV1."""
    if not raw:
        return []
    text = raw.decode("utf-8", "replace")
    by_id: dict[int, dict] = {}
    for line in text.split("\n"):
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 5:
            continue
        try:
            item_id = int(parts[0])
            quantity = int(parts[1])
            behavior = int(parts[3])
        except ValueError:
            continue
        if item_id <= 0 or quantity < 0:
            continue
        raw_name = unescape_field(parts[4])
        by_id[item_id] = {
            "id": item_id,
            "name": consumable_label(item_id, raw_name),
            "raw_name": raw_name,
            "quantity": quantity,
            "equipped": parts[2] == "1",
            "behavior": behavior,
        }
    return sorted(
        by_id.values(),
        key=lambda item: (
            not item["equipped"],
            item["quantity"] <= 0,
            item["id"] not in KNOWN_CONSUMABLE_MAP,
            item["id"],
        ),
    )


def merge_catalog(live_items: list[dict] | None = None, *, connected: bool = False) -> list[dict]:
    """Merge live game consumables with built-in defaults so controls work before attach."""
    merged: dict[int, dict] = {}
    if live_items:
        for item in live_items:
            item_id = int(item["id"])
            merged[item_id] = {
                "id": item_id,
                "name": item.get("name") or consumable_label(item_id, item.get("raw_name", "")),
                "raw_name": item.get("raw_name", ""),
                "quantity": item.get("quantity"),
                "equipped": bool(item.get("equipped", False)),
                "behavior": int(item.get("behavior", BEHAVIOR_NONE)),
            }
    if not merged:
        for item_id, label, raw_name, behavior in KNOWN_CONSUMABLES:
            merged[item_id] = {
                "id": item_id,
                "name": label,
                "raw_name": raw_name,
                "quantity": None,
                "equipped": False,
                "behavior": behavior,
            }
    elif not connected:
        for item in merged.values():
            item["quantity"] = None
            item["equipped"] = False
    return sorted(
        merged.values(),
        key=lambda item: (
            not item["equipped"],
            item["quantity"] is None or item["quantity"] <= 0,
            item["id"] not in KNOWN_CONSUMABLE_MAP,
            item["id"],
        ),
    )


class ManagedConsumable(ManagedMatchmaking):
    """Bridge for BongoConsumable.dll (BongoHelper.ConsumableLockV1)."""

    ASSEMBLY = "BongoConsumable"
    NAMESPACE = "BongoHelper"
    CLASS = "ConsumableLockV1"
    FIELDS = (
        "Instance", "Active", "LockAll", "LockedCount", "ConfigVersion",
        "ShutdownRequested", "Serial", "HookedEntries", "ProtectedCount",
        "LastProtectedId", "LastProtectedSeq", "InventoryReady",
        "WatcherRunning", "LockedIds", "CatalogUtf8", "Message",
    )
    STATIC_FIELDS = frozenset(("Instance", "LockedIds", "CatalogUtf8", "Message"))
    METHODS = ("Sync",)

    def load(self):
        if self.handles is not None:
            return
        if not self.assembly_path().is_file():
            raise RuntimeError("consumable lock module is missing")
        super().load()

    def _read_i32(self, instance: int, name: str) -> int:
        return struct.unpack("<i", self.proc.read(
            instance + self.handles[name]["offset"], 4))[0]

    def _write_i32(self, instance: int, name: str, value: int) -> None:
        self.proc.write(instance + self.handles[name]["offset"], struct.pack("<i", value))

    def configure(self, *, enabled: bool, lock_all: bool = False, locked_ids=()) -> dict:
        """Write lock configuration to pinned memory and report whether Sync() is needed."""
        if not enabled and self.handles is None:
            return {"loaded": False, "watcher_running": False, "needs_sync": False}
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("消耗品锁定模块实例不可用")

        ids = normalize_locked_ids(locked_ids)
        if enabled:
            array = self.proc.read_u64(self._static_slot("LockedIds"))
            if not array or self.proc.read_u64(array + 0x18) < len(ids):
                raise RuntimeError("消耗品锁定列表缓冲区不可用")
            if ids:
                self.proc.write(array + 0x20, struct.pack(f"<{len(ids)}i", *ids))
            self._write_i32(instance, "LockedCount", len(ids))
            self._write_i32(instance, "LockAll", int(bool(lock_all)))
            self._write_i32(instance, "ShutdownRequested", 0)
            self._write_i32(instance, "Active", 1)
        else:
            self._write_i32(instance, "Active", 0)
            self._write_i32(instance, "ShutdownRequested", 1)

        version = self._read_i32(instance, "ConfigVersion")
        next_version = 1 if version >= 0x7FFFFFF0 else version + 1
        self._write_i32(instance, "ConfigVersion", next_version)

        watcher_running = bool(self._read_i32(instance, "WatcherRunning"))
        return {
            "loaded": True,
            "watcher_running": watcher_running,
            "needs_sync": bool(enabled and not watcher_running),
            "config_version": next_version,
            "locked_ids": ids,
        }

    def request_sync(self) -> tuple[int, int]:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("消耗品锁定模块实例不可用")
        return self.handles["Sync"]["member"], instance

    def shutdown(self) -> bool:
        """Signal the in-game watcher coroutine to restore original click handlers and stop."""
        if self.handles is None:
            return False
        instance = self.instance()
        if not instance:
            return False
        self._write_i32(instance, "Active", 0)
        self._write_i32(instance, "ShutdownRequested", 1)
        version = self._read_i32(instance, "ConfigVersion")
        next_version = 1 if version >= 0x7FFFFFF0 else version + 1
        self._write_i32(instance, "ConfigVersion", next_version)
        return True

    def snapshot(self) -> dict:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("消耗品锁定模块实例不可用")

        serial1 = self._read_i32(instance, "Serial")
        if serial1 & 1:
            raise OSError("消耗品状态正在更新，稍后重试")

        active = bool(self._read_i32(instance, "Active"))
        lock_all = bool(self._read_i32(instance, "LockAll"))
        locked_count = self._read_i32(instance, "LockedCount")
        config_version = self._read_i32(instance, "ConfigVersion")
        shutdown_requested = bool(self._read_i32(instance, "ShutdownRequested"))
        hooked_entries = self._read_i32(instance, "HookedEntries")
        protected_count = self._read_i32(instance, "ProtectedCount")
        last_protected_id = self._read_i32(instance, "LastProtectedId")
        last_protected_seq = self._read_i32(instance, "LastProtectedSeq")
        inventory_ready = bool(self._read_i32(instance, "InventoryReady"))
        watcher_running = bool(self._read_i32(instance, "WatcherRunning"))

        catalog_slot = self._static_slot("CatalogUtf8")
        array = self.proc.read_u64(catalog_slot)
        raw = b""
        if array:
            count = self.proc.read_u64(array + 0x18)
            if count > MAX_CATALOG_BYTES:
                raise RuntimeError("消耗品列表缓冲区大小无效")
            if count:
                raw = self.proc.read(array + 0x20, count)

        msg_slot = self._static_slot("Message")
        msg_ptr = self.proc.read_u64(msg_slot)
        message = ""
        if msg_ptr:
            size = struct.unpack("<i", self.proc.read(msg_ptr + 16, 4))[0]
            if not 0 <= size <= MAX_MESSAGE_CHARS:
                raise RuntimeError("消耗品模块返回的提示长度无效")
            if size:
                message = self.proc.read(msg_ptr + 20, size * 2).decode("utf-16-le", "replace")

        if (self._read_i32(instance, "Serial") != serial1
                or self.proc.read_u64(catalog_slot) != array
                or self.instance() != instance):
            raise OSError("消耗品状态正在更新，稍后重试")

        return {
            "active": active,
            "lock_all": lock_all,
            "locked_count": locked_count,
            "config_version": config_version,
            "shutdown_requested": shutdown_requested,
            "serial": serial1,
            "hooked_entries": hooked_entries,
            "protected_count": protected_count,
            "last_protected_id": last_protected_id,
            "last_protected_seq": last_protected_seq,
            "inventory_ready": inventory_ready,
            "watcher_running": watcher_running,
            "items": parse_catalog(raw),
            "message": message,
            "receiver": instance,
            "identity": (self.proc.identity(), instance),
        }
