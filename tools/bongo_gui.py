"""BongoCat 自动拾取 · 控制台
By Lvv

Control panel for the auto-pickup / auto-open client. A worker thread owns the
game connection so the window stays responsive while the tap pipe and the
main-thread trampoline do their work.

Switches mirror the CLI behaviours:
  自动点击    keep the tap stream flowing (pipe -> Cat.Tap -> Pets.AddPet)
  自动开箱    open any chest that is ready (Shop.OnClick on the main thread)
  解除冷却    pin both chest cooldowns to zero so a chest re-arms at once;
              switching it off restores the values changed in this session

Closing the window detaches cleanly and restores the delegate entry.
"""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from bongo_arrange import (
    BLOCKED as ARRANGE_BLOCKED,
    EMPTY as ARRANGE_EMPTY,
    FAILED as ARRANGE_FAILED,
    PATTERN_HEART,
    PATTERN_LABELS,
    PATTERN_TEXT,
    PATTERNS as ARRANGE_PATTERNS,
    SIZE_LABELS,
    SIZES as ARRANGE_SIZES,
    SUCCESS as ARRANGE_SUCCESS,
    text_to_template,
)
from bongo_chat import (
    ChatLog,
    KIND_CHAT,
    KIND_ENTER,
    KIND_LEAVE,
    KIND_MEMBER_JOIN,
    KIND_MEMBER_LEAVE,
    KIND_MEMBER_NAME,
    KIND_ROOM_NAME,
    MAX_CHAT_RECORDS,
    MEMBER_EVENT_KINDS,
    METADATA_KINDS,
    export_chat_file,
    format_room_banner,
    member_event_action,
    room_label,
    sender_label,
)
from bongo_consumable import (
    DEFAULT_LOCKED_IDS,
    consumable_label,
    merge_catalog,
    normalize_locked_ids,
)
from bongo_engine import Bridge
from bongo_exchange import IDLE, PENDING, SUCCESS, BLOCKED, FAILED, UNKNOWN
from bongo_log import RuntimeLog
from bongo_matchmaking import POOL_TTL, RoomPicker
from bongo_open import DISPATCH_TIMEOUT, IDLE_GRACE, WAIT_NOTICE_AFTER, open_outcome
from bongo_pawpass import (
    BLOCKED as PAWPASS_BLOCKED,
    CLAIMED as PAWPASS_CLAIMED,
    FAILED as PAWPASS_FAILED,
    MODE_LABELS as PAWPASS_MODE_LABELS,
    MODE_PETS as PAWPASS_MODE_PETS,
    MODE_TAPS as PAWPASS_MODE_TAPS,
    MODES as PAWPASS_MODES,
    PENDING as PAWPASS_PENDING,
    UNKNOWN as PAWPASS_UNKNOWN,
    format_reward_log as format_pawpass_reward_log,
    normalize_mode as normalize_pawpass_mode,
    plan_pawpass,
    season_label as pawpass_season_label,
    track_label as pawpass_track_label,
)
from bongo_pipe import TapPipe
from bongo_proc import find_pid
from bongo_timing import TapRhythm, chest_name, wait_text
from bongo_tokens import TokenTracker
from bongo_version import __version__

PROCESS = "BongoCat.exe"

BG = "#111318"
PANEL = "#181b22"
ROW = "#1f232d"
ROW_HOVER = "#272c38"
BORDER = "#2a2f3d"
DIVIDER = "#242936"
FG = "#edf0f7"
FG_SOFT = "#ccd2df"
MUTED = "#949db2"
DIM = "#737c93"
ACCENT = "#4c8bf5"
ACCENT_HOVER = "#3b7ae4"
ACCENT_SOFT = "#213456"
ACCENT_TEXT = "#8cb8ff"
TRACK_OFF = "#343a49"
GOOD = "#3ecf8e"
GOOD_BG = "#142921"
WARN = "#e5a94c"
WARN_BG = "#2b2316"
BAD = "#ef6b73"
BAD_BG = "#2c191f"

FONT = ("Microsoft YaHei UI", 9)
FONT_B = ("Microsoft YaHei UI", 9, "bold")
FONT_T = ("Microsoft YaHei UI", 13, "bold")
FONT_NUM = ("Segoe UI", 15, "bold")
FONT_S = ("Microsoft YaHei UI", 8)
FONT_SB = ("Microsoft YaHei UI", 8, "bold")
FONT_LOG = ("Microsoft YaHei UI", 9)

PETS_PRESETS = (
    ("1万", "10000"),
    ("10万", "100000"),
    ("100万", "1000000"),
)
ARRANGE_TEXT_PRESETS = ("CAT", "666", "♥", "猫")
ARRANGE_QUEUE_TIMEOUT = 10.0

PETS_LIMIT = 2147483646
PETS_QUEUE_TIMEOUT = 15.0
PETS_CONFIRM_TIMEOUT = 5.0
PETS_QUIET_TIME = 0.3
HUNT_SETTLE = 3.0
HUNT_LOAD_TIMEOUT = 60.0
HUNT_JOIN_TIMEOUT = 25.0
HUNT_RETRY = 15.0
HUNT_STALL_TIMEOUT = 15.0
HUNT_IDLE_TIMEOUT = 45.0
HUNT_LEAVE_DWELL = 3.0
EXCHANGE_STALL_AFTER = 120.0
EXCHANGE_STALL_REMINDER = 60.0
CHAT_POLL_INTERVAL = 0.35
CHAT_RETRY_INTERVAL = 15.0
CONSUMABLE_POLL_INTERVAL = 0.5
CONSUMABLE_INVENTORY_INTERVAL = 1.0
CONSUMABLE_RETRY_INTERVAL = 10.0
CONSUMABLE_SYNC_TIMEOUT = 10.0
PAWPASS_POLL_FAST = 0.15
PAWPASS_POLL_ACTIVE = 0.5
PAWPASS_POLL_TAPS = 1.5
PAWPASS_POLL_IDLE = 5.0
PAWPASS_PASSIVE_INTERVAL = 2.0
PAWPASS_RETRY_INTERVAL = 10.0
PAWPASS_SYNC_TIMEOUT = 10.0
PAWPASS_CLAIM_TIMEOUT = 40.0
PAWPASS_REFRESH_TIMEOUT = 8.0
PAWPASS_CLAIM_COOLDOWN = 0.35


def friendly_error(err: str) -> str:
    """Translate raw engine/system errors into plain Chinese for users."""
    text = (err or "").strip()
    if not text:
        return ""
    low = text.lower()
    if "access denied" in low:
        return "权限不足，请右键以管理员身份运行小助手"
    if "not running" in low:
        return "未检测到 BongoCat，请先启动游戏"
    if "cannot open the process" in low:
        return "无法连接游戏进程，请尝试以管理员身份运行"
    if "global matchmaking module is missing" in low:
        return "缺少随机选房组件，请重新下载完整版本"
    if "chat module is missing" in low:
        return "缺少房间聊天监听组件，请重新下载完整版本"
    if "consumable lock module is missing" in low:
        return "缺少消耗品锁定组件，请重新下载完整版本"
    if "pawpass module is missing" in low:
        return "缺少 PawPass 自动解锁组件，请重新下载完整版本"
    if "steam global room search failed" in low:
        return "Steam 房间搜索失败，稍后自动重试"
    if text.startswith("attach failed:"):
        detail = text.split(":", 1)[1].strip()
        return f"连接游戏失败：{detail}" if detail else "连接游戏失败，稍后重试"
    if text.startswith("previous session cleanup failed:"):
        return "上次连接清理未完成，正在重试"
    return text


def parse_pets_amount(value):
    if isinstance(value, str):
        value = value.strip()
        if not value or not value.isascii() or not value.isdigit():
            raise ValueError("请输入正整数，例如 100000")
        if len(value) > 10:
            raise ValueError(f"增加数量不能超过 {PETS_LIMIT:,}")
        value = int(value)
    if type(value) is not int or not 1 <= value <= PETS_LIMIT:
        raise ValueError(f"增加数量须为 1 至 {PETS_LIMIT:,} 的整数")
    return value


def token_time_text(history, shop=None, no_cooldown=False):
    """Return concise, plain-Chinese chest replenishment info."""
    if history.get("last_at") is None:
        recent = ""
    else:
        stamp = time.strftime("%H:%M", time.localtime(history["last_at"]))
        recent = f"上次补充 {stamp} (+{history['gain']})"
    status = history.get("status", "loading")
    messages = {
        "loading": "库存读取中…",
        "stocked": "可开次数充足",
        "paused": "等待下次补充",
        "learning": "补充时间统计中",
        "irregular": "补充间隔不固定",
        "overdue": "等待 Steam 补充",
    }
    if status == "estimating":
        stamp = time.strftime("%H:%M", time.localtime(history["next_at"]))
        remaining = wait_text(max(1, history["remaining"]))
        forecast = f"预计 {stamp} 补充（{remaining}）"
    elif (status in ("learning", "paused", "irregular") and shop
          and shop.get("instance") and not shop.get("opening")
          and not shop.get("waiting_for_server") and not shop.get("ready")
          and shop.get("stock", 0) > 0 and not no_cooldown):
        stamp = time.strftime("%H:%M",
                              time.localtime(time.time() + shop["stock"]))
        action = "下次检查约" if shop.get("tokens") == 0 and shop["stock"] <= 60 else "参考补充约"
        forecast = f"{action} {stamp}"
    else:
        forecast = messages.get(status, "")
        if status == "learning" and no_cooldown:
            forecast = "解除冷却中，等待补充"
    return recent, forecast


def teammate_labels(members):
    """Key labels by identity; duplicate names get a unique SteamID suffix."""
    groups = {}
    for member in members:
        groups.setdefault(member["name"] or "未命名队友", []).append(member["steam_id"])
    labels = {}
    for name, ids in groups.items():
        for steam_id in ids:
            label = name
            if len(ids) > 1:
                length = 6
                while any(other != steam_id and other[-length:] == steam_id[-length:]
                          for other in ids):
                    length += 1
                suffix = ("…" if length < len(steam_id) else "") + steam_id[-length:]
                label += f"（{suffix}）"
            labels[steam_id] = label
    return labels


