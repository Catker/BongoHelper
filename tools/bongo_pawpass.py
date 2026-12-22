"""Managed PawPass auto-unlock bridge, snapshot parser, and action planner.
By Lvv
"""
from __future__ import annotations

from datetime import datetime
import struct

from bongo_chat import unescape_field
from bongo_matchmaking import ManagedMatchmaking

IDLE, PENDING, CLAIMED, BLOCKED, FAILED, UNKNOWN = range(6)

MODE_PETS = "pets"
MODE_TAPS = "taps"
MODES = (MODE_PETS, MODE_TAPS)
MODE_LABELS = {
    MODE_PETS: "Pets 增额补齐",
    MODE_TAPS: "联动自动点击",
}

MAX_PASSES_BYTES = 256 * 1024
MAX_TEXT_CHARS = 4096


def normalize_mode(mode: str | None) -> str:
    if mode in MODES:
        return mode
    return MODE_PETS


def season_label(code: str) -> str:
    cleaned = (code or "").strip()
    return f"{cleaned} 期" if cleaned else "未知赛季"


def track_label(has_free: bool, has_premium: bool) -> str:
    if has_free and has_premium:
        return "免费+高级"
    if has_free:
        return "免费"
    if has_premium:
        return "高级"
    return "未解锁"


def parse_season_window(start_date: str, end_date: str,
                        now: datetime | None = None) -> tuple[bool, bool]:
    """Compute (has_started, is_past) matching PawPassEntity.StartDateTime / EndDateTime."""
    current = datetime.now() if now is None else now
    has_started = False
    is_past = False
    try:
        start_dt = datetime.strptime((start_date or "").strip(), "%Y-%m-%d")
        has_started = current >= start_dt
    except ValueError:
        has_started = False
    try:
        end_dt = datetime.strptime((end_date or "").strip(), "%Y-%m-%d")
        end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        is_past = current > end_dt
    except ValueError:
        is_past = False
    return has_started, is_past


def parse_passes(raw: bytes) -> list[dict]:
    """Parse UTF-8 tab-delimited pass table emitted by PawPassAutoV1."""
    if not raw:
        return []
    text = raw.decode("utf-8", "replace")
    out: list[dict] = []
    for line in text.split("\n"):
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 21:
            continue
        try:
            taps = int(parts[9])
            total_taps = int(parts[10])
            tpm = int(parts[11])
            total_milestones = int(parts[12])
            eligible_total = int(parts[13])
            eligible_claimed = int(parts[14])
            eligible_claimable = int(parts[15])
            eligible_locked = int(parts[16])
            taps_needed_next = int(parts[17])
            taps_needed_all = int(parts[18])
            free_unclaimed = int(parts[19])
            premium_unclaimed = int(parts[20])
        except ValueError:
            continue
        if total_milestones < 0 or taps < 0 or total_taps < 0 or tpm < 0:
            continue
        has_free = parts[5] == "1"
        has_premium = parts[6] == "1"
        out.append({
            "season": unescape_field(parts[0]),
            "start_date": unescape_field(parts[1]),
            "end_date": unescape_field(parts[2]),
            "has_started": parts[3] == "1",
            "is_past": parts[4] == "1",
            "has_free": has_free,
            "has_premium": has_premium,
            "is_joined": has_free or has_premium,
            "is_active": parts[7] == "1",
            "can_be_active": parts[8] == "1",
            "taps": taps,
            "total_taps": total_taps,
            "taps_per_milestone": tpm,
            "total_milestones": total_milestones,
            "eligible_total": max(0, eligible_total),
            "eligible_claimed": max(0, eligible_claimed),
            "eligible_claimable": max(0, eligible_claimable),
            "eligible_locked": max(0, eligible_locked),
            "taps_needed_next": max(0, taps_needed_next),
            "taps_needed_all": max(0, taps_needed_all),
            "free_unclaimed": max(0, free_unclaimed),
            "premium_unclaimed": max(0, premium_unclaimed),
            "eligible_unclaimed": max(0, free_unclaimed) + max(0, premium_unclaimed),
        })
    return out