class Worker(threading.Thread):
    """Owns the game connection and runs the tap/open loop."""

    def __init__(self, events: queue.Queue):
        super().__init__(daemon=True)
        self.events = events
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.opts = {"taps": True, "open": True, "no_cooldown": False,
                     "gift": False, "gift_all": False, "gift_members": frozenset(), "rate": 4.0,
                     "simulate": False, "hunt": False, "hunt_auto_pets": False,
                     "hunt_pets_amount": 100000, "exchange": False, "arrange": False,
                     "consumable_lock": False, "consumable_lock_all": False,
                     "consumable_locked_ids": DEFAULT_LOCKED_IDS,
                     "pawpass": False, "pawpass_mode": PAWPASS_MODE_PETS}
        self.rhythm = TapRhythm()
        self.next_tap = 0.0
        self.next_poll = 0.0
        self._tap_settings = None
        self._suppress_tap = False
        self.members = []
        self.members_connected = False
        self.members_error = ""
        self.members_refresh_pending = False
        self.last_members_read = None
        self._last_members_event = None
        self.bridge = Bridge()
        self.pipe = TapPipe()
        self._last_attach_error = ""
        self._open_ready = False
        self._install_retry_at = 0.0
        self._install_waiting = False
        self._token_counts = {"normal": None, "emote": None}
        self._tokens_read_at = -float("inf")
        self._token_tracker = TokenTracker()
        self.opens = 0
        self.gifts = 0
        self.last_open = 0.0
        self.last_pin = -float("inf")
        self.last_gift = 0.0
        self.open_pending = False
        self.open_armed_at = 0.0
        self.open_clicked_at = 0.0
        self.open_before = 0
        self.open_name = ""
        self.open_instance = 0
        self.open_idle_since = None
        self.open_wait_noted = False
        self.retry_after = 0.0
        self.gift_pending = False
        self.gift_armed_at = 0.0
        self.gift_before = 0
        self.gift_kind = ""
        self.gift_name = ""
        self.gift_target = None
        self.gift_attempts = {}
        self.gift_member_attempts = {}
        self.last_gift_note = 0.0
        self.gift_note_reason = ""
        self.restore_pending = False
        self.restore_retry_at = 0.0
        self.pets_available = False
        self._pets_request = None
        self.hunt_phase = "idle"
        self.hunt_action = ""
        self.hunt_open_turn = True
        self.hunt_armed_at = 0.0
        self.hunt_deadline = 0.0
        self.hunt_lobby = 0
        self.hunt_rooms = 0
        self.hunt_picker = RoomPicker()
        self.hunt_target = 0
        self.hunt_search_after = 0.0
        self.hunt_seen = set()
        self.hunt_unready = set()
        self.hunt_roster = frozenset()
        self.hunt_stable_at = 0.0
        self.hunt_loading_since = None
        self.hunt_loaded_at = None
        self.hunt_idle_at = None
        self.hunt_gifts_before = 0
        self.hunt_last_gift_at = None
        self.hunt_flags = {}
        self.hunt_progress_at = 0.0
        self.hunt_pets_cooldown_until = 0.0
        self.hunt_pets_streak = 0
        self.hunt_pets_reserved = False
        self._hunt_pets_gen = 0
        self._hunt_status = ""
        self.exchanges = 0
        self.exchange_pending = False
        self.exchange_dispatch = False
        self.exchange_armed_at = 0.0
        self.exchange_next = 0.0
        self.exchange_totals = {}
        self.exchange_fault = None
        self._exchange_note = None
        self._exchange_wait_noted = False
        self._exchange_wait_key = None
        self._exchange_wait_since = None
        self._exchange_warning_at = None
        self._exchange_health_active = False
        self._exchange_reconcile = False
        self.arrange_available = False
        self._arrange_paused = False
        self._arrange_request = None
        self._arrange_auto_sync = None
        self._arrange_auto_reflow = True
        self._arrange_reflow_seen = None
        self._arrange_active_pattern = None
        self._arrange_active_text = ""
        self._arrange_can_undo = False
        self._arrange_last_poll = -float("inf")
        self._chat_last_seq = 0
        self._chat_identity = None
        self._chat_last_poll = -float("inf")
        self._chat_retry_at = 0.0
        self._chat_error_noted = False
        self._chat_last_banner_lobby = 0
        self._consumable_dirty = False
        self._consumable_sync_req = None
        self._consumable_last_poll = -float("inf")
        self._consumable_inv_read_at = -float("inf")
        self._consumable_retry_at = 0.0
        self._consumable_error_noted = False
        self._consumable_items = []
        self._consumable_protected = 0
        self._consumable_last_seq = 0
        self._consumable_identity = None
        self._consumable_logged_items = set()
        self._consumable_last_emit = None
        self._pawpass_dirty = False
        self._pawpass_sync_req = None
        self._pawpass_last_poll = -float("inf")
        self._pawpass_passive_read_at = -float("inf")
        self._pawpass_retry_at = 0.0
        self._pawpass_claim_cooldown_until = 0.0
        self._pawpass_error_noted = False
        self._pawpass_passes = []
        self._pawpass_ready = False
        self._pawpass_identity = None
        self._pawpass_claimed_totals = {}
        self._pawpass_claimed_session = 0
        self._pawpass_claim_req = None
        self._pawpass_refresh_req = None
        self._pawpass_pets_gen = 0
        self._pawpass_pets_blocked = False
        self._pawpass_pets_block_reason = ""
        self._pawpass_pets_cooldown_until = 0.0
        self._pawpass_forced_taps = False
        self._pawpass_taps_user_paused = False
        self._pawpass_status_key = None
        self._pawpass_last_action = ""
        self._pawpass_last_emit = None

    def emit(self, kind, **payload):
        self.events.put({"kind": kind, **payload})

    def request_pets(self, amount):
        amount = parse_pets_amount(amount)
        with self.lock:
            if not self.pets_available or self.stop_flag.is_set():
                raise ValueError("请先启动并连接游戏")
            if self.exchange_pending or self._exchange_reconcile:
                raise ValueError("合成正在等待确认，请稍后再增加 Pets")
            if self._pets_request is not None:
                raise ValueError("正在处理中，请稍候")
            self._pets_request = {
                "amount": amount, "phase": "queued", "created": time.monotonic(),
                "quiet_key": None, "quiet_since": 0.0, "source": "manual"}
        self.emit("pets", busy=True, text="准备增加 Pets…", level="muted")

    @staticmethod
    def _arrange_label(pattern: int, text: str = "") -> str:
        if pattern == PATTERN_TEXT:
            cleaned = (text or "").strip()
            return f"摆字「{cleaned}」" if cleaned else "Aa 摆字"
        return PATTERN_LABELS.get(pattern, "自定义阵型")

    def request_arrange(self, *, pattern: int = PATTERN_HEART, size: int = 1,
                        include_main: bool = False, auto_reflow: bool = True,
                        text: str = "", undo: bool = False):
        template = None
        cleaned_text = " ".join((text or "").strip().split())
        if not undo:
            if pattern not in PATTERN_LABELS:
                raise ValueError("请选择有效的阵型")
            if size not in SIZE_LABELS:
                raise ValueError("请选择有效的规模")
            if pattern == PATTERN_TEXT:
                template = text_to_template(cleaned_text)
        with self.lock:
            if not self.arrange_available or self.stop_flag.is_set():
                raise ValueError("请先启动并连接游戏")
            if self._exchange_health_active or self._exchange_warning_at is not None:
                raise ValueError("合成等待超时暂停中，暂时无法排布")
            if self._arrange_request is not None:
                raise ValueError("正在排布中，请稍候")
            can_undo = self._arrange_can_undo
            self._arrange_request = {
                "action": "Undo" if undo else "Run",
                "pattern": pattern,
                "size": size,
                "include_main": bool(include_main),
                "auto_reflow": bool(auto_reflow),
                "text": cleaned_text,
                "template": template,
                "phase": "queued",
                "created": time.monotonic(),
                "armed_at": 0.0,
            }
            if not undo:
                self.opts["arrange"] = True
                self._arrange_paused = False
                self._arrange_auto_reflow = bool(auto_reflow)
            self._arrange_auto_sync = None
            self.next_poll = 0.0
        self.emit("arrange", busy=True, can_undo=can_undo,
                  text="正在撤销排布…" if undo else "正在排布猫猫…", level="muted")

    def set_arrange_enabled(self, enabled: bool):
        enabled = bool(enabled)
        cancelled_manual = False
        can_undo = False
        with self.lock:
            self.opts["arrange"] = enabled
            self._arrange_paused = not enabled
            if not enabled:
                req = self._arrange_request
                if req is not None and req["phase"] == "queued":
                    cancelled_manual = req["action"] != "SyncAuto"
                    self._arrange_request = None
                can_undo = self._arrange_can_undo
                if self.arrange_available and not self.stop_flag.is_set():
                    self._arrange_auto_sync = False
                    self.next_poll = 0.0
            else:
                if (self._arrange_auto_reflow
                        and self.arrange_available and not self.stop_flag.is_set()):
                    self._arrange_auto_sync = True
                    self.next_poll = 0.0
        if cancelled_manual:
            self.emit("arrange", busy=False, can_undo=can_undo, text="", level="muted")

    def set_arrange_auto_reflow(self, enabled: bool):
        with self.lock:
            self._arrange_auto_reflow = bool(enabled)
            if not enabled:
                req = self._arrange_request
                if req is not None and req["phase"] == "queued" and req["action"] == "SyncAuto":
                    self._arrange_request = None
            if self.arrange_available and not self.stop_flag.is_set():
                if not enabled or not self._arrange_paused:
                    self._arrange_auto_sync = bool(enabled)
                    self.next_poll = 0.0

    def _finish_arrange(self, text: str, level: str = "muted", *,
                        can_undo: bool | None = None, log_text: str | None = None,
                        expected=None):
        with self.lock:
            if expected is not None and self._arrange_request is not expected:
                return
            self._arrange_request = None
            if can_undo is not None:
                self._arrange_can_undo = bool(can_undo)
            current_undo = self._arrange_can_undo
        self.emit("arrange", busy=False, can_undo=current_undo, text=text, level=level)
        if log_text:
            self.emit("log", text=log_text, level=level)

    def _service_arrange_housekeeping(self):
        """Handle zero-pipe auto-off writes and queued timeouts even during exchange/pets."""
        with self.lock:
            disable_auto = (self._arrange_auto_sync is False
                            and self._arrange_request is None)
            paused = self._arrange_paused
            auto_pref = self._arrange_auto_reflow
            if disable_auto:
                self._arrange_auto_sync = None
            req = (self._arrange_request
                   if self._arrange_request is not None
                   and self._arrange_request["phase"] == "queued"
                   else None)
            recovery_active = (self._exchange_health_active
                               or self._exchange_warning_at is not None)
        if disable_auto and getattr(self.bridge, "arrange_loaded", lambda: False)():
            try:
                self.bridge.set_arrange_auto_reflow(False)
                if self._arrange_active_pattern is not None:
                    if paused:
                        if auto_pref:
                            self.emit("log", text="花式摆阵：已暂停人数变动自动重排", level="muted")
                    else:
                        self.emit("log", text="花式摆阵：已关闭人数变动自动重排", level="muted")
            except Exception as exc:
                self.emit("log", text=f"花式摆阵：关闭变动重排失败（{friendly_error(str(exc))}）",
                          level="warn")
        if req is not None:
            now = time.monotonic()
            expired = now - req["created"] >= ARRANGE_QUEUE_TIMEOUT
            if recovery_active or expired:
                if req["action"] == "SyncAuto":
                    with self.lock:
                        if self._arrange_request is req:
                            self._arrange_request = None
                elif recovery_active:
                    self._finish_arrange(
                        "合成等待超时暂停中，已取消排布", "warn",
                        log_text="花式摆阵：合成等待超时暂停中，已取消排队请求",
                        expected=req)
                else:
                    self._finish_arrange(
                        "排布等待超时，请重试", "warn",
                        log_text="花式摆阵：等待执行超时，请重试",
                        expected=req)

    def _sync_arrange_auto(self):
        with self.lock:
            sync = self._arrange_auto_sync
            paused = self._arrange_paused
            auto_pref = self._arrange_auto_reflow
            if sync is None or self._arrange_request is not None:
                return False
            self._arrange_auto_sync = None
        if not getattr(self.bridge, "arrange_loaded", lambda: False)():
            return False
        try:
            if not sync:
                self.bridge.set_arrange_auto_reflow(False)
                if self._arrange_active_pattern is not None:
                    if paused:
                        if auto_pref:
                            self.emit("log", text="花式摆阵：已暂停人数变动自动重排", level="muted")
                    else:
                        self.emit("log", text="花式摆阵：已关闭人数变动自动重排", level="muted")
                return False
            snap = self.bridge.arrange_state()
            if not snap.get("active_layout"):
                self.bridge.set_arrange_auto_reflow(True)
                return False
            with self.lock:
                # Never overwrite a manual Run/Undo or stale toggle that arrived during snapshot().
                if (self._arrange_request is not None
                        or not self._arrange_auto_reflow
                        or self._arrange_paused):
                    return False
                self._arrange_request = {
                    "action": "SyncAuto",
                    "pattern": snap.get("pattern", PATTERN_HEART),
                    "size": snap.get("size", 1),
                    "include_main": bool(snap.get("include_main")),
                    "auto_reflow": True,
                    "text": self._arrange_active_text,
                    "template": None,
                    "phase": "queued",
                    "created": time.monotonic(),
                    "armed_at": 0.0,
                }
            return True
        except Exception as exc:
            self.emit("log", text=f"花式摆阵：切换变动重排失败（{friendly_error(str(exc))}）",
                      level="warn")
            return False

    def _arrange_loop(self) -> bool:
        with self.lock:
            req = self._arrange_request
            phase = req["phase"] if req is not None else None
        if req is None:
            return False
        now = time.monotonic()
        action = req["action"]
        try:
            if phase == "queued":
                if now - req["created"] >= ARRANGE_QUEUE_TIMEOUT:
                    if action == "SyncAuto":
                        with self.lock:
                            if self._arrange_request is req:
                                self._arrange_request = None
                    else:
                        self._finish_arrange("排布等待超时，请重试", "warn",
                                             log_text="花式摆阵：等待执行超时，请重试",
                                             expected=req)
                    return True
                if not self.pipe.ready or not self._ensure_open_ready():
                    return True
                armed = self.bridge.arm_arrange(
                    pattern=req["pattern"], size=req["size"],
                    include_main=req["include_main"], auto_reflow=req["auto_reflow"],
                    template=req["template"], action=action)
                if self.stop_flag.is_set():
                    return True
                if not armed:
                    return True
                with self.lock:
                    keep_armed = self._arrange_request is req
                    if keep_armed:
                        req["phase"] = "dispatched"
                        req["armed_at"] = time.monotonic()
                        phase = "dispatched"
                if not keep_armed:
                    self.bridge.cancel_open()
                    self._suppress_tap = True
                    return True
                self._suppress_tap = True
                if not self.pipe.send(1):
                    self.bridge.cancel_open()
                    if action == "SyncAuto":
                        with self.lock:
                            if self._arrange_request is req:
                                self._arrange_request = None
                    else:
                        self._finish_arrange("未能发送排布请求，请重试", "warn",
                                             log_text="花式摆阵：未能发送请求，已取消",
                                             expected=req)
                return True

            # phase == "dispatched"
            stats = self.bridge.stats()
            if self.stop_flag.is_set():
                return True
            if not stats.get("clicked"):
                if now - req["armed_at"] < DISPATCH_TIMEOUT:
                    return True
                self.bridge.cancel_open()
                stats = self.bridge.stats()
                if stats.get("active"):
                    # The Unity call already started running; wait for completion instead of dropping it.
                    return True
                if not stats.get("clicked"):
                    if action == "SyncAuto":
                        with self.lock:
                            if self._arrange_request is req:
                                self._arrange_request = None
                    else:
                        self._finish_arrange("排布请求未响应，请重试", "warn",
                                             log_text="花式摆阵：游戏未响应排布请求，请重试",
                                             expected=req)
                    return True
            if stats.get("exception"):
                if action == "SyncAuto":
                    with self.lock:
                        if self._arrange_request is req:
                            self._arrange_request = None
                else:
                    self._finish_arrange("排布执行出错，请重试", "bad",
                                         log_text=f"花式摆阵：游戏内执行异常（0x{stats['exception']:X}）",
                                         expected=req)
                return True

            snap = self.bridge.arrange_state()
            self._arrange_reflow_seen = (snap.get("receiver", 0), snap.get("reflow_count", 0))
            if action == "SyncAuto":
                with self.lock:
                    if self._arrange_request is req:
                        self._arrange_request = None
                    still_auto = self._arrange_auto_reflow and not self._arrange_paused
                if still_auto:
                    self.emit("log", text="花式摆阵：已恢复人数变动自动重排", level="good")
                elif getattr(self.bridge, "arrange_loaded", lambda: False)():
                    try:
                        self.bridge.set_arrange_auto_reflow(False)
                    except Exception:
                        pass
                return True
            if action == "Undo":
                if snap["state"] == ARRANGE_SUCCESS:
                    self._arrange_active_pattern = None
                    n = snap["arranged"]
                    self._finish_arrange(
                        f"已恢复排布前位置（{n} 只猫）", "muted", can_undo=False,
                        log_text=f"花式摆阵：已撤销排布，恢复 {n} 只猫猫位置",
                        expected=req)
                else:
                    self._finish_arrange(
                        "当前房间没有可撤销的排布记录", "warn", can_undo=False,
                        expected=req)
                return True

            # action == "Run"
            label = self._arrange_label(req["pattern"], req["text"])
            if snap["state"] == ARRANGE_SUCCESS:
                self._arrange_active_pattern = req["pattern"]
                self._arrange_active_text = req["text"]
                with self.lock:
                    keep_auto = (bool(req["auto_reflow"])
                                 and self._arrange_auto_reflow
                                 and not self._arrange_paused)
                if req["auto_reflow"] and not keep_auto and getattr(self.bridge, "arrange_loaded", lambda: False)():
                    try:
                        self.bridge.set_arrange_auto_reflow(False)
                    except Exception:
                        pass
                n = snap["arranged"]
                hidden = snap["hidden"]
                hidden_note = f"（跳过 {hidden} 只已隐藏）" if hidden > 0 else ""
                auto_note = " · 变动自动重排" if keep_auto else ""
                self._finish_arrange(
                    f"已摆好 {label}（{n} 只猫）{auto_note}", "good",
                    can_undo=snap["can_undo"],
                    log_text=f"花式摆阵：已按 {label} 排布 {n} 只猫猫{hidden_note}{auto_note}",
                    expected=req)
            elif snap["state"] == ARRANGE_EMPTY:
                msg = ("房间猫猫均已隐藏，无法排布"
                       if snap.get("message") == "all_hidden"
                       else "当前房间没有可排布的猫猫")
                self._finish_arrange(msg, "warn", can_undo=snap["can_undo"],
                                     log_text=f"花式摆阵：{msg}",
                                     expected=req)
            elif snap["state"] == ARRANGE_BLOCKED:
                msg = ("房间猫猫正在加载中，请稍候再试"
                       if snap.get("message") == "lobby_loading"
                       else "游戏界面尚未就绪，请稍候再试")
                self._finish_arrange(msg, "warn", can_undo=snap["can_undo"],
                                     expected=req)
            else:
                detail = friendly_error(snap.get("message") or "未知错误")
                self._finish_arrange(f"排布失败：{detail}", "bad",
                                     can_undo=snap["can_undo"],
                                     log_text=f"花式摆阵失败：{detail}",
                                     expected=req)
            return True
        except Exception as exc:
            if phase == "dispatched":
                try:
                    self.bridge.cancel_open()
                except Exception:
                    pass
            if action == "SyncAuto":
                with self.lock:
                    if self._arrange_request is req:
                        self._arrange_request = None
            else:
                detail = friendly_error(str(exc))
                self._finish_arrange(f"排布失败：{detail}", "bad",
                                     log_text=f"花式摆阵失败：{detail}",
                                     expected=req)
            return True

    def _poll_arrange_reflow(self):
        if not getattr(self.bridge, "arrange_loaded", lambda: False)():
            return
        with self.lock:
            if self._arrange_request is not None:
                return
            auto_on = self._arrange_auto_reflow
        now = time.monotonic()
        if now - self._arrange_last_poll < 1.0:
            return
        self._arrange_last_poll = now
        try:
            snap = self.bridge.arrange_state()
        except Exception:
            return
        seen_key = (snap.get("receiver", 0), snap.get("reflow_count", 0))
        if (self._arrange_reflow_seen is not None
                and seen_key != self._arrange_reflow_seen
                and snap.get("reflow_count", 0) > 0):
            self._arrange_reflow_seen = seen_key
            pattern = snap.get("applied_pattern", self._arrange_active_pattern)
            label = self._arrange_label(
                pattern if pattern in PATTERN_LABELS else PATTERN_HEART,
                self._arrange_active_text)
            n = snap.get("arranged", 0)
            with self.lock:
                self._arrange_can_undo = bool(snap.get("can_undo"))
                if self._arrange_request is not None:
                    return
            status = f"自动重排 {label}（{n} 只猫）" + (" · 变动自动重排" if auto_on else "")
            self.emit("arrange", busy=False, can_undo=bool(snap.get("can_undo")),
                      text=status, level="good")
            self.emit("log", text=f"花式摆阵：房间人数变动，已自动重排 {n} 只猫猫（{label}）",
                      level="good")
        elif self._arrange_reflow_seen is None:
            self._arrange_reflow_seen = seen_key

    def _finish_pets(self, outcome, text, *, reason="", **details):
        with self.lock:
            request = self._pets_request
            self._pets_request = None
        if request is None:
            return
        source = request.get("source", "manual")
        disable_auto = False
        now = time.monotonic()
        if source == "hunt":
            if outcome == "confirmed":
                self.hunt_progress_at = now
                if self.hunt_idle_at is not None:
                    self.hunt_idle_at = now
                self.hunt_open_turn = False
                self.hunt_pets_reserved = True
                self.hunt_pets_cooldown_until = 0.0
                self.hunt_pets_streak += 1
            elif reason == "limit":
                with self.lock:
                    disable_auto = self.opts["hunt_auto_pets"]
                    if disable_auto:
                        self.opts["hunt_auto_pets"] = False
                        self._hunt_pets_gen += 1
            elif reason in ("timeout", "not_ready"):
                self.hunt_pets_cooldown_until = now + HUNT_RETRY
        elif source == "pawpass":
            if outcome == "confirmed":
                self._pawpass_pets_cooldown_until = 0.0
                self._pawpass_request_post_topup_refresh(request)
            elif reason == "limit":
                self._pawpass_pets_blocked = True
                self._pawpass_pets_block_reason = "Pets 累计获取已接近上限，可切换为「联动自动点击」模式继续"
            elif reason in ("timeout", "not_ready"):
                self._pawpass_pets_cooldown_until = now + PAWPASS_RETRY_INTERVAL
            elif outcome == "unknown":
                self._pawpass_pets_blocked = True
                self._pawpass_pets_block_reason = "补点击结果未确认，已暂停 Pets 补齐，请核对余额或切换为「联动自动点击」"
        if outcome == "unknown":
            with self.lock:
                if self.opts["hunt_auto_pets"]:
                    disable_auto = True
                    self.opts["hunt_auto_pets"] = False
                    self._hunt_pets_gen += 1
        level = ("good" if outcome == "confirmed"
                 else "muted" if reason == "cancelled"
                 else "bad" if outcome == "rejected"
                 else "warn")
        self.emit("pets", busy=False, outcome=outcome, text=text, level=level,
                  amount=request["amount"], source=source, **details)
        self.emit("log", text=text, level=level)
        if disable_auto:
            self.emit("opts", hunt_auto_pets=False)
            notice = ("Pets 累计获取已接近上限，已自动关闭自动补 Pets"
                      if reason == "limit"
                      else "增加 Pets 未确认到账，已自动关闭自动补 Pets，请核对余额后再开启")
            self.emit("log", text="赛博活佛：" + notice, level="warn")

    def _pets_loop(self, st):
        with self.lock:
            request = self._pets_request
        if request is None:
            return
        now = time.monotonic()
        if self.stop_flag.is_set():
            return
        source = request.get("source", "manual")
        if request["phase"] == "queued":
            if source == "hunt":
                target_costs = request.get("target_costs")
                with self.lock:
                    selected = self._gift_selection_locked()
                    keep = (self.opts["hunt"] and self.opts["hunt_auto_pets"]
                            and self.opts["hunt_pets_amount"] is not None
                            and request.get("gen") == self._hunt_pets_gen
                            and bool(selected)
                            and (not target_costs
                                 or any(sid in selected for sid, _ in target_costs)))
                if not keep:
                    self._finish_pets("rejected", "已取消自动补 Pets", reason="cancelled")
                    return
                if self.bridge.lobby_id() != request.get("lobby"):
                    self._finish_pets("rejected", "当前房间已变化，已取消自动补 Pets",
                                      reason="cancelled")
                    return
            elif source == "pawpass":
                with self.lock:
                    keep = (self.opts["pawpass"]
                            and self.opts["pawpass_mode"] == PAWPASS_MODE_PETS
                            and request.get("gen") == self._pawpass_pets_gen
                            and not self._pawpass_pets_blocked)
                if not keep:
                    self._finish_pets("rejected", "已取消 PawPass 自动补点击",
                                      reason="cancelled")
                    return
            if now - request["created"] >= PETS_QUEUE_TIMEOUT:
                self._finish_pets("rejected", "增加失败：等待游戏超时", reason="timeout")
                return
            if (self.open_pending or self.gift_pending or self.hunt_action
                    or self.exchange_pending or self._exchange_reconcile
                    or self._pawpass_claim_req is not None
                    or not self.pipe.ready
                    or any(s.get("opening") or s.get("waiting_for_server")
                           for s in st["shops"])):
                return
            live_costs = None
            if source == "hunt":
                try:
                    live_ids = self.bridge.teammate_ids()
                except Exception:
                    self._finish_pets("rejected", "读取队友失败，已取消自动补 Pets",
                                      reason="cancelled")
                    return
                if self.stop_flag.is_set():
                    return
                if self.bridge.lobby_id() != request.get("lobby"):
                    self._finish_pets("rejected", "当前房间已变化，已取消自动补 Pets",
                                      reason="cancelled")
                    return
                target_costs = request.get("target_costs")
                if target_costs:
                    live_costs = [cost for sid, cost in target_costs
                                  if sid in live_ids and cost > 0]
                    if not live_costs:
                        self.last_members_read = None
                        self._finish_pets("rejected", "当前可送队友已离开，已取消自动补 Pets",
                                          reason="cancelled")
                        return
                elif not live_ids:
                    self.last_members_read = None
                    self._finish_pets("rejected", "当前可送队友已离开，已取消自动补 Pets",
                                      reason="cancelled")
                    return
        wallet = self.bridge.pets_state()
        if self.stop_flag.is_set():
            return
        now = time.monotonic()
        if request["phase"] == "queued":
            if now - request["created"] >= PETS_QUEUE_TIMEOUT:
                self._finish_pets("rejected", "增加失败：等待游戏超时", reason="timeout")
                return
            if not wallet["pets"] or not wallet["initialized"]:
                self._finish_pets("rejected", "增加失败：游戏尚未就绪", reason="not_ready")
                return
            remaining = PETS_LIMIT - wallet["gained"]
            if source == "hunt":
                min_cost = min(live_costs) if live_costs else 0
                max_cost = max(live_costs) if live_costs else 0
                if min_cost and wallet["balance"] >= min_cost:
                    self._finish_pets("rejected", "当前 Pets 已足够送箱，已取消自动补 Pets",
                                      reason="cancelled")
                    return
                if min_cost:
                    min_needed = min_cost - wallet["balance"]
                    max_needed = max_cost - wallet["balance"]
                    if remaining < min_needed:
                        self._finish_pets(
                            "rejected", f"增加失败：已接近上限，最多还能加 {max(0, remaining):,}",
                            reason="limit")
                        return
                    configured = request.get("configured", request["amount"])
                    request["amount"] = min(max(configured, max_needed), remaining)
                elif request["amount"] > remaining:
                    self._finish_pets(
                        "rejected", f"增加失败：已接近上限，最多还能加 {max(0, remaining):,}",
                        reason="limit")
                    return
            elif source == "pawpass":
                min_needed = max(1, int(request.get("min_needed", 1) or 1))
                if remaining < min_needed:
                    self._finish_pets(
                        "rejected",
                        f"PawPass 补点击失败：Pets 累计获取已接近上限，最多还能加 {max(0, remaining):,}",
                        reason="limit")
                    return
                request["amount"] = min(request["amount"], remaining)
            elif request["amount"] > remaining:
                self._finish_pets(
                    "rejected", f"增加失败：已接近上限，最多还能加 {max(0, remaining):,}",
                    reason="limit")
                return
            key = wallet["pets"], wallet["gained"], wallet["spent"]
            if request["quiet_key"] != key:
                request["quiet_key"], request["quiet_since"] = key, now
                return
            if now - request["quiet_since"] < PETS_QUIET_TIME:
                return
            # Publish submission atomically under self.lock before the write:
            # an ambiguous failure must never turn into a second increment, and
            # a concurrent UI disable/edit must win over a queued hunt top-up.
            with self.lock:
                if source == "hunt":
                    target_costs = request.get("target_costs")
                    selected = self._gift_selection_locked()
                    keep = (self.opts["hunt"] and self.opts["hunt_auto_pets"]
                            and self.opts["hunt_pets_amount"] is not None
                            and request.get("gen") == self._hunt_pets_gen
                            and bool(selected)
                            and (not target_costs
                                 or any(sid in selected for sid, _ in target_costs)))
                elif source == "pawpass":
                    keep = (self.opts["pawpass"]
                            and self.opts["pawpass_mode"] == PAWPASS_MODE_PETS
                            and request.get("gen") == self._pawpass_pets_gen
                            and not self._pawpass_pets_blocked)
                else:
                    keep = True
                if not keep or self.stop_flag.is_set() or self._pets_request is not request:
                    cancel_queued = True
                else:
                    cancel_queued = False
                    request.update(phase="submitted", before=wallet, sent_at=time.monotonic())
            if cancel_queued:
                if source == "hunt" and not self.stop_flag.is_set():
                    self._finish_pets("rejected", "已取消自动补 Pets", reason="cancelled")
                elif source == "pawpass" and not self.stop_flag.is_set():
                    self._finish_pets("rejected", "已取消 PawPass 自动补点击", reason="cancelled")
                return
            accepted = self.pipe.send(request["amount"])
            if not accepted:
                self._finish_pets(
                    "unknown", "未确认到账：发送中断，请核对游戏余额（不会自动重试）")
            else:
                self.emit("pets", busy=True,
                          text=("赛博活佛已发送自动补 Pets，正在确认余额…"
                                if source == "hunt"
                                else "PawPass 已发送补点击请求，正在确认…"
                                if source == "pawpass"
                                else "已发送，正在确认余额…"),
                          level="muted")
            return
        before = request["before"]
        if wallet["pets"] != before["pets"] or not wallet["initialized"]:
            self._finish_pets("unknown", "未确认到账：游戏状态已变化，请核对余额（不会自动重试）")
            return
        gained = wallet["gained"] - before["gained"]
        if (gained == request["amount"] and wallet["spent"] == before["spent"]
                and wallet["balance"] - before["balance"] == request["amount"]):
            prefix = ("赛博活佛：Pets 已自动增加" if source == "hunt"
                      else "PawPass：已通过 Pets 增额补齐点击" if source == "pawpass"
                      else "Pets 已增加")
            self._finish_pets(
                "confirmed", f"{prefix} +{request['amount']:,}"
                f"（{before['balance']:,} → {wallet['balance']:,}）",
                before=before["balance"], balance=wallet["balance"])
        elif gained > request["amount"] or wallet["spent"] != before["spent"]:
            self._finish_pets(
                "unknown", f"未确认到账：期间有其他收支，当前余额 {wallet['balance']:,}，请核对")
        elif now - request["sent_at"] >= PETS_CONFIRM_TIMEOUT:
            self._finish_pets(
                "unknown", f"未确认到账：确认超时，当前余额 {wallet['balance']:,}，请核对")

    def set_opt(self, **kw):
        rejected_exchange = False
        paused_pawpass_taps = False
        with self.lock:
            if kw.get("exchange") and (
                    self._exchange_health_active or self._exchange_warning_at is not None):
                kw["exchange"] = False
                rejected_exchange = True
            if "gift_members" in kw:
                current_ids = {m["steam_id"] for m in self.members}
                kw["gift_members"] = frozenset(kw["gift_members"]) & current_ids
            selection_changed = (
                kw.get("gift_members", self.opts["gift_members"]) != self.opts["gift_members"]
                or kw.get("gift_all", self.opts["gift_all"]) != self.opts["gift_all"])
            if ("no_cooldown" in kw
                    and bool(kw["no_cooldown"]) != self.opts["no_cooldown"]):
                self.restore_pending = not kw["no_cooldown"]
                self.restore_retry_at = 0.0
                self.last_pin = -float("inf")
            if "taps" in kw:
                new_taps = bool(kw["taps"])
                if not new_taps and self._pawpass_forced_taps:
                    self._pawpass_forced_taps = False
                    self._pawpass_taps_user_paused = True
                    paused_pawpass_taps = True
                elif new_taps:
                    self._pawpass_taps_user_paused = False
            prev_hunt = self.opts["hunt"]
            prev_auto = self.opts["hunt_auto_pets"]
            prev_amount = self.opts["hunt_pets_amount"]
            if "hunt_pets_amount" in kw and kw["hunt_pets_amount"] is not None:
                kw["hunt_pets_amount"] = parse_pets_amount(kw["hunt_pets_amount"])
            self.opts.update(kw)
            if ((prev_hunt and not self.opts["hunt"])
                    or (prev_auto and not self.opts["hunt_auto_pets"])
                    or self.opts["hunt_pets_amount"] != prev_amount):
                self._hunt_pets_gen += 1
            if "exchange" in kw:
                self.exchange_next = self.next_poll = 0.0
            if "hunt" in kw or "hunt_auto_pets" in kw:
                self.next_poll = 0.0
            if kw.get("hunt_auto_pets"):
                self.hunt_pets_cooldown_until = 0.0
                self.hunt_pets_streak = 0
            if selection_changed:
                self._emit_teammates_locked()
        if rejected_exchange:
            self.emit("opts", exchange=False)
        if paused_pawpass_taps:
            self.emit("log",
                      text="PawPass：检测到手动关闭自动点击，暂停自动补点（重新开启自动点击或切换为 Pets 增额补齐后继续）",
                      level="warn")

    def toggle_gift_all(self) -> bool:
        """Atomically flip whole-team gifting so rapid clicks cannot leave it stuck on."""
        with self.lock:
            enabled = not self.opts["gift_all"]
            self.opts["gift_all"] = enabled
            if enabled:
                self.opts["gift"] = True
            self._emit_teammates_locked()
        if enabled:
            self.emit("opts", gift=True)
        return enabled

    def _emit_teammates_locked(self):
        payload = {"members": [dict(m) for m in self.members],
                   "selected": (frozenset(m["steam_id"] for m in self.members)
                                if self.opts["gift_all"] else self.opts["gift_members"]),
                   "all_members": self.opts["gift_all"],
                   "connected": self.members_connected, "error": self.members_error}
        if payload != self._last_members_event:
            self._last_members_event = payload
            self.emit("teammates", **payload)

    def request_teammates_refresh(self):
        """The UI only requests a read; all Bridge access stays on the worker."""
        with self.lock:
            self.members_refresh_pending = True

    def _clear_teammates(self):
        with self.lock:
            self.members = []
            self.members_connected = False
            self.members_error = ""
            self.opts["gift_members"] = frozenset()
            self.members_refresh_pending = False
            self.last_members_read = None
            self._emit_teammates_locked()

    def _refresh_teammates(self):
        now = time.monotonic()
        with self.lock:
            requested = self.members_refresh_pending
            self.members_refresh_pending = False
        if not requested and self.last_members_read is not None and now - self.last_members_read < 2:
            return
        self.last_members_read = now
        try:
            # Cheap current-team read, independent of the gift-button scan.
            members = {m["steam_id"]: {"steam_id": m["steam_id"], "name": m["name"]}
                       for m in self.bridge.teammates() if m["steam_id"]}
            if self.stop_flag.is_set():
                return
            with self.lock:
                self.members = sorted(members.values(), key=lambda m: m["steam_id"])
                self.members_connected = True
                self.members_error = ""
                self.opts["gift_members"] &= frozenset(members)
                self._emit_teammates_locked()
        except Exception as exc:
            # A failed roster read must not reset the auto-open connection.
            # Keep the last snapshot, but block new gifts until a read succeeds.
            with self.lock:
                error = f"读取队友失败：{exc}"
                changed = error != self.members_error
                self.members_connected = True
                self.members_error = error
                self._emit_teammates_locked()
            if changed:
                self.emit("log", text=error, level="warn")
        if (requested and not self.stop_flag.is_set() and not self.members_error
                and self._gift_selection()):
            try:
                self.bridge.gift_buttons(max_age=0)
                self.gift_attempts.clear()
                self.gift_member_attempts.clear()
                self.gift_note_reason = ""
            except Exception as exc:
                self.emit("log", text=f"刷新队友箱子失败：{exc}", level="warn")

    def _gift_selection(self):
        with self.lock:
            return self._gift_selection_locked()

    def _gift_selection_locked(self):
        if not self.members_connected or self.members_error:
            return frozenset()
        if self.opts["hunt"]:
            return (frozenset(m["steam_id"] for m in self.members)
                    if self.hunt_phase == "gifting" else frozenset())
        if not self.opts["gift"]:
            return frozenset()
        return (frozenset(m["steam_id"] for m in self.members) if self.opts["gift_all"]
                else self.opts["gift_members"])

    def _hunt_note(self, text, level="muted", *, log=True):
        if text != self._hunt_status:
            self._hunt_status = text
            self.emit("hunt", text=text, rooms=self.hunt_rooms)
            if log:
                self.emit("log", text="赛博活佛：" + text, level=level)

    def _hunt_reset(self):
        self.hunt_phase = "idle"
        self.hunt_action = ""
        self.hunt_open_turn = True
        self.hunt_lobby = 0
        self.hunt_target = 0
        self.hunt_search_after = 0.0
        self.hunt_picker.clear_pool()
        self.hunt_seen.clear()
        self.hunt_unready.clear()
        self.hunt_loaded_at = None
        self.hunt_loading_since = None
        self.hunt_idle_at = None
        self.hunt_last_gift_at = None
        self.hunt_flags.clear()
        self.hunt_pets_cooldown_until = 0.0
        self.hunt_pets_streak = 0
        self.hunt_pets_reserved = False
        self._hunt_status = ""

    def _hunt_entered(self, lobby, now):
        self.hunt_phase = "gifting"
        self.hunt_lobby = lobby
        self.hunt_picker.entered(lobby, now)
        self.hunt_target = 0
        self.hunt_rooms += 1
        self.hunt_seen.clear()
        self.hunt_unready.clear()
        self.hunt_roster = frozenset()
        self.hunt_loading_since = now
        self.hunt_loaded_at = None
        self.hunt_idle_at = None
        self.hunt_gifts_before = self.gifts
        self.hunt_last_gift_at = None
        self.hunt_flags.clear()
        self.hunt_pets_streak = 0
        self.hunt_pets_reserved = False
        self.hunt_stable_at = self.hunt_progress_at = now
        self.last_members_read = None
        self.gift_attempts.clear()
        self.gift_member_attempts.clear()
        self.bridge.invalidate_gifts()
        self._hunt_note(f"已进入第 {self.hunt_rooms} 个房间", "good")

    def _maybe_queue_hunt_pets(self, st, costs, now, *, target_costs=()):
        """Queue an automatic Pets top-up for hunt mode when enabled and safe.

        Returns None when the room should wait for Pets; otherwise returns the
        plain-Chinese reason to log before leaving the room.
        """
        positive_costs = [cost for cost in costs if cost > 0]
        if not positive_costs:
            return "当前 Pets 不够送箱，准备换房"
        min_cost = min(positive_costs)
        max_cost = max(positive_costs)
        min_needed = min_cost - st["balance"]
        max_needed = max_cost - st["balance"]
        if min_needed <= 0:
            return "当前 Pets 不够送箱，准备换房"
        gained = st.get("gained", st["balance"] + st["spent"])
        remaining = PETS_LIMIT - gained
        emit_disable = False
        with self.lock:
            if (not self.opts["hunt"] or not self.opts["hunt_auto_pets"]
                    or self.stop_flag.is_set()):
                return "当前 Pets 不够送箱，准备换房"
            if self._pets_request is not None:
                self.hunt_progress_at = now
                return None
            if (self.exchange_pending or self._exchange_reconcile
                    or self._exchange_health_active
                    or self._exchange_warning_at is not None):
                return "当前 Pets 不够送箱，准备换房"
            if (not self.pets_available or now < self.hunt_pets_cooldown_until
                    or self.hunt_pets_streak >= 1):
                return "当前 Pets 不够送箱，准备换房"
            configured = self.opts["hunt_pets_amount"]
            if configured is None:
                return "当前 Pets 不够送箱，顶部增加数量无效，准备换房"
            if remaining < min_needed:
                emit_disable = self.opts["hunt_auto_pets"]
                self.opts["hunt_auto_pets"] = False
                self._hunt_pets_gen += 1
            else:
                amount = min(max(configured, max_needed), remaining)
                self._pets_request = {
                    "amount": amount,
                    "phase": "queued",
                    "created": now,
                    "quiet_key": None,
                    "quiet_since": 0.0,
                    "source": "hunt",
                    "configured": configured,
                    "target_costs": tuple(target_costs),
                    "lobby": self.hunt_lobby,
                    "gen": self._hunt_pets_gen,
                }
        if emit_disable:
            self.emit("opts", hunt_auto_pets=False)
            return "Pets 累计获取已接近上限，无法自动补充，已关闭自动补 Pets"
        self.hunt_progress_at = now
        if self.hunt_idle_at is not None:
            self.hunt_idle_at = now
        self.emit("pets", busy=True, text=f"赛博活佛自动增加 +{amount:,} Pets…", level="muted")
        self._hunt_note(f"Pets 不够送箱，自动增加 +{amount:,} Pets…", "warn")
        return None

    def _hunt_loop(self, st):
        """Advance room work between serialized chest requests."""
        with self.lock:
            enabled = self.opts["hunt"]
        if not enabled or self.stop_flag.is_set():
            if self.hunt_action:
                self.bridge.cancel_open()
            if self.hunt_phase != "idle":
                try:
                    self.bridge.cancel_lobby_search()
                except Exception as exc:
                    self.emit("log", text=f"取消选房失败：{friendly_error(str(exc))}", level="warn")
                self._hunt_reset()
                self.emit("hunt", text="已停止", rooms=self.hunt_rooms)
            return False
        try:
            return self._hunt_step(st)
        except Exception as exc:
            if self.hunt_action:
                self.bridge.cancel_open()
                self.bridge.invalidate_lobby()
            self.hunt_action = ""
            try:
                self.bridge.cancel_lobby_search()
            except Exception as cleanup_error:
                self.emit("log", text=f"取消选房失败：{friendly_error(str(cleanup_error))}", level="warn")
            self.hunt_picker.rejected(self.hunt_target, time.monotonic())
            self.hunt_target = 0
            self.hunt_phase = "retry"
            self.hunt_deadline = time.monotonic() + HUNT_RETRY
            self._hunt_note(f"换房失败（{friendly_error(str(exc))}），15 秒后重试", "warn")
            return True

    def _hunt_step(self, st):
        now = time.monotonic()
        if self.hunt_action:
            stats = self.bridge.stats()
            if stats.get("clicked"):
                action = self.hunt_action
                if stats.get("exception"):
                    stage = {"leave": "离开当前房间", "reset": "准备随机入房",
                             "search": "搜索房间",
                             "join": "进入随机房间"}[action]
                    raise RuntimeError(f"{stage}出错（0x{stats['exception']:X}）")
                self.hunt_action = ""
                self.hunt_phase = {"leave": "wait_leave", "reset": "join",
                                   "search": "wait_search",
                                   "join": "wait_join"}[action]
                self.hunt_deadline = now + HUNT_JOIN_TIMEOUT
            elif now - self.hunt_armed_at >= 4.0:
                raise TimeoutError("游戏未响应换房操作")
            return True
        if self.hunt_phase == "retry" and now < self.hunt_deadline:
            return True
        lobby = self.bridge.lobby_id()
        if self.hunt_phase == "idle":
            if not self.bridge.prepare_lobby():
                self._hunt_note("正在连接房间功能…", log=False)
                return True
            self.hunt_phase = "leave" if lobby else "reset"
            if lobby:
                self.hunt_picker.entered(lobby, now)
        elif self.hunt_phase == "retry":
            if lobby:
                self._hunt_entered(lobby, now)
            else:
                self.hunt_phase = "reset"
        if lobby and self.hunt_phase in ("join", "wait_search"):
            self.hunt_picker.entered(lobby, now)
            self.hunt_target = 0
            self.bridge.cancel_lobby_search()
            self.hunt_phase = "leave"
        if self.hunt_phase == "wait_leave":
            if not lobby:
                self.hunt_phase = "reset"
            elif now >= self.hunt_deadline:
                raise TimeoutError("离开房间超时")
            return True
        if self.hunt_phase == "wait_join":
            if lobby:
                self._hunt_entered(lobby, now)
            elif now >= self.hunt_deadline:
                raise TimeoutError("暂未找到可加入的房间")
            return True
        if self.hunt_phase == "wait_search":
            rooms = self.bridge.lobby_search_result()
            if rooms is None:
                if now >= self.hunt_deadline:
                    raise TimeoutError("搜索房间超时")
                return True
            self.hunt_picker.update(rooms, now)
            self.hunt_target = self.hunt_picker.choose(now)
            self.hunt_phase = "join"
            if not self.hunt_target:
                self.hunt_search_after = now + HUNT_RETRY
                self._hunt_note(
                    f"暂无可进房间（候选 {self.hunt_picker.total} 间），15 秒后重试")
            else:
                self._hunt_note(
                    f"已找到可用房间（候选 {self.hunt_picker.total} 间）", log=False)
            return True
        if self.hunt_phase == "gifting":
            if lobby != self.hunt_lobby:
                if lobby:
                    self._hunt_entered(lobby, now)
                else:
                    self.hunt_phase = "reset"
                return True
            if (self.hunt_loaded_at is None and self.hunt_loading_since is not None
                    and now - self.hunt_loading_since >= HUNT_LOAD_TIMEOUT):
                self._hunt_note(f"队友加载等待超时，本房已送 {self.gifts - self.hunt_gifts_before} 箱，"
                                "准备换房", "warn")
                self.hunt_phase = "leave"
                return True
            # Discovery and lobby metadata can churn forever. Only a paid gift
            # extends this deadline; _tick finishes any pending gift first.
            if self.hunt_idle_at is not None and now - self.hunt_idle_at >= HUNT_IDLE_TIMEOUT:
                self._hunt_note(f"连续 {HUNT_IDLE_TIMEOUT:.0f} 秒无送箱进展，"
                                f"本房已送 {self.gifts - self.hunt_gifts_before} 箱，准备换房",
                                "warn")
                self.hunt_phase = "leave"
        if self.hunt_phase == "gifting":
            if self.members_error or not self.members_connected:
                self._hunt_note("等待队友列表恢复", log=False)
                return True
            roster = frozenset(m["steam_id"] for m in self.members)
            if roster != self.hunt_roster:
                self.hunt_roster = roster
                self.hunt_stable_at = now
                if self.hunt_loading_since is None:
                    self.hunt_loading_since = now
            loaded = self.bridge.lobby_loaded(lobby)
            if self.hunt_loaded_at is None and (
                    not loaded or now - self.hunt_stable_at < HUNT_SETTLE):
                if self.hunt_loading_since is None:
                    self.hunt_loading_since = now
                if now - self.hunt_loading_since < HUNT_LOAD_TIMEOUT:
                    self._hunt_note(f"等待队友加载（{len(roster)} 人）", log=False)
                    return True
                self._hunt_note(f"队友加载等待超时，本房已送 {self.gifts - self.hunt_gifts_before} 箱，"
                                "准备换房", "warn")
                self.hunt_phase = "leave"
                return True
            if self.hunt_loaded_at is None:
                self.hunt_loaded_at = self.hunt_idle_at = now
            if self.hunt_loading_since is not None:
                self.hunt_progress_at = now
                self.hunt_loading_since = None
                self.bridge.invalidate_gifts()
            flags = self.bridge.lobby_chest_flags(lobby, roster)
            if flags != self.hunt_flags:
                newly_ready = {key for key, ready in flags.items()
                               if ready is True and self.hunt_flags.get(key) is not True
                               and key not in self.hunt_seen}
                self.hunt_flags = dict(flags)
                if newly_ready:
                    self.hunt_unready.difference_update(
                        key for key in tuple(self.hunt_unready) if key[:2] in newly_ready)
                    for key in tuple(self.gift_attempts):
                        if key[:2] in newly_ready:
                            del self.gift_attempts[key]
                    self.hunt_progress_at = now
            # Lobby flags may lag behind the visible slots. Always discover
            # buttons and let the main-thread chest guard verify availability.
            buttons = self.bridge.gift_buttons() if roster else []
            if self.stop_flag.is_set() or (roster and not self._gift_selection()):
                return True
            now = time.monotonic()
            available = self._gift_candidates(buttons, roster, hunting=True)
            if available:
                prices = {s["name"]: s["price"] for s in st["shops"] if s["instance"]}
                priced = [(b, prices.get("emote" if b["type"] else "normal", 0)) for b in available]
                costs = [cost for _, cost in priced]
                if (not any(0 < cost <= st["balance"] for cost in costs)
                        and not self.bridge.gift_scan_complete()):
                    self.hunt_progress_at = now
                    self._hunt_note("继续检查房内可送箱子…", log=False)
                    return True
                if not any(cost > 0 for cost in costs):
                    self._hunt_note("箱子价格尚未就绪，准备换房", "warn")
                elif not any(0 < cost <= st["balance"] for cost in costs):
                    target_costs = tuple((b["steam_id"], cost) for b, cost in priced if cost > 0)
                    fallback = self._maybe_queue_hunt_pets(
                        st, costs, now, target_costs=target_costs)
                    if fallback is None:
                        return True
                    self._hunt_note(fallback, "warn")
                elif now - self.hunt_progress_at < HUNT_STALL_TIMEOUT:
                    self._hunt_note(f"正在检查房内 {len(roster)} 位队友的箱子"
                                    f"（本房已送 {self.gifts - self.hunt_gifts_before} 箱）",
                                    log=False)
                    if self._ensure_open_ready() and not self.stop_flag.is_set():
                        self._gift_loop(st)
                    return True
                else:
                    self._hunt_note("当前房间暂未能送出箱子，准备换房", "warn")
            else:
                if roster and not self.bridge.gift_scan_complete():
                    self.hunt_progress_at = now
                    self._hunt_note("正在查找房内可送箱子…", log=False)
                    return True
                rejected_ready = {
                    (b["steam_id"], b["type"]) for b in buttons
                    if self._gift_key(b) in self.hunt_unready
                    and (b.get("ready") is True
                         or flags.get((b["steam_id"], b["type"])) is True)
                }
                if rejected_ready:
                    self._hunt_note(f"房内 {len(rejected_ready)} 个箱子暂不可送，准备换房", "warn")
                else:
                    self._hunt_note("没有可送箱子，直接换房")
            self._hunt_note(f"本房已送 {self.gifts - self.hunt_gifts_before} 箱，准备换房")
            self.hunt_phase = "leave"
        if self.hunt_phase in ("leave", "reset", "join"):
            if not self.pipe.ready or not self._ensure_open_ready():
                return True
            with self.lock:
                if not self.opts["hunt"] or self.stop_flag.is_set():
                    return True
            action = self.hunt_phase
            if action == "leave" and self.hunt_last_gift_at is not None:
                if now - self.hunt_last_gift_at < HUNT_LEAVE_DWELL:
                    self._hunt_note("等待送箱同步后再换房…", log=False)
                    return True
            if action == "join":
                if self.hunt_target and now - self.hunt_picker.updated_at >= POOL_TTL:
                    self.hunt_target = 0
                if not self.hunt_target:
                    self.hunt_target = self.hunt_picker.choose(now)
                if not self.hunt_target:
                    if now < self.hunt_search_after:
                        return True
                    action = "search"
            armed = (self.bridge.arm_lobby(action, lobby=self.hunt_target)
                     if action == "join" else self.bridge.arm_lobby(action))
            if armed:
                with self.lock:
                    enabled = self.opts["hunt"] and not self.stop_flag.is_set()
                if not enabled:
                    self.bridge.cancel_open()
                    return True
                self.hunt_action = action
                self.hunt_armed_at = now
                self._suppress_tap = True
                if not self.pipe.send(1):
                    raise RuntimeError("未能发送换房请求")
                self._hunt_note({"leave": "正在离开当前房间…", "reset": "准备进入随机房间…",
                                 "search": "正在搜索可用房间…",
                                 "join": "正在进入随机房间…"}[action], log=False)
            return True
        return True

    def request_cooldown_restore(self):
        """Ask the worker to restore this session's original chest cooldown.

        The UI thread cannot touch game memory safely, and doing it inline
        here would also write while the loop holds the same fields. The flag
        is read on the next pass, which is at most one tick away.
        """
        with self.lock:
            self.restore_pending = True
            self.restore_retry_at = 0.0

    def _pin_cooldown(self, shops):
        self.bridge.clear_cooldown(shops)

    def _restore_cooldown(self):
        changed = [a for a in self.bridge.restore_cooldown()
                   if a["was_refresh"] != a["now_refresh"]]
        if changed:
            values = "、".join(f"{chest_name(a['name'])} {a['now_refresh']} 秒" for a in changed)
            self.emit("log", text=f"冷却已还原：下次开箱后按你原本的设置计时（{values}）",
                      level="good")
        else:
            self.emit("log", text="当前宝箱没有需要还原的冷却设置", level="muted")

    def _restore_cooldown_if_due(self):
        with self.lock:
            restore = (self.restore_pending and not self.opts["no_cooldown"]
                       and time.monotonic() >= self.restore_retry_at)
            if restore:
                self.restore_pending = False
        if not restore:
            return False
        try:
            self._restore_cooldown()
        except Exception as exc:
            with self.lock:
                self.restore_pending = not self.opts["no_cooldown"]
                self.restore_retry_at = time.monotonic() + 1.0
            self.emit("log", text=f"还原冷却失败，稍后重试：{exc}", level="bad")
        return True

    def _sync_cooldown(self, st):
        changed = self._restore_cooldown_if_due()
        if self.stop_flag.is_set():
            return st
        if self.exchange_pending or self._exchange_reconcile:
            return self.bridge.state() if changed and not self.stop_flag.is_set() else st
        now = time.monotonic()
        with self.lock:
            pin = self.opts["no_cooldown"] and now - self.last_pin >= 0.8
            if pin:
                # Set before the call so a concurrent switch change can reset it.
                self.last_pin = now
        if pin:
            self._pin_cooldown(st["shops"])
            changed = True
            if self.stop_flag.is_set():
                return st
            # Turning off during a remote write must restore before arming.
            self._restore_cooldown_if_due()
        return self.bridge.state() if changed and not self.stop_flag.is_set() else st

    def _close_session(self):
        with self.lock:
            self.pets_available = False
            self.arrange_available = False
            arrange_was_pending = self._arrange_request is not None
            self._arrange_request = None
            self._arrange_auto_sync = None
            self._arrange_can_undo = False
            submitted = self._pets_request and self._pets_request["phase"] == "submitted"
        if arrange_was_pending:
            self.emit("arrange", busy=False, can_undo=False, text="连接已断开，排布已取消", level="warn")
        else:
            self.emit("arrange", busy=False, can_undo=False, text="", level="muted")
        self._arrange_reflow_seen = None
        self._arrange_active_pattern = None
        self._arrange_active_text = ""
        self._arrange_last_poll = -float("inf")
        self._chat_last_poll = -float("inf")
        self._chat_retry_at = 0.0
        self._chat_error_noted = False
        self._chat_last_banner_lobby = 0
        with self.lock:
            self._consumable_sync_req = None
            self._consumable_dirty = bool(self.opts.get("consumable_lock"))
        self._consumable_last_poll = -float("inf")
        self._consumable_inv_read_at = -float("inf")
        self._consumable_retry_at = 0.0
        self._consumable_error_noted = False
        self._consumable_items = []
        self._consumable_protected = 0
        self._consumable_last_seq = 0
        self._consumable_identity = None
        self._consumable_logged_items = set()
        self._consumable_last_emit = None
        self.emit("consumable", active=False, watcher_running=False, hooked=0,
                  protected=0, inventory_ready=False, live=False, error="", items=[])
        released_pawpass_taps = False
        with self.lock:
            self._pawpass_sync_req = None
            self._pawpass_dirty = bool(self.opts.get("pawpass"))
            self._pawpass_pets_gen += 1
            if self._pawpass_forced_taps:
                self._pawpass_forced_taps = False
                self.opts["taps"] = False
                released_pawpass_taps = True
            self._pawpass_taps_user_paused = False
            pawpass_mode = self.opts.get("pawpass_mode", PAWPASS_MODE_PETS)
        self._pawpass_last_poll = -float("inf")
        self._pawpass_passive_read_at = -float("inf")
        self._pawpass_retry_at = 0.0
        self._pawpass_claim_cooldown_until = 0.0
        self._pawpass_error_noted = False
        self._pawpass_passes = []
        self._pawpass_ready = False
        self._pawpass_identity = None
        self._pawpass_claim_req = None
        self._pawpass_refresh_req = None
        self._pawpass_pets_blocked = False
        self._pawpass_pets_block_reason = ""
        self._pawpass_pets_cooldown_until = 0.0
        self._pawpass_status_key = None
        self._pawpass_last_action = ""
        self._pawpass_last_emit = None
        if released_pawpass_taps:
            self.emit("opts", taps=False)
        self.emit("pawpass", active=False, mode=pawpass_mode, watcher_running=False,
                  ready=False, live=False, claiming=False, claimed_session=self._pawpass_claimed_session,
                  action="", status_text="", status_level="muted", error="", passes=[])
        self._finish_pets(
            "unknown" if submitted else "rejected",
            "未确认到账：连接已断开，请核对余额"
            if submitted else "已取消增加 Pets",
            reason="disconnect")
        if self.exchange_pending:
            self._exchange_reconcile = True
            self.emit("exchange_log", text="连接已断开，游戏会继续处理本次合成，重连后将自动核对",
                      level="warn")
        if self._exchange_health_active:
            self.emit("recovery", active=False)
            self._exchange_health_active = False
        self.exchange_pending = self.exchange_dispatch = False
        self.exchange_armed_at = 0.0
        self.exchange_next = 0.0
        self._exchange_note = None
        # Bridge.close restores our cooldown changes and closes its handle even
        # when restoration fails. A pipe failure must not skip bridge cleanup.
        for resource, name in ((self.bridge, "游戏连接"), (self.pipe, "点击通道")):
            try:
                resource.close()
            except Exception as exc:
                self.emit("log", text=f"清理{name}失败：{exc}", level="bad")
        self.open_pending = self.gift_pending = False
        self.open_armed_at = self.open_clicked_at = self.gift_armed_at = 0.0
        self.open_before = self.gift_before = 0
        self.open_name = self.gift_kind = self.gift_name = ""
        self.open_instance = 0
        self.open_idle_since = None
        self.open_wait_noted = False
        self._clear_teammates()
        self.last_open = self.last_gift = self.retry_after = 0.0
        self.last_pin = -float("inf")
        self.next_tap = self.next_poll = 0.0
        self._tap_settings = None
        self._suppress_tap = False
        self.rhythm.reset()
        self.gift_target = None
        self.gift_attempts.clear()
        self.gift_member_attempts.clear()
        self.last_gift_note = 0.0
        self.gift_note_reason = ""
        self._last_attach_error = ""
        self._hunt_reset()
        self._open_ready = False
        self._install_retry_at = 0.0
        self._install_waiting = False
        self._token_counts = {"normal": None, "emote": None}
        self._tokens_read_at = -float("inf")
        self._token_tracker = TokenTracker()
        with self.lock:
            self.restore_pending = False
            self.restore_retry_at = 0.0
        self.emit("status", attached=False)

    def run(self):
        try:
            while not self.stop_flag.is_set():
                try:
                    self._tick()
                except Exception as exc:
                    if self.bridge.process_exited():
                        self.emit("log", text="游戏已退出，等待重新连接", level="muted")
                    else:
                        self.emit("log", text=f"后台线程出错（{exc}），正在重新连接", level="bad")
                    self._close_session()
                    self.stop_flag.wait(1.5)
        finally:
            self._close_session()

    def _ensure_open_ready(self, *, for_exchange=False):
        if time.monotonic() < self._install_retry_at:
            return False
        installed = self.bridge.install()
        if self.stop_flag.is_set():
            return False
        if not installed:
            self._open_ready = False
            self._install_retry_at = time.monotonic() + 1.5
            if not self._install_waiting:
                self.emit("exchange_log" if for_exchange else "log",
                          text=("合成功能尚未就绪，稍后自动重试" if for_exchange
                                else "开箱功能尚未就绪，稍后自动重试；点击不受影响"),
                          level="warn")
            self._install_waiting = True
            return False
        self._open_ready = True
        if self._install_waiting:
            self.emit("exchange_log" if for_exchange else "log",
                      text=("合成功能已就绪" if for_exchange else "开箱功能已就绪，已按当前开关恢复"),
                      level="good")
        self._install_waiting = False
        return True

    def _chests_with_tokens(self, shops):
        now = time.monotonic()
        if now - self._tokens_read_at >= 1.0:
            self._tokens_read_at = now
            try:
                self._token_counts = self.bridge.chest_tokens()
            except Exception:
                self._token_counts = {"normal": None, "emote": None}
            now = time.monotonic()
            for change in self._token_tracker.observe(self._token_counts, now, time.time()):
                self.emit("log", text=f"{chest_name(change['name'])}补充了 "
                          f"+{change['gain']} 次（{change['before']} → {change['after']}）",
                          level="good", timestamp=change["at"])
        wall_time = time.time()
        return [dict(shop, tokens=self._token_counts.get(shop["name"]),
                     token_history=self._token_tracker.snapshot(shop["name"], now, wall_time))
                for shop in shops]

    def _tap_and_wait(self, skip_tap=False, poll_done=True):
        with self.lock:
            opts = dict(self.opts)
            arrange_fast = (self._arrange_request is not None
                            and self._arrange_request["phase"] == "dispatched")
            consumable_fast = (self._consumable_sync_req is not None
                               and self._consumable_sync_req["phase"] == "dispatched")
            pawpass_fast = (self._pawpass_sync_req is not None
                            and self._pawpass_sync_req["phase"] == "dispatched")
            fast_wait = arrange_fast or consumable_fast or pawpass_fast
            skip_tap = skip_tap or self._pets_request is not None or fast_wait
        now = time.monotonic()
        settings = (opts["taps"], opts["rate"], opts["simulate"])
        if settings != self._tap_settings:
            self.rhythm.reset()
            self.next_tap = now
            self._tap_settings = settings
        period = max(0.05, 1.0 / max(opts["rate"], 1.0))
        if fast_wait:
            period = 0.05
        if opts["simulate"] and poll_done:
            self.next_poll = now + period
        if (opts["taps"] and not skip_tap and not self.stop_flag.is_set()
                and (not opts["simulate"] or now >= self.next_tap)):
            accepted = self.pipe.send(1)
            if opts["simulate"]:
                self.next_tap = now + (self.rhythm.delay(max(opts["rate"], 1.0), True)
                                       if accepted else min(0.05, period))
        if opts["simulate"]:
            wake = self.next_poll
            if opts["taps"] and not skip_tap:
                wake = min(wake, self.next_tap)
            if fast_wait:
                wake = min(wake, time.monotonic() + 0.05)
            self.stop_flag.wait(max(0.001, wake - time.monotonic()))
        else:
            self.stop_flag.wait(period)

    def _tick(self):
        if self.stop_flag.is_set():
            return
        with self.lock:
            opts = dict(self.opts)
            pets_pending = self._pets_request is not None
            arrange_pending = (self._arrange_request is not None
                               or self._arrange_auto_sync is not None)
            consumable_pending = (self._consumable_dirty
                                  or self._consumable_sync_req is not None)
            pawpass_pending = (self._pawpass_dirty
                               or self._pawpass_sync_req is not None
                               or self._pawpass_claim_req is not None
                               or self._pawpass_refresh_req is not None)
            restore_due = (self.restore_pending and not opts["no_cooldown"]
                           and time.monotonic() >= self.restore_retry_at)
        settings = (opts["taps"], opts["rate"], opts["simulate"])
        if (opts["simulate"] and self.bridge.attached and settings == self._tap_settings
                and not pets_pending and not arrange_pending and not consumable_pending
                and not pawpass_pending
                and not restore_due and time.monotonic() < self.next_poll):
            if opts["taps"] and time.monotonic() >= self.next_tap:
                self.pipe.connect()
            self._tap_and_wait(poll_done=False)
            return
        self._suppress_tap = False
        if not self.bridge.attached:
            if self.members_connected:
                self._clear_teammates()
            attached = self.bridge.attach()
            if self.stop_flag.is_set():
                return
            if not attached:
                self._clear_teammates()
                err = self.bridge.last_error
                if err != self._last_attach_error:
                    self._last_attach_error = err
                    self.emit("status", attached=False, error=err,
                              waiting=self.bridge.waiting_for_game)
                self.pipe.close()
                self.stop_flag.wait(1.5)
                return
            self._last_attach_error = ""
            with self.lock:
                if self.opts.get("consumable_lock"):
                    self._consumable_dirty = True
                if self.opts.get("pawpass"):
                    self._pawpass_dirty = True
            self.emit("status", attached=True)

        st = self.bridge.state()
        if self.stop_flag.is_set():
            return
        with self.lock:
            self.pets_available = bool(st.get("pets"))
            self.arrange_available = True
        st = self._sync_cooldown(st)
        if self.stop_flag.is_set():
            return
        with self.lock:
            no_cooldown = self.opts["no_cooldown"]
        self.emit("state", shops=self._chests_with_tokens(st["shops"]),
                  balance=st["balance"], spent=st["spent"],
                  no_cooldown=no_cooldown, pets_ready=bool(st.get("pets")))
        self._refresh_teammates()
        if self.stop_flag.is_set():
            return
        self._poll_chat()
        if self.stop_flag.is_set():
            return
        self._service_arrange_housekeeping()
        self._consumable_apply_config()
        if self.stop_flag.is_set():
            return
        self._poll_consumable()
        if self.stop_flag.is_set():
            return
        self._pawpass_apply_config()
        if self.stop_flag.is_set():
            return
        self._poll_pawpass(st)
        if self.stop_flag.is_set():
            return
        with self.lock:
            opts = dict(self.opts)
            pets_pending = self._pets_request is not None
            arrange_pending = (self._arrange_request is not None
                               or self._arrange_auto_sync is not None)
            arrange_dispatched = (self._arrange_request is not None
                                  and self._arrange_request["phase"] == "dispatched")
            consumable_pending = self._consumable_sync_req is not None
            consumable_dispatched = (self._consumable_sync_req is not None
                                     and self._consumable_sync_req["phase"] == "dispatched")
            pawpass_sync_pending = self._pawpass_sync_req is not None
            pawpass_sync_dispatched = (self._pawpass_sync_req is not None
                                       and self._pawpass_sync_req["phase"] == "dispatched")

        pending = self.open_pending or self.gift_pending
        if (opts["taps"] or opts["open"] or opts["hunt"]
                or opts["exchange"] or self.exchange_pending or self._exchange_reconcile
                or self._gift_selection() or pending or pets_pending or arrange_pending
                or consumable_pending or pawpass_sync_pending):
            self.pipe.connect()
            if self.stop_flag.is_set():
                return
        # Finish an earlier request even if its switch was turned off. Never
        # arm both paths against the same balance/spent snapshot.
        skip_tap = False
        if self.open_pending:
            self._open_loop(st)
        elif self.gift_pending:
            skip_tap = self._gift_loop(st)
        if self.stop_flag.is_set():
            return

        if consumable_dispatched and self._consumable_loop():
            self._tap_and_wait(skip_tap=True)
            return

        if pawpass_sync_dispatched and self._pawpass_sync_loop():
            self._tap_and_wait(skip_tap=True)
            return

        if arrange_dispatched and self._arrange_loop():
            self._tap_and_wait(skip_tap=True)
            return

        if self.exchange_pending or self._exchange_reconcile:
            with self.lock:
                queued_pets = (self._pets_request is not None
                               and self._pets_request["phase"] == "queued")
            if queued_pets:
                self._finish_pets("rejected", "合成正在等待确认，已取消本次增加 Pets",
                                  reason="exchange")
            self._exchange_loop(st)
            self._tap_and_wait(skip_tap=True)
            return

        with self.lock:
            pets_pending = self._pets_request is not None
        if pets_pending:
            if self.hunt_action:
                self._hunt_loop(st)
                if self.stop_flag.is_set():
                    return
                if self.hunt_action:
                    self._tap_and_wait(skip_tap=True)
                    return
            self._pets_loop(st)
            self._tap_and_wait(skip_tap=True)
            return

        if not pending and not self.hunt_action:
            if self._consumable_loop():
                self._tap_and_wait(skip_tap=True)
                return
            if self._pawpass_sync_loop():
                self._tap_and_wait(skip_tap=True)
                return
            self._sync_arrange_auto()
            if self._arrange_loop():
                self._tap_and_wait(skip_tap=True)
                return
            self._poll_arrange_reflow()

        if (not pending and not self.hunt_action
                and self._exchange_loop(st)):
            self._tap_and_wait(skip_tap=True)
            return

        if not pending and (opts["hunt"] or self.hunt_phase != "idle"):
            # Lobby actions share the shop dispatcher. A self-open must wait
            # for their receipt, then yield a turn so room work keeps moving.
            if (opts["hunt"] and opts["open"] and self.hunt_open_turn
                    and not (self.hunt_pets_reserved and self.hunt_phase == "gifting")
                    and self.hunt_phase != "idle" and not self.hunt_action
                    and self.pipe.ready and time.monotonic() >= self.retry_after):
                if self._ensure_open_ready() and not self.stop_flag.is_set():
                    self._open_loop(st)
                if self.stop_flag.is_set():
                    return
                if self.open_pending:
                    self.hunt_open_turn = False
                if self.open_pending or self._suppress_tap:
                    self._tap_and_wait(skip_tap=True)
                    return
            self.hunt_open_turn = True
            if self._hunt_loop(st):
                self._tap_and_wait(skip_tap=bool(self.hunt_action or self.gift_pending
                                               or self._suppress_tap))
                return

        if not pending:
            if opts["open"] or self._gift_selection():
                installed = self._ensure_open_ready()
                if self.stop_flag.is_set():
                    return
                if not installed:
                    self._tap_and_wait()
                    return
                # install may be slow; use the current switches for this tick.
                with self.lock:
                    opts = dict(self.opts)

            with self.lock:
                opts = dict(self.opts)

            if self.pipe.ready and time.monotonic() >= self.retry_after:
                if opts["open"]:
                    self._open_loop(st)
                if self.stop_flag.is_set():
                    return
                if opts["gift"] and not self.open_pending and time.monotonic() >= self.retry_after:
                    skip_tap = self._gift_loop(st)

        if self.stop_flag.is_set():
            return
        # A trigger is itself a tap. Keep continuous frames behind it.
        skip_tap = (skip_tap or self._suppress_tap
                    or (not pending and (self.open_pending or self.gift_pending)))
        self._tap_and_wait(skip_tap)

    def _exchange_status(self, text, level="muted"):
        key = (text, level, self.exchanges)
        if key != self._exchange_note:
            self._exchange_note = key
            self.emit("exchange", text=text, count=self.exchanges, level=level)
            self.emit("exchange_log", text=text, level=level)

    def _exchange_stop(self, text):
        with self.lock:
            enabled = self.opts["exchange"]
        if enabled:
            self.set_opt(exchange=False)
            self.emit("opts", exchange=False)
        self._exchange_status(text + "；已关闭自动合成，请核对后再开启", "bad")

    def _exchange_wait(self, now, snapshot=None, *, uncertain=False):
        """Keep the original batch reserved while making a stall visible."""
        if snapshot is not None:
            key = (snapshot.get("identity", snapshot.get("receiver", 0)),
                   snapshot["serial"])
            if key != self._exchange_wait_key:
                self._exchange_wait_key = key
                self._exchange_wait_since = self.exchange_armed_at or now
                self._exchange_warning_at = None
        if self._exchange_wait_since is None:
            self._exchange_wait_since = self.exchange_armed_at or now
        elapsed = max(0, now - self._exchange_wait_since)
        if (elapsed < EXCHANGE_STALL_AFTER and not uncertain
                and not self._exchange_health_active and self._exchange_warning_at is None):
            return False
        with self.lock:
            enabled = self.opts["exchange"]
        if enabled:
            self.set_opt(exchange=False)
            self.emit("opts", exchange=False)
        message = (
            f"合成等待超时（已等待 {int(elapsed) // 60} 分 {int(elapsed) % 60:02d} 秒），"
            "已自动暂停全部操作且不会重复提交。"
            "请退出 BongoCat，在 Steam 更新后重新启动，助手会自动重连并恢复其他功能。")
        if (self._exchange_warning_at is None
                or now - self._exchange_warning_at >= EXCHANGE_STALL_REMINDER):
            with self.lock:
                self._exchange_warning_at = now
                self._exchange_health_active = True
            self.emit("log", text=message, level="bad")
            self._exchange_status(message, "bad")
            self.emit("recovery", active=True, text=message)
        elif not self._exchange_health_active:
            # A connection reset must not hide an unresolved native batch.
            with self.lock:
                self._exchange_health_active = True
            self.emit("recovery", active=True, text=message)
        return True

    def _exchange_wait_finished(self):
        with self.lock:
            had_warning = self._exchange_warning_at is not None
            was_active = self._exchange_health_active
            self._exchange_wait_key = self._exchange_wait_since = None
            self._exchange_warning_at = None
            self._exchange_health_active = False
            if had_warning:
                self.opts["exchange"] = False
        if was_active:
            self.emit("recovery", active=False)
        if had_warning:
            self.emit("opts", exchange=False)
            self.emit("log", text="之前的合成已结束，其他功能已自动恢复；"
                      "自动合成保持关闭，核对库存后可重新开启", level="warn")

    def _exchange_loop(self, st):
        now = time.monotonic()
        with self.lock:
            enabled = self.opts["exchange"]
        if not self.exchange_pending and not self._exchange_reconcile:
            if (not enabled or now < self.exchange_next or self.open_pending
                    or self.gift_pending or self.hunt_action
                    or self._pawpass_claim_req is not None
                    or any(s.get("opening") or s.get("waiting_for_server")
                           for s in st["shops"])):
                return False
        try:
            snapshot = self.bridge.exchange_state()
            if self.stop_flag.is_set():
                return True
            state = snapshot["state"]
            if self.exchange_pending and self.exchange_dispatch:
                receipt = self.bridge.stats()
                if not receipt.get("clicked"):
                    if now - self.exchange_armed_at < DISPATCH_TIMEOUT:
                        return True
                    self.bridge.cancel_open()
                    receipt = self.bridge.stats()
                    if receipt.get("active"):
                        self._exchange_wait(now)
                        return True
                    # Read after cancellation so a completed Run cannot be mistaken
                    # for a request which never reached the game's main thread.
                    snapshot = self.bridge.exchange_state()
                    state = snapshot["state"]
                    if state != PENDING and not receipt.get("clicked"):
                        self.exchange_pending = self.exchange_dispatch = False
                        self._exchange_wait_finished()
                        self._exchange_stop("游戏未响应合成请求，为防重复未重试")
                        return True
                if receipt.get("exception"):
                    self.exchange_dispatch = False
                    if state == PENDING or state == UNKNOWN and snapshot.get("native_busy"):
                        self._exchange_wait(now, snapshot, uncertain=True)
                    else:
                        self.exchange_pending = False
                        self._exchange_wait_finished()
                        self._exchange_stop("合成过程出错，结果未确认")
                    return True
                self.exchange_dispatch = False

            key = snapshot.get("identity", snapshot.get("receiver", 0))
            completed = snapshot["Completed"]
            self._exchange_reconcile = False
            # The receiver outlives the helper; establish this run's starting count.
            previous = self.exchange_totals.setdefault(key, completed)
            if state == PENDING:
                self.exchange_pending = True
                if not self.exchange_armed_at:
                    self.exchange_armed_at = now
                if self._exchange_wait(now, snapshot):
                    return True
                self._exchange_status(
                    "正在合成 10 件重复道具，等待 Steam 确认…"
                    if snapshot.get("Submitted", 1) else "正在检查重复道具，准备合成…")
                if (not self._exchange_wait_noted
                        and now - self.exchange_armed_at >= WAIT_NOTICE_AFTER):
                    self._exchange_wait_noted = True
                    self.emit("exchange_log", text="合成处理较慢，继续等待结果，不重复提交",
                              level="warn")
                return True
            fault_key = (snapshot.get("identity", snapshot.get("receiver", 0)),
                         snapshot["serial"])
            if state == UNKNOWN and snapshot.get("native_busy"):
                self.exchange_pending, self.exchange_dispatch = True, False
                self._exchange_wait(now, snapshot, uncertain=True)
                return True
            self._exchange_wait_finished()
            if (state == UNKNOWN or state == FAILED
                    and (self.exchange_pending or self.exchange_fault != fault_key)):
                self.exchange_fault = fault_key
                self.exchange_pending = self.exchange_dispatch = False
                reason = {"native_exchange_failed": "合成未成功，道具未被消耗",
                          "inventory_result_uncertain": "无法确认合成后的库存变化"}.get(
                              snapshot["message"], snapshot["message"] or "合成结果未确认")
                self._exchange_stop(reason)
                return True

            if state == SUCCESS and completed > previous:
                self.exchanges += completed - previous
                self.exchange_totals[key] = completed
                output = snapshot["output"] or f"道具 #{snapshot['OutputId']}"
                ownership = {0: "新获得", 1: "重复获得"}.get(
                    snapshot.get("OutputOwnedBefore"), "新旧状态未知")
                self._exchange_status(
                    f"合成成功 #{self.exchanges}：[{ownership}] {output}", "good")

            if self.exchange_pending:
                self.exchange_pending = self.exchange_dispatch = False
                self.exchange_next = now + (2.0 if state == SUCCESS else 5.0)
                self.exchange_armed_at = 0.0
                self._exchange_wait_noted = False
                if state == IDLE:
                    self._exchange_status(
                        f"重复不足 10 件（装饰 {snapshot['CosmeticSpare']} / "
                        f"表情 {snapshot['EmoteSpare']}，每种留 1 件）")
                elif state == BLOCKED:
                    reason, _, item_id = snapshot["message"].partition(":")
                    if reason in ("missing_exchange_item", "exchange_definition_unavailable"):
                        self.exchange_next = now + 30.0
                        detail = (f"游戏缺少 #{item_id} 的道具信息"
                                  if reason == "missing_exchange_item"
                                  else "暂时无法读取合成配方")
                        self._exchange_status(f"{detail}，已跳过本次合成，稍后重试", "warn")
                    else:
                        detail = {
                            "inventory_loading": "库存刷新中，稍后检查",
                            "exchange_inactive": "等待游戏合成功能就绪",
                            "user_trash": "检测到游戏内正在使用回收站，等待完成后继续",
                        }.get(reason, "检测到游戏内正在手动合成，等待完成后继续")
                        self._exchange_status(detail)
                return True
            if not enabled:
                return False
            if not self.pipe.ready or not self._ensure_open_ready(for_exchange=True):
                return True
            with self.lock:
                if not self.opts["exchange"] or self.stop_flag.is_set():
                    return False
            if not self.bridge.arm_exchange():
                return True
            self.exchange_pending = self.exchange_dispatch = True
            self.exchange_armed_at = time.monotonic()
            self._exchange_wait_noted = False
            with self.lock:
                enabled = self.opts["exchange"]
            if not enabled or self.stop_flag.is_set():
                self.bridge.cancel_open()
                self._suppress_tap = True
                return True
            if not self.pipe.send(1):
                self.bridge.cancel_open()
                self._exchange_stop("未能发送合成请求，正在核对执行状态")
            return True
        except OSError:
            if self.exchange_pending or self._exchange_reconcile:
                if not self._exchange_wait(now):
                    self._exchange_status("正在重新确认合成状态，不会重复提交", "warn")
                return True
            self.exchange_next = now + 5.0
            return False
        except Exception as exc:
            if self.exchange_pending or self._exchange_reconcile:
                self._exchange_wait(now, uncertain=True)
            else:
                self._exchange_stop(f"合成出错：{friendly_error(str(exc))}")
            return self.exchange_pending or self._exchange_reconcile

    def _open_loop(self, st):
        now = time.monotonic()
        if self.open_pending:
            stats = self.bridge.stats()
            if self.stop_flag.is_set():
                return
            outcome = open_outcome(stats, st, self.open_instance, self.open_before)
            if outcome == "dispatching":
                if now - self.open_armed_at > DISPATCH_TIMEOUT:
                    self.bridge.cancel_open()
                    self.open_pending = False
                    self.retry_after = time.monotonic() + 4.0
                    self._open_ready = False
                    self._install_retry_at = 0.0
                    self.pipe.close()
                    self.emit("log", text=f"{chest_name(self.open_name)}：自动开箱未响应，正在重新连接",
                              level="warn")
                return
            if not self.open_clicked_at:
                self.open_clicked_at = now
            if outcome == "waiting":
                self.open_idle_since = None
                if not self.open_wait_noted and now - self.open_clicked_at >= WAIT_NOTICE_AFTER:
                    self.open_wait_noted = True
                    self.emit("log", text=f"{chest_name(self.open_name)}：游戏处理较慢，继续等待开箱结果",
                              level="warn")
                return
            if outcome == "unspent":
                if self.open_idle_since is None:
                    self.open_idle_since = now
                if now - self.open_idle_since < IDLE_GRACE:
                    return
            self.open_pending = False
            self.last_open = now
            if outcome == "exception":
                self.emit("log", text=f"{chest_name(self.open_name)}：开箱出错，已跳过本次",
                          level="bad")
            elif outcome == "changed":
                self.retry_after = now + 4.0
                self.emit("log", text=f"{chest_name(self.open_name)}：宝箱状态已变化，本次结果无法确认",
                          level="warn")
            elif outcome == "success":
                spent = st["spent"] - self.open_before
                self.opens += 1
                self.emit("log", text=f"{chest_name(self.open_name)} 开箱成功 #{self.opens}"
                          f"（-{spent:,} Pets）", level="good")
                self.emit("opens", count=self.opens)
            else:
                self.emit("log", text=f"{chest_name(self.open_name)}：开箱未扣费，本次不计数",
                          level="warn")
            return

        if self.gift_pending or now < self.retry_after or now - self.last_open < 2.0:
            return
        target = next((s for s in st["shops"] if s["instance"] and s["ready"]
                       and not s["opening"] and not s.get("waiting_for_server", False)
                       and s["price"] > 0
                       and st["balance"] >= s["price"]), None)
        if not target:
            return
        with self.lock:
            enabled = (self.opts["open"]
                       and (self.opts["no_cooldown"] or not self.restore_pending))
        if not enabled or not self.pipe.ready:
            return
        armed = self.bridge.arm(target["instance"])
        if self.stop_flag.is_set() or not armed:
            return
        with self.lock:
            enabled = (self.opts["open"]
                       and (self.opts["no_cooldown"] or not self.restore_pending))
        if not enabled:
            self.bridge.cancel_open()
            self._suppress_tap = True
            return
        self.last_open = self.open_armed_at = time.monotonic()
        self.open_clicked_at = 0.0
        self.open_before = st["spent"]
        self.open_name = target["name"]
        self.open_instance = target["instance"]
        self.open_idle_since = None
        self.open_wait_noted = False
        self.open_pending = True
        if not self.pipe.send(1):
            self.bridge.cancel_open()
            self.open_pending = False
            self.retry_after = time.monotonic() + 4.0
            self.emit("log", text=f"{chest_name(self.open_name)}：没能发出开箱请求，已取消",
                      level="warn")

    def _gift_note(self, reason, text, level="muted"):
        now = time.monotonic()
        if reason != self.gift_note_reason or now - self.last_gift_note >= 60:
            self.emit("log", text=text, level=level)
            self.last_gift_note = now
            self.gift_note_reason = reason

    @staticmethod
    def _gift_key(button):
        return button["steam_id"], button["type"], button["object"]

    def _gift_candidates(self, buttons, selected, *, hunting=False):
        return [b for b in buttons if b["steam_id"] in selected
                and (not b["clicked"] or b.get("reset_clicked") is True)
                and not b.get("gift_blocked", False) and b["type"] in (0, 1)
                and (hunting or b.get("ready") is not False)
                and (not hunting or (
                    (b["steam_id"], b["type"]) not in self.hunt_seen
                    and self._gift_key(b) not in self.hunt_unready))]

    def _defer_gift(self):
        if self.gift_target is not None:
            self.gift_attempts[self.gift_target] = time.monotonic() + 8.0
        self.gift_target = None

    def _gift_loop(self, st):
        """Isolate gift discovery failures from the auto-open path."""
        try:
            return self._gift_step(st)
        except Exception as exc:
            now = time.monotonic()
            target = f"（{self.gift_name}）" if self.gift_target is not None else ""
            self.bridge.cancel_gift()
            self._defer_gift()
            self.gift_pending = False
            self.retry_after = now + 4.0
            self._gift_note("error", f"帮队友开箱出错{target}：{exc}", level="warn")
            return True  # Do not trigger a partially armed request with a normal tap.

    def _gift_step(self, st):
        """Finish pending work, or arm only an explicitly selected current teammate."""
        now = time.monotonic()
        if self.gift_pending:
            stats = self.bridge.gift_stats()
            if self.stop_flag.is_set():
                return
            if stats.get("done"):
                after = self.bridge.state()
                if self.stop_flag.is_set():
                    return
                spent = max(0, after["spent"] - self.gift_before)
                self.gift_pending = False
                if stats.get("invoked") != 0:
                    self.last_gift = time.monotonic()
                if stats.get("exception"):
                    self._defer_gift()
                    self.emit("log", text=f"给 {self.gift_name} 送箱出错，已跳过这次", level="bad")
                elif stats.get("invoked") == 0:
                    if self.hunt_phase == "gifting" and self.gift_target is not None:
                        if self.gift_target not in self.hunt_unready:
                            self.hunt_progress_at = time.monotonic()
                        self.hunt_unready.add(self.gift_target)
                    # An unavailable chest is a normal idle state; retry silently.
                    self._defer_gift()
                elif spent > 0:
                    if self.hunt_phase == "gifting" and self.gift_target is not None:
                        self.hunt_seen.add(self.gift_target[:2])
                        self.hunt_progress_at = self.hunt_idle_at = self.hunt_last_gift_at = time.monotonic()
                        self.hunt_pets_streak = 0
                        self.hunt_pets_reserved = False
                    self.gift_target = None
                    self.gifts += 1
                    self.emit("log", text=f"已送出{self.gift_kind}给 {self.gift_name} #{self.gifts}"
                              f"（-{spent:,} Pets）", level="good")
                    self.emit("gifts", count=self.gifts)
                else:
                    self._defer_gift()
                    self.emit("log", text=f"给 {self.gift_name} 送箱：点了没扣费，稍后重试",
                              level="warn")
                self.bridge.refresh_gift_flags()
            elif now - self.gift_armed_at > 4.0:
                self.bridge.cancel_gift()
                self._defer_gift()
                self.gift_pending = False
                self.retry_after = time.monotonic() + 4.0
                self.emit("log", text=f"给 {self.gift_name} 送箱：游戏没响应，稍后重试",
                          level="warn")
            return

        if (self.open_pending or now < self.retry_after or now - self.last_gift < 4.0
                or not self._gift_selection() or not self.pipe.ready):
            return
        buttons = self.bridge.gift_buttons()
        if self.stop_flag.is_set() or not self._gift_selection():
            return

        # Both the scan and state read may be slow; use the latest selection and
        # balance, then validate the live identity in arm_gift itself.
        st = self.bridge.state()
        if self.stop_flag.is_set():
            return
        self._refresh_teammates()
        if self.stop_flag.is_set():
            return
        prices = {s["name"]: s["price"] for s in st["shops"] if s["instance"]}
        with self.lock:
            selected = self._gift_selection_locked()
            labels = teammate_labels(self.members)
            hunting = self.opts["hunt"]
        if not selected:
            return
        live_keys = {self._gift_key(b) for b in buttons}
        self.gift_attempts = {key: until for key, until in self.gift_attempts.items()
                              if key in live_keys}
        self.gift_member_attempts = {sid: attempted for sid, attempted in self.gift_member_attempts.items()
                                     if sid in {m["steam_id"] for m in self.members}}
        available = self._gift_candidates(buttons, selected, hunting=hunting)
        if not available:
            return
        priced = [(b, prices.get("emote" if b["type"] == 1 else "normal", 0))
                  for b in available]
        priced = [(b, price) for b, price in priced if price > 0]
        if not priced:
            self._gift_note("no_price", "帮队友开箱：箱子价格还没读到，稍后重试")
            return
        affordable = [b for b, price in priced if price <= st["balance"]]
        if not affordable:
            minimum = min(price for _, price in priced)
            self._gift_note("balance", f"帮队友开箱：Pets 不够（需 {minimum:,}，"
                            f"还差 {minimum - st['balance']:,}），攒够后自动继续")
            return
        now = time.monotonic()
        candidates = [b for b in affordable if self.gift_attempts.get(self._gift_key(b), 0) <= now]
        candidates.sort(key=lambda b: (
            *((b.get("ready") is not True, b.get("ready") is False) if hunting else ()),
            self.gift_member_attempts.get(b["steam_id"], 0),
            self.gift_attempts.get(self._gift_key(b), 0)))
        for target in candidates:
            with self.lock:
                if target["steam_id"] not in self._gift_selection_locked():
                    continue
            key = self._gift_key(target)
            self.gift_target = key
            self.gift_name = labels.get(target["steam_id"], target["name"])
            self.gift_attempts[key] = time.monotonic() + 4.0
            self.gift_member_attempts[target["steam_id"]] = time.monotonic()
            armed = self.bridge.arm_gift(target["object"], steam_id=target["steam_id"])
            if self.stop_flag.is_set():
                return
            if not armed:
                self._defer_gift()
                continue
            if target["steam_id"] not in self._gift_selection():
                self.bridge.cancel_gift()
                self.gift_target = None
                return True
            self.gift_pending = True
            self.gift_armed_at = time.monotonic()
            self.gift_before = st["spent"]
            self.gift_kind = "表情箱" if target["type"] == 1 else "普通箱"
            self.gift_note_reason = ""
            if not self.pipe.send(1):
                self.bridge.cancel_gift()
                self._defer_gift()
                self.gift_pending = False
                self.retry_after = time.monotonic() + 4.0
                self.emit("log", text=f"给 {self.gift_name} 送箱：没能发出请求，已取消", level="warn")
                return True
            return

    def shutdown(self):
        self.stop_flag.set()

    def _poll_chat(self):
        """Read incremental room chat messages without disturbing main gameplay loops."""
        poll = getattr(self.bridge, "poll_chat", None)
        if poll is None or self.stop_flag.is_set():
            return
        now = time.monotonic()
        if now < self._chat_retry_at or now - self._chat_last_poll < CHAT_POLL_INTERVAL:
            return
        self._chat_last_poll = now
        try:
            snap = poll(self._chat_last_seq)
        except OSError:
            return
        except Exception as exc:
            self._chat_retry_at = now + CHAT_RETRY_INTERVAL
            if not self._chat_error_noted:
                self._chat_error_noted = True
                self.emit("log",
                          text=f"房间聊天监听暂不可用（{friendly_error(str(exc))}），稍后重试",
                          level="warn")
            return
        if self.stop_flag.is_set():
            return
        if self._chat_error_noted:
            self._chat_error_noted = False
            self.emit("log", text="房间聊天监听已恢复", level="good")
        identity = snap.get("identity", snap.get("receiver", 0))
        head_seq = int(snap.get("head_seq", 0) or 0)
        if identity != self._chat_identity or head_seq < self._chat_last_seq:
            self._chat_identity = identity
            self._chat_last_seq = 0
            if head_seq > 0 and not snap.get("entries"):
                try:
                    snap = poll(0)
                except Exception:
                    return
                if self.stop_flag.is_set():
                    return
                head_seq = int(snap.get("head_seq", 0) or 0)
        with self.lock:
            hunting = bool(self.opts.get("hunt")) or self.hunt_phase != "idle"
        entries = snap.get("entries") or ()
        for entry in entries:
            seq = int(entry.get("seq", 0) or 0)
            if seq <= self._chat_last_seq:
                continue
            self._chat_last_seq = seq
            kind = entry.get("kind")
            lobby_id = int(entry.get("lobby_id", 0) or 0)
            if kind in (KIND_ENTER, KIND_LEAVE):
                if hunting:
                    if kind == KIND_LEAVE and lobby_id == self._chat_last_banner_lobby:
                        self._chat_last_banner_lobby = 0
                    continue
                self._chat_last_banner_lobby = lobby_id if kind == KIND_ENTER else 0
                self.emit("chat", entry=entry)
            elif kind in MEMBER_EVENT_KINDS or kind in METADATA_KINDS:
                if hunting:
                    continue
                self.emit("chat", entry=entry)
            elif kind == KIND_CHAT:
                if lobby_id and lobby_id != self._chat_last_banner_lobby:
                    self._chat_last_banner_lobby = lobby_id
                    self.emit("chat", entry={
                        "seq": 0,
                        "kind": KIND_ENTER,
                        "timestamp": entry.get("timestamp"),
                        "lobby_id": lobby_id,
                        "sender_id": "",
                        "is_me": False,
                        "room_name": entry.get("room_name", ""),
                        "sender_name": "",
                        "message": "",
                    })
                self.emit("chat", entry=entry)
        if head_seq > self._chat_last_seq:
            self._chat_last_seq = head_seq

    def set_consumable_lock(self, *, enabled=None, lock_all=None, locked_ids=None):
        with self.lock:
            if enabled is not None:
                self.opts["consumable_lock"] = bool(enabled)
            if lock_all is not None:
                self.opts["consumable_lock_all"] = bool(lock_all)
            if locked_ids is not None:
                self.opts["consumable_locked_ids"] = frozenset(normalize_locked_ids(locked_ids))
            self._consumable_dirty = True
            self._consumable_retry_at = 0.0
            if (not self.opts["consumable_lock"]
                    and self._consumable_sync_req is not None
                    and self._consumable_sync_req["phase"] == "queued"):
                self._consumable_sync_req = None

    def _emit_consumable(self, *, active: bool, watcher_running: bool = False,
                         hooked: int = 0, protected: int = 0,
                         inventory_ready: bool = False, live: bool = False,
                         error: str = "", items=None):
        item_list = list(self._consumable_items if items is None else items)
        sig = (
            bool(active),
            bool(watcher_running),
            int(hooked),
            int(protected),
            bool(inventory_ready),
            bool(live),
            str(error or ""),
            tuple(
                (i["id"], i["name"], i.get("quantity"), bool(i.get("equipped")), int(i.get("behavior", 0)))
                for i in item_list
            ),
        )
        if sig == self._consumable_last_emit:
            return
        self._consumable_last_emit = sig
        self.emit(
            "consumable",
            active=bool(active),
            watcher_running=bool(watcher_running),
            hooked=int(hooked),
            protected=int(protected),
            inventory_ready=bool(inventory_ready),
            live=bool(live),
            error=str(error or ""),
            items=item_list,
        )

    def _consumable_apply_config(self):
        configure = getattr(self.bridge, "configure_consumable_lock", None)
        if configure is None or self.stop_flag.is_set():
            return
        now = time.monotonic()
        with self.lock:
            dirty = self._consumable_dirty
            enabled = bool(self.opts.get("consumable_lock"))
            lock_all = bool(self.opts.get("consumable_lock_all"))
            locked_ids = tuple(sorted(self.opts.get("consumable_locked_ids") or ()))
        if not dirty:
            return
        if enabled and now < self._consumable_retry_at:
            return
        try:
            res = configure(enabled=enabled, lock_all=lock_all, locked_ids=locked_ids)
        except Exception as exc:
            self._consumable_retry_at = now + CONSUMABLE_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._consumable_error_noted:
                self._consumable_error_noted = True
                self.emit("log", text=f"消耗品锁定同步失败（{err}），稍后重试", level="warn")
            self._emit_consumable(active=enabled, live=False, error=err)
            return

        with self.lock:
            same = (
                bool(self.opts.get("consumable_lock")) == enabled
                and bool(self.opts.get("consumable_lock_all")) == lock_all
                and tuple(sorted(self.opts.get("consumable_locked_ids") or ())) == locked_ids
            )
            if same:
                self._consumable_dirty = False
            if enabled and res.get("needs_sync") and self._consumable_sync_req is None:
                self._consumable_sync_req = {
                    "phase": "queued",
                    "created": now,
                    "armed_at": 0.0,
                }
            elif not enabled and self._consumable_sync_req is not None:
                if self._consumable_sync_req["phase"] == "queued":
                    self._consumable_sync_req = None

        if self._consumable_error_noted:
            self._consumable_error_noted = False
            self.emit("log", text="消耗品锁定已恢复", level="good")
        if not enabled:
            self._emit_consumable(
                active=False, watcher_running=False, hooked=0,
                protected=self._consumable_protected,
                inventory_ready=bool(self._consumable_items),
                live=bool(self._consumable_items), error="",
                items=self._consumable_items,
            )
        else:
            self._consumable_last_poll = -float("inf")
            if res.get("needs_sync"):
                self._emit_consumable(
                    active=True, watcher_running=False, hooked=0,
                    protected=self._consumable_protected,
                    inventory_ready=bool(self._consumable_items),
                    live=bool(self._consumable_items), error="",
                    items=self._consumable_items,
                )

    def _consumable_loop(self) -> bool:
        with self.lock:
            req = self._consumable_sync_req
            phase = req["phase"] if req is not None else None
            enabled = bool(self.opts.get("consumable_lock"))
        if req is None:
            return False
        now = time.monotonic()
        try:
            if phase == "queued":
                if not enabled:
                    with self.lock:
                        if self._consumable_sync_req is req:
                            self._consumable_sync_req = None
                    return False
                if now - req["created"] >= CONSUMABLE_SYNC_TIMEOUT:
                    with self.lock:
                        if self._consumable_sync_req is req:
                            self._consumable_sync_req = None
                            self._consumable_dirty = True
                    self._consumable_retry_at = now + 2.0
                    self.emit("log", text="消耗品锁定同步等待超时，稍后重试", level="warn")
                    self._emit_consumable(active=True, error="同步超时，正在重试")
                    return True
                if not self.pipe.ready or not self._ensure_open_ready():
                    return True
                armed = self.bridge.arm_consumable_sync()
                if self.stop_flag.is_set():
                    return True
                if not armed:
                    return True
                with self.lock:
                    keep = self._consumable_sync_req is req and bool(self.opts.get("consumable_lock"))
                    if keep:
                        req["phase"] = "dispatched"
                        req["armed_at"] = time.monotonic()
                        phase = "dispatched"
                if not keep:
                    self.bridge.cancel_open()
                    self._suppress_tap = True
                    return True
                self._suppress_tap = True
                if not self.pipe.send(1):
                    self.bridge.cancel_open()
                    with self.lock:
                        if self._consumable_sync_req is req:
                            self._consumable_sync_req = None
                            self._consumable_dirty = True
                    self._consumable_retry_at = now + 1.5
                return True

            # phase == "dispatched"
            stats = self.bridge.stats()
            if self.stop_flag.is_set():
                return True
            if not stats.get("clicked"):
                if now - req["armed_at"] < DISPATCH_TIMEOUT:
                    return True
                self.bridge.cancel_open()
                stats = self.bridge.stats()
                if stats.get("active"):
                    return True
                if not stats.get("clicked"):
                    with self.lock:
                        if self._consumable_sync_req is req:
                            self._consumable_sync_req = None
                            if self.opts.get("consumable_lock"):
                                self._consumable_dirty = True
                    self._consumable_retry_at = now + 2.0
                    self.emit("log", text="消耗品锁定同步未响应，稍后重试", level="warn")
                    self._emit_consumable(active=enabled, error="游戏未响应同步请求，正在重试")
                    return True
            if stats.get("exception"):
                with self.lock:
                    if self._consumable_sync_req is req:
                        self._consumable_sync_req = None
                        if self.opts.get("consumable_lock"):
                            self._consumable_dirty = True
                self._consumable_retry_at = now + CONSUMABLE_RETRY_INTERVAL
                err = f"游戏内执行异常（0x{stats['exception']:X}）"
                self.emit("log", text=f"消耗品锁定：{err}", level="bad")
                self._emit_consumable(active=enabled, error=err)
                return True
            with self.lock:
                if self._consumable_sync_req is req:
                    self._consumable_sync_req = None
            self._consumable_last_poll = -float("inf")
            self._poll_consumable()
            return True
        except Exception as exc:
            with self.lock:
                if self._consumable_sync_req is req:
                    self._consumable_sync_req = None
                    if self.opts.get("consumable_lock"):
                        self._consumable_dirty = True
            self._consumable_retry_at = now + CONSUMABLE_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._consumable_error_noted:
                self._consumable_error_noted = True
                self.emit("log", text=f"消耗品锁定同步出错（{err}）", level="warn")
            self._emit_consumable(active=enabled, error=err)
            return True

    def _poll_consumable(self):
        loaded_fn = getattr(self.bridge, "consumable_loaded", None)
        state_fn = getattr(self.bridge, "consumable_state", None)
        inv_fn = getattr(self.bridge, "consumable_inventory", None)
        if self.stop_flag.is_set():
            return
        with self.lock:
            enabled = bool(self.opts.get("consumable_lock"))
            sync_pending = self._consumable_sync_req is not None
        now = time.monotonic()
        if not enabled or loaded_fn is None or state_fn is None or not loaded_fn():
            if inv_fn is None or now - self._consumable_inv_read_at < CONSUMABLE_INVENTORY_INTERVAL:
                return
            self._consumable_inv_read_at = now
            try:
                items = inv_fn()
            except Exception:
                return
            if self.stop_flag.is_set():
                return
            self._consumable_items = list(items or [])
            self._emit_consumable(
                active=enabled,
                watcher_running=False,
                hooked=0,
                protected=self._consumable_protected,
                inventory_ready=True,
                live=True,
                error="",
                items=self._consumable_items,
            )
            return
        if now < self._consumable_retry_at or now - self._consumable_last_poll < CONSUMABLE_POLL_INTERVAL:
            return
        self._consumable_last_poll = now
        try:
            snap = state_fn()
        except OSError:
            return
        except Exception as exc:
            self._consumable_retry_at = now + CONSUMABLE_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._consumable_error_noted:
                self._consumable_error_noted = True
                self.emit("log", text=f"读取消耗品状态失败（{err}），稍后重试", level="warn")
            self._emit_consumable(active=True, error=err)
            return
        if self.stop_flag.is_set():
            return

        identity = snap.get("identity", snap.get("receiver", 0))
        if identity != self._consumable_identity:
            self._consumable_identity = identity
            self._consumable_last_seq = 0
            self._consumable_logged_items.clear()

        items = snap.get("items") or []
        if items:
            self._consumable_items = items
        protected = int(snap.get("protected_count", 0) or 0)
        self._consumable_protected = protected
        last_seq = int(snap.get("last_protected_seq", 0) or 0)
        last_id = int(snap.get("last_protected_id", 0) or 0)
        if last_seq > self._consumable_last_seq:
            self._consumable_last_seq = last_seq
            if last_id > 0 and last_id not in self._consumable_logged_items:
                self._consumable_logged_items.add(last_id)
                raw_name = next((i.get("raw_name", "") for i in self._consumable_items
                                 if i["id"] == last_id), "")
                label = consumable_label(last_id, raw_name)
                self.emit("log", text=f"消耗品锁定已生效：使用 {label} 未消耗库存", level="good")

        watcher_running = bool(snap.get("watcher_running"))
        if enabled and not watcher_running and not sync_pending and not snap.get("shutdown_requested"):
            with self.lock:
                if self.opts.get("consumable_lock") and self._consumable_sync_req is None:
                    self._consumable_sync_req = {
                        "phase": "queued",
                        "created": now,
                        "armed_at": 0.0,
                    }

        self._emit_consumable(
            active=enabled,
            watcher_running=watcher_running,
            hooked=int(snap.get("hooked_entries", 0) or 0),
            protected=protected,
            inventory_ready=bool(snap.get("inventory_ready")),
            live=bool(self._consumable_items) or bool(snap.get("inventory_ready")),
            error=snap.get("message") or "",
            items=self._consumable_items,
        )

    def set_pawpass(self, *, enabled=None, mode=None):
        released_taps = False
        with self.lock:
            if enabled is not None:
                enabled = bool(enabled)
                self.opts["pawpass"] = enabled
                self._pawpass_dirty = True
                self._pawpass_retry_at = 0.0
                self.next_poll = 0.0
                if enabled:
                    self._pawpass_pets_blocked = False
                    self._pawpass_pets_block_reason = ""
                    self._pawpass_pets_cooldown_until = 0.0
                    self._pawpass_taps_user_paused = False
                    self._pawpass_status_key = None
                else:
                    self._pawpass_pets_gen += 1
                    if (self._pawpass_sync_req is not None
                            and self._pawpass_sync_req["phase"] == "queued"):
                        self._pawpass_sync_req = None
                    if self._pawpass_forced_taps:
                        self._pawpass_forced_taps = False
                        self.opts["taps"] = False
                        released_taps = True
                    self._pawpass_taps_user_paused = False
            if mode is not None:
                norm = normalize_pawpass_mode(mode)
                if norm != self.opts["pawpass_mode"]:
                    self.opts["pawpass_mode"] = norm
                    self._pawpass_pets_gen += 1
                    self._pawpass_pets_blocked = False
                    self._pawpass_pets_block_reason = ""
                    self._pawpass_pets_cooldown_until = 0.0
                    self._pawpass_taps_user_paused = False
                    self._pawpass_status_key = None
                    self._pawpass_last_poll = -float("inf")
                    self.next_poll = 0.0
                    if norm != PAWPASS_MODE_TAPS and self._pawpass_forced_taps:
                        self._pawpass_forced_taps = False
                        self.opts["taps"] = False
                        released_taps = True
        if released_taps:
            self.emit("opts", taps=False)
            self.emit("log", text="PawPass：已恢复关闭自动点击", level="muted")

    def _pawpass_release_forced_taps(self, log_text: str | None = None):
        released = False
        with self.lock:
            if self._pawpass_forced_taps:
                self._pawpass_forced_taps = False
                self.opts["taps"] = False
                released = True
        if released:
            self.emit("opts", taps=False)
            if log_text:
                self.emit("log", text=log_text, level="muted")

    def _pawpass_request_post_topup_refresh(self, request: dict):
        req_fn = getattr(self.bridge, "request_pawpass_refresh", None)
        loaded_fn = getattr(self.bridge, "pawpass_loaded", None)
        if req_fn is None or loaded_fn is None or not loaded_fn():
            return
        try:
            seq = req_fn()
        except Exception:
            self._pawpass_pets_cooldown_until = time.monotonic() + 3.0
            return
        self._pawpass_refresh_req = {
            "seq": seq,
            "sent_at": time.monotonic(),
            "season": request.get("season", ""),
            "before_taps": int(request.get("before_taps", 0) or 0),
            "amount": int(request.get("amount", 0) or 0),
        }
        self._pawpass_last_poll = -float("inf")

    def _pawpass_log_status(self, key, text: str, level: str = "muted"):
        if key != self._pawpass_status_key:
            self._pawpass_status_key = key
            self.emit("log", text=text, level=level)

    def _emit_pawpass(self, *, active: bool, mode: str = PAWPASS_MODE_PETS,
                      watcher_running: bool = False, ready: bool = False,
                      live: bool = False, claiming: bool = False,
                      action: str = "", status_text: str = "",
                      status_level: str = "muted", error: str = "", passes=None):
        pass_list = list(self._pawpass_passes if passes is None else passes)
        sig = (
            bool(active),
            str(mode),
            bool(watcher_running),
            bool(ready),
            bool(live),
            bool(claiming),
            int(self._pawpass_claimed_session),
            str(action or ""),
            str(status_text or ""),
            str(status_level or "muted"),
            str(error or ""),
            tuple(
                (
                    p.get("season", ""),
                    bool(p.get("has_started")),
                    bool(p.get("is_past")),
                    bool(p.get("has_free")),
                    bool(p.get("has_premium")),
                    bool(p.get("is_active")),
                    p.get("taps"),
                    int(p.get("total_taps", 0) or 0),
                    int(p.get("eligible_total", 0) or 0),
                    int(p.get("eligible_claimed", 0) or 0),
                    int(p.get("eligible_claimable", 0) or 0),
                    int(p.get("eligible_locked", 0) or 0),
                    int(p.get("taps_needed_all", 0) or 0),
                    int(p.get("free_unclaimed", 0) or 0),
                    int(p.get("premium_unclaimed", 0) or 0),
                )
                for p in pass_list
            ),
        )
        if sig == self._pawpass_last_emit:
            return
        self._pawpass_last_emit = sig
        self.emit(
            "pawpass",
            active=bool(active),
            mode=str(mode),
            watcher_running=bool(watcher_running),
            ready=bool(ready),
            live=bool(live),
            claiming=bool(claiming),
            claimed_session=int(self._pawpass_claimed_session),
            action=str(action or ""),
            status_text=str(status_text or ""),
            status_level=str(status_level or "muted"),
            error=str(error or ""),
            passes=pass_list,
        )

    def _pawpass_apply_config(self):
        configure = getattr(self.bridge, "configure_pawpass", None)
        if configure is None or self.stop_flag.is_set():
            return
        now = time.monotonic()
        with self.lock:
            dirty = self._pawpass_dirty
            enabled = bool(self.opts.get("pawpass"))
            mode = self.opts.get("pawpass_mode", PAWPASS_MODE_PETS)
        if not dirty:
            return
        if enabled and now < self._pawpass_retry_at:
            return
        try:
            res = configure(enabled=enabled)
        except Exception as exc:
            self._pawpass_retry_at = now + PAWPASS_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._pawpass_error_noted:
                self._pawpass_error_noted = True
                self.emit("log", text=f"PawPass 自动解锁启动失败（{err}），稍后重试", level="warn")
            self._emit_pawpass(active=enabled, mode=mode, live=False, error=err)
            return

        with self.lock:
            same = bool(self.opts.get("pawpass")) == enabled
            if same:
                self._pawpass_dirty = False
            if enabled and res.get("needs_sync") and self._pawpass_sync_req is None:
                self._pawpass_sync_req = {
                    "phase": "queued",
                    "created": now,
                    "armed_at": 0.0,
                }
            elif not enabled and self._pawpass_sync_req is not None:
                if self._pawpass_sync_req["phase"] == "queued":
                    self._pawpass_sync_req = None

        if self._pawpass_error_noted:
            self._pawpass_error_noted = False
            self.emit("log", text="PawPass 自动解锁已恢复", level="good")
        if not enabled:
            self._pawpass_claim_req = None
            self._pawpass_refresh_req = None
            self._emit_pawpass(
                active=False, mode=mode, watcher_running=False,
                ready=self._pawpass_ready, live=bool(self._pawpass_passes),
                passes=self._pawpass_passes,
            )
        else:
            self._pawpass_last_poll = -float("inf")
            if res.get("needs_sync"):
                self._emit_pawpass(
                    active=True, mode=mode, watcher_running=False,
                    ready=self._pawpass_ready, live=bool(self._pawpass_passes),
                    status_text="正在初始化 PawPass 监听…",
                    passes=self._pawpass_passes,
                )

    def _pawpass_sync_loop(self) -> bool:
        with self.lock:
            req = self._pawpass_sync_req
            phase = req["phase"] if req is not None else None
            enabled = bool(self.opts.get("pawpass"))
            mode = self.opts.get("pawpass_mode", PAWPASS_MODE_PETS)
        if req is None:
            return False
        now = time.monotonic()
        try:
            if phase == "queued":
                if not enabled:
                    with self.lock:
                        if self._pawpass_sync_req is req:
                            self._pawpass_sync_req = None
                    return False
                if now - req["created"] >= PAWPASS_SYNC_TIMEOUT:
                    with self.lock:
                        if self._pawpass_sync_req is req:
                            self._pawpass_sync_req = None
                            self._pawpass_dirty = True
                    self._pawpass_retry_at = now + 2.0
                    self.emit("log", text="PawPass 自动解锁初始化等待超时，稍后重试", level="warn")
                    self._emit_pawpass(active=True, mode=mode, error="初始化超时，正在重试")
                    return True
                if not self.pipe.ready or not self._ensure_open_ready():
                    return True
                armed = self.bridge.arm_pawpass_sync()
                if self.stop_flag.is_set():
                    return True
                if not armed:
                    return True
                with self.lock:
                    keep = self._pawpass_sync_req is req and bool(self.opts.get("pawpass"))
                    if keep:
                        req["phase"] = "dispatched"
                        req["armed_at"] = time.monotonic()
                        phase = "dispatched"
                if not keep:
                    self.bridge.cancel_open()
                    self._suppress_tap = True
                    return True
                self._suppress_tap = True
                if not self.pipe.send(1):
                    self.bridge.cancel_open()
                    with self.lock:
                        if self._pawpass_sync_req is req:
                            self._pawpass_sync_req = None
                            self._pawpass_dirty = True
                    self._pawpass_retry_at = now + 1.5
                return True

            # phase == "dispatched"
            stats = self.bridge.stats()
            if self.stop_flag.is_set():
                return True
            if not stats.get("clicked"):
                if now - req["armed_at"] < DISPATCH_TIMEOUT:
                    return True
                self.bridge.cancel_open()
                stats = self.bridge.stats()
                if stats.get("active"):
                    return True
                if not stats.get("clicked"):
                    with self.lock:
                        if self._pawpass_sync_req is req:
                            self._pawpass_sync_req = None
                            if self.opts.get("pawpass"):
                                self._pawpass_dirty = True
                    self._pawpass_retry_at = now + 2.0
                    self.emit("log", text="PawPass 自动解锁初始化未响应，稍后重试", level="warn")
                    self._emit_pawpass(active=enabled, mode=mode, error="游戏未响应初始化请求，正在重试")
                    return True
            if stats.get("exception"):
                with self.lock:
                    if self._pawpass_sync_req is req:
                        self._pawpass_sync_req = None
                        if self.opts.get("pawpass"):
                            self._pawpass_dirty = True
                self._pawpass_retry_at = now + PAWPASS_RETRY_INTERVAL
                err = f"游戏内执行异常（0x{stats['exception']:X}）"
                self.emit("log", text=f"PawPass 自动解锁：{err}", level="bad")
                self._emit_pawpass(active=enabled, mode=mode, error=err)
                return True
            with self.lock:
                if self._pawpass_sync_req is req:
                    self._pawpass_sync_req = None
            self._pawpass_last_poll = -float("inf")
            return True
        except Exception as exc:
            with self.lock:
                if self._pawpass_sync_req is req:
                    self._pawpass_sync_req = None
                    if self.opts.get("pawpass"):
                        self._pawpass_dirty = True
            self._pawpass_retry_at = now + PAWPASS_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._pawpass_error_noted:
                self._pawpass_error_noted = True
                self.emit("log", text=f"PawPass 自动解锁同步出错（{err}）", level="warn")
            self._emit_pawpass(active=enabled, mode=mode, error=err)
            return True

    def _poll_pawpass(self, st):
        loaded_fn = getattr(self.bridge, "pawpass_loaded", None)
        state_fn = getattr(self.bridge, "pawpass_state", None)
        passive_fn = getattr(self.bridge, "pawpass_passive_summary", None)
        if self.stop_flag.is_set():
            return
        with self.lock:
            enabled = bool(self.opts.get("pawpass"))
            mode = self.opts.get("pawpass_mode", PAWPASS_MODE_PETS)
            sync_pending = self._pawpass_sync_req is not None
        now = time.monotonic()

        if not enabled or loaded_fn is None or state_fn is None or not loaded_fn():
            if passive_fn is None or now - self._pawpass_passive_read_at < PAWPASS_PASSIVE_INTERVAL:
                return
            self._pawpass_passive_read_at = now
            try:
                passes = passive_fn()
            except Exception:
                return
            if self.stop_flag.is_set():
                return
            self._pawpass_passes = list(passes or [])
            self._pawpass_ready = bool(self._pawpass_passes)
            plan = plan_pawpass(self._pawpass_passes)
            self._emit_pawpass(
                active=enabled, mode=mode, watcher_running=False,
                ready=self._pawpass_ready, live=True,
                action=plan["action"], passes=self._pawpass_passes,
            )
            return

        if now < self._pawpass_retry_at:
            return
        if self._pawpass_claim_req is not None or self._pawpass_refresh_req is not None:
            interval = PAWPASS_POLL_FAST
        elif self._pawpass_last_action == "claim" or not self._pawpass_ready:
            interval = PAWPASS_POLL_ACTIVE
        elif self._pawpass_last_action == "need_taps":
            interval = PAWPASS_POLL_TAPS
        else:
            interval = PAWPASS_POLL_IDLE
        if now - self._pawpass_last_poll < interval:
            return
        self._pawpass_last_poll = now

        try:
            snap = state_fn()
        except OSError:
            return
        except Exception as exc:
            self._pawpass_retry_at = now + PAWPASS_RETRY_INTERVAL
            err = friendly_error(str(exc))
            if not self._pawpass_error_noted:
                self._pawpass_error_noted = True
                self.emit("log", text=f"读取 PawPass 状态失败（{err}），稍后重试", level="warn")
            self._emit_pawpass(active=True, mode=mode, error=err)
            return
        if self.stop_flag.is_set():
            return
        if self._pawpass_error_noted:
            self._pawpass_error_noted = False
            self.emit("log", text="PawPass 自动解锁状态已恢复", level="good")

        identity = snap.get("identity", snap.get("receiver", 0))
        claimed_total = int(snap.get("claimed_count", 0) or 0)
        if identity != self._pawpass_identity:
            self._pawpass_identity = identity
            self._pawpass_claimed_totals.setdefault(identity, claimed_total)
            self._pawpass_claim_req = None
            self._pawpass_refresh_req = None
            self._pawpass_pets_blocked = False
            self._pawpass_pets_block_reason = ""
            self._pawpass_status_key = None
        prev_claimed = self._pawpass_claimed_totals.setdefault(identity, claimed_total)
        if claimed_total > prev_claimed:
            self._pawpass_claimed_session += claimed_total - prev_claimed
            self._pawpass_claimed_totals[identity] = claimed_total

        self._pawpass_passes = list(snap.get("passes") or [])
        self._pawpass_ready = bool(snap.get("ready"))
        watcher_running = bool(snap.get("watcher_running"))

        if enabled and not watcher_running and not sync_pending and not snap.get("shutdown_requested"):
            with self.lock:
                if self.opts.get("pawpass") and self._pawpass_sync_req is None:
                    self._pawpass_sync_req = {
                        "phase": "queued",
                        "created": now,
                        "armed_at": 0.0,
                    }

        # Reconcile post-topup refresh confirmation.
        if self._pawpass_refresh_req is not None:
            rreq = self._pawpass_refresh_req
            if snap.get("ready") and snap.get("handled_refresh_seq") == rreq["seq"]:
                self._pawpass_refresh_req = None
                matched = next(
                    (p for p in self._pawpass_passes if p.get("season") == rreq["season"]),
                    None,
                )
                if (matched is not None
                        and matched.get("taps") is not None
                        and matched["taps"] <= rreq["before_taps"]
                        and matched["taps"] < matched.get("total_taps", 0)):
                    self._pawpass_pets_blocked = True
                    self._pawpass_pets_block_reason = (
                        "Pets 已增加但通行证点击进度未变化，已暂停自动补齐以防重复增额"
                    )
                    self.emit("log", text="PawPass：" + self._pawpass_pets_block_reason, level="warn")
            elif now - rreq["sent_at"] >= PAWPASS_REFRESH_TIMEOUT:
                self._pawpass_refresh_req = None
                self._pawpass_pets_cooldown_until = now + 5.0
                self.emit("log", text="PawPass：等待通行证进度刷新超时，稍后重检", level="warn")

        # Reconcile pending claim result.
        if self._pawpass_claim_req is not None:
            creq = self._pawpass_claim_req
            if snap.get("handled_claim_seq") == creq["seq"]:
                self._pawpass_claim_req = None
                cstate = snap.get("state")
                cmsg = snap.get("message") or ""
                if cstate == PAWPASS_CLAIMED:
                    season = snap.get("last_claimed_season", "")
                    matched = next((p for p in self._pawpass_passes if p.get("season") == season), None)
                    claimed_n = matched["eligible_claimed"] if matched else None
                    total_n = matched["eligible_total"] if matched else None
                    self.emit(
                        "log",
                        text=format_pawpass_reward_log(
                            season,
                            int(snap.get("last_claimed_milestone", 0) or 0),
                            bool(snap.get("last_claimed_premium")),
                            snap.get("last_claimed_reward", ""),
                            claimed=claimed_n,
                            total=total_n,
                        ),
                        level="good",
                    )
                    self._pawpass_claim_cooldown_until = now + PAWPASS_CLAIM_COOLDOWN
                    self._pawpass_status_key = None
                elif cstate == PAWPASS_BLOCKED:
                    busy_notes = {
                        "user_claiming": "检测到游戏内正在手动领取通行证奖励，稍后继续",
                        "pending_unlock": "检测到游戏内正在解锁高级通行证，稍后继续",
                        "user_exchange": "检测到游戏内正在合成道具，稍后继续",
                        "user_trash": "检测到游戏内正在使用回收站，稍后继续",
                    }
                    if cmsg in busy_notes:
                        self._pawpass_claim_cooldown_until = now + 2.5
                        self._pawpass_log_status(("blocked", cmsg), "PawPass：" + busy_notes[cmsg])
                    else:
                        self._pawpass_claim_cooldown_until = now + 0.5
                elif cstate == PAWPASS_FAILED:
                    self._pawpass_claim_cooldown_until = now + PAWPASS_RETRY_INTERVAL
                    self.emit("log", text="PawPass：领取奖励未成功，稍后自动重试", level="warn")
                elif cstate == PAWPASS_UNKNOWN:
                    self._pawpass_claim_cooldown_until = now + PAWPASS_RETRY_INTERVAL
                    detail = "等待 Steam 响应超时" if cmsg == "claim_timeout" else (cmsg or "结果暂未确认")
                    self.emit("log", text=f"PawPass：领取结果暂未确认（{detail}），等待库存同步后核对",
                              level="warn")
            elif now - creq["sent_at"] >= PAWPASS_CLAIM_TIMEOUT:
                self._pawpass_claim_req = None
                self._pawpass_claim_cooldown_until = now + PAWPASS_RETRY_INTERVAL
                self.emit("log", text="PawPass：等待领取响应超时，等待库存同步后核对", level="warn")

        self._pawpass_step(snap, st, now, mode=mode, watcher_running=watcher_running)

    def _pawpass_step(self, snap: dict, st: dict, now: float, *,
                      mode: str, watcher_running: bool):
        plan = plan_pawpass(self._pawpass_passes)
        action = plan["action"]
        self._pawpass_last_action = action

        if not snap.get("ready"):
            self._emit_pawpass(
                active=True, mode=mode, watcher_running=watcher_running,
                ready=False, live=bool(self._pawpass_passes),
                claiming=self._pawpass_claim_req is not None or snap.get("state") == PAWPASS_PENDING,
                action=action, status_text="等待游戏通行证与库存加载…", status_level="muted",
                passes=self._pawpass_passes,
            )
            return

        # Release auto-tap override as soon as no joined pass still needs clicks.
        if plan["total_locked"] == 0 and self._pawpass_forced_taps:
            self._pawpass_release_forced_taps("PawPass：点击数已达标，已自动恢复关闭自动点击")

        claiming = self._pawpass_claim_req is not None or snap.get("state") == PAWPASS_PENDING
        refreshing = self._pawpass_refresh_req is not None
        status_text = ""
        status_level = "muted"

        with self.lock:
            recovery = bool(self._exchange_health_active or self._exchange_warning_at is not None)
            pets_req = self._pets_request
            taps_on = bool(self.opts.get("taps"))
            user_paused_taps = self._pawpass_taps_user_paused

        busy_other = (
            recovery
            or self.exchange_pending
            or self._exchange_reconcile
            or self.open_pending
            or self.gift_pending
            or bool(self.hunt_action)
            or pets_req is not None
        )

        if claiming:
            dp = plan.get("display_pass")
            season = pawpass_season_label(dp["season"]) if dp else ""
            status_text = f"正在领取 {season} 奖励…" if season else "正在领取奖励…"
            status_level = "accent"
        elif refreshing:
            status_text = "正在核对补齐后的通行证点击进度…"
            status_level = "muted"
        elif action == "claim":
            dp = plan["claim_pass"]
            status_text = (f"{pawpass_season_label(dp['season'])} 有 {plan['total_claimable']} 档奖励可领"
                           + ("（等待其他操作完成）" if busy_other else "，准备领取…"))
            status_level = "accent"
            if (watcher_running and not busy_other
                    and now >= self._pawpass_claim_cooldown_until):
                try:
                    seq = self.bridge.request_pawpass_claim()
                    self._pawpass_claim_req = {"seq": seq, "sent_at": now}
                    claiming = True
                    status_text = f"正在领取 {pawpass_season_label(dp['season'])} 奖励…"
                except Exception as exc:
                    self._pawpass_claim_cooldown_until = now + PAWPASS_RETRY_INTERVAL
                    self.emit("log", text=f"PawPass：发起领取失败（{friendly_error(str(exc))}）",
                              level="warn")
        elif action == "need_taps":
            tap_pass = plan["tap_pass"]
            if tap_pass is None:
                status_text = "正在切换目标赛季以累计点击数…"
                status_level = "muted"
            elif mode == PAWPASS_MODE_PETS:
                needed_all = plan["taps_needed_all"]
                needed_next = max(1, plan["taps_needed_next"])
                if self._pawpass_pets_blocked:
                    status_text = self._pawpass_pets_block_reason or "Pets 补齐已暂停"
                    status_level = "warn"
                elif pets_req is not None and pets_req.get("source") == "pawpass":
                    status_text = f"正在通过 Pets 增额补齐 +{pets_req['amount']:,} 点击…"
                    status_level = "warn"
                elif not watcher_running or busy_other or not self.pets_available:
                    status_text = (f"还差 {needed_all:,} 点击（等待当前操作完成后自动补齐）"
                                   if busy_other else f"还差 {needed_all:,} 点击，等待游戏就绪…")
                    status_level = "muted"
                elif now < self._pawpass_pets_cooldown_until:
                    status_text = f"还差 {needed_all:,} 点击，稍后重试补齐…"
                    status_level = "warn"
                else:
                    gained = st.get("gained", st["balance"] + st["spent"])
                    remaining = PETS_LIMIT - gained
                    if remaining < needed_next:
                        self._pawpass_pets_blocked = True
                        self._pawpass_pets_block_reason = (
                            "Pets 累计获取已接近上限，无法继续通过 Pets 增额补点击，可切换为「联动自动点击」"
                        )
                        self._pawpass_log_status(("limit", tap_pass["season"]),
                                                 "PawPass：" + self._pawpass_pets_block_reason, "warn")
                        status_text = self._pawpass_pets_block_reason
                        status_level = "warn"
                    else:
                        amount = min(needed_all, remaining)
                        with self.lock:
                            can_queue = (
                                self.opts.get("pawpass")
                                and self.opts.get("pawpass_mode") == PAWPASS_MODE_PETS
                                and self._pets_request is None
                                and not self.stop_flag.is_set()
                            )
                            if can_queue:
                                self._pets_request = {
                                    "amount": amount,
                                    "min_needed": needed_next,
                                    "season": tap_pass["season"],
                                    "before_taps": int(tap_pass["taps"]),
                                    "phase": "queued",
                                    "created": now,
                                    "quiet_key": None,
                                    "quiet_since": 0.0,
                                    "source": "pawpass",
                                    "gen": self._pawpass_pets_gen,
                                }
                        if can_queue:
                            self.emit("pets", busy=True,
                                      text=f"PawPass 自动补齐 +{amount:,} 点击…", level="muted")
                            self._pawpass_log_status(
                                ("pets_topup", tap_pass["season"], tap_pass["taps"], amount),
                                f"PawPass {pawpass_season_label(tap_pass['season'])}：点击数不足（还差 {needed_all:,} 次），"
                                f"联动 Pets 增额补齐 +{amount:,}",
                                "warn",
                            )
                            status_text = f"正在通过 Pets 增额补齐 +{amount:,} 点击…"
                            status_level = "warn"
            else:
                # PAWPASS_MODE_TAPS: link with existing auto-tap feature.
                needed_all = plan["taps_needed_all"]
                needed_next = plan["taps_needed_next"]
                if not taps_on and not user_paused_taps:
                    engaged = False
                    with self.lock:
                        if (self.opts.get("pawpass")
                                and self.opts.get("pawpass_mode") == PAWPASS_MODE_TAPS
                                and not self.opts.get("taps")
                                and not self._pawpass_taps_user_paused):
                            self.opts["taps"] = True
                            self._pawpass_forced_taps = True
                            engaged = True
                            taps_on = True
                    if engaged:
                        self.emit("opts", taps=True)
                        self._pawpass_log_status(
                            ("taps_engaged", tap_pass["season"]),
                            f"PawPass {pawpass_season_label(tap_pass['season'])}：点击数不足"
                            f"（还差 {needed_all:,} 次），已联动开启自动点击",
                            "good",
                        )
                if user_paused_taps and not taps_on:
                    status_text = f"还差 {needed_all:,} 点击 · 已手动关闭自动点击（请重新开启或切换 Pets 补齐）"
                    status_level = "warn"
                else:
                    status_text = (f"已联动自动点击补点中 · 距下一档还差 {needed_next:,} 次"
                                   f"（总差 {needed_all:,} 次）")
                    status_level = "accent"
        elif action == "wait_inventory":
            status_text = "有未领奖励等待 Steam 库存凭证同步…"
            status_level = "warn"
            self._pawpass_log_status(("wait_inventory",), "PawPass：等待 Steam 库存凭证同步后领取", "warn")
        elif action == "wait_join":
            unjoined = plan["unjoined_current"]
            label = pawpass_season_label(unjoined["season"]) if unjoined else "本期"
            status_text = f"等待 Steam 发放 {label} 通行证资格…"
            status_level = "muted"
            self._pawpass_log_status(("wait_join", unjoined["season"] if unjoined else ""),
                                     f"PawPass：等待 Steam 发放 {label} 通行证资格…", "muted")
        elif action == "wait_next":
            next_p = plan.get("next_pass")
            latest = plan.get("latest_pass")
            if next_p is not None:
                start_hint = f"（{pawpass_season_label(next_p['season'])} · {next_p['start_date']} 开启）"
            elif latest is not None:
                start_hint = f"（{pawpass_season_label(latest['season'])} 已领完）"
            else:
                start_hint = ""
            status_text = f"当前可领奖励已全部领完，等待下一期{start_hint}"
            status_level = "good"
            log_key = ("wait_next", latest["season"] if latest else "",
                       next_p["season"] if next_p else "")
            self._pawpass_log_status(log_key, "PawPass：" + status_text, "good")
        else:
            status_text = "暂未检测到可用通行证，等待下一期…"
            status_level = "muted"

        self._emit_pawpass(
            active=True,
            mode=mode,
            watcher_running=watcher_running,
            ready=True,
            live=True,
            claiming=claiming,
            action=action,
            status_text=status_text,
            status_level=status_level,
            error=snap.get("message") if snap.get("state") == PAWPASS_UNKNOWN else "",
            passes=self._pawpass_passes,
        )


def _apply_dark_titlebar(window):
    """Enable native dark title bar on Windows 10/11 when available."""
    misc = getattr(tk, "Misc", None)
    if sys.platform != "win32" or misc is None or not isinstance(window, misc):
        return
    try:
        if not window.winfo_exists():
            return
        window.update_idletasks()
        wid = window.winfo_id()
        if not isinstance(wid, int) or wid <= 0:
            return
        hwnd = ctypes.windll.user32.GetParent(wid) or wid
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        value = ctypes.c_int(1)
        for attr in (20, 19):
            if dwm(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        # Match Windows 11 title bar caption color to PANEL (#181b22 -> BGR 0x00221B18).
        caption = ctypes.c_int(0x00221B18)
        dwm(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        # Force DWM caption redraw on Windows 10/11 by toggling 1px width if mapped.
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        rect = _RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 0 and h > 0:
                flags = SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
                ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, w + 1, h, flags)
                ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, w, h, flags)
    except Exception:
        pass


def _asset_path(name: str):
    from pathlib import Path
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name


def _apply_app_icon(root):
    """Apply multi-resolution Windows .ico for taskbar/titlebar and return header badge PhotoImage."""
    ico = _asset_path("bongo_helper.ico")
    ico_applied = False
    if sys.platform == "win32" and ico.is_file():
        try:
            root.iconbitmap(default=str(ico))
            ico_applied = True
        except Exception:
            pass
    badge = None
    png24 = _asset_path("bongo_helper_24.png")
    if png24.is_file():
        try:
            badge = tk.PhotoImage(master=root, file=str(png24))
        except Exception:
            badge = None
    if not ico_applied:
        fallback = badge or _create_app_icon(root)
        if fallback is not None:
            try:
                root.iconphoto(True, fallback)
            except Exception:
                pass
            if badge is None:
                badge = fallback
    return badge