def plan_pawpass(passes: list[dict]) -> dict:
    """Decide the next PawPass automation step from a parsed pass snapshot."""
    if not passes:
        return {
            "action": "no_passes",
            "display_pass": None,
            "claim_pass": None,
            "tap_pass": None,
            "taps_needed_next": 0,
            "taps_needed_all": 0,
            "total_claimable": 0,
            "total_locked": 0,
            "total_unclaimed": 0,
            "next_pass": None,
            "latest_pass": None,
            "unjoined_current": None,
            "joined_seasons": [],
        }

    started = [p for p in passes if p.get("has_started")]
    future = [p for p in passes if not p.get("has_started")]
    joined = [p for p in started if p.get("is_joined")]
    active = next((p for p in started if p.get("is_active")), None)
    latest_started = started[-1] if started else None
    next_pass = future[0] if future else None
    unjoined_current = next(
        (p for p in reversed(started) if not p.get("is_past") and not p.get("is_joined")),
        None,
    )

    # Order joined passes: active pass first, then newest -> oldest.
    ordered_joined: list[dict] = []
    if active is not None and active.get("is_joined"):
        ordered_joined.append(active)
    for p in reversed(joined):
        if p not in ordered_joined:
            ordered_joined.append(p)

    total_claimable = sum(int(p.get("eligible_claimable", 0) or 0) for p in ordered_joined)
    total_locked = sum(int(p.get("eligible_locked", 0) or 0) for p in ordered_joined)
    total_unclaimed = sum(int(p.get("eligible_unclaimed", 0) or 0) for p in ordered_joined)

    claim_pass = next(
        (p for p in ordered_joined if int(p.get("eligible_claimable", 0) or 0) > 0),
        None,
    )
    locked_pass = next(
        (p for p in ordered_joined if int(p.get("eligible_locked", 0) or 0) > 0),
        None,
    )
    active_tap_pass = (
        active
        if (active is not None and active.get("is_joined")
            and int(active.get("eligible_locked", 0) or 0) > 0
            and int(active.get("taps_needed_all", 0) or 0) > 0)
        else None
    )

    if claim_pass is not None:
        action = "claim"
        display_pass = claim_pass
    elif locked_pass is not None:
        action = "need_taps"
        display_pass = active_tap_pass or locked_pass
    elif total_unclaimed > 0:
        action = "wait_inventory"
        display_pass = next(
            (p for p in ordered_joined if int(p.get("eligible_unclaimed", 0) or 0) > 0),
            ordered_joined[0],
        )
    elif unjoined_current is not None:
        action = "wait_join"
        display_pass = unjoined_current
    else:
        action = "wait_next"
        display_pass = (
            (active if active is not None and active.get("is_joined") else None)
            or (ordered_joined[0] if ordered_joined else None)
            or latest_started
            or next_pass
        )

    return {
        "action": action,
        "display_pass": display_pass,
        "claim_pass": claim_pass,
        "tap_pass": active_tap_pass,
        "taps_needed_next": int(active_tap_pass["taps_needed_next"]) if active_tap_pass else 0,
        "taps_needed_all": int(active_tap_pass["taps_needed_all"]) if active_tap_pass else 0,
        "total_claimable": total_claimable,
        "total_locked": total_locked,
        "total_unclaimed": total_unclaimed,
        "next_pass": next_pass,
        "latest_pass": latest_started,
        "unjoined_current": unjoined_current,
        "joined_seasons": ordered_joined,
    }


def format_reward_log(season: str, milestone: int, premium: bool, reward: str, *,
                      claimed: int | None = None, total: int | None = None) -> str:
    track = "高级" if premium else "免费"
    detail = f"（{reward}）" if reward else ""
    progress = f"（{claimed}/{total}）" if claimed is not None and total else ""
    return f"PawPass {season_label(season)}：已领取{track}第 {milestone} 档{detail}{progress}"