def _create_app_icon(root):
    """Draw a minimal dark-themed cat silhouette icon in memory."""
    try:
        img = tk.PhotoImage(master=root, width=32, height=32)
        bg = "#1b2436"
        border = "#4c8bf5"
        cat = "#edf0f7"
        eye = "#111318"
        # Rounded square badge
        rows = []
        for y in range(32):
            line = []
            for x in range(32):
                dx = max(0, 6 - x, x - 25)
                dy = max(0, 6 - y, y - 25)
                dist2 = dx * dx + dy * dy
                if dist2 > 36:
                    line.append(BG)
                elif dist2 > 24:
                    line.append(border)
                else:
                    # Cat ears + head silhouette
                    in_head = ((x - 16) / 9.5) ** 2 + ((y - 18.5) / 7.5) ** 2 <= 1.0
                    left_ear = (8 <= x <= 13 and 7 <= y <= 15
                                and y >= 7 + (x - 8) * 1.1 and x >= 8 + (y - 7) * 0.15)
                    right_ear = (18 <= x <= 23 and 7 <= y <= 15
                                 and y >= 7 + (23 - x) * 1.1 and x <= 23 - (y - 7) * 0.15)
                    in_eye = ((x - 12.5) ** 2 + (y - 18) ** 2 <= 1.7
                              or (x - 19.5) ** 2 + (y - 18) ** 2 <= 1.7)
                    if (in_head or left_ear or right_ear) and not in_eye:
                        line.append(cat)
                    elif in_eye and in_head:
                        line.append(eye)
                    else:
                        line.append(bg)
            rows.append("{" + " ".join(line) + "}")
        img.put(" ".join(rows))
        return img
    except Exception:
        return None


class ToggleSwitch(tk.Canvas):
    """A pill switch drawn by hand, so it matches the dark panel."""

    W, H = 38, 20

    def __init__(self, master, variable: tk.BooleanVar, command=None, *, bg=ROW):
        super().__init__(master, width=self.W, height=self.H, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.var = variable
        self.command = command
        self._pos = 1.0 if variable.get() else 0.0
        self._anim = None
        self._focused = False
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._on_key_toggle)
        self.bind("<Return>", self._on_key_toggle)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_key_toggle(self, _=None):
        self._toggle()
        return "break"

    def _on_focus_in(self, _=None):
        self._focused = True
        self._draw()

    def _on_focus_out(self, _=None):
        self._focused = False
        self._draw()

    def _on_destroy(self, _=None):
        if self._anim:
            try:
                self.after_cancel(self._anim)
            except Exception:
                pass
            self._anim = None

    def _toggle(self, _=None):
        self.var.set(not self.var.get())
        self._animate(1.0 if self.var.get() else 0.0)
        if self.command:
            self.command()

    def sync(self, value: bool):
        """Reflect a value decided elsewhere without re-running the command."""
        if self.var.get() != value:
            self.var.set(value)
        self._animate(1.0 if value else 0.0)

    STEP = 0.18

    def _animate(self, target):
        if self._anim:
            try:
                self.after_cancel(self._anim)
            except Exception:
                pass
            self._anim = None
        if hasattr(self, "winfo_exists"):
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
        cur = self._pos
        # Stop when this frame reaches the target instead of when it is merely
        # close to it: a fixed step overshoots 1.0 by 0.08, which is far outside
        # any "close enough" epsilon, and the loop then bounces between 0.9 and
        # 1.08 forever.
        if abs(target - cur) <= self.STEP:
            self._pos = target
            self._draw()
            return
        self._pos = cur + (self.STEP if target > cur else -self.STEP)
        self._draw()
        self._anim = self.after(12, lambda: self._animate(target))

    def _draw(self):
        self.delete("all")
        t = min(max(self._pos, 0.0), 1.0)
        track = self._mix(TRACK_OFF, ACCENT, t)
        r = self.H / 2
        self.create_oval(0, 0, self.H, self.H, fill=track, outline="")
        self.create_oval(self.W - self.H, 0, self.W, self.H, fill=track, outline="")
        self.create_rectangle(r, 0, self.W - r, self.H, fill=track, outline="")
        if getattr(self, "_focused", False):
            self.create_arc(1, 1, self.H - 1, self.H - 1, start=90, extent=180,
                            style="arc", outline=ACCENT_TEXT, width=1.5)
            self.create_arc(self.W - self.H + 1, 1, self.W - 1, self.H - 1,
                            start=270, extent=180, style="arc",
                            outline=ACCENT_TEXT, width=1.5)
            self.create_line(r, 1, self.W - r, 1, fill=ACCENT_TEXT, width=1.5)
            self.create_line(r, self.H - 1, self.W - r, self.H - 1,
                             fill=ACCENT_TEXT, width=1.5)
        knob_r = r - 3
        cx = r + (self.W - 2 * r) * t
        self.create_oval(cx - knob_r, r - knob_r, cx + knob_r, r + knob_r,
                         fill="#ffffff", outline="")

    @staticmethod
    def _mix(c1, c2, t):
        a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
        b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
        out = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
        return "#%02x%02x%02x" % out

    def set_bg(self, color):
        self.configure(bg=color)
        self._draw()


class RateSlider(tk.Canvas):
    """Minimal dark horizontal slider matching ToggleSwitch."""

    def __init__(self, master, variable: tk.DoubleVar, *,
                 from_=1.0, to=12.0, step=0.5, command=None, bg=PANEL):
        super().__init__(master, height=22, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.var = variable
        self.from_ = float(from_)
        self.to = float(to)
        self.step = float(step)
        self.command = command
        self._active = True
        self._hover = False
        self._dragging = False
        self._focused = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Left>", lambda _e: self._nudge(-1))
        self.bind("<Right>", lambda _e: self._nudge(1))
        self.bind("<Down>", lambda _e: self._nudge(-1))
        self.bind("<Up>", lambda _e: self._nudge(1))
        self.bind("<Home>", lambda _e: self._set_value(self.from_))
        self.bind("<End>", lambda _e: self._set_value(self.to))
        self._draw()

    def set_active(self, active: bool):
        self._active = bool(active)
        self._draw()

    def _on_focus_in(self, _=None):
        self._focused = True
        self._draw()

    def _on_focus_out(self, _=None):
        self._focused = False
        self._draw()

    def _nudge(self, direction: int):
        step = self.step if self.step > 0 else 0.5
        self._set_value(float(self.var.get()) + direction * step)
        return "break"

    def _set_value(self, raw):
        if self.step > 0:
            val = round(raw / self.step) * self.step
        else:
            val = raw
        val = round(min(max(val, self.from_), self.to), 1)
        if abs(self.var.get() - val) > 1e-6:
            self.var.set(val)
            self._draw()
            if self.command:
                self.command(val)
        else:
            self._draw()
        return "break"

    def _on_enter(self, _=None):
        self._hover = True
        self._draw()

    def _on_leave(self, _=None):
        self._hover = False
        self._draw()

    def _on_press(self, event):
        self.focus_set()
        self._dragging = True
        self._set_from_x(event.x)

    def _on_drag(self, event):
        if self._dragging:
            self._set_from_x(event.x)

    def _on_release(self, _=None):
        self._dragging = False
        self._draw()

    def _set_from_x(self, x):
        w = max(self.winfo_width(), 40)
        pad = 9
        usable = max(1, w - 2 * pad)
        ratio = min(max((x - pad) / usable, 0.0), 1.0)
        raw = self.from_ + ratio * (self.to - self.from_)
        self._set_value(raw)

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 40)
        h = max(self.winfo_height(), 22)
        cy = h / 2
        pad = 9
        usable = max(1, w - 2 * pad)
        val = min(max(float(self.var.get()), self.from_), self.to)
        t = (val - self.from_) / max(self.to - self.from_, 1e-6)
        cx = pad + usable * t
        tr = 2
        fill_color = ACCENT if self._active else DIM
        # Track background
        self.create_oval(pad - tr, cy - tr, pad + tr, cy + tr, fill=TRACK_OFF, outline="")
        self.create_oval(w - pad - tr, cy - tr, w - pad + tr, cy + tr, fill=TRACK_OFF, outline="")
        self.create_rectangle(pad, cy - tr, w - pad, cy + tr, fill=TRACK_OFF, outline="")
        # Filled left track
        if cx > pad:
            self.create_oval(pad - tr, cy - tr, pad + tr, cy + tr, fill=fill_color, outline="")
            self.create_rectangle(pad, cy - tr, cx, cy + tr, fill=fill_color, outline="")
        # Thumb
        focused = getattr(self, "_focused", False)
        if focused:
            self.create_oval(cx - 8.5, cy - 8.5, cx + 8.5, cy + 8.5,
                             fill="", outline=ACCENT_TEXT, width=1.5)
        r = 6.5 if (self._hover or self._dragging or focused) else 5.5
        outline = fill_color if (self._hover or self._dragging or focused) else BORDER
        self.create_oval(cx - r, cy - r, cx + r, cy + r,
                         fill="#ffffff" if self._active else FG_SOFT,
                         outline=outline, width=1.5)