class ManagedPawPass(ManagedMatchmaking):
    """Bridge for BongoPawPass.dll (BongoHelper.PawPassAutoV1)."""

    ASSEMBLY = "BongoPawPass"
    NAMESPACE = "BongoHelper"
    CLASS = "PawPassAutoV1"
    FIELDS = (
        "Instance", "Active", "ShutdownRequested", "ClaimRequestSeq",
        "RefreshRequestSeq", "Serial", "State", "Ready", "WatcherRunning",
        "HandledClaimSeq", "HandledRefreshSeq", "ClaimedCount",
        "LastClaimedMilestone", "LastClaimedPremium", "LastClaimedRewardId",
        "LastClaimedQuantity", "ClaimSeq", "PassesUtf8", "LastClaimedSeason",
        "LastClaimedReward", "Message",
    )
    STATIC_FIELDS = frozenset((
        "Instance", "PassesUtf8", "LastClaimedSeason", "LastClaimedReward", "Message",
    ))
    METHODS = ("Sync",)

    def load(self):
        if self.handles is not None:
            return
        if not self.assembly_path().is_file():
            raise RuntimeError("pawpass module is missing")
        super().load()

    def _read_i32(self, instance: int, name: str) -> int:
        return struct.unpack("<i", self.proc.read(
            instance + self.handles[name]["offset"], 4))[0]

    def _write_i32(self, instance: int, name: str, value: int) -> None:
        self.proc.write(instance + self.handles[name]["offset"], struct.pack("<i", value))

    def _read_static_string(self, name: str) -> str:
        slot = self._static_slot(name)
        ptr = self.proc.read_u64(slot)
        if not ptr:
            return ""
        size = struct.unpack("<i", self.proc.read(ptr + 16, 4))[0]
        if not 0 <= size <= MAX_TEXT_CHARS:
            raise RuntimeError("PawPass 模块返回的文字长度无效")
        if not size:
            return ""
        return self.proc.read(ptr + 20, size * 2).decode("utf-16-le", "replace")

    def configure(self, *, enabled: bool) -> dict:
        if not enabled and self.handles is None:
            return {"loaded": False, "watcher_running": False, "needs_sync": False}
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("PawPass 模块实例不可用")
        if enabled:
            self._write_i32(instance, "ShutdownRequested", 0)
            self._write_i32(instance, "Active", 1)
        else:
            self._write_i32(instance, "Active", 0)
            self._write_i32(instance, "ShutdownRequested", 1)
        watcher_running = bool(self._read_i32(instance, "WatcherRunning"))
        return {
            "loaded": True,
            "watcher_running": watcher_running,
            "needs_sync": bool(enabled and not watcher_running),
        }

    def request_sync(self) -> tuple[int, int]:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("PawPass 模块实例不可用")
        return self.handles["Sync"]["member"], instance

    def request_claim(self) -> int:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("PawPass 模块实例不可用")
        current = self._read_i32(instance, "ClaimRequestSeq")
        next_seq = 1 if current >= 0x7FFFFFF0 else current + 1
        self._write_i32(instance, "ClaimRequestSeq", next_seq)
        return next_seq

    def request_refresh(self) -> int:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("PawPass 模块实例不可用")
        current = self._read_i32(instance, "RefreshRequestSeq")
        next_seq = 1 if current >= 0x7FFFFFF0 else current + 1
        self._write_i32(instance, "RefreshRequestSeq", next_seq)
        return next_seq

    def shutdown(self) -> bool:
        if self.handles is None:
            return False
        instance = self.instance()
        if not instance:
            return False
        self._write_i32(instance, "Active", 0)
        self._write_i32(instance, "ShutdownRequested", 1)
        return True

    def snapshot(self) -> dict:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("PawPass 模块实例不可用")

        serial1 = self._read_i32(instance, "Serial")
        if serial1 & 1:
            raise OSError("PawPass 状态正在更新，稍后重试")

        active = bool(self._read_i32(instance, "Active"))
        shutdown_requested = bool(self._read_i32(instance, "ShutdownRequested"))
        claim_request_seq = self._read_i32(instance, "ClaimRequestSeq")
        refresh_request_seq = self._read_i32(instance, "RefreshRequestSeq")
        state = self._read_i32(instance, "State")
        ready = bool(self._read_i32(instance, "Ready"))
        watcher_running = bool(self._read_i32(instance, "WatcherRunning"))
        handled_claim_seq = self._read_i32(instance, "HandledClaimSeq")
        handled_refresh_seq = self._read_i32(instance, "HandledRefreshSeq")
        claimed_count = self._read_i32(instance, "ClaimedCount")
        last_milestone = self._read_i32(instance, "LastClaimedMilestone")
        last_premium = bool(self._read_i32(instance, "LastClaimedPremium"))
        last_reward_id = self._read_i32(instance, "LastClaimedRewardId")
        last_quantity = self._read_i32(instance, "LastClaimedQuantity")
        claim_seq = self._read_i32(instance, "ClaimSeq")

        passes_slot = self._static_slot("PassesUtf8")
        array = self.proc.read_u64(passes_slot)
        raw = b""
        if array:
            count = self.proc.read_u64(array + 0x18)
            if count > MAX_PASSES_BYTES:
                raise RuntimeError("PawPass 列表缓冲区大小无效")
            if count:
                raw = self.proc.read(array + 0x20, count)

        last_season = self._read_static_string("LastClaimedSeason")
        last_reward = self._read_static_string("LastClaimedReward")
        message = self._read_static_string("Message")

        if (state not in range(6)
                or self._read_i32(instance, "Serial") != serial1
                or self.proc.read_u64(passes_slot) != array
                or self.instance() != instance):
            raise OSError("PawPass 状态正在更新，稍后重试")

        return {
            "active": active,
            "shutdown_requested": shutdown_requested,
            "claim_request_seq": claim_request_seq,
            "refresh_request_seq": refresh_request_seq,
            "serial": serial1,
            "state": state,
            "ready": ready,
            "watcher_running": watcher_running,
            "handled_claim_seq": handled_claim_seq,
            "handled_refresh_seq": handled_refresh_seq,
            "claimed_count": claimed_count,
            "last_claimed_season": last_season,
            "last_claimed_milestone": last_milestone,
            "last_claimed_premium": last_premium,
            "last_claimed_reward_id": last_reward_id,
            "last_claimed_quantity": last_quantity,
            "last_claimed_reward": last_reward,
            "claim_seq": claim_seq,
            "passes": parse_passes(raw),
            "message": message,
            "receiver": instance,
            "identity": (self.proc.identity(), instance),
        }