class DarkScrollbar(tk.Canvas):
    """Slim auto-hiding dark vertical scrollbar without Win95 chrome."""

    def __init__(self, master, *, orient="vertical", command=None, bg=PANEL, width=10):
        super().__init__(master, width=width, bg=bg, highlightthickness=0, bd=0)
        self.orient = orient
        self.command = command
        self._first = 0.0
        self._last = 1.0
        self._hover = False
        self._drag_offset = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def configure(self, cnf=None, **kw):
        if "command" in kw:
            self.command = kw.pop("command")
        if kw or cnf:
            return super().configure(cnf, **kw)
        return None

    config = configure

    def set(self, first, last):
        self._first = max(0.0, min(1.0, float(first)))
        self._last = max(self._first, min(1.0, float(last)))
        self._draw()

    def _visible(self):
        return (self._last - self._first) < 0.999

    def _thumb_bounds(self):
        h = max(self.winfo_height(), 20)
        pad = 3
        track = max(1, h - 2 * pad)
        span = max(24, int(track * (self._last - self._first)))
        max_top = max(0, track - span)
        denom = max(1e-6, 1.0 - (self._last - self._first))
        top = pad + int((self._first / denom) * max_top)
        return top, top + span, pad, track, span

    def _on_enter(self, _=None):
        self._hover = True
        self._draw()

    def _on_leave(self, _=None):
        self._hover = False
        self._draw()

    def _on_press(self, event):
        if not self._visible() or not self.command:
            return
        top, bottom, pad, track, span = self._thumb_bounds()
        if top <= event.y <= bottom:
            self._drag_offset = event.y - top
        else:
            self._drag_offset = span / 2
            self._move_to(event.y - self._drag_offset)
        self._draw()

    def _on_drag(self, event):
        if self._drag_offset is not None and self.command:
            self._move_to(event.y - self._drag_offset)

    def _on_release(self, _=None):
        self._drag_offset = None
        self._draw()

    def _move_to(self, target_top):
        _, _, pad, track, span = self._thumb_bounds()
        max_top = max(1, track - span)
        frac = min(max((target_top - pad) / max_top, 0.0), 1.0)
        visible = self._last - self._first
        self.command("moveto", frac * max(0.0, 1.0 - visible))

    def _draw(self):
        self.delete("all")
        if not self._visible():
            self.configure(cursor="")
            return
        self.configure(cursor="hand2")
        w = max(self.winfo_width(), 10)
        top, bottom, _, _, _ = self._thumb_bounds()
        thick = 6 if (self._hover or self._drag_offset is not None) else 4
        x0 = (w - thick) / 2
        x1 = x0 + thick
        r = thick / 2
        color = ("#65728f" if self._drag_offset is not None
                 else "#4d5770" if self._hover else "#353c4f")
        self.create_oval(x0, top, x1, top + thick, fill=color, outline="")
        self.create_oval(x0, bottom - thick, x1, bottom, fill=color, outline="")
        if bottom - top > thick:
            self.create_rectangle(x0, top + r, x1, bottom - r, fill=color, outline="")


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self._started_at = time.monotonic()
        self._runtime_seconds = 0
        self._runtime_log = RuntimeLog()
        self._runtime_log.write("session", f"BongoCat 小助手 v{__version__} 启动")
        self._chat_log = ChatLog()
        self._game_attached = False
        self._exchange_alert = ""
        self._active_log_tab = "run"
        self._exchange_count = 0
        self._exchange_unread = False
        self._exchange_unread_level = "muted"
        self._chat_count = 0
        self._chat_unread = False
        self._chat_records = []
        self._chat_has_placeholder = False
        self._copy_reset_after = None
        self._export_reset_after = None
        self._root_titlebar_after = None
        self._members_titlebar_after = None
        self.events: queue.Queue = queue.Queue()
        self.worker = Worker(self.events)
        self.teammates = []
        self.gift_members = frozenset()
        self.gift_all = False
        self.teammates_connected = False
        self.teammates_error = ""
        self.members_window = None
        self.member_vars = {}
        self.member_widgets = {}
        self._member_roster_key = None
        self._pets_busy = False
        self._pets_ready = False
        self._arrange_pattern = PATTERN_HEART
        self._arrange_size = 1
        self._arrange_include_main = False
        self._arrange_auto_reflow = True
        self._arrange_busy = False
        self._arrange_can_undo = False
        self._consumable_lock_all = False
        self._consumable_locked_ids = DEFAULT_LOCKED_IDS
        self._consumable_items = []
        self._consumable_live = False
        self._consumable_watcher = False
        self._consumable_hooked = 0
        self._consumable_protected = 0
        self._consumable_inventory_ready = False
        self._consumable_error = ""
        self._pawpass_mode = PAWPASS_MODE_PETS
        self._pawpass_passes = []
        self._pawpass_live = False
        self._pawpass_ready = False
        self._pawpass_watcher = False
        self._pawpass_claiming = False
        self._pawpass_claimed_session = 0
        self._pawpass_action = ""
        self._pawpass_status_text = ""
        self._pawpass_status_level = "muted"
        self._pawpass_error = ""
        self._build()
        self.worker.start()
        self.root.after(120, self._drain)

    # -- layout ---------------------------------------------------------
    def _build(self):
        r = self.root
        r.title(f"BongoCat 小助手 v{__version__}")
        r.configure(bg=BG)
        r.geometry("1100x880")
        r.minsize(920, 620)
        self._icon = _apply_app_icon(r)
        _apply_dark_titlebar(r)
        self._root_titlebar_after = r.after(10, lambda: _apply_dark_titlebar(r))

        # Unified compact top bar (brand + live status + session counters)
        header = tk.Frame(r, bg=PANEL)
        header.pack(fill="x")
        top_inner = tk.Frame(header, bg=PANEL)
        top_inner.pack(fill="x", padx=18, pady=9)
        tk.Frame(header, bg=BORDER, height=1).pack(fill="x")

        if self._icon is not None:
            tk.Label(top_inner, image=self._icon, bg=PANEL, bd=0).pack(
                side="left", padx=(0, 8))
        tk.Label(top_inner, text="BongoCat 小助手", bg=PANEL, fg=FG,
                 font=FONT_T).pack(side="left")
        tk.Label(top_inner, text=f"v{__version__}", bg=ROW, fg=MUTED,
                 font=FONT_S, padx=6, pady=1).pack(side="left", padx=(8, 12))
        tk.Frame(top_inner, bg=BORDER, width=1, height=16).pack(side="left", padx=(0, 12))

        self.dot = tk.Canvas(top_inner, width=9, height=9, bg=PANEL, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 7))
        self.dot_id = self.dot.create_oval(0, 0, 9, 9, fill=DIM, outline="")
        self.status_lbl = tk.Label(top_inner, text="正在连接 BongoCat…", bg=PANEL,
                                   fg=MUTED, font=FONT)
        self.status_lbl.pack(side="left")

        tk.Label(top_inner, text="By Lvv", bg=PANEL, fg=DIM,
                 font=FONT_S).pack(side="right")
        tk.Frame(top_inner, bg=BORDER, width=1, height=14).pack(side="right", padx=10)
        self.runtime_lbl = tk.Label(top_inner, text="00:00:00", bg=PANEL,
                                    fg=MUTED, font=FONT_S)
        self.runtime_lbl.pack(side="right")
        self.exchange_count_lbl = tk.Label(
            top_inner, text="合成 0", bg=PANEL, fg=MUTED, font=FONT_S)
        self.exchange_count_lbl.pack(side="right", padx=(0, 12))
        self.gift_lbl = tk.Label(top_inner, text="", bg=PANEL, fg=MUTED, font=FONT_S)
        self.gift_lbl.pack(side="right", padx=(0, 12))
        self.open_lbl = tk.Label(top_inner, text="开箱 0", bg=PANEL, fg=MUTED, font=FONT_B)
        self.open_lbl.pack(side="right", padx=(0, 12))

        # Recovery alert banner (only shown when active, right below top bar)
        self.recovery_banner = tk.Label(
            r, text="", bg=BAD_BG, fg=BAD, font=FONT, anchor="w", justify="left",
            padx=14, pady=9, highlightbackground=BAD, highlightthickness=1,
            wraplength=980)
        r.bind("<Configure>", self._on_root_resize)

        # Main workspace split
        self.panes = tk.PanedWindow(r, orient="horizontal", bg=BG, bd=0,
                                    sashwidth=8, sashrelief="flat")
        self.panes.pack(fill="both", expand=True, padx=14, pady=(9, 10))

        controls_holder = tk.Frame(self.panes, bg=BG)
        self.panes.add(controls_holder, minsize=408, width=426, stretch="never")
        self.controls_canvas = tk.Canvas(controls_holder, bg=BG, bd=0,
                                         highlightthickness=0, width=414, height=1)
        controls_scrollbar = DarkScrollbar(controls_holder, bg=BG,
                                           command=self.controls_canvas.yview)
        controls_scrollbar.pack(side="right", fill="y", padx=(2, 0))
        self.controls_canvas.pack(side="left", fill="both", expand=True)
        self.controls_canvas.configure(yscrollcommand=controls_scrollbar.set)
        self.controls = tk.Frame(self.controls_canvas, bg=BG)
        self._controls_window = self.controls_canvas.create_window(
            (0, 0), window=self.controls, anchor="nw")
        self.controls_canvas.bind("<Configure>", self._on_controls_canvas_configure)
        self.controls.bind("<Configure>", self._on_controls_configure)
        controls = self.controls

        # Card 1: Pets balance + 2-column chests
        self._build_dashboard(controls)

        # Switches state
        self.var_taps = tk.BooleanVar(value=True)
        self.var_simulate = tk.BooleanVar(value=False)
        self.var_open = tk.BooleanVar(value=True)
        self.var_exchange = tk.BooleanVar(value=False)
        self.var_cd = tk.BooleanVar(value=False)
        self.var_gift = tk.BooleanVar(value=False)
        self.var_hunt = tk.BooleanVar(value=False)
        self.var_hunt_auto_pets = tk.BooleanVar(value=False)
        self.var_arrange = tk.BooleanVar(value=False)
        self.var_consumable_lock = tk.BooleanVar(value=False)
        self.var_pawpass = tk.BooleanVar(value=False)
        self.var_rate = tk.DoubleVar(value=4.0)
        self.switches = {}

        # Card 2: Auto-Tap + Speed + Rhythm (grouped together!)
        tap_card = self._card(controls)
        self.switches["taps"] = self._card_row(
            tap_card, "自动点击", "后台持续打鼓攒 Pets",
            self.var_taps, self._on_taps)
        self._divider(tap_card)
        rate_row = tk.Frame(tap_card, bg=PANEL)
        rate_row.pack(fill="x", padx=14, pady=(5, 2))
        self.rate_title_lbl = tk.Label(rate_row, text="点击速度", bg=PANEL,
                                       fg=MUTED, font=FONT_S)
        self.rate_title_lbl.pack(side="left")
        self.rate_lbl = tk.Label(rate_row, text="4.0 次/秒", bg=PANEL,
                                 fg=FG_SOFT, font=FONT_SB, width=11, anchor="e")
        self.rate_lbl.pack(side="right")
        self.rate_slider = RateSlider(rate_row, self.var_rate, from_=1.0, to=12.0,
                                      step=0.5, command=self._on_rate, bg=PANEL)
        self.rate_slider.pack(side="left", fill="x", expand=True, padx=(10, 6))
        self.switches["simulate"] = self._card_row(
            tap_card, "仿真节奏", "模拟真人快慢变化与偶尔停顿",
            self.var_simulate, self._on_simulate, compact=True)

        # Card 3: Auto-Open + Cooldown + Auto-Exchange
        chest_card = self._card(controls)
        self.switches["open"] = self._card_row(
            chest_card, "自动开箱", "宝箱就绪后自动开启",
            self.var_open, self._on_open)
        self._divider(chest_card)
        self.switches["no_cooldown"] = self._card_row(
            chest_card, "解除冷却", "跳过等待时间，仍需可开次数与 Pets",
            self.var_cd, self._on_cd)
        self._divider(chest_card)
        self.switches["exchange"] = self._card_row(
            chest_card, "自动合成", "满 10 件同品质重复道具合成，每种留 1 件",
            self.var_exchange, self._on_exchange)
        self._exchange_status_packed = False
        self.exchange_status_lbl = tk.Label(
            chest_card, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=400, cursor="hand2")
        self.exchange_status_lbl.bind("<Button-1>", lambda _e: self._select_log_tab("exchange"))

        # Card 4: Auto PawPass unlock & reward claim
        self._build_pawpass_card(controls)

        # Card 5: Consumable Lock (use fireworks/snowballs without consuming)
        self._build_consumable_card(controls)

        # Card 5: Teammate Gifting + Cyber Buddha
        social_card = self._card(controls)
        self.switches["gift"] = self._card_row(
            social_card, "帮队友开箱", "花自己的 Pets 帮选中队友开箱",
            self.var_gift, self._on_gift)
        members_bar = tk.Frame(social_card, bg=ROW)
        members_bar.pack(fill="x", padx=12, pady=(0, 7))
        self.members_summary = tk.Label(
            members_bar, text="未连接游戏", bg=ROW, fg=MUTED, font=FONT_S, anchor="w")
        self.members_summary.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        self.members_btn = tk.Button(
            members_bar, text="选人", command=self._show_members, bg=PANEL,
            fg=FG_SOFT, activebackground=ROW_HOVER, activeforeground=FG,
            font=FONT_S, bd=0, padx=9, pady=2, cursor="hand2")
        self.members_btn.pack(side="right", padx=(4, 6), pady=3)
        self.gift_all_btn = tk.Button(
            members_bar, text="全队自动", command=self._toggle_gift_all_quick,
            bg=PANEL, fg=FG_SOFT, activebackground=ACCENT_HOVER,
            activeforeground="#ffffff", font=FONT_S, bd=0, padx=9, pady=2,
            cursor="hand2")
        self.gift_all_btn.pack(side="right", pady=3)
        self._divider(social_card)
        self.switches["hunt"] = self._card_row(
            social_card, "赛博活佛", "自动随机换房，帮房内所有队友开箱",
            self.var_hunt, self._on_hunt)
        hunt_pets_bar = tk.Frame(social_card, bg=ROW, cursor="hand2")
        hunt_pets_bar._base_bg = ROW
        hunt_pets_bar.pack(fill="x", padx=12, pady=(0, 6))
        hunt_pets_left = tk.Frame(hunt_pets_bar, bg=ROW, cursor="hand2")
        hunt_pets_left.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        tk.Label(hunt_pets_left, text="Pets 不足自动补", bg=ROW, fg=FG_SOFT,
                 font=FONT_SB, cursor="hand2").pack(side="left")
        tk.Label(hunt_pets_left, text="· 按顶部数量自动增加", bg=ROW, fg=MUTED,
                 font=FONT_S, cursor="hand2").pack(side="left", padx=(4, 0))
        hunt_pets_sw = ToggleSwitch(
            hunt_pets_bar, self.var_hunt_auto_pets, self._on_hunt_auto_pets, bg=ROW)
        hunt_pets_sw.pack(side="right", padx=(6, 8), pady=4)
        for widget in (hunt_pets_bar, hunt_pets_left, *hunt_pets_left.winfo_children()):
            widget.bind("<Button-1>", lambda _e, s=hunt_pets_sw: s._toggle())
        self._bind_hover(hunt_pets_bar, hunt_pets_bar, hunt_pets_sw)
        self.switches["hunt_auto_pets"] = hunt_pets_sw
        self._hunt_status_packed = False
        self.hunt_status_lbl = tk.Label(
            social_card, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=400)

        # Card 6: Creative Cat Formations & Custom Text
        self._build_arrange_card(controls)

        def bind_wheel(widget):
            widget.bind("<MouseWheel>", self._scroll_controls)
            widget.bind("<FocusIn>", lambda _e, w=widget: self._ensure_control_visible(w),
                        add="+")
            for child in widget.winfo_children():
                bind_wheel(child)

        bind_wheel(self.controls)
        self.controls_canvas.bind("<MouseWheel>", self._scroll_controls)

        # Right panel: Unified tabbed log card
        self._build_log_panel()

    def _on_controls_canvas_configure(self, event):
        self.controls_canvas.itemconfigure(self._controls_window, width=event.width)
        self._sync_controls_scroll()

    def _on_controls_configure(self, _event=None):
        self._sync_controls_scroll()

    def _sync_controls_scroll(self):
        canvas = getattr(self, "controls_canvas", None)
        controls = getattr(self, "controls", None)
        if canvas is None or controls is None:
            return
        try:
            bbox = canvas.bbox("all")
            if bbox is not None:
                canvas.configure(scrollregion=bbox)
            view_h = canvas.winfo_height()
            total_h = controls.winfo_reqheight()
            if view_h > 1 and total_h <= view_h:
                canvas.yview_moveto(0.0)
        except Exception:
            pass

    def _ensure_control_visible(self, widget):
        canvas = getattr(self, "controls_canvas", None)
        controls = getattr(self, "controls", None)
        if canvas is None or controls is None:
            return
        try:
            total_h = max(controls.winfo_height(), controls.winfo_reqheight())
            view_h = canvas.winfo_height()
            if total_h <= view_h or total_h <= 1:
                return
            target = (widget.master if isinstance(widget, ToggleSwitch)
                      and widget.master is not None else widget)
            y_top = target.winfo_rooty() - controls.winfo_rooty()
            y_bot = y_top + max(target.winfo_height(), target.winfo_reqheight())
            first, last = canvas.yview()
            vis_top = first * total_h
            vis_bot = last * total_h
            margin = 8
            if y_top - margin < vis_top:
                canvas.yview_moveto(max(0.0, (y_top - margin) / total_h))
            elif y_bot + margin > vis_bot:
                canvas.yview_moveto(min(1.0, max(0.0, (y_bot + margin - view_h) / total_h)))
        except Exception:
            pass

    def _on_root_resize(self, event):
        if event.widget is self.root and hasattr(self, "recovery_banner"):
            self.recovery_banner.configure(wraplength=max(260, event.width - 64))

    def _card(self, parent, *, last=False):
        card = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER,
                        highlightthickness=1)
        card.pack(fill="x", pady=(0, 0 if last else 5))
        return card

    @staticmethod
    def _divider(parent):
        tk.Frame(parent, bg=DIVIDER, height=1).pack(fill="x", padx=14)

    def _build_dashboard(self, parent):
        card = self._card(parent)

        # Pets header + quick presets + numeric add
        pets = tk.Frame(card, bg=PANEL)
        pets.pack(fill="x", padx=12, pady=(7, 6))
        top = tk.Frame(pets, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="Pets 余额", bg=PANEL, fg=MUTED, font=FONT_S).pack(side="left", pady=(4, 0))
        self.pets_balance_lbl = tk.Label(top, text="—", bg=PANEL, fg=FG, font=FONT_NUM)
        self.pets_balance_lbl.pack(side="right")

        form = tk.Frame(pets, bg=PANEL)
        form.pack(fill="x", pady=(4, 0))
        self.var_pets_amount = tk.StringVar(value="100000")
        self.var_pets_amount.trace_add("write", lambda *_a: self._on_pets_amount_changed())
        self.pets_preset_btns = {}
        for label, amount in PETS_PRESETS:
            btn = tk.Button(
                form, text=label,
                command=lambda a=amount: self._select_pets_preset(a),
                bg=ROW, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=6, pady=3,
                cursor="hand2")
            btn.pack(side="left", padx=(0, 3))
            self.pets_preset_btns[amount] = btn

        self.pets_entry = tk.Entry(
            form, textvariable=self.var_pets_amount, width=10, bg=BG, fg=FG,
            insertbackground=FG, selectbackground=ACCENT, disabledbackground=BG,
            disabledforeground=MUTED, font=FONT, bd=0, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=ACCENT, justify="right")
        self.pets_entry.pack(side="left", fill="x", expand=True, padx=(3, 5), ipady=3)
        self.pets_entry.bind("<Return>", self._on_add_pets)
        self.pets_entry.bind("<KeyRelease>", lambda _e: self._on_pets_amount_changed())
        self.pets_add_btn = tk.Button(
            form, text="增加 Pets", command=self._on_add_pets, bg=ROW,
            fg=DIM, activebackground=ACCENT_HOVER, activeforeground="#ffffff",
            disabledforeground=DIM, font=FONT_B, bd=0, padx=10, pady=3,
            cursor="hand2", state="disabled")
        self.pets_add_btn.pack(side="right")
        self._sync_preset_highlight()

        self._pets_result_packed = False
        self.pets_result_lbl = tk.Label(
            pets, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=380)

        self._divider(card)

        # 2-column compact chest status tiles
        chests = tk.Frame(card, bg=PANEL)
        chests.pack(fill="x", padx=10, pady=(5, 6))
        chests.columnconfigure(0, weight=1, uniform="chest")
        chests.columnconfigure(1, weight=1, uniform="chest")
        self.chest_widgets = {}
        self.chest_token_widgets = {}
        self.chest_history_widgets = {}
        self._chest_recent_packed = {}
        for idx, (name, label) in enumerate((("normal", "普通宝箱"), ("emote", "表情宝箱"))):
            tile = tk.Frame(chests, bg=ROW)
            tile.grid(row=0, column=idx, sticky="nsew",
                      padx=(0, 4) if idx == 0 else (4, 0))
            head = tk.Frame(tile, bg=ROW)
            head.pack(fill="x", padx=9, pady=(5, 1))
            tk.Label(head, text=label, bg=ROW, fg=FG, font=FONT_B).pack(side="left")
            tokens = tk.Label(head, text="余 — 箱", bg=ROW, fg=DIM, font=FONT_SB)
            tokens.pack(side="right")
            self.chest_token_widgets[name] = tokens
            state = tk.Label(tile, text="等待连接", bg=ROW, fg=MUTED, font=FONT_S, anchor="w")
            state.pack(fill="x", padx=9, pady=(0, 1))
            self.chest_widgets[name] = state
            forecast = tk.Label(tile, text="", bg=ROW, fg=MUTED, font=FONT_S,
                                anchor="w", justify="left", wraplength=170)
            forecast.pack(fill="x", padx=9, pady=(0, 4))
            recent = tk.Label(tile, text="", bg=ROW, fg=DIM, font=FONT_S, anchor="w")
            self.chest_history_widgets[name] = (recent, forecast)
            self._chest_recent_packed[name] = False

    def _select_pets_preset(self, amount: str):
        if self._pets_busy:
            return
        self.var_pets_amount.set(amount)
        self._sync_preset_highlight()
        self._sync_pets_amount(amount)
        self.pets_entry.focus_set()
        self.pets_entry.icursor("end")

    def _on_pets_amount_changed(self):
        self._sync_preset_highlight()
        self._sync_pets_amount()

    def _sync_pets_amount(self, raw=None):
        if raw is None:
            var = getattr(self, "var_pets_amount", None)
            if var is None:
                return None
            raw = var.get()
        try:
            amount = parse_pets_amount(raw)
        except ValueError:
            amount = None
        worker = getattr(self, "worker", None)
        if worker is not None:
            worker.set_opt(hunt_pets_amount=amount)
        return amount

    def _sync_preset_highlight(self):
        btns = getattr(self, "pets_preset_btns", None)
        if not btns:
            return
        current = self.var_pets_amount.get().strip()
        for amount, btn in btns.items():
            active = (current == amount)
            btn.configure(bg=ACCENT_SOFT if active else ROW,
                          fg=ACCENT_TEXT if active else FG_SOFT)

    def _show_pets_result(self, text, color):
        self.pets_result_lbl.configure(text=text, fg=color)
        if text and not getattr(self, "_pets_result_packed", False):
            self.pets_result_lbl.pack(fill="x", pady=(3, 0))
            self._pets_result_packed = True
        elif not text and getattr(self, "_pets_result_packed", False):
            self.pets_result_lbl.pack_forget()
            self._pets_result_packed = False

    def _show_inline_status(self, label, attr_name, text, color):
        label.configure(text=text, fg=color)
        if not hasattr(self, attr_name):
            return
        packed = getattr(self, attr_name)
        if text and not packed:
            label.pack(fill="x", padx=14, pady=(0, 6))
            setattr(self, attr_name, True)
        elif not text and packed:
            label.pack_forget()
            setattr(self, attr_name, False)

    def _build_arrange_card(self, parent):
        card = self._card(parent, last=True)
        self.arrange_card = card

        # Header switch row (related settings stay hidden while switched off)
        self.switches["arrange"] = self._card_row(
            card, "花式摆阵", "创意阵型 · 人数变动自动重排",
            self.var_arrange, self._on_arrange_toggle)

        # Collapsible settings body (packed only when var_arrange is True)
        self._arrange_settings_packed = False
        settings = tk.Frame(card, bg=PANEL)
        self.arrange_settings = settings
        self._divider(settings)

        # 9 formation buttons (5 + 4 uniform rows)
        grid1 = tk.Frame(settings, bg=PANEL)
        grid1.pack(fill="x", padx=12, pady=(6, 3))
        grid2 = tk.Frame(settings, bg=PANEL)
        grid2.pack(fill="x", padx=12, pady=(0, 4))
        self.arrange_pattern_btns = {}
        first_row = ARRANGE_PATTERNS[:5]
        second_row = ARRANGE_PATTERNS[5:]
        for col, (pid, _key, label) in enumerate(first_row):
            grid1.columnconfigure(col, weight=1, uniform="arr_p1")
            btn = tk.Button(
                grid1, text=label,
                command=lambda p=pid: self._select_arrange_pattern(p),
                bg=ROW, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=2, pady=3,
                cursor="hand2")
            btn.grid(row=0, column=col, sticky="ew",
                     padx=(0, 3 if col < len(first_row) - 1 else 0))
            self.arrange_pattern_btns[pid] = btn
        for col, (pid, _key, label) in enumerate(second_row):
            grid2.columnconfigure(col, weight=1, uniform="arr_p2")
            btn = tk.Button(
                grid2, text=label,
                command=lambda p=pid: self._select_arrange_pattern(p),
                bg=ROW, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=2, pady=3,
                cursor="hand2")
            btn.grid(row=0, column=col, sticky="ew",
                     padx=(0, 3 if col < len(second_row) - 1 else 0))
            self.arrange_pattern_btns[pid] = btn

        # Conditional custom text bar (shown only when Aa 摆字 is selected)
        self._arrange_text_packed = False
        self.arrange_text_bar = tk.Frame(settings, bg=ROW)
        tk.Label(self.arrange_text_bar, text="文字", bg=ROW, fg=MUTED,
                 font=FONT_S).pack(side="left", padx=(8, 4), pady=4)
        self.var_arrange_text = tk.StringVar(value="CAT")
        self.arrange_text_entry = tk.Entry(
            self.arrange_text_bar, textvariable=self.var_arrange_text, width=10,
            bg=BG, fg=FG, insertbackground=FG, selectbackground=ACCENT,
            disabledbackground=BG, disabledforeground=MUTED, font=FONT_S, bd=0,
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT)
        self.arrange_text_entry.pack(side="left", fill="x", expand=True, padx=(0, 5), pady=4, ipady=2)
        self.arrange_text_entry.bind("<Return>", self._on_arrange)
        self.arrange_text_chip_btns = {}
        for chip in ARRANGE_TEXT_PRESETS:
            cbtn = tk.Button(
                self.arrange_text_bar, text=chip,
                command=lambda t=chip: self._select_arrange_text_preset(t),
                bg=PANEL, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=6, pady=1,
                cursor="hand2")
            cbtn.pack(side="left", padx=(0, 3), pady=4)
            self.arrange_text_chip_btns[chip] = cbtn

        # Inset bar (Size presets + Include MainCat + Auto-reflow toggles)
        self.arrange_opts_bar = tk.Frame(settings, bg=ROW)
        self.arrange_opts_bar.pack(fill="x", padx=12, pady=(0, 5))
        tk.Label(self.arrange_opts_bar, text="规模", bg=ROW, fg=MUTED,
                 font=FONT_S).pack(side="left", padx=(8, 4), pady=4)
        self.arrange_size_btns = {}
        for sid, _key, label in ARRANGE_SIZES:
            sbtn = tk.Button(
                self.arrange_opts_bar, text=label,
                command=lambda s=sid: self._select_arrange_size(s),
                bg=PANEL, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=7, pady=1,
                cursor="hand2")
            sbtn.pack(side="left", padx=(0, 3), pady=3)
            self.arrange_size_btns[sid] = sbtn

        self.arrange_auto_btn = tk.Button(
            self.arrange_opts_bar, text="变动重排", command=self._toggle_arrange_auto,
            bg=ACCENT_SOFT, fg=ACCENT_TEXT, activebackground=ACCENT_HOVER,
            activeforeground="#ffffff", font=FONT_S, bd=0, padx=8, pady=1,
            cursor="hand2")
        self.arrange_auto_btn.pack(side="right", padx=(3, 6), pady=3)
        self.arrange_main_btn = tk.Button(
            self.arrange_opts_bar, text="含主猫", command=self._toggle_arrange_main,
            bg=PANEL, fg=FG_SOFT, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT_S, bd=0, padx=8, pady=1,
            cursor="hand2")
        self.arrange_main_btn.pack(side="right", pady=3)

        # Action row: Undo + Primary Arrange button
        action_bar = tk.Frame(settings, bg=PANEL)
        action_bar.pack(fill="x", padx=12, pady=(0, 6))
        self.arrange_undo_btn = tk.Button(
            action_bar, text="撤销", command=self._on_arrange_undo, bg=ROW, fg=DIM,
            activebackground=ROW_HOVER, activeforeground=FG,
            disabledforeground=DIM, font=FONT_S, bd=0, padx=12, pady=3,
            cursor="hand2", state="disabled")
        self.arrange_undo_btn.pack(side="left", padx=(0, 6))
        self.arrange_btn = tk.Button(
            action_bar, text="一键排布", command=self._on_arrange, bg=ROW, fg=DIM,
            activebackground=ACCENT_HOVER, activeforeground="#ffffff",
            disabledforeground=DIM, font=FONT_B, bd=0, padx=10, pady=3,
            cursor="hand2", state="disabled")
        self.arrange_btn.pack(side="left", fill="x", expand=True)

        self._arrange_status_packed = False
        self.arrange_status_lbl = tk.Label(
            settings, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=390)

        self._sync_arrange_visibility()
        self._refresh_arrange_controls()

    def _arrange_enabled(self) -> bool:
        var = getattr(self, "var_arrange", None)
        return True if var is None else bool(var.get())

    def _reveal_arrange_card(self):
        root = getattr(self, "root", None)
        card = getattr(self, "arrange_card", None)
        if root is None or card is None:
            return
        try:
            if not root.winfo_exists():
                return
            root.update_idletasks()
        except Exception:
            return
        self._sync_controls_scroll()
        self._ensure_control_visible(card)

    def _sync_arrange_visibility(self):
        settings = getattr(self, "arrange_settings", None)
        if settings is None:
            return
        want = self._arrange_enabled()
        packed = getattr(self, "_arrange_settings_packed", False)
        if want and not packed:
            settings.pack(fill="x")
            self._arrange_settings_packed = True
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._reveal_arrange_card)
                except Exception:
                    pass
        elif not want and packed:
            settings.pack_forget()
            self._arrange_settings_packed = False
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._sync_controls_scroll)
                except Exception:
                    pass

    def _on_arrange_toggle(self):
        enabled = self._arrange_enabled()
        self._sync_arrange_visibility()
        self.worker.set_arrange_enabled(enabled)
        self._refresh_arrange_controls()
        self._note("花式摆阵 " + ("开" if enabled else "关"),
                   "good" if enabled else "muted")

    def _select_arrange_pattern(self, pattern: int):
        if self._arrange_busy:
            return
        self._arrange_pattern = pattern
        self._refresh_arrange_controls()
        if pattern == PATTERN_TEXT and hasattr(self, "arrange_text_entry"):
            self.arrange_text_entry.focus_set()
            self.arrange_text_entry.icursor("end")

    def _select_arrange_size(self, size: int):
        if self._arrange_busy:
            return
        self._arrange_size = size
        self._refresh_arrange_controls()

    def _select_arrange_text_preset(self, text: str):
        if self._arrange_busy:
            return
        self.var_arrange_text.set(text)
        if hasattr(self, "arrange_text_entry"):
            self.arrange_text_entry.focus_set()
            self.arrange_text_entry.icursor("end")

    def _toggle_arrange_main(self):
        if self._arrange_busy:
            return
        self._arrange_include_main = not self._arrange_include_main
        self._refresh_arrange_controls()

    def _toggle_arrange_auto(self):
        self._arrange_auto_reflow = not self._arrange_auto_reflow
        self.worker.set_arrange_auto_reflow(self._arrange_auto_reflow)
        self._refresh_arrange_controls()
        self._note("人数变动自动重排 " + ("开" if self._arrange_auto_reflow else "关"),
                   "good" if self._arrange_auto_reflow else "muted")

    def _refresh_arrange_controls(self):
        if not hasattr(self, "arrange_btn"):
            return
        enabled = self._arrange_enabled()
        ready = (enabled and self._game_attached and not self._arrange_busy
                 and not getattr(self, "_exchange_alert", ""))
        self.arrange_btn.configure(
            state="normal" if ready else "disabled",
            text="排布中…" if self._arrange_busy else "一键排布",
            bg=ACCENT if ready else ROW,
            fg="#ffffff" if ready else DIM)
        can_undo = ready and self._arrange_can_undo
        self.arrange_undo_btn.configure(
            state="normal" if can_undo else "disabled",
            bg=ROW,
            fg=FG_SOFT if can_undo else DIM)
        for pid, btn in getattr(self, "arrange_pattern_btns", {}).items():
            active = (pid == self._arrange_pattern)
            btn.configure(
                state="disabled" if self._arrange_busy else "normal",
                bg=ACCENT_SOFT if active else ROW,
                fg=ACCENT_TEXT if active else FG_SOFT)
        for sid, btn in getattr(self, "arrange_size_btns", {}).items():
            active = (sid == self._arrange_size)
            btn.configure(
                state="disabled" if self._arrange_busy else "normal",
                bg=ACCENT_SOFT if active else PANEL,
                fg=ACCENT_TEXT if active else FG_SOFT)
        if hasattr(self, "arrange_main_btn"):
            self.arrange_main_btn.configure(
                state="disabled" if self._arrange_busy else "normal",
                bg=ACCENT_SOFT if self._arrange_include_main else PANEL,
                fg=ACCENT_TEXT if self._arrange_include_main else FG_SOFT)
        if hasattr(self, "arrange_auto_btn"):
            self.arrange_auto_btn.configure(
                bg=ACCENT_SOFT if self._arrange_auto_reflow else PANEL,
                fg=ACCENT_TEXT if self._arrange_auto_reflow else MUTED)
        if hasattr(self, "arrange_text_bar"):
            want_text = (self._arrange_pattern == PATTERN_TEXT)
            if want_text and not self._arrange_text_packed:
                self.arrange_text_bar.pack(
                    before=self.arrange_opts_bar, fill="x", padx=12, pady=(0, 4))
                self._arrange_text_packed = True
                if enabled:
                    root = getattr(self, "root", None)
                    if root is not None:
                        try:
                            root.after_idle(self._reveal_arrange_card)
                        except Exception:
                            pass
            elif not want_text and self._arrange_text_packed:
                self.arrange_text_bar.pack_forget()
                self._arrange_text_packed = False
                if enabled:
                    self._sync_controls_scroll()
            if hasattr(self, "arrange_text_entry"):
                self.arrange_text_entry.configure(
                    state="disabled" if self._arrange_busy else "normal")
            for btn in getattr(self, "arrange_text_chip_btns", {}).values():
                btn.configure(state="disabled" if self._arrange_busy else "normal")

    def _show_arrange_status(self, text, color, *, reveal=False):
        if not hasattr(self, "arrange_status_lbl"):
            return
        at_bottom = False
        canvas = getattr(self, "controls_canvas", None)
        if canvas is not None:
            try:
                at_bottom = canvas.yview()[1] >= 0.99
            except Exception:
                pass
        self._show_inline_status(
            self.arrange_status_lbl, "_arrange_status_packed", text, color)
        if text and self._arrange_enabled() and (reveal or at_bottom):
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._reveal_arrange_card)
                except Exception:
                    pass

    def _on_arrange(self, _event=None):
        if self._arrange_busy or not self._arrange_enabled():
            return "break"
        text = self.var_arrange_text.get() if hasattr(self, "var_arrange_text") else ""
        try:
            self.worker.request_arrange(
                pattern=self._arrange_pattern,
                size=self._arrange_size,
                include_main=self._arrange_include_main,
                auto_reflow=self._arrange_auto_reflow,
                text=text,
                undo=False)
        except ValueError as exc:
            self._show_arrange_status(str(exc), BAD, reveal=True)
            return "break"
        self._arrange_busy = True
        self._show_arrange_status("正在排布猫猫…", MUTED, reveal=True)
        self._refresh_arrange_controls()
        return "break"

    def _on_arrange_undo(self):
        if self._arrange_busy or not self._arrange_can_undo or not self._arrange_enabled():
            return
        try:
            self.worker.request_arrange(undo=True)
        except ValueError as exc:
            self._show_arrange_status(str(exc), BAD, reveal=True)
            return
        self._arrange_busy = True
        self._show_arrange_status("正在撤销排布…", MUTED, reveal=True)
        self._refresh_arrange_controls()

    def _build_pawpass_card(self, parent):
        if not hasattr(self, "_pawpass_mode"):
            self._pawpass_mode = PAWPASS_MODE_PETS
        if not hasattr(self, "_pawpass_passes"):
            self._pawpass_passes = []
        if not hasattr(self, "_pawpass_live"):
            self._pawpass_live = False
        if not hasattr(self, "_pawpass_ready"):
            self._pawpass_ready = False
        if not hasattr(self, "_pawpass_watcher"):
            self._pawpass_watcher = False
        if not hasattr(self, "_pawpass_claiming"):
            self._pawpass_claiming = False
        if not hasattr(self, "_pawpass_claimed_session"):
            self._pawpass_claimed_session = 0
        if not hasattr(self, "_pawpass_action"):
            self._pawpass_action = ""
        if not hasattr(self, "_pawpass_status_text"):
            self._pawpass_status_text = ""
        if not hasattr(self, "_pawpass_status_level"):
            self._pawpass_status_level = "muted"
        if not hasattr(self, "_pawpass_error"):
            self._pawpass_error = ""
        if not hasattr(self, "var_pawpass"):
            self.var_pawpass = tk.BooleanVar(value=False)

        card = self._card(parent)
        self.pawpass_card = card
        self.switches["pawpass"] = self._card_row(
            card, "自动解锁 PawPass", "自动补点击并领取通行证奖励，领完等待下一期",
            self.var_pawpass, self._on_pawpass_toggle)

        # Compact always-visible summary bar (shown while settings are collapsed).
        self._pawpass_compact_packed = False
        self.pawpass_compact_bar = tk.Frame(card, bg=ROW)
        self.pawpass_compact_title = tk.Label(
            self.pawpass_compact_bar, text="PawPass 通行证", bg=ROW, fg=MUTED,
            font=FONT_S, anchor="w")
        self.pawpass_compact_title.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        self.pawpass_compact_badge = tk.Label(
            self.pawpass_compact_bar, text="未连接游戏", bg=ROW, fg=DIM,
            font=FONT_S, anchor="e")
        self.pawpass_compact_badge.pack(side="right", padx=(4, 10), pady=4)

        # Collapsible settings body (shown when switch is ON).
        self._pawpass_settings_packed = False
        settings = tk.Frame(card, bg=PANEL)
        self.pawpass_settings = settings
        self._divider(settings)

        mode_bar = tk.Frame(settings, bg=ROW)
        mode_bar.pack(fill="x", padx=12, pady=(6, 4))
        tk.Label(mode_bar, text="补点击方式", bg=ROW, fg=MUTED,
                 font=FONT_S).pack(side="left", padx=(10, 6), pady=4)
        self.pawpass_mode_btns = {}
        for mode in PAWPASS_MODES:
            btn = tk.Button(
                mode_bar, text=PAWPASS_MODE_LABELS[mode],
                command=lambda m=mode: self._select_pawpass_mode(m),
                bg=PANEL, fg=FG_SOFT, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=8, pady=2,
                cursor="hand2")
            btn.pack(side="left", padx=(0, 4), pady=3)
            self.pawpass_mode_btns[mode] = btn

        progress_bar = tk.Frame(settings, bg=ROW)
        progress_bar.pack(fill="x", padx=12, pady=(0, 5))
        self.pawpass_progress_lbl = tk.Label(
            progress_bar, text="等待连接 BongoCat…", bg=ROW, fg=MUTED,
            font=FONT_S, anchor="w")
        self.pawpass_progress_lbl.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        self.pawpass_count_lbl = tk.Label(
            progress_bar, text="", bg=ROW, fg=DIM, font=FONT_SB, anchor="e")
        self.pawpass_count_lbl.pack(side="right", padx=(4, 10), pady=4)

        self._pawpass_status_packed = False
        self.pawpass_status_lbl = tk.Label(
            settings, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=390)

        self._sync_pawpass_visibility()
        self._refresh_pawpass_controls()

    def _pawpass_enabled(self) -> bool:
        var = getattr(self, "var_pawpass", None)
        return False if var is None else bool(var.get())

    def _reveal_pawpass_card(self):
        root = getattr(self, "root", None)
        card = getattr(self, "pawpass_card", None)
        if root is None or card is None:
            return
        try:
            if not root.winfo_exists():
                return
            root.update_idletasks()
        except Exception:
            return
        self._sync_controls_scroll()
        self._ensure_control_visible(card)

    def _sync_pawpass_visibility(self):
        settings = getattr(self, "pawpass_settings", None)
        compact_bar = getattr(self, "pawpass_compact_bar", None)
        want = self._pawpass_enabled()
        if compact_bar is not None:
            compact_packed = getattr(self, "_pawpass_compact_packed", False)
            if not want and not compact_packed:
                compact_bar.pack(fill="x", padx=12, pady=(0, 7))
                self._pawpass_compact_packed = True
            elif want and compact_packed:
                compact_bar.pack_forget()
                self._pawpass_compact_packed = False
        if settings is None:
            return
        packed = getattr(self, "_pawpass_settings_packed", False)
        if want and not packed:
            settings.pack(fill="x")
            self._pawpass_settings_packed = True
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._reveal_pawpass_card)
                except Exception:
                    pass
        elif not want and packed:
            settings.pack_forget()
            self._pawpass_settings_packed = False
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._sync_controls_scroll)
                except Exception:
                    pass

    def _on_pawpass_toggle(self):
        enabled = self._pawpass_enabled()
        mode = getattr(self, "_pawpass_mode", PAWPASS_MODE_PETS)
        self._sync_pawpass_visibility()
        self.worker.set_pawpass(enabled=enabled, mode=mode)
        self._refresh_pawpass_controls()
        if enabled:
            self._note(f"自动解锁 PawPass 开（{PAWPASS_MODE_LABELS[mode]}）", "good")
        else:
            self._note("自动解锁 PawPass 关", "muted")

    def _select_pawpass_mode(self, mode: str):
        norm = normalize_pawpass_mode(mode)
        if norm == getattr(self, "_pawpass_mode", PAWPASS_MODE_PETS):
            return
        self._pawpass_mode = norm
        self.worker.set_pawpass(mode=norm)
        self._refresh_pawpass_controls()
        self._note(f"PawPass 补点击方式已切换为「{PAWPASS_MODE_LABELS[norm]}」", "good")

    def _refresh_pawpass_controls(self):
        enabled = self._pawpass_enabled()
        attached = bool(getattr(self, "_game_attached", False))
        mode = getattr(self, "_pawpass_mode", PAWPASS_MODE_PETS)
        passes = list(getattr(self, "_pawpass_passes", ()))
        live = bool(getattr(self, "_pawpass_live", False))
        ready = bool(getattr(self, "_pawpass_ready", False))
        claimed_session = int(getattr(self, "_pawpass_claimed_session", 0) or 0)
        plan = plan_pawpass(passes)
        dp = plan.get("display_pass")

        for m, btn in getattr(self, "pawpass_mode_btns", {}).items():
            selected = (m == mode)
            btn.configure(
                bg=ACCENT_SOFT if selected else PANEL,
                fg=ACCENT_TEXT if selected else FG_SOFT,
            )

        # Compact always-visible bar (when collapsed).
        if hasattr(self, "pawpass_compact_title") and hasattr(self, "pawpass_compact_badge"):
            if not attached:
                self.pawpass_compact_title.configure(text="PawPass 通行证", fg=MUTED)
                self.pawpass_compact_badge.configure(text="未连接游戏", fg=DIM)
            elif not live:
                self.pawpass_compact_title.configure(text="PawPass 通行证", fg=MUTED)
                self.pawpass_compact_badge.configure(text="状态读取中…", fg=MUTED)
            elif dp is None:
                self.pawpass_compact_title.configure(text="PawPass 通行证", fg=MUTED)
                self.pawpass_compact_badge.configure(text="暂无赛季", fg=DIM)
            else:
                s_lbl = pawpass_season_label(dp["season"])
                t_lbl = pawpass_track_label(dp["has_free"], dp["has_premium"])
                self.pawpass_compact_title.configure(text=f"{s_lbl}（{t_lbl}）", fg=FG_SOFT)
                unclaimed = plan["total_unclaimed"]
                if not dp["is_joined"]:
                    self.pawpass_compact_badge.configure(text="等待本期资格", fg=MUTED)
                elif unclaimed > 0:
                    self.pawpass_compact_badge.configure(
                        text=f"已领 {dp['eligible_claimed']}/{dp['eligible_total']} · 待领 {unclaimed}",
                        fg=WARN,
                    )
                else:
                    self.pawpass_compact_badge.configure(
                        text=f"{dp['eligible_claimed']}/{dp['eligible_total']} 已全部领完",
                        fg=GOOD,
                    )

        # Expanded progress strip.
        if hasattr(self, "pawpass_progress_lbl") and hasattr(self, "pawpass_count_lbl"):
            if not attached:
                self.pawpass_progress_lbl.configure(text="等待连接 BongoCat…", fg=DIM)
                self.pawpass_count_lbl.configure(text="", fg=DIM)
            elif not live or (enabled and not ready and dp is None):
                self.pawpass_progress_lbl.configure(text="正在读取通行证信息…", fg=MUTED)
                self.pawpass_count_lbl.configure(text="", fg=DIM)
            elif dp is None:
                self.pawpass_progress_lbl.configure(text="暂未检测到可用通行证", fg=MUTED)
                self.pawpass_count_lbl.configure(text="", fg=DIM)
            else:
                s_lbl = pawpass_season_label(dp["season"])
                t_lbl = pawpass_track_label(dp["has_free"], dp["has_premium"])
                taps = dp.get("taps")
                total_taps = int(dp.get("total_taps", 0) or 0)
                if taps is not None and total_taps > 0:
                    prog = f"{s_lbl}（{t_lbl}） · {taps:,} / {total_taps:,} 点击"
                else:
                    prog = f"{s_lbl}（{t_lbl}）"
                self.pawpass_progress_lbl.configure(text=prog, fg=FG_SOFT)
                if dp["is_joined"] and dp["eligible_total"] > 0:
                    done = dp["eligible_unclaimed"] == 0
                    self.pawpass_count_lbl.configure(
                        text=f"已领 {dp['eligible_claimed']}/{dp['eligible_total']}",
                        fg=GOOD if done else ACCENT_TEXT,
                    )
                else:
                    self.pawpass_count_lbl.configure(text="未加入", fg=DIM)

        # Expanded inline status line.
        if hasattr(self, "pawpass_status_lbl"):
            err = getattr(self, "_pawpass_error", "")
            raw_status = getattr(self, "_pawpass_status_text", "")
            raw_level = getattr(self, "_pawpass_status_level", "muted")
            if not enabled:
                text, color = "", MUTED
            elif err:
                text, color = f"自动解锁暂不可用：{err}", BAD
            elif not attached:
                text, color = "等待连接 BongoCat 后自动生效", MUTED
            elif raw_status:
                suffix = f" · 本次已领 {claimed_session} 档" if claimed_session > 0 else ""
                text = raw_status + suffix
                color = {"good": GOOD, "warn": WARN, "bad": BAD, "accent": ACCENT_TEXT}.get(
                    raw_level, MUTED)
            else:
                text, color = "正在初始化 PawPass 监听…", MUTED
            self._show_inline_status(
                self.pawpass_status_lbl, "_pawpass_status_packed", text, color)

    def _build_consumable_card(self, parent):
        if not hasattr(self, "_consumable_lock_all"):
            self._consumable_lock_all = False
        if not hasattr(self, "_consumable_locked_ids"):
            self._consumable_locked_ids = DEFAULT_LOCKED_IDS
        if not hasattr(self, "_consumable_items"):
            self._consumable_items = []
        if not hasattr(self, "_consumable_live"):
            self._consumable_live = False
        if not hasattr(self, "_consumable_watcher"):
            self._consumable_watcher = False
        if not hasattr(self, "_consumable_hooked"):
            self._consumable_hooked = 0
        if not hasattr(self, "_consumable_protected"):
            self._consumable_protected = 0
        if not hasattr(self, "_consumable_inventory_ready"):
            self._consumable_inventory_ready = False
        if not hasattr(self, "_consumable_error"):
            self._consumable_error = ""
        if not hasattr(self, "var_consumable_lock"):
            self.var_consumable_lock = tk.BooleanVar(value=False)

        card = self._card(parent)
        self.consumable_card = card
        self.switches["consumable_lock"] = self._card_row(
            card, "消耗品锁定", "锁定后使用烟花、雪球等消耗品不减数量",
            self.var_consumable_lock, self._on_consumable_toggle)

        # Compact always-visible stock strip (shown when lock details are collapsed).
        self._consumable_stock_packed = False
        self.consumable_stock_bar = tk.Frame(card, bg=ROW)
        self.consumable_stock_items = tk.Frame(self.consumable_stock_bar, bg=ROW)
        self.consumable_stock_items.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        self.consumable_stock_total = tk.Label(
            self.consumable_stock_bar, text="未连接游戏", bg=ROW, fg=DIM,
            font=FONT_S, anchor="e")
        self.consumable_stock_total.pack(side="right", padx=(4, 10), pady=4)
        self.consumable_stock_widgets = {}
        self._consumable_stock_key = None

        self._consumable_settings_packed = False
        settings = tk.Frame(card, bg=PANEL)
        self.consumable_settings = settings
        self._divider(settings)

        bar = tk.Frame(settings, bg=ROW)
        bar.pack(fill="x", padx=12, pady=(6, 4))
        self.consumable_summary_lbl = tk.Label(
            bar, text="", bg=ROW, fg=MUTED, font=FONT_S, anchor="w")
        self.consumable_summary_lbl.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=4)
        self.consumable_all_btn = tk.Button(
            bar, text="全部锁定", command=self._toggle_consumable_lock_all,
            bg=PANEL, fg=FG_SOFT, activebackground=ACCENT_HOVER,
            activeforeground="#ffffff", font=FONT_S, bd=0, padx=9, pady=2,
            cursor="hand2")
        self.consumable_all_btn.pack(side="right", padx=(4, 6), pady=3)

        self.consumable_items_frame = tk.Frame(settings, bg=PANEL)
        self.consumable_items_frame.pack(fill="x", padx=12, pady=(0, 5))
        self.consumable_item_rows = {}
        self._consumable_rows_key = None

        self._consumable_status_packed = False
        self.consumable_status_lbl = tk.Label(
            settings, text="", bg=PANEL, fg=MUTED, font=FONT_S,
            anchor="w", justify="left", wraplength=390)

        self._sync_consumable_visibility()
        self._refresh_consumable_controls()

    def _consumable_enabled(self) -> bool:
        var = getattr(self, "var_consumable_lock", None)
        return False if var is None else bool(var.get())

    def _reveal_consumable_card(self):
        root = getattr(self, "root", None)
        card = getattr(self, "consumable_card", None)
        if root is None or card is None:
            return
        try:
            if not root.winfo_exists():
                return
            root.update_idletasks()
        except Exception:
            return
        self._sync_controls_scroll()
        self._ensure_control_visible(card)

    def _sync_consumable_visibility(self):
        settings = getattr(self, "consumable_settings", None)
        stock_bar = getattr(self, "consumable_stock_bar", None)
        want = self._consumable_enabled()
        if stock_bar is not None:
            stock_packed = getattr(self, "_consumable_stock_packed", False)
            if not want and not stock_packed:
                stock_bar.pack(fill="x", padx=12, pady=(0, 7))
                self._consumable_stock_packed = True
            elif want and stock_packed:
                stock_bar.pack_forget()
                self._consumable_stock_packed = False
        if settings is None:
            return
        packed = getattr(self, "_consumable_settings_packed", False)
        if want and not packed:
            settings.pack(fill="x")
            self._consumable_settings_packed = True
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._reveal_consumable_card)
                except Exception:
                    pass
        elif not want and packed:
            settings.pack_forget()
            self._consumable_settings_packed = False
            self._sync_controls_scroll()
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    root.after_idle(self._sync_controls_scroll)
                except Exception:
                    pass

    def _consumable_catalog(self) -> list[dict]:
        return merge_catalog(
            getattr(self, "_consumable_items", []),
            connected=bool(getattr(self, "_game_attached", False)
                           and getattr(self, "_consumable_live", False)),
        )

    def _on_consumable_toggle(self):
        enabled = self._consumable_enabled()
        self._sync_consumable_visibility()
        self.worker.set_consumable_lock(
            enabled=enabled,
            lock_all=self._consumable_lock_all,
            locked_ids=self._consumable_locked_ids,
        )
        self._refresh_consumable_controls()
        if enabled:
            if self._consumable_lock_all:
                detail = "全部消耗品"
            else:
                catalog = self._consumable_catalog()
                names = [i["name"] for i in catalog if i["id"] in self._consumable_locked_ids]
                detail = "、".join(names) if names else "未选项目"
            self._note(f"消耗品锁定 开（{detail}）", "good")
        else:
            self._note("消耗品锁定 关", "muted")

    def _toggle_consumable_lock_all(self):
        self._consumable_lock_all = not getattr(self, "_consumable_lock_all", False)
        self.worker.set_consumable_lock(
            lock_all=self._consumable_lock_all,
            locked_ids=self._consumable_locked_ids,
        )
        self._refresh_consumable_controls()
        self._note(
            "消耗品锁定：已切换为全部锁定" if self._consumable_lock_all
            else "消耗品锁定：已切换为按项锁定",
            "good" if self._consumable_lock_all else "muted",
        )

    def _toggle_consumable_item(self, item_id: int):
        catalog = self._consumable_catalog()
        if getattr(self, "_consumable_lock_all", False):
            self._consumable_lock_all = False
            self._consumable_locked_ids = frozenset(
                i["id"] for i in catalog if i["id"] != item_id
            )
        else:
            current = set(getattr(self, "_consumable_locked_ids", frozenset()))
            if item_id in current:
                current.discard(item_id)
            else:
                current.add(item_id)
            self._consumable_locked_ids = frozenset(current)
        self.worker.set_consumable_lock(
            lock_all=self._consumable_lock_all,
            locked_ids=self._consumable_locked_ids,
        )
        self._refresh_consumable_controls()

    def _refresh_consumable_controls(self):
        if not hasattr(self, "consumable_summary_lbl"):
            return
        enabled = self._consumable_enabled()
        attached = bool(getattr(self, "_game_attached", False))
        lock_all = bool(getattr(self, "_consumable_lock_all", False))
        locked_ids = getattr(self, "_consumable_locked_ids", frozenset())
        catalog = self._consumable_catalog()

        total = len(catalog)
        selected = total if lock_all else sum(1 for item in catalog if item["id"] in locked_ids)
        has_live_qty = attached and any(item.get("quantity") is not None for item in catalog)
        total_qty = sum(int(item.get("quantity") or 0) for item in catalog) if has_live_qty else None
        qty_suffix = f" · 共 {total_qty:,} 个" if total_qty is not None else ""
        if lock_all:
            summary_text = f"已锁定全部（{total} 种{qty_suffix}）"
            summary_fg = ACCENT_TEXT
        elif selected == 0:
            summary_text = f"未选择消耗品（共 {total} 种{qty_suffix}）"
            summary_fg = WARN if enabled else MUTED
        else:
            summary_text = f"已选 {selected} / {total} 种{qty_suffix}"
            summary_fg = FG_SOFT
        self.consumable_summary_lbl.configure(text=summary_text, fg=summary_fg)

        stock_items = getattr(self, "consumable_stock_items", None)
        stock_total = getattr(self, "consumable_stock_total", None)
        if stock_items is not None and stock_total is not None:
            shown = catalog[:4]
            extra_kinds = max(0, len(catalog) - len(shown))
            stock_key = (
                tuple(
                    (item["id"], item["name"], item.get("quantity"), bool(item.get("equipped")))
                    for item in shown
                ),
                extra_kinds,
                attached,
                bool(getattr(self, "_consumable_live", False)),
            )
            if stock_key != getattr(self, "_consumable_stock_key", None):
                self._consumable_stock_key = stock_key
                for child in stock_items.winfo_children():
                    child.destroy()
                self.consumable_stock_widgets = {}
                for idx, item in enumerate(shown):
                    item_id = item["id"]
                    qty = item.get("quantity")
                    if idx > 0:
                        sep = tk.Label(stock_items, text="·", bg=ROW, fg=BORDER, font=FONT_S)
                        sep.pack(side="left", padx=(6, 6))
                        sep.bind("<MouseWheel>", self._scroll_controls)
                    name_lbl = tk.Label(stock_items, text=item["name"], bg=ROW, fg=MUTED,
                                        font=FONT_S)
                    name_lbl.pack(side="left")
                    if not attached or qty is None:
                        qty_text, qty_fg = "—", DIM
                    elif qty <= 0:
                        qty_text, qty_fg = "0", DIM
                    else:
                        qty_text, qty_fg = f"{qty:,}", GOOD
                    qty_lbl = tk.Label(stock_items, text=qty_text, bg=ROW, fg=qty_fg,
                                       font=FONT_SB)
                    qty_lbl.pack(side="left", padx=(4, 0))
                    name_lbl.bind("<MouseWheel>", self._scroll_controls)
                    qty_lbl.bind("<MouseWheel>", self._scroll_controls)
                    self.consumable_stock_widgets[item_id] = (name_lbl, qty_lbl)
                if extra_kinds > 0:
                    more = tk.Label(stock_items, text=f"+{extra_kinds}", bg=ROW, fg=DIM,
                                    font=FONT_S)
                    more.pack(side="left", padx=(6, 0))
                    more.bind("<MouseWheel>", self._scroll_controls)
            if not attached:
                stock_total.configure(text="未连接游戏", fg=DIM)
            elif total_qty is None:
                stock_total.configure(text="库存读取中…", fg=MUTED)
            elif total_qty > 0:
                stock_total.configure(text=f"共 {total_qty:,} 个", fg=FG_SOFT)
            else:
                stock_total.configure(text="暂无库存", fg=DIM)

        if hasattr(self, "consumable_all_btn"):
            self.consumable_all_btn.configure(
                bg=ACCENT if lock_all else PANEL,
                fg="#ffffff" if lock_all else FG_SOFT,
            )

        holder = getattr(self, "consumable_items_frame", None)
        if holder is not None:
            rows_key = tuple(
                (
                    item["id"],
                    item["name"],
                    item.get("quantity"),
                    bool(item.get("equipped")),
                    lock_all or (item["id"] in locked_ids),
                    attached,
                    bool(getattr(self, "_consumable_live", False)),
                )
                for item in catalog
            )
            if rows_key != getattr(self, "_consumable_rows_key", None):
                self._consumable_rows_key = rows_key
                for child in holder.winfo_children():
                    child.destroy()
                self.consumable_item_rows = {}
                for idx, item in enumerate(catalog):
                    item_id = item["id"]
                    is_locked = lock_all or (item_id in locked_ids)
                    base_bg = ACCENT_SOFT if is_locked else ROW
                    row = tk.Frame(holder, bg=base_bg, cursor="hand2")
                    row._base_bg = base_bg
                    row.pack(fill="x", pady=(0, 3 if idx < len(catalog) - 1 else 0))

                    mark = tk.Label(
                        row, text="✓" if is_locked else "○",
                        bg=base_bg, fg=GOOD if is_locked else DIM,
                        font=FONT_B, cursor="hand2")
                    mark.pack(side="left", padx=(9, 5), pady=4)

                    name_lbl = tk.Label(
                        row, text=item["name"],
                        bg=base_bg, fg=FG if is_locked else FG_SOFT,
                        font=FONT_SB if is_locked else FONT_S, cursor="hand2")
                    name_lbl.pack(side="left", pady=4)

                    qty = item.get("quantity")
                    equipped = bool(item.get("equipped"))
                    if not attached:
                        meta_text, meta_fg = "待连接", DIM
                    elif qty is None:
                        meta_text, meta_fg = "读取中…", MUTED
                    elif qty <= 0:
                        meta_text, meta_fg = "未拥有", DIM
                    elif equipped:
                        meta_text, meta_fg = f"余 {qty:,} · 轮盘中", GOOD if is_locked else ACCENT_TEXT
                    else:
                        meta_text, meta_fg = f"余 {qty:,}", MUTED
                    meta_lbl = tk.Label(
                        row, text=meta_text, bg=base_bg, fg=meta_fg,
                        font=FONT_S, cursor="hand2")
                    meta_lbl.pack(side="right", padx=(6, 9), pady=4)

                    for widget in (row, mark, name_lbl, meta_lbl):
                        widget.bind("<Button-1>",
                                    lambda _e, iid=item_id: self._toggle_consumable_item(iid))
                        widget.bind("<MouseWheel>", self._scroll_controls)
                    self._bind_hover(row, row, None)
                    self.consumable_item_rows[item_id] = row
                self._sync_controls_scroll()

        if hasattr(self, "consumable_status_lbl"):
            err = getattr(self, "_consumable_error", "")
            watcher = bool(getattr(self, "_consumable_watcher", False))
            hooked = int(getattr(self, "_consumable_hooked", 0) or 0)
            protected = int(getattr(self, "_consumable_protected", 0) or 0)
            if not enabled:
                status_text, status_color = "", MUTED
            elif err:
                status_text, status_color = f"锁定暂不可用：{err}", BAD
            elif not attached:
                status_text, status_color = "等待连接 BongoCat 后自动生效", MUTED
            elif not lock_all and not locked_ids:
                status_text, status_color = "请至少勾选一种消耗品，或点击「全部锁定」", WARN
            elif not watcher:
                status_text, status_color = "正在同步游戏内锁定状态…", MUTED
            elif protected > 0:
                status_text = f"已生效 · 累计省下 {protected:,} 次消耗"
                status_color = GOOD
            elif hooked > 0:
                status_text = f"已生效 · 轮盘已保护 {hooked} 个消耗品槽位"
                status_color = GOOD
            else:
                status_text = "已生效 · 将消耗品装备到表情轮盘后使用即可不减"
                status_color = ACCENT_TEXT
            self._show_inline_status(
                self.consumable_status_lbl, "_consumable_status_packed",
                status_text, status_color)

    def _build_log_panel(self):
        self.log_panel = tk.Frame(self.panes, bg=PANEL,
                                  highlightbackground=BORDER, highlightthickness=1)
        self.panes.add(self.log_panel, minsize=430, stretch="always")

        toolbar = tk.Frame(self.log_panel, bg=PANEL)
        toolbar.pack(fill="x", padx=10, pady=7)

        self.tab_run_btn = tk.Button(
            toolbar, text="运行日志",
            command=lambda: self._select_log_tab("run"),
            bg=ACCENT_SOFT, fg=FG, activebackground=ACCENT_SOFT,
            activeforeground=FG, font=FONT_B, bd=0, padx=8, pady=4,
            cursor="hand2")
        self.tab_run_btn.pack(side="left", padx=(0, 4))

        self.tab_exchange_btn = tk.Button(
            toolbar, text="合成日志",
            command=lambda: self._select_log_tab("exchange"),
            bg=PANEL, fg=MUTED, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT, bd=0, padx=8, pady=4,
            cursor="hand2")
        self.tab_exchange_btn.pack(side="left")

        self.tab_chat_btn = tk.Button(
            toolbar, text="聊天记录",
            command=lambda: self._select_log_tab("chat"),
            bg=PANEL, fg=MUTED, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT, bd=0, padx=8, pady=4,
            cursor="hand2")
        self.tab_chat_btn.pack(side="left", padx=(4, 0))

        chat_log = getattr(self, "_chat_log", None)
        if self._runtime_log.available or (chat_log is not None and chat_log.available):
            self.open_log_btn = tk.Button(
                toolbar, text="目录", command=self._open_log_dir,
                bg=ROW, fg=MUTED, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT_S, bd=0, padx=6, pady=4,
                cursor="hand2")
            self.open_log_btn.pack(side="right", padx=(4, 0))
        self.clear_btn = tk.Button(
            toolbar, text="清空", command=self._clear_active_log,
            bg=ROW, fg=FG_SOFT, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT_S, bd=0, padx=7, pady=4,
            cursor="hand2")
        self.clear_btn.pack(side="right", padx=(4, 0))
        self._export_btn_packed = False
        self.export_btn = tk.Button(
            toolbar, text="导出", command=self._export_chat_log,
            bg=ROW, fg=DIM, activebackground=ROW_HOVER,
            activeforeground=FG, disabledforeground=DIM, font=FONT_S,
            bd=0, padx=7, pady=4, cursor="hand2", state="disabled")
        self.copy_btn = tk.Button(
            toolbar, text="复制", command=self._copy_active_log,
            bg=ROW, fg=FG_SOFT, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT_S, bd=0, padx=7, pady=4,
            cursor="hand2")
        self.copy_btn.pack(side="right", padx=(4, 0))
        self.follow_btn = tk.Button(
            toolbar, text="跟随", command=self._toggle_active_follow,
            bg=ACCENT_SOFT, fg=ACCENT_TEXT, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT_S, bd=0, padx=7, pady=4,
            cursor="hand2")
        self.follow_btn.pack(side="right")

        tk.Frame(self.log_panel, bg=BORDER, height=1).pack(fill="x")

        self._log_body = tk.Frame(self.log_panel, bg=PANEL)
        self._log_body.pack(fill="both", expand=True)

        self.var_follow_log = tk.BooleanVar(value=True)
        self.var_follow_exchange_log = tk.BooleanVar(value=True)
        self.var_follow_chat_log = tk.BooleanVar(value=True)
        self.var_show_chat_members = tk.BooleanVar(value=True)
        self._run_log_frame, self.log = self._create_log_widget(self._log_body)
        self._exchange_log_frame, self.exchange_log = self._create_log_widget(self._log_body)
        self._chat_log_frame = tk.Frame(self._log_body, bg=PANEL)
        chat_subbar = tk.Frame(self._chat_log_frame, bg=PANEL)
        chat_subbar.pack(fill="x", padx=10, pady=(6, 5))
        self.chat_members_btn = tk.Button(
            chat_subbar, text="成员进出：开", command=self._toggle_chat_members,
            bg=ACCENT_SOFT, fg=ACCENT_TEXT, activebackground=ROW_HOVER,
            activeforeground=FG, font=FONT_S, bd=0, padx=8, pady=3,
            cursor="hand2")
        self.chat_members_btn.pack(side="left")
        tk.Frame(self._chat_log_frame, bg=BORDER, height=1).pack(fill="x")
        chat_log_inner, self.chat_log = self._create_log_widget(self._chat_log_frame)
        chat_log_inner.pack(fill="both", expand=True)
        self.chat_log.tag_configure("room", foreground=MUTED)
        self.chat_log.tag_configure("member_name", foreground=FG_SOFT)
        self.chat_log.tag_configure("member_event", foreground=MUTED)
        self.chat_log.tag_configure("sender_other", foreground=ACCENT_TEXT, font=FONT_B)
        self.chat_log.tag_configure("sender_me", foreground=GOOD, font=FONT_B)
        self.chat_log.tag_configure("chat_text", foreground=FG)
        self.chat_log.tag_configure("placeholder", foreground=DIM)
        self._set_chat_placeholder()
        self._run_log_frame.pack(fill="both", expand=True)
        self._refresh_log_tabs()

    def _create_log_widget(self, parent):
        frame = tk.Frame(parent, bg=PANEL)
        scrollbar = DarkScrollbar(frame, bg=PANEL)
        scrollbar.pack(side="right", fill="y", padx=(0, 2), pady=4)
        log = tk.Text(
            frame, width=1, height=5, bg=PANEL, fg=FG, bd=0,
            highlightthickness=0, font=FONT_LOG, state="disabled",
            wrap="word", padx=14, pady=10, insertbackground=FG,
            spacing1=2, spacing3=4, selectbackground=ACCENT,
            yscrollcommand=scrollbar.set)
        log.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=log.yview)
        for tag, color in (("good", GOOD), ("warn", WARN), ("bad", BAD), ("muted", FG_SOFT)):
            log.tag_configure(tag, foreground=color)
        log.tag_configure("timestamp", foreground=DIM)
        return frame, log

    def _select_log_tab(self, tab: str):
        if tab not in ("run", "exchange", "chat"):
            return
        self._active_log_tab = tab
        run_frame = getattr(self, "_run_log_frame", None)
        ex_frame = getattr(self, "_exchange_log_frame", None)
        chat_frame = getattr(self, "_chat_log_frame", None)
        if tab == "exchange":
            self._exchange_unread = False
            self._exchange_unread_level = "muted"
            if run_frame is not None:
                run_frame.pack_forget()
            if chat_frame is not None:
                chat_frame.pack_forget()
            if ex_frame is not None:
                ex_frame.pack(fill="both", expand=True)
            self._follow_exchange_log()
        elif tab == "chat":
            self._chat_unread = False
            if run_frame is not None:
                run_frame.pack_forget()
            if ex_frame is not None:
                ex_frame.pack_forget()
            if chat_frame is not None:
                chat_frame.pack(fill="both", expand=True)
            self._follow_chat_log()
        else:
            if ex_frame is not None:
                ex_frame.pack_forget()
            if chat_frame is not None:
                chat_frame.pack_forget()
            if run_frame is not None:
                run_frame.pack(fill="both", expand=True)
            self._follow_log()
        self._refresh_log_tabs()

    def _refresh_log_tabs(self):
        tab_run = getattr(self, "tab_run_btn", None)
        tab_ex = getattr(self, "tab_exchange_btn", None)
        if not tab_run or not tab_ex:
            return
        active = getattr(self, "_active_log_tab", "run")
        is_run = active == "run"
        is_ex = active == "exchange"
        is_chat = active == "chat"
        tab_run.configure(
            bg=ACCENT_SOFT if is_run else PANEL,
            fg=FG if is_run else MUTED,
            font=FONT_B if is_run else FONT)
        ex_text = f"合成 · {self._exchange_count}" if self._exchange_count else "合成日志"
        if self._exchange_unread and not is_ex:
            ex_text += " ●"
            ex_fg = BAD if self._exchange_unread_level == "bad" else WARN if self._exchange_unread_level == "warn" else GOOD
        else:
            ex_fg = FG if is_ex else MUTED
        tab_ex.configure(
            text=ex_text,
            bg=ACCENT_SOFT if is_ex else PANEL,
            fg=ex_fg,
            font=FONT_B if is_ex else FONT)
        tab_chat = getattr(self, "tab_chat_btn", None)
        if tab_chat is not None:
            chat_count = getattr(self, "_chat_count", 0)
            chat_unread = getattr(self, "_chat_unread", False)
            chat_text = f"聊天 · {chat_count}" if chat_count else "聊天记录"
            if chat_unread and not is_chat:
                chat_text += " ●"
                chat_fg = ACCENT_TEXT
            else:
                chat_fg = FG if is_chat else MUTED
            tab_chat.configure(
                text=chat_text,
                bg=ACCENT_SOFT if is_chat else PANEL,
                fg=chat_fg,
                font=FONT_B if is_chat else FONT)
        if is_chat:
            follow_var = getattr(self, "var_follow_chat_log", self.var_follow_log)
        elif is_ex:
            follow_var = self.var_follow_exchange_log
        else:
            follow_var = self.var_follow_log
        following = follow_var.get()
        if hasattr(self, "follow_btn"):
            self.follow_btn.configure(
                bg=ACCENT_SOFT if following else ROW,
                fg=ACCENT_TEXT if following else MUTED)
        export_btn = getattr(self, "export_btn", None)
        if export_btn is not None:
            packed = getattr(self, "_export_btn_packed", False)
            if is_chat and not packed:
                copy_btn = getattr(self, "copy_btn", None)
                if copy_btn is not None:
                    export_btn.pack(side="right", padx=(4, 0), before=copy_btn)
                else:
                    export_btn.pack(side="right", padx=(4, 0))
                self._export_btn_packed = True
            elif not is_chat and packed:
                export_btn.pack_forget()
                self._export_btn_packed = False
            has_records = self._has_visible_chat_records()
            export_btn.configure(
                state="normal" if has_records else "disabled",
                fg=FG_SOFT if has_records else DIM)
        members_btn = getattr(self, "chat_members_btn", None)
        if members_btn is not None:
            show_members = self._show_chat_members()
            members_btn.configure(
                text="成员进出：开" if show_members else "成员进出：关",
                bg=ACCENT_SOFT if show_members else ROW,
                fg=ACCENT_TEXT if show_members else MUTED)

    def _toggle_active_follow(self):
        if self._active_log_tab == "exchange":
            self.var_follow_exchange_log.set(not self.var_follow_exchange_log.get())
            self._follow_exchange_log()
        elif self._active_log_tab == "chat":
            self.var_follow_chat_log.set(not self.var_follow_chat_log.get())
            self._follow_chat_log()
        else:
            self.var_follow_log.set(not self.var_follow_log.get())
            self._follow_log()
        self._refresh_log_tabs()

    def _clear_active_log(self):
        if self._active_log_tab == "exchange":
            self._clear_exchange_log()
        elif self._active_log_tab == "chat":
            self._clear_chat_log()
        else:
            self._clear_log()

    def _copy_active_log(self):
        if self._active_log_tab == "exchange":
            self._copy_exchange_log()
        elif self._active_log_tab == "chat":
            self._copy_chat_log()
        else:
            self._copy_log()
        self._flash_copy_feedback()

    def _flash_export_feedback(self):
        btn = getattr(self, "export_btn", None)
        if not btn:
            return
        if getattr(self, "_export_reset_after", None):
            try:
                self.root.after_cancel(self._export_reset_after)
            except Exception:
                pass
        btn.configure(text="已导出", fg=GOOD)
        self._export_reset_after = self.root.after(
            1500, self._reset_export_feedback)

    def _reset_export_feedback(self):
        self._export_reset_after = None
        btn = getattr(self, "export_btn", None)
        if btn is not None:
            try:
                if btn.winfo_exists():
                    has_records = self._has_visible_chat_records()
                    btn.configure(text="导出", fg=FG_SOFT if has_records else DIM)
            except Exception:
                pass

    def _show_chat_members(self) -> bool:
        var = getattr(self, "var_show_chat_members", None)
        return True if var is None else bool(var.get())

    def _has_visible_chat_records(self) -> bool:
        show_members = self._show_chat_members()
        for rec in getattr(self, "_chat_records", ()):
            kind = rec.get("kind")
            if kind in METADATA_KINDS:
                continue
            if not show_members and kind in MEMBER_EVENT_KINDS:
                continue
            return True
        return False

    def _toggle_chat_members(self):
        var = getattr(self, "var_show_chat_members", None)
        if var is not None:
            var.set(not var.get())
        self._rebuild_chat_log()
        self._refresh_log_tabs()

    def _export_chat_log(self):
        records = list(getattr(self, "_chat_records", ()))
        if not self._has_visible_chat_records():
            return
        from tkinter import filedialog
        default_name = time.strftime("bongo-chat-%Y%m%d-%H%M%S.txt")
        chosen = filedialog.asksaveasfilename(
            parent=getattr(self, "root", None),
            title="导出房间聊天记录",
            defaultextension=".txt",
            initialfile=default_name,
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not chosen:
            return
        try:
            count = export_chat_file(
                chosen, records, include_member_events=self._show_chat_members())
        except OSError as exc:
            self._note(f"导出聊天记录失败：{exc}", "bad")
            return
        self._flash_export_feedback()
        self._note(f"已导出房间聊天记录（{count} 条消息）至 {chosen}", "good")

    def _flash_copy_feedback(self):
        btn = getattr(self, "copy_btn", None)
        if not btn:
            return
        if getattr(self, "_copy_reset_after", None):
            try:
                self.root.after_cancel(self._copy_reset_after)
            except Exception:
                pass
        btn.configure(text="已复制", fg=GOOD)
        self._copy_reset_after = self.root.after(
            1500, self._reset_copy_feedback)

    def _reset_copy_feedback(self):
        self._copy_reset_after = None
        btn = getattr(self, "copy_btn", None)
        if btn is not None:
            try:
                if btn.winfo_exists():
                    btn.configure(text="复制", fg=FG_SOFT)
            except Exception:
                pass

    def _open_log_dir(self):
        journal = getattr(self, "_runtime_log", None)
        if not journal or not journal.available:
            journal = getattr(self, "_chat_log", None)
        if not journal or not journal.available:
            return
        try:
            os.startfile(str(journal.path.parent))
        except Exception:
            pass

    def _refresh_pets_controls(self):
        ready = (self._pets_ready and not self._pets_busy
                 and not getattr(self, "_exchange_alert", ""))
        self.pets_add_btn.configure(
            state="normal" if ready else "disabled",
            text="增加中…" if self._pets_busy else "增加 Pets")
        if hasattr(self, "pets_preset_btns"):
            self.pets_add_btn.configure(
                bg=ACCENT if ready else ROW,
                fg="#ffffff" if ready else DIM)
            for btn in self.pets_preset_btns.values():
                btn.configure(state="disabled" if self._pets_busy else "normal")
        self.pets_entry.configure(state="disabled" if self._pets_busy else "normal")

    def _scroll_controls(self, event):
        canvas = self.controls_canvas
        if self.controls.winfo_height() > canvas.winfo_height():
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _card_row(self, parent, title, desc, var, cmd, *, compact=False):
        outer = tk.Frame(parent, bg=PANEL, cursor="hand2")
        outer._base_bg = PANEL
        outer.pack(fill="x")
        left = tk.Frame(outer, bg=PANEL, cursor="hand2")
        left.pack(side="left", fill="x", expand=True,
                  padx=(12, 8), pady=2 if compact else 3)
        t_lbl = tk.Label(left, text=title, bg=PANEL, fg=FG,
                         font=FONT_S if compact else FONT_B, cursor="hand2")
        t_lbl.pack(anchor="w")
        d_lbl = tk.Label(left, text=desc, bg=PANEL, fg=MUTED,
                         font=FONT_S, cursor="hand2")
        d_lbl.pack(anchor="w")
        sw = ToggleSwitch(outer, var, cmd, bg=PANEL)
        sw.pack(side="right", padx=14)
        for widget in (outer, left, t_lbl, d_lbl):
            widget.bind("<Button-1>", lambda _e, s=sw: s._toggle())
        self._bind_hover(outer, outer, sw)
        return sw

    def _bind_hover(self, root_widget, outer, switch):
        state = {"inside": False}

        def enter(_=None):
            if not state["inside"]:
                state["inside"] = True
                self._hover(outer, switch, True)

        def leave(_=None):
            px, py = root_widget.winfo_pointerxy()
            widget = root_widget.winfo_containing(px, py)
            # Still somewhere inside this row (a sibling child took the event):
            # keep the highlight instead of flickering off and on again.
            while widget is not None:
                if widget is outer:
                    return
                widget = getattr(widget, "master", None)
            if state["inside"]:
                state["inside"] = False
                self._hover(outer, switch, False)

        def walk(w):
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            for child in w.winfo_children():
                walk(child)

        walk(outer)

    @staticmethod
    def _hover(outer, switch, on):
        base = getattr(outer, "_base_bg", ROW)
        color = ROW_HOVER if on else base
        outer.configure(bg=color)
        for child in outer.winfo_children():
            try:
                child.configure(bg=color)
                for sub in child.winfo_children():
                    sub.configure(bg=color)
            except Exception:
                pass
        if isinstance(switch, ToggleSwitch):
            switch.set_bg(color)

    def _show_members(self):
        if self.members_window is not None:
            self.members_window.lift()
            return
        window = self.members_window = tk.Toplevel(self.root)
        window.title("选择队友")
        window.configure(bg=BG)
        window.geometry("400x440")
        window.minsize(340, 300)
        window.transient(self.root)
        window.protocol("WM_DELETE_WINDOW", self._close_members)
        window.bind("<Escape>", lambda _e: self._close_members())
        _apply_dark_titlebar(window)
        self._members_titlebar_after = window.after(
            10, lambda w=window: _apply_dark_titlebar(w))
        self.member_widgets = {}
        self._member_roster_key = None

        all_row = tk.Frame(window, bg=PANEL, highlightbackground=BORDER,
                           highlightthickness=1)
        all_row.pack(fill="x", padx=14, pady=(14, 10))
        all_text = tk.Frame(all_row, bg=PANEL)
        all_text.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        tk.Label(all_text, text="全队自动送箱", bg=PANEL, fg=FG, font=FONT_B).pack(anchor="w")
        tk.Label(all_text, text="自动给全房队友（含新加入队友）送箱",
                 bg=PANEL, fg=MUTED, font=FONT_S).pack(anchor="w")
        self.var_gift_all = tk.BooleanVar(value=self.gift_all)
        self.gift_all_switch = ToggleSwitch(all_row, self.var_gift_all,
                                            self._on_gift_all, bg=PANEL)
        self.gift_all_switch.pack(side="right", padx=12)

        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=14, pady=(0, 8))
        self.member_selection_buttons = []
        for text, command in (("全选", self._select_current_members),
                              ("清空", self._clear_member_selection),
                              ("刷新", self.worker.request_teammates_refresh)):
            control = tk.Button(actions, text=text, command=command, bg=ROW, fg=FG_SOFT,
                                activebackground=ROW_HOVER, activeforeground=FG, bd=0,
                                font=FONT_S, padx=10, pady=4, cursor="hand2")
            control.pack(side="left", padx=(0, 6))
            if text != "刷新":
                self.member_selection_buttons.append(control)
        self.members_status = tk.Label(actions, bg=BG, fg=MUTED, font=FONT_S,
                                       justify="right", anchor="e")
        self.members_status.pack(side="right", fill="x", expand=True)

        holder = tk.Frame(window, bg=PANEL, highlightbackground=BORDER,
                          highlightthickness=1)
        holder.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.members_canvas = tk.Canvas(holder, bg=PANEL, highlightthickness=0)
        scrollbar = DarkScrollbar(holder, orient="vertical", bg=PANEL,
                                  command=self.members_canvas.yview)
        scrollbar.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.members_canvas.configure(yscrollcommand=scrollbar.set)
        self.members_canvas.pack(side="left", fill="both", expand=True)
        self.members_list = tk.Frame(self.members_canvas, bg=PANEL)
        list_id = self.members_canvas.create_window((0, 0), window=self.members_list, anchor="nw")
        self.members_list.bind("<Configure>", lambda _: self.members_canvas.configure(
            scrollregion=self.members_canvas.bbox("all")))
        self.members_canvas.bind("<Configure>", lambda ev: self.members_canvas.itemconfigure(
            list_id, width=ev.width))
        # Bind locally so closing the picker leaves the main window's bindings alone.
        window.bind("<MouseWheel>", self._scroll_members)
        window.bind("<Button-4>", lambda _: self.members_canvas.yview_scroll(-1, "units"))
        window.bind("<Button-5>", lambda _: self.members_canvas.yview_scroll(1, "units"))
        self._render_members()

    def _scroll_members(self, event):
        delta = event.delta
        if delta:
            self.members_canvas.yview_scroll(-max(1, abs(delta) // 120) if delta > 0
                                              else max(1, abs(delta) // 120), "units")
        return "break"

    def _close_members(self):
        window = self.members_window
        if window is None:
            return
        timer = getattr(self, "_members_titlebar_after", None)
        if timer is not None:
            try:
                window.after_cancel(timer)
            except Exception:
                pass
            self._members_titlebar_after = None
        if getattr(self, "gift_all_switch", None) is not None:
            on_destroy = getattr(self.gift_all_switch, "_on_destroy", None)
            if callable(on_destroy):
                on_destroy()
        window.destroy()
        self.members_window = None
        self.member_vars = {}
        self.member_widgets = {}
        self._member_roster_key = None

    def _members_text(self):
        count = len(self.gift_members)
        total = len(self.teammates)
        if not self.teammates_connected:
            return "未连接游戏"
        if self.teammates_error:
            return "队友读取失败"
        if not total:
            return "当前房间无队友"
        if self.gift_all:
            return f"全队自动（{total} 人）"
        return f"已选 {count} / {total} 人"

    def _render_members(self):
        text = self._members_text()
        fg = MUTED
        gift_on = bool(getattr(self, "var_gift", None) and self.var_gift.get())
        hunt_on = bool(getattr(self, "var_hunt", None) and self.var_hunt.get())
        if hunt_on and self.teammates_connected:
            display = f"赛博活佛运行中（{len(self.teammates)} 人）"
            fg = GOOD
        elif (gift_on and self.teammates_connected and not self.teammates_error
              and len(self.teammates) > 0 and not self.gift_all and not self.gift_members):
            display = f"已选 0 / {len(self.teammates)} 人 · 请选人或点全队"
            fg = WARN
        else:
            display = text
            if self.gift_all and self.teammates_connected:
                fg = ACCENT
            elif self.teammates_error:
                fg = BAD
        if hasattr(self, "members_summary"):
            if gift_on or hunt_on or self.gift_all or self.teammates_error:
                self.members_summary.configure(text=display, fg=fg)
            else:
                self.members_summary.configure(text=text)
        gift_all_btn = getattr(self, "gift_all_btn", None)
        if gift_all_btn is not None:
            gift_all_btn.configure(
                bg=ACCENT if self.gift_all else PANEL,
                fg="#ffffff" if self.gift_all else FG_SOFT)
        if self.members_window is None:
            return
        self.gift_all_switch.sync(self.gift_all)
        for control in self.member_selection_buttons:
            control.configure(state="disabled" if self.gift_all else "normal")
        self.members_status.configure(text=self.teammates_error or text)
        labels = teammate_labels(self.teammates)
        roster_key = (
            tuple((m["steam_id"], labels[m["steam_id"]]) for m in self.teammates),
            bool(self.teammates),
            bool(self.teammates_connected),
            bool(self.teammates_error),
        )
        member_widgets = getattr(self, "member_widgets", None)
        if (member_widgets is not None and self.teammates
                and getattr(self, "_member_roster_key", None) == roster_key
                and set(member_widgets) == {m["steam_id"] for m in self.teammates}):
            state = "disabled" if self.gift_all else "normal"
            for steam_id, widget in member_widgets.items():
                var = self.member_vars.get(steam_id)
                desired = steam_id in self.gift_members
                if var is not None and var.get() != desired:
                    var.set(desired)
                widget.configure(state=state)
            return
        focused_sid = None
        if member_widgets:
            try:
                current_focus = self.members_window.focus_get()
            except Exception:
                current_focus = None
            for sid, widget in member_widgets.items():
                if widget is current_focus:
                    focused_sid = sid
                    break
        for widget in self.members_list.winfo_children():
            widget.destroy()
        self.member_vars = {}
        self.member_widgets = {}
        self._member_roster_key = roster_key
        for member in self.teammates:
            steam_id = member["steam_id"]
            var = tk.BooleanVar(value=steam_id in self.gift_members)
            self.member_vars[steam_id] = var
            cb = tk.Checkbutton(
                self.members_list, text=labels[steam_id], variable=var,
                command=lambda sid=steam_id: self._on_member(sid),
                bg=PANEL, fg=FG, selectcolor=ROW, activebackground=ROW_HOVER,
                activeforeground=FG, font=FONT, anchor="w",
                state="disabled" if self.gift_all else "normal",
                wraplength=310, padx=10, pady=6, cursor="hand2")
            cb.pack(fill="x")
            self.member_widgets[steam_id] = cb
        if focused_sid and focused_sid in self.member_widgets and not self.gift_all:
            try:
                self.member_widgets[focused_sid].focus_set()
            except Exception:
                pass
        if not self.teammates:
            tk.Label(self.members_list, text="请先启动 BongoCat" if not self.teammates_connected
                     else "队友列表暂不可用" if self.teammates_error else "当前房间没有其他队友",
                     bg=PANEL, fg=MUTED, font=FONT).pack(padx=12, pady=24)

    def _set_gift_members(self, members):
        current = {m["steam_id"] for m in self.teammates}
        self.worker.set_opt(gift_members=frozenset(members) & current)
        # The worker publishes its authoritative selection, including pruning;
        # rendering stays ordered with roster updates through the event queue.

    def _toggle_gift_all_quick(self):
        enabled = self.worker.toggle_gift_all()
        self.gift_all = enabled
        if enabled and "gift" in getattr(self, "switches", {}):
            self.switches["gift"].sync(True)
        if hasattr(self, "members_summary"):
            self._render_members()
        self._note("全队自动送箱已开启" if enabled else "全队自动送箱已关闭",
                   "good" if enabled else "muted")

    def _on_gift_all(self):
        enabled = self.var_gift_all.get()
        self.worker.set_opt(gift_all=enabled, **({"gift": True} if enabled else {}))
        self.gift_all = enabled
        if enabled:
            self.worker.emit("opts", gift=True)
            if "gift" in getattr(self, "switches", {}):
                self.switches["gift"].sync(True)
        if hasattr(self, "members_summary"):
            self._render_members()
        self._note("全队自动送箱已开启" if enabled else "全队自动送箱已关闭，已恢复手动选择",
                   "good" if enabled else "muted")

    def _on_member(self, steam_id):
        with self.worker.lock:
            selected = set(self.worker.opts["gift_members"])
        if self.member_vars[steam_id].get():
            selected.add(steam_id)
        else:
            selected.discard(steam_id)
        self._set_gift_members(selected)

    def _select_current_members(self):
        self._set_gift_members(m["steam_id"] for m in self.teammates)

    def _clear_member_selection(self):
        self._set_gift_members(())

    # -- callbacks ------------------------------------------------------
    def _on_add_pets(self, _event=None):
        if self._pets_busy:
            return "break"
        try:
            amount = parse_pets_amount(self.var_pets_amount.get())
            self.worker.request_pets(amount)
        except ValueError as exc:
            self._show_pets_result(str(exc), BAD)
            return "break"
        self._pets_busy = True
        self._show_pets_result("准备增加 Pets…", MUTED)
        self._refresh_pets_controls()
        return "break"

    def _sync_taps_visual(self, on: bool):
        if hasattr(self, "rate_slider"):
            self.rate_slider.set_active(on)
        if hasattr(self, "rate_title_lbl"):
            self.rate_title_lbl.configure(fg=MUTED if on else DIM)
        if hasattr(self, "rate_lbl"):
            self.rate_lbl.configure(fg=FG_SOFT if on else DIM)

    def _on_taps(self):
        on = self.var_taps.get()
        self.worker.set_opt(taps=on)
        self._sync_taps_visual(on)
        self._note("自动点击 " + ("开" if on else "关"),
                   "good" if on else "muted")

    def _on_simulate(self):
        val = self.var_simulate.get()
        self.worker.set_opt(simulate=val)
        rate = round(self.var_rate.get(), 1)
        self.rate_lbl.configure(text=("平均 " if val else "") + f"{rate:.1f} 次/秒")
        self._note("仿真节奏 " + ("开" if val else "关"),
                   "good" if val else "muted")

    def _on_open(self):
        val = self.var_open.get()
        self.worker.set_opt(open=val)
        self._note("自动开箱 " + ("开" if val else "关"), "good" if val else "muted")

    def _on_exchange(self):
        enabled = self.var_exchange.get()
        if enabled and getattr(self, "_exchange_alert", ""):
            if "exchange" in getattr(self, "switches", {}):
                self.switches["exchange"].sync(False)
            else:
                self.var_exchange.set(False)
            self._show_inline_status(
                self.exchange_status_lbl, "_exchange_status_packed",
                "已暂停：合成等待超时，请查看顶部提示", BAD)
            return
        self.worker.set_opt(exchange=enabled)
        text = ("已开启：满 10 件重复道具自动合成（每种留 1 件）"
                if enabled else "已关闭")
        self._show_inline_status(
            self.exchange_status_lbl, "_exchange_status_packed",
            text if enabled else "", GOOD if enabled else MUTED)
        self.events.put({"kind": "exchange_log", "text": "自动合成" + text,
                         "level": "good" if enabled else "muted"})

    def _on_cd(self):
        val = self.var_cd.get()
        self.worker.set_opt(no_cooldown=val)
        if val:
            self._note("解除冷却已开启", "warn")
        else:
            self._note("解除冷却已关闭，正在恢复原有计时", "muted")

    def _on_gift(self):
        val = self.var_gift.get()
        self.worker.set_opt(gift=val)
        if hasattr(self, "members_summary"):
            self._render_members()
        self._note("帮队友开箱 " + ("开" if val else "关"),
                   "warn" if val else "muted")

    def _on_hunt(self):
        enabled = self.var_hunt.get()
        self.worker.set_opt(hunt=enabled)
        self._show_inline_status(
            self.hunt_status_lbl, "_hunt_status_packed",
            "准备进入随机房间…" if enabled else "",
            WARN if enabled else MUTED)
        if hasattr(self, "members_summary"):
            self._render_members()
        self._note("赛博活佛已开启，将自动随机换房送箱"
                   if enabled else "赛博活佛已关闭",
                   "warn" if enabled else "muted")

    def _on_hunt_auto_pets(self):
        enabled = self.var_hunt_auto_pets.get()
        if enabled:
            try:
                amount = parse_pets_amount(self.var_pets_amount.get())
            except ValueError as exc:
                if "hunt_auto_pets" in getattr(self, "switches", {}):
                    self.switches["hunt_auto_pets"].sync(False)
                else:
                    self.var_hunt_auto_pets.set(False)
                self.worker.set_opt(hunt_auto_pets=False, hunt_pets_amount=None)
                if hasattr(self, "pets_result_lbl"):
                    self._show_pets_result(str(exc), BAD)
                self._note(f"无法开启赛博活佛自动补 Pets：{exc}", "bad")
                return
            self.worker.set_opt(hunt_auto_pets=True, hunt_pets_amount=amount)
            hunt_on = bool(getattr(self, "var_hunt", None) and self.var_hunt.get())
            suffix = "" if hunt_on else "，开启赛博活佛后生效"
            self._note(f"赛博活佛 Pets 不足自动补已开启（每次 +{amount:,}{suffix}）", "warn")
        else:
            self.worker.set_opt(hunt_auto_pets=False)
            self._note("赛博活佛 Pets 不足自动补已关闭", "muted")

    def _on_rate(self, _=None):
        rate = round(self.var_rate.get(), 1)
        self.rate_lbl.configure(text=("平均 " if self.var_simulate.get() else "")
                                + f"{rate:.1f} 次/秒")
        self.worker.set_opt(rate=rate)

    # -- event pump -----------------------------------------------------
    def _note(self, text, level="muted"):
        self.events.put({"kind": "log", "text": text, "level": level})

    def _drain(self):
        try:
            while True:
                self._handle(self.events.get_nowait())
        except queue.Empty:
            pass
        elapsed = int(time.monotonic() - self._started_at)
        if elapsed != self._runtime_seconds:
            hours, remainder = divmod(elapsed, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.runtime_lbl.configure(text=f"{hours:02d}:{minutes:02d}:{seconds:02d}")
            self._runtime_seconds = elapsed
        self.root.after(120, self._drain)

    def _handle(self, ev):
        kind = ev["kind"]
        if kind == "recovery":
            self._exchange_alert = ev.get("text", "") if ev["active"] else ""
            self._render_recovery()
        elif kind == "exchange_log":
            level = ev.get("level", "muted")
            self._append_exchange(ev["text"], level, timestamp=ev.get("timestamp"))
            if getattr(self, "_active_log_tab", "run") != "exchange":
                rank = {"muted": 0, "good": 1, "warn": 2, "bad": 3}
                if not getattr(self, "_exchange_unread", False):
                    self._exchange_unread = True
                    self._exchange_unread_level = level
                elif rank.get(level, 0) >= rank.get(getattr(self, "_exchange_unread_level", "muted"), 0):
                    self._exchange_unread_level = level
                self._refresh_log_tabs()
        elif kind == "chat":
            entry = ev["entry"]
            self._append_chat(entry)
            if entry.get("kind") == KIND_CHAT:
                self._chat_count = getattr(self, "_chat_count", 0) + 1
                if getattr(self, "_active_log_tab", "run") != "chat":
                    self._chat_unread = True
            self._refresh_log_tabs()
        elif kind == "exchange":
            self._exchange_count = ev["count"]
            if hasattr(self, "exchange_count_lbl"):
                self.exchange_count_lbl.configure(
                    text=f"合成 {ev['count']}", fg=FG if ev["count"] else MUTED)
            is_recovery = bool(getattr(self, "_exchange_alert", "")) or (
                ev.get("level") == "bad" and "合成等待超时" in ev.get("text", ""))
            if is_recovery:
                summary = "已暂停：合成等待超时，请查看顶部提示"
            else:
                prefix = f"已合成 {ev['count']} 次 · " if ev["count"] else ""
                summary = f"{prefix}{ev['text']}"
            self._show_inline_status(
                self.exchange_status_lbl, "_exchange_status_packed",
                summary,
                {"good": GOOD, "warn": WARN, "bad": BAD}.get(ev.get("level"), MUTED))
            self._refresh_log_tabs()
        elif kind == "hunt":
            text = ev["text"]
            rooms = ev["rooms"]
            shown = "" if (text == "已停止" and rooms == 0) else (
                f"已逛 {rooms} 房 · {text}" if rooms else text)
            self._show_inline_status(
                self.hunt_status_lbl, "_hunt_status_packed", shown, MUTED)
        elif kind == "status":
            on = ev["attached"]
            self._game_attached = on
            if not on:
                if hasattr(self, "exchange_status_lbl"):
                    self._show_inline_status(
                        self.exchange_status_lbl, "_exchange_status_packed", "", MUTED)
                if hasattr(self, "hunt_status_lbl"):
                    self._show_inline_status(
                        self.hunt_status_lbl, "_hunt_status_packed", "", MUTED)
                if hasattr(self, "pets_balance_lbl"):
                    self._pets_ready = False
                    self.pets_balance_lbl.configure(text="—")
                    self._refresh_pets_controls()
                if hasattr(self, "arrange_btn"):
                    self._arrange_busy = False
                    self._arrange_can_undo = False
                    self._show_inline_status(
                        self.arrange_status_lbl, "_arrange_status_packed", "", MUTED)
                    self._refresh_arrange_controls()
                if hasattr(self, "consumable_summary_lbl"):
                    self._consumable_items = []
                    self._consumable_live = False
                    self._consumable_watcher = False
                    self._consumable_hooked = 0
                    self._consumable_protected = 0
                    self._consumable_inventory_ready = False
                    self._consumable_error = ""
                    self._refresh_consumable_controls()
                if hasattr(self, "pawpass_compact_bar"):
                    self._pawpass_passes = []
                    self._pawpass_live = False
                    self._pawpass_ready = False
                    self._pawpass_watcher = False
                    self._pawpass_claiming = False
                    self._pawpass_action = ""
                    self._pawpass_status_text = ""
                    self._pawpass_status_level = "muted"
                    self._pawpass_error = ""
                    self._refresh_pawpass_controls()
                for widget in getattr(self, "chest_token_widgets", {}).values():
                    widget.configure(text="余 — 箱", fg=DIM)
                for widget in getattr(self, "chest_widgets", {}).values():
                    widget.configure(text="等待连接", fg=DIM)
                for name, (recent, forecast) in getattr(self, "chest_history_widgets", {}).items():
                    recent.configure(text="")
                    if getattr(self, "_chest_recent_packed", {}).get(name):
                        recent.pack_forget()
                        self._chest_recent_packed[name] = False
                    forecast.configure(text="", fg=MUTED)
            waiting = ev.get("waiting", False)
            self.dot.itemconfigure(self.dot_id, fill=GOOD if on else WARN if waiting else BAD)
            err = (ev.get("error") or "").strip()
            if on:
                self.status_lbl.configure(text="已连接 BongoCat", fg=FG)
                if not self.teammates_connected and hasattr(self, "members_summary"):
                    self.members_summary.configure(text="正在读取队友…")
                self._append("已连接 BongoCat", "good")
                if hasattr(self, "arrange_btn"):
                    self._refresh_arrange_controls()
                if hasattr(self, "consumable_summary_lbl"):
                    self._refresh_consumable_controls()
                if hasattr(self, "pawpass_compact_bar"):
                    self._refresh_pawpass_controls()
                if getattr(self, "_exchange_alert", ""):
                    self._render_recovery()
            elif waiting:
                self.status_lbl.configure(text="等待游戏加载…", fg=WARN)
                self._append(friendly_error(err), "warn")
            elif err and "not running" not in err:
                # Something other than "game not started" - say what it is, or
                # the panel just looks frozen.
                self.status_lbl.configure(text="连接失败", fg=BAD)
                self._append(f"连接失败：{friendly_error(err)}", "bad")
            else:
                self.status_lbl.configure(text="等待 BongoCat 启动…", fg=MUTED)
                self._append("未检测到 BongoCat，启动游戏后将自动连接", "muted")
        elif kind == "teammates":
            self.teammates = ev["members"]
            self.gift_members = frozenset(ev["selected"])
            self.gift_all = ev.get("all_members", False)
            self.teammates_connected = ev["connected"]
            self.teammates_error = ev.get("error", "")
            self._render_members()
        elif kind == "state":
            bal = ev["balance"]
            if hasattr(self, "pets_balance_lbl"):
                self._pets_ready = ev.get("pets_ready", False)
                self.pets_balance_lbl.configure(text=f"{bal:,}" if self._pets_ready else "—")
                self._refresh_pets_controls()
            no_cooldown = ev.get("no_cooldown", False)
            for sh in ev["shops"]:
                w = self.chest_widgets.get(sh["name"])
                if not w:
                    continue
                count = sh.get("tokens")
                counter = getattr(self, "chest_token_widgets", {}).get(sh["name"])
                if counter:
                    counter.configure(
                        text="余 — 箱" if count is None else f"余 {count:,} 箱",
                        fg=DIM if count is None else WARN if count == 0 else GOOD)
                history_widgets = getattr(self, "chest_history_widgets", {}).get(sh["name"])
                if history_widgets:
                    recent, forecast = token_time_text(
                        sh.get("token_history", {}), sh, no_cooldown)
                    history_widgets[0].configure(text=recent)
                    recent_map = getattr(self, "_chest_recent_packed", None)
                    if recent_map is not None:
                        if recent and not recent_map.get(sh["name"]):
                            history_widgets[0].pack(fill="x", padx=10, pady=(0, 5))
                            recent_map[sh["name"]] = True
                        elif not recent and recent_map.get(sh["name"]):
                            history_widgets[0].pack_forget()
                            recent_map[sh["name"]] = False
                    history_widgets[1].configure(text=forecast, fg=MUTED)
                if not sh["instance"]:
                    w.configure(text="等待宝箱加载…", fg=DIM)
                elif sh["opening"] or sh.get("waiting_for_server", False):
                    w.configure(text="正在开箱…", fg=ACCENT)
                elif count == 0:
                    w.configure(text="次数已用完，等待补充", fg=WARN)
                elif sh["price"] and bal < sh["price"]:
                    status = "已就绪" if sh["ready"] else (
                        wait_text(sh["stock"]) if sh["stock"] > 0 and not no_cooldown
                        else "等待游戏就绪")
                    w.configure(text=f"{status} · Pets 不够", fg=WARN)
                elif sh["ready"]:
                    w.configure(text="可开", fg=GOOD)
                else:
                    status = (wait_text(sh["stock"]) if sh["stock"] > 0 and not no_cooldown
                              else "等待游戏就绪")
                    w.configure(text=status, fg=FG_SOFT if sh["stock"] > 0 and not no_cooldown else DIM)
        elif kind == "pets":
            self._pets_busy = ev["busy"]
            self._show_pets_result(
                ev["text"],
                {"good": GOOD, "bad": BAD, "warn": WARN}.get(ev.get("level"), MUTED))
            if ev.get("outcome") == "confirmed":
                self.pets_balance_lbl.configure(text=f"{ev['balance']:,}")
            self._refresh_pets_controls()
        elif kind == "arrange":
            self._arrange_busy = bool(ev.get("busy", False))
            if "can_undo" in ev:
                self._arrange_can_undo = bool(ev["can_undo"])
            self._show_arrange_status(
                ev.get("text", ""),
                {"good": GOOD, "bad": BAD, "warn": WARN}.get(ev.get("level"), MUTED),
                reveal=False)
            self._refresh_arrange_controls()
        elif kind == "consumable":
            self._consumable_items = list(ev.get("items") or [])
            self._consumable_live = bool(ev.get("live", False))
            self._consumable_watcher = bool(ev.get("watcher_running", False))
            self._consumable_hooked = int(ev.get("hooked", 0) or 0)
            self._consumable_protected = int(ev.get("protected", 0) or 0)
            self._consumable_inventory_ready = bool(ev.get("inventory_ready", False))
            self._consumable_error = str(ev.get("error") or "")
            self._refresh_consumable_controls()
        elif kind == "pawpass":
            self._pawpass_passes = list(ev.get("passes") or [])
            if ev.get("mode") in PAWPASS_MODES:
                self._pawpass_mode = ev["mode"]
            self._pawpass_live = bool(ev.get("live", False))
            self._pawpass_ready = bool(ev.get("ready", False))
            self._pawpass_watcher = bool(ev.get("watcher_running", False))
            self._pawpass_claiming = bool(ev.get("claiming", False))
            self._pawpass_claimed_session = int(ev.get("claimed_session", 0) or 0)
            self._pawpass_action = str(ev.get("action") or "")
            self._pawpass_status_text = str(ev.get("status_text") or "")
            self._pawpass_status_level = str(ev.get("status_level") or "muted")
            self._pawpass_error = str(ev.get("error") or "")
            self._refresh_pawpass_controls()
        elif kind == "opts":
            # A queued rollback may predate another UI change.
            with self.worker.lock:
                current = dict(self.worker.opts)
            for key, sw in self.switches.items():
                if key in ev and key in current:
                    sw.sync(bool(current[key]))
            if "exchange" in ev and getattr(self, "_exchange_alert", "") and hasattr(self, "exchange_status_lbl"):
                self._show_inline_status(
                    self.exchange_status_lbl, "_exchange_status_packed",
                    "已暂停：合成等待超时，请查看顶部提示", BAD)
            if ("gift" in ev or "hunt" in ev) and hasattr(self, "members_summary"):
                self._render_members()
            if "taps" in ev:
                self._sync_taps_visual(bool(current.get("taps", True)))
            if "arrange" in ev:
                self._sync_arrange_visibility()
                self._refresh_arrange_controls()
            if "consumable_lock" in ev:
                self._sync_consumable_visibility()
                self._refresh_consumable_controls()
            if "pawpass" in ev:
                self._sync_pawpass_visibility()
                self._refresh_pawpass_controls()
        elif kind == "opens":
            self.open_lbl.configure(text=f"开箱 {ev['count']}", fg=FG)
        elif kind == "gifts":
            self.gift_lbl.configure(text=f"送箱 {ev['count']}", fg=FG_SOFT)
        elif kind == "log":
            self._append(ev["text"], ev.get("level", "muted"),
                         timestamp=ev.get("timestamp"))

    def _render_recovery(self):
        text = getattr(self, "_exchange_alert", "")
        banner = getattr(self, "recovery_banner", None)
        if banner is not None:
            if text:
                banner.configure(text=text)
                panes = getattr(self, "panes", None)
                if panes is not None:
                    banner.pack(before=panes, fill="x", padx=14, pady=(8, 0))
                else:
                    banner.pack(fill="x", padx=14, pady=(8, 0))
            else:
                banner.pack_forget()
        if hasattr(self, "exchange_status_lbl"):
            if text:
                self._show_inline_status(
                    self.exchange_status_lbl, "_exchange_status_packed",
                    "已暂停：合成等待超时，请查看顶部提示", BAD)
            elif getattr(self, "_exchange_status_packed", False):
                self._show_inline_status(
                    self.exchange_status_lbl, "_exchange_status_packed", "", MUTED)
        if hasattr(self, "pets_add_btn"):
            self._refresh_pets_controls()
        if hasattr(self, "arrange_btn"):
            self._refresh_arrange_controls()
        if getattr(self, "_game_attached", False):
            self.dot.itemconfigure(self.dot_id, fill=BAD if text else GOOD)
            self.status_lbl.configure(
                text="已暂停：合成结果未确认" if text else "已连接 BongoCat",
                fg=BAD if text else FG)

    def _append(self, text, tag, timestamp=None):
        journal = getattr(self, "_runtime_log", None)
        if journal is not None:
            journal.write("运行", text, tag, timestamp)
        self._append_to(self.log, self.var_follow_log, text, tag, timestamp)

    def _append_exchange(self, text, tag, timestamp=None):
        journal = getattr(self, "_runtime_log", None)
        if journal is not None:
            journal.write("合成", text, tag, timestamp)
        self._append_to(self.exchange_log, self.var_follow_exchange_log, text, tag, timestamp)

    def _set_chat_placeholder(self):
        log = getattr(self, "chat_log", None)
        if log is None:
            return
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.insert("end", "连接 BongoCat 并加入多人房间后，房间聊天记录将自动显示在这里并同步保存到本地日志。\n",
                   "placeholder")
        log.configure(state="disabled")
        self._chat_has_placeholder = True

    @staticmethod
    def _insert_chat_entry(log, entry: dict):
        ts = entry.get("timestamp")
        stamp = time.localtime(ts) if ts is not None else time.localtime()
        log.insert("end", time.strftime("[%H:%M:%S] ", stamp), "timestamp")
        kind = entry.get("kind")
        if kind == KIND_CHAT:
            raw = str(entry.get("message", ""))
            clean = raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
            sender_tag = "sender_me" if entry.get("is_me") else "sender_other"
            sid = str(entry.get("sender_id") or "").strip()
            has_name = bool((entry.get("sender_name") or "").strip())
            name_tags = (sender_tag,) if (has_name or not sid) else (sender_tag, f"sender_anon_{sid}")
            log.insert("end", sender_label(entry), name_tags)
            log.insert("end", "：", sender_tag)
            log.insert("end", clean + "\n", "chat_text")
        elif kind in MEMBER_EVENT_KINDS:
            sid = str(entry.get("sender_id") or "").strip()
            has_name = bool((entry.get("sender_name") or "").strip())
            name_tags = ("member_name",) if (has_name or not sid) else ("member_name", f"sender_anon_{sid}")
            log.insert("end", sender_label(entry), name_tags)
            log.insert("end", f" {member_event_action(entry)}\n", "member_event")
        else:
            lobby_id = int(entry.get("lobby_id", 0) or 0)
            has_room = bool((entry.get("room_name") or "").strip())
            room_tags = ("room",) if (has_room or not lobby_id) else ("room", f"room_anon_{lobby_id}")
            log.insert("end", format_room_banner(entry) + "\n", room_tags)

    def _apply_room_name_update(self, entry: dict):
        lobby_id = int(entry.get("lobby_id", 0) or 0)
        new_name = " ".join((entry.get("room_name") or "").strip().split())
        if not lobby_id or not new_name:
            return
        records = getattr(self, "_chat_records", None) or ()
        for rec in reversed(records):
            if int(rec.get("lobby_id", 0) or 0) != lobby_id:
                break
            if not (rec.get("room_name") or "").strip():
                rec["room_name"] = new_name
        log = getattr(self, "chat_log", None)
        if log is None:
            return
        tag = f"room_anon_{lobby_id}"
        ranges = log.tag_ranges(tag)
        if not ranges:
            return
        fallback = room_label(lobby_id, "")
        resolved = room_label(lobby_id, new_name)
        log.configure(state="normal")
        for idx in range(len(ranges) - 2, -1, -2):
            start, end = ranges[idx], ranges[idx + 1]
            existing = log.get(start, end)
            updated = existing.replace(fallback, resolved)
            if updated != existing:
                log.delete(start, end)
                log.insert(start, updated, ("room",))
            else:
                log.tag_remove(tag, start, end)
        log.configure(state="disabled")

    def _apply_member_name_update(self, entry: dict):
        sender_id = str(entry.get("sender_id") or "").strip()
        new_name = " ".join((entry.get("sender_name") or "").strip().split())
        if not sender_id or not new_name:
            return
        records = getattr(self, "_chat_records", None) or ()
        for rec in records:
            if str(rec.get("sender_id") or "").strip() == sender_id and not (rec.get("sender_name") or "").strip():
                rec["sender_name"] = new_name
        log = getattr(self, "chat_log", None)
        if log is None:
            return
        tag = f"sender_anon_{sender_id}"
        ranges = log.tag_ranges(tag)
        if not ranges:
            return
        log.configure(state="normal")
        for idx in range(len(ranges) - 2, -1, -2):
            start, end = ranges[idx], ranges[idx + 1]
            keep_tags = tuple(t for t in log.tag_names(start) if t not in (tag, "sel"))
            is_me = "sender_me" in keep_tags
            resolved = sender_label({
                "sender_id": sender_id,
                "sender_name": new_name,
                "is_me": is_me,
            })
            log.delete(start, end)
            log.insert(start, resolved, keep_tags)
        log.configure(state="disabled")

    def _rebuild_chat_log(self):
        log = getattr(self, "chat_log", None)
        if log is None:
            return
        records = getattr(self, "_chat_records", None) or ()
        if not records and getattr(self, "_chat_has_placeholder", False):
            return
        follow = getattr(self, "var_follow_chat_log", None)
        following = (follow.get() if follow is not None else True) and log.yview()[1] >= 0.999
        show_members = self._show_chat_members()
        visible = [
            rec for rec in records
            if rec.get("kind") not in METADATA_KINDS
            and (show_members or rec.get("kind") not in MEMBER_EVENT_KINDS)
        ][-1000:]
        log.configure(state="normal")
        log.delete("1.0", "end")
        self._chat_has_placeholder = False
        for rec in visible:
            self._insert_chat_entry(log, rec)
        if following:
            log.see("end")
        log.configure(state="disabled")

    def _append_chat(self, entry: dict):
        kind = entry.get("kind")
        if kind == KIND_ROOM_NAME:
            self._apply_room_name_update(entry)
            return
        if kind == KIND_MEMBER_NAME:
            self._apply_member_name_update(entry)
            return
        is_member_event = kind in MEMBER_EVENT_KINDS
        show_members = self._show_chat_members()
        chat_journal = getattr(self, "_chat_log", None)
        if chat_journal is not None and (not is_member_event or show_members):
            chat_journal.write(entry)
        records = getattr(self, "_chat_records", None)
        if records is None:
            self._chat_records = records = []
        records.append(dict(entry))
        if len(records) > MAX_CHAT_RECORDS:
            del records[:-MAX_CHAT_RECORDS]
        if is_member_event and not show_members:
            return
        log = getattr(self, "chat_log", None)
        follow = getattr(self, "var_follow_chat_log", None)
        if log is None:
            return
        following = (follow.get() if follow is not None else True) and log.yview()[1] >= 0.999
        log.configure(state="normal")
        if getattr(self, "_chat_has_placeholder", False):
            log.delete("1.0", "end")
            self._chat_has_placeholder = False
        self._insert_chat_entry(log, entry)
        extra = int(log.index("end-1c").split(".")[0]) - 1001
        if extra > 0:
            log.delete("1.0", f"{extra + 1}.0")
        if following:
            log.see("end")
        log.configure(state="disabled")

    def _follow_chat_log(self):
        follow = getattr(self, "var_follow_chat_log", None)
        log = getattr(self, "chat_log", None)
        if log is not None and (follow is None or follow.get()):
            log.see("end")

    def _clear_chat_log(self):
        log = getattr(self, "chat_log", None)
        if log is not None:
            log.configure(state="normal")
            log.delete("1.0", "end")
            log.configure(state="disabled")
        records = getattr(self, "_chat_records", None)
        if records is not None:
            records.clear()
        self._chat_count = 0
        self._chat_unread = False
        self._chat_has_placeholder = False
        self._refresh_log_tabs()

    def _copy_chat_log(self):
        self.root.clipboard_clear()
        if getattr(self, "_chat_has_placeholder", False):
            return
        log = getattr(self, "chat_log", None)
        if log is not None:
            self.root.clipboard_append(log.get("1.0", "end-1c"))

    @staticmethod
    def _append_to(log, follow, text, tag, timestamp=None):
        following = follow.get() and log.yview()[1] >= 0.999
        log.configure(state="normal")
        stamp = time.localtime(timestamp) if timestamp is not None else time.localtime()
        log.insert("end", time.strftime("[%H:%M:%S] ", stamp), "timestamp")
        log.insert("end", text + "\n", tag)
        extra = int(log.index("end-1c").split(".")[0]) - 1001
        if extra > 0:
            log.delete("1.0", f"{extra + 1}.0")
        if following:
            log.see("end")
        log.configure(state="disabled")

    def _follow_exchange_log(self):
        if self.var_follow_exchange_log.get():
            self.exchange_log.see("end")

    def _clear_exchange_log(self):
        self.exchange_log.configure(state="normal")
        self.exchange_log.delete("1.0", "end")
        self.exchange_log.configure(state="disabled")

    def _copy_exchange_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.exchange_log.get("1.0", "end-1c"))

    def _follow_log(self):
        if self.var_follow_log.get():
            self.log.see("end")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _copy_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log.get("1.0", "end-1c"))

    def on_close(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self.worker.shutdown()
        self.root.after(50, self._wait_for_worker)

    def _wait_for_worker(self):
        if self.worker.is_alive():
            self.root.after(50, self._wait_for_worker)
        else:
            self._drain()
            for attr in ("_copy_reset_after", "_export_reset_after", "_root_titlebar_after"):
                timer = getattr(self, attr, None)
                if timer is not None:
                    try:
                        self.root.after_cancel(timer)
                    except Exception:
                        pass
                    setattr(self, attr, None)
            if getattr(self, "members_window", None) is not None:
                self._close_members()
            journal = getattr(self, "_runtime_log", None)
            if journal is not None:
                journal.close()
            chat_journal = getattr(self, "_chat_log", None)
            if chat_journal is not None:
                chat_journal.close()
            self.root.destroy()


def _log_crash(exc_type, exc_value, tb):
    """Windowed builds have no console, so unhandled errors go to a file."""
    import traceback
    from pathlib import Path
    try:
        path = Path.home() / "bongo-auto-error.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(time.strftime("\n[%Y-%m-%d %H:%M:%S]\n"))
            traceback.print_exception(exc_type, exc_value, tb, file=fh)
    except Exception:
        pass
    try:
        from tkinter import messagebox
        messagebox.showerror("BongoCat 小助手", f"程序出错：{exc_value}")
    except Exception:
        pass


def main():
    sys.excepthook = _log_crash
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lvv.BongoCatHelper")
        except Exception:
            pass
    try:
        find_pid(PROCESS)
    except LookupError:
        pass  # the worker keeps retrying
    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
