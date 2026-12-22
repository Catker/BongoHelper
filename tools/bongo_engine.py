"""BongoCat auto-open engine: taps plus chest opening, no host mouse involved.
By Lvv


Two cooperating paths, both driven from outside the process:

  taps   -> the game's own "farmer" pipe. Ipc.Update (Unity main thread) turns
            each frame into Cat.Tap + Pets.AddPet, so the tap currency that pays
            for chests grows while the host mouse is untouched.

  open   -> Shop.OnClick touches Unity state (StartCoroutine, SetActive), so it
            must run on the main thread. We do not call it from a foreign thread
            (that faults inside Mono). Instead we swap the native entry of the
            OnKeyPressed delegate - the same delegate Ipc.Update already pumps on
            the main loop - with a stub that performs the open and forwards the
            original tap. Execution therefore happens where Unity expects it.

The open goes through mono_runtime_invoke rather than a raw call because:
  * OnClick is an instance method, so `this` has to reach the callee properly
  * a managed exception lands in the exc slot instead of killing the process
"""
from __future__ import annotations

from collections import deque
import struct
import time

import keystone

from bongo_core import ModuleNotLoaded, MonoResolver, RemoteProcess, OBJ_HEADER, PAGE_READWRITE
from bongo_proc import find_pid
from bongo_steam import SteamLobbyChests, SteamNames
from bongo_matchmaking import ManagedMatchmaking
from bongo_exchange import ManagedExchange, UNKNOWN
from bongo_arrange import ManagedArrange
from bongo_chat import ManagedChat
from bongo_consumable import (
    BEHAVIOR_NONE,
    KNOWN_CONSUMABLE_MAP,
    KNOWN_CONSUMABLES,
    ManagedConsumable,
    consumable_label,
)
from bongo_pawpass import ManagedPawPass, parse_season_window

MONO_DIR = None  # kept for the analysis probes; the client reads exports from the live process
PIPE_PATH = r"\\.\pipe\BongoCatxTheFarmerWasReplaced"

# Shop.cs initialises _stockRefreshTime to 1800 and the field carries no
# [SerializeField], so this is what the game restores by itself on launch.
REFRESH_DEFAULT = 1800

# Marker block layout shared between Python and the generated stub.
M_RAN = 0x00
M_PULSES = 0x08
M_TARGET = 0x10
M_ARG = 0x18
M_ARMED = 0x20
M_CLICKED = 0x28
M_METHOD = 0x30
M_INSTANCE = 0x38
M_EXC = 0x40
M_RESULT = 0x48
M_ACTIVE = 0x50
M_SIZE = 0x80

# Gift trampoline gets its own marker block so a gift request can never be
# overwritten by (or overwrite) a shop-open request that is still in flight.
G_ARMED = 0x00
G_DONE = 0x08
G_METHOD = 0x10
G_INSTANCE = 0x18
G_EXC = 0x20
G_RESULT = 0x28
G_INVOKED = 0x30  # OnClicked was called locally; not a recipient acknowledgement.
G_READY = 0x38    # The actual chest GameObject was active on the main thread.
G_ACTIVE = 0x40
G_RESET = 0x48   # Reset a stale UI click latch only after the live chest guard.
G_ACCEPTED = 0x50
G_SIZE = 0x80
MAX_TRAMPOLINES = 32
GIFT_SCAN_BYTES = 32 << 20
GIFT_SCAN_SECONDS = 0.03


class GameNotReady(RuntimeError):
    """Mono is running, but the game's assembly has not loaded yet."""


class Bridge:
    """Owns the remote session and keeps every resolved handle together."""

    def __init__(self, image="BongoCat.exe", mono_dir=None):
        self.image = image
        self.mono_dir = mono_dir
        self.proc: RemoteProcess | None = None
        self.mono: MonoResolver | None = None
        self.last_error = ""
        self.waiting_for_game = False
        self._h: dict[str, dict] = {}
        # Trampoline chain: the game's own entry, the slot it was found in, and
        # the forward target baked into each of our two stubs.
        self._marker = 0
        self._stub = 0
        self._gift_marker = 0
        self._gift_stub = 0
        self._original_entry = 0
        self._delegate_slot = 0
        self._shop_forward = 0
        self._gift_forward = 0
        self._gift_buttons: list[dict] = []
        self._gift_scan_at: float | None = None
        self._gift_scan = None
        self._gift_vtable = 0
        self._steam_names: SteamNames | None = None
        self._steam_chests: SteamLobbyChests | None = None
        self._gift_ready_at: float | None = None
        self._gift_ready_cache: dict[tuple[int, str, int], bool] = {}
        self._gift_ready_keys: set[tuple[int, str, int]] = set()
        self._gift_sent: set[tuple[str, int, int]] = set()
        self._gift_pending_key: tuple[str, int, int] | None = None
        self._names_read_at: float | None = None
        self._teammate_names: dict[str, str] = {}
        self._roster_members: set[str] = set()
        self._roster_objects: set[int] = set()
        self._published: set[int] = set()
        self._trampoline_pool = {}
        self._pool_identity = None
        self._shop_installed = False
        self._gift_installed = False
        self._cooldowns: dict[int, tuple[str, int]] = {}
        self._lobby_objects = {}
        self._lobby_scan = None
        self._matchmaking = None
        self._exchange = None
        self._arrange = None
        self._chat = None
        self._consumable = None
        self._consumable_catalog_cache = None
        self._pawpass = None
        self._pawpass_catalog_cache = None

    # -- lifecycle ------------------------------------------------------
    def attach(self) -> bool:
        """Attach, or return False with the reason left in last_error.

        Every failure is caught here: this runs on a worker thread in the GUI,
        where an exception would kill the thread and leave the panel silently
        stuck on "waiting" with no way for the user to see why.
        """
        self.waiting_for_game = False
        RemoteProcess.reap_pending()
        try:
            pid = find_pid(self.image)
        except LookupError:
            self.last_error = f"{self.image} is not running"
            return False

        try:
            self.close()
        except Exception as exc:
            self.last_error = f"previous session cleanup failed: {exc}"
            return False
        try:
            proc = RemoteProcess(pid)
        except OSError as exc:
            # OSError(winerror, text) lands the code in errno, not .winerror.
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            if code == 5:
                self.last_error = "access denied opening the game (run as administrator)"
            else:
                self.last_error = f"cannot open the process: {exc}"
            return False

        try:
            self.proc = proc
            self.mono = MonoResolver(proc)
            if not self.mono.domain:
                self.waiting_for_game = True
                self.last_error = "游戏运行环境正在初始化，稍后自动重试"
                self.close()
                return False
            self.handles()
        except GameNotReady:
            self.waiting_for_game = True
            self.last_error = "等待游戏加载脚本，稍后自动重试"
            self.close()
            return False
        except ModuleNotLoaded:
            self.waiting_for_game = True
            self.last_error = ("等待游戏加载运行环境，稍后自动重试；"
                               "若长时间无进展，请检查游戏版本")
            self.close()
            return False
        except Exception as exc:
            self.last_error = f"attach failed: {exc}"
            self.close()
            return False

        self.last_error = ""
        return True

    def close(self):
        error = None
        try:
            if self.proc and not self.process_exited():
                try:
                    self.cancel_open()
                except Exception as exc:
                    error = exc
                try:
                    self.cancel_lobby_search()
                except Exception as exc:
                    error = error or exc
                try:
                    self.stop_arrange_auto()
                except Exception as exc:
                    error = error or exc
                try:
                    self.stop_chat()
                except Exception as exc:
                    error = error or exc
                try:
                    self.stop_consumable_lock()
                except Exception as exc:
                    error = error or exc
                try:
                    self.stop_pawpass()
                except Exception as exc:
                    error = error or exc
                try:
                    self.restore_cooldown()
                except Exception as exc:
                    error = error or exc
                if not self.process_exited():
                    try:
                        self._uninstall()
                    except Exception as exc:
                        error = error or exc
                if error and self.process_exited():
                    error = None
        finally:
            if self.proc:
                self.proc.close()
            self.proc = None
            self.mono = None
            self._h = {}
            self._gift_buttons = []
            self._gift_scan_at = None
            self._gift_scan = None
            self._gift_vtable = 0
            self._steam_names = None
            self._steam_chests = None
            self._gift_ready_at = None
            self._gift_ready_cache.clear()
            self._gift_ready_keys.clear()
            self._gift_sent.clear()
            self._gift_pending_key = None
            self._names_read_at = None
            self._teammate_names.clear()
            self._roster_members.clear()
            self._roster_objects.clear()
            self._cooldowns.clear()
            self._lobby_objects.clear()
            self._lobby_scan = None
            self._matchmaking = None
            self._exchange = None
            self._arrange = None
            self._chat = None
            self._consumable = None
            self._consumable_catalog_cache = None
            self._pawpass = None
            self._pawpass_catalog_cache = None
            self._forget_trampolines()
        if error:
            raise error

    def process_exited(self) -> bool:
        if not self.proc:
            return False
        try:
            return not self.proc.is_running()
        except OSError:
            # An inconclusive query must not skip restoration or hide errors.
            return False

    @property
    def attached(self) -> bool:
        return bool(self.proc and self.mono)

    # -- symbol resolution ---------------------------------------------
    def handles(self) -> dict:
        if "core" in self._h:
            return self._h["core"]
        queries = [
            {"key": "kh", "kind": "field", "namespace": "BongoCat.OSSpecific",
             "class": "GlobalKeyHook", "field": "Instance", "static": True},
            {"key": "onkey", "kind": "field", "namespace": "BongoCat.OSSpecific",
             "class": "GlobalKeyHook", "field": "OnKeyPressed"},
            {"key": "cat", "kind": "field", "namespace": "BongoCat", "class": "Cat",
             "field": "Instance", "static": True},
            {"key": "tap", "kind": "method", "namespace": "BongoCat", "class": "Cat",
             "method": "Tap", "params": 1},
            {"key": "shop", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "NormalShop", "static": True},
            {"key": "shop_emote", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "EmoteShop", "static": True},
            {"key": "onclick", "kind": "method", "namespace": "BongoCat", "class": "Shop",
             "method": "OnClick", "params": 0},
            {"key": "ready", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "ChestIsReady"},
            {"key": "opening", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "_openingChest"},
            {"key": "stock", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "StockRefreshTimeLeft"},
            {"key": "_stockRefreshTime", "kind": "field", "namespace": "BongoCat",
             "class": "Shop", "field": "_stockRefreshTime"},
            {"key": "_shopItem", "kind": "field", "namespace": "BongoCat", "class": "Shop",
             "field": "_shopItem"},
            {"key": "Price", "kind": "field", "namespace": "BongoCat", "class": "ShopItem",
             "field": "Price"},
            {"key": "waiting", "kind": "field", "namespace": "BongoCat", "class": "ShopItem",
             "field": "_waitingForServer"},
            {"key": "pets", "kind": "field", "namespace": "BongoCat", "class": "Pets",
             "field": "Instance", "static": True},
            {"key": "gained", "kind": "field", "namespace": "BongoCat", "class": "Pets",
             "field": "_currentGained"},
            {"key": "spent", "kind": "field", "namespace": "BongoCat", "class": "Pets",
             "field": "_totalSpent"},
        ]
        h = self.mono.resolve(queries)
        missing = [k for k, v in h.items() if not v["member"]]
        if missing:
            if len(missing) == len(h) and all(not v.get("class") for v in h.values()):
                raise GameNotReady("game assembly is not loaded")
            raise RuntimeError(f"failed to resolve: {missing}")
        h["StockRefreshTimeLeft"] = h["stock"]
        self._h["core"] = h
        return h

    # -- state ----------------------------------------------------------
    def _static_obj(self, key: str) -> int:
        h = self.handles()[key]
        data = h["static_data"]
        return self.proc.read_u64(data + h["offset"]) if data else 0

    def shops(self) -> list[dict]:
        """Both chest shops, each with its own readiness, price and cooldown.

        The game runs NormalShop and EmoteShop as separate instances with
        separate timers AND separate PlayerPrefs cooldown keys
        ("TIME_LEFT" / "EMOTE_CHEST_TIME_LEFT"), so a client that watches only
        NormalShop sits idle while the emote chest is ready to open.
        """
        h = self.handles()
        out = []
        for label, key in (("normal", "shop"), ("emote", "shop_emote")):
            inst = self._static_obj(key)
            entry = {"name": label, "instance": inst, "ready": False,
                     "opening": False, "waiting_for_server": False, "stock": 0, "price": 0}
            if inst:
                offsets = {k: h[k]["offset"] for k in
                           ("ready", "opening", "stock", "_stockRefreshTime", "_shopItem")}
                start = min(offsets.values())
                end = max(offsets[k] + size for k, size in
                          (("ready", 1), ("opening", 1), ("stock", 4),
                           ("_stockRefreshTime", 4), ("_shopItem", 8)))
                raw = self.proc.read(inst + start, end - start)
                entry["ready"] = bool(raw[offsets["ready"] - start])
                entry["opening"] = bool(raw[offsets["opening"] - start])
                entry["stock"] = struct.unpack_from("<i", raw, offsets["stock"] - start)[0]
                entry["refresh"] = struct.unpack_from(
                    "<i", raw, offsets["_stockRefreshTime"] - start)[0]
                item = struct.unpack_from("<Q", raw, offsets["_shopItem"] - start)[0]
                if item:
                    price, waiting = h["Price"]["offset"], h["waiting"]["offset"]
                    item_start = min(price, waiting)
                    item_raw = self.proc.read(
                        item + item_start, max(price + 4, waiting + 1) - item_start)
                    entry["price"] = struct.unpack_from("<i", item_raw, price - item_start)[0]
                    entry["waiting_for_server"] = bool(item_raw[waiting - item_start])
            out.append(entry)
        return out

    def state(self) -> dict:
        h = self.handles()
        pets = self._static_obj("pets")
        shops = self.shops()
        normal = next((s for s in shops if s["name"] == "normal"), None)
        st = {"shop": normal["instance"] if normal else 0, "pets": pets,
              "shops": shops, "ready": False, "opening": False, "stock": 0,
              "balance": 0, "gained": 0, "spent": 0}
        if normal:
            st["ready"], st["opening"], st["stock"] = (
                normal["ready"], normal["opening"], normal["stock"])
        if pets:
            gained, spent = h["gained"]["offset"], h["spent"]["offset"]
            start = min(gained, spent)
            raw = self.proc.read(pets + start, max(gained, spent) + 4 - start)
            g = struct.unpack_from("<i", raw, gained - start)[0]
            s = struct.unpack_from("<i", raw, spent - start)[0]
            st["gained"], st["spent"], st["balance"] = g, s, max(g - s, 0)
        return st

    def pets_state(self) -> dict:
        """Read initialization and currency counters without changing the game."""
        h = self.handles()
        status = self._inventory_layout("pets_status", [
            {"key": "initialized", "kind": "field", "namespace": "BongoCat",
             "class": "Pets", "field": "_init"},
            {"key": "achievement", "kind": "field", "namespace": "BongoCat",
             "class": "Pets", "field": "_currentAchievement"},
        ])
        pets = self._static_obj("pets")
        if not pets:
            return {"pets": 0, "initialized": False, "gained": 0,
                    "achievement": 0, "spent": 0, "balance": 0}
        offsets = {key: h[key]["offset"] for key in ("gained", "spent")}
        offsets.update({key: value["offset"] for key, value in status.items()})
        start = min(offsets.values())
        end = max(offset + (1 if key == "initialized" else 4)
                  for key, offset in offsets.items())
        raw = self.proc.read(pets + start, end - start)
        result = {key: struct.unpack_from("<i", raw, offsets[key] - start)[0]
                  for key in ("gained", "achievement", "spent")}
        result.update(pets=pets, initialized=bool(raw[offsets["initialized"] - start]),
                      balance=max(result["gained"] - result["spent"], 0))
        if self._static_obj("pets") != pets:
            raise RuntimeError("Pets instance changed while reading its balance")
        return result

    def _inventory_layout(self, key, queries):
        if key not in self._h:
            layout = self.mono.resolve(queries)
            if any(not v["member"] for v in layout.values()):
                raise RuntimeError("failed to resolve inventory layout")
            self._h[key] = layout
        return self._h[key]

    def _inventory_ready(self):
        layout = self._inventory_layout("inventory_status", [
            {"key": "instance", "kind": "field", "namespace": "BongoCat",
             "class": "CatInventory", "field": "Instance", "static": True},
            *({"key": key, "kind": "field", "namespace": "BongoCat",
               "class": "CatInventory", "field": field}
              for key, field in (("fetching", "FetchingItems"),
                                 ("initialized", "IsInitialized"))),
        ])
        field = layout["instance"]
        if not field["static_data"]:
            raise OSError("inventory is not initialized")
        slot = field["static_data"] + field["offset"]
        instance = self.proc.read_u64(slot)
        if not instance:
            raise OSError("inventory is not initialized")
        fetching, initialized = layout["fetching"]["offset"], layout["initialized"]["offset"]
        start, end = min(fetching, initialized), max(fetching, initialized) + 1
        raw = self.proc.read(instance + start, end - start)
        if not raw[initialized - start]:
            raise OSError("inventory is not initialized")
        if raw[fetching - start]:
            raise OSError("inventory is loading")
        if self.proc.read_u64(slot) != instance:
            raise OSError("inventory changed while reading")
        return slot, instance

    def _inventory_quantities(self, item_ids) -> dict[int, int]:
        """Read total Steam quantities for selected item IDs from a settled refresh."""
        wanted = {int(item_id) for item_id in item_ids}
        owner = self._inventory_ready()
        layout = self._inventory_layout("inventory", [
            {"key": "index", "kind": "field", "assembly": "Heathen.Steamworks",
             "namespace": "Heathen.SteamworksIntegration.API", "class": "Inventory/Client",
             "field": "_itemIndex", "static": True},
            *({"key": key, "kind": "field", "assembly": "Heathen.Steamworks",
               "namespace": "Heathen.SteamworksIntegration", "class": "ItemDetail",
               "field": field}
              for key, field in (("detail", "ItemDetails"), ("last", "tags"))),
            *({"key": key, "kind": "field", "assembly": "com.rlabrecque.steamworks.net",
               "namespace": "Steamworks", "class": "SteamItemDetails_t", "field": field}
              for key, field in (("definition", "m_iDefinition"), ("quantity", "m_unQuantity"))),
        ])
        index_field = layout["index"]
        if not index_field["static_data"]:
            raise OSError("inventory is not initialized")
        index_slot = index_field["static_data"] + index_field["offset"]
        index = self.proc.read_u64(index_slot)
        if not index:
            raise OSError("inventory is not initialized")
        mapping = self._inventory_layout("inventory_dictionary", [
            {"key": key, "kind": "field", "object": index, "field": field}
            for key, field in (("entries", "_entries"), ("count", "_count"),
                               ("version", "_version"))
        ])
        version = self.proc.read(index + mapping["version"]["offset"], 4)
        count = struct.unpack("<i", self.proc.read(index + mapping["count"]["offset"], 4))[0]
        if not 0 < count <= 100000:
            # GetAllItems clears the index before its asynchronous response.
            raise OSError("inventory is loading")
        entries = self.proc.read_u64(index + mapping["entries"]["offset"])
        if not entries or not count <= self.proc.read_u64(entries + 0x18) <= 100000:
            raise OSError("inventory changed while reading")
        fields = self._inventory_layout("inventory_entry", [
            {"key": key, "kind": "field", "object": entries, "element": True, "field": key}
            for key in ("hashCode", "key", "value")
        ])
        offsets = {key: value["offset"] - OBJ_HEADER for key, value in fields.items()}
        if any(not 0 <= off <= 128 for off in offsets.values()):
            raise OSError("invalid inventory entry layout")
        stride = (offsets["value"] + 15) & ~7
        raw = self.proc.read(entries + 0x20, count * stride)
        totals = {item_id: 0 for item_id in wanted}
        detail_offset = layout["detail"]["offset"] - OBJ_HEADER
        detail_stride = (layout["last"]["offset"] - OBJ_HEADER + 15) & ~7
        definition = detail_offset + layout["definition"]["offset"] - OBJ_HEADER
        quantity = detail_offset + layout["quantity"]["offset"] - OBJ_HEADER
        if not (0 <= definition <= 256 and 0 <= quantity <= 256
                and max(definition + 4, quantity + 2) <= detail_stride <= 512):
            raise OSError("invalid inventory item layout")
        for i in range(count):
            off = i * stride
            if struct.unpack_from("<i", raw, off + offsets["hashCode"])[0] < 0:
                continue
            item_id = struct.unpack_from("<i", raw, off + offsets["key"])[0]
            if item_id not in totals:
                continue
            details = struct.unpack_from("<Q", raw, off + offsets["value"])[0]
            if not details:
                raise OSError("inventory list is unavailable")
            members = self._inventory_layout("inventory_list", [
                {"key": key, "kind": "field", "object": details, "field": field}
                for key, field in (("items", "_items"), ("size", "_size"),
                                   ("version", "_version"))
            ])
            list_version = self.proc.read(details + members["version"]["offset"], 4)
            size = struct.unpack("<i", self.proc.read(details + members["size"]["offset"], 4))[0]
            array = self.proc.read_u64(details + members["items"]["offset"])
            if not array or not 0 <= size <= self.proc.read_u64(array + 0x18) <= 100000:
                raise OSError("inventory list changed while reading")
            items = self.proc.read(array + 0x20, size * detail_stride) if size else b""
            for n in range(size):
                if struct.unpack_from("<i", items, n * detail_stride + definition)[0] != item_id:
                    raise OSError("inventory item changed while reading")
                totals[item_id] += struct.unpack_from("<H", items, n * detail_stride + quantity)[0]
            if (self.proc.read(details + members["version"]["offset"], 4) != list_version
                    or self.proc.read_u64(details + members["items"]["offset"]) != array):
                raise OSError("inventory list changed while reading")
        if (self._inventory_ready() != owner
                or self.proc.read(index + mapping["version"]["offset"], 4) != version
                or self.proc.read_u64(index + mapping["entries"]["offset"]) != entries
                or self.proc.read_u64(index_slot) != index):
            raise OSError("inventory changed while reading")
        return totals

    def chest_tokens(self) -> dict:
        """Read token totals only from a completed Steam inventory refresh."""
        # GetAllItems clears the index, then rebuilds it across async callbacks.
        # A nonempty dictionary can still be missing token entries or stacks.
        totals = self._inventory_quantities((98, 90))
        return {"normal": totals[98], "emote": totals[90]}

    def _discover_consumable_entries(self, owner_instance: int) -> list[dict]:
        """Discover consumable SteamItemRuntime objects from CatInventory.Items (read-only)."""
        try:
            layout = self._inventory_layout("consumable_catalog", [
                {"key": "items", "kind": "field", "namespace": "BongoCat",
                 "class": "CatInventory", "field": "Items"},
                {"key": "slot", "kind": "field", "namespace": "BongoCat",
                 "class": "SteamItemRuntime", "field": "ItemSlot"},
                {"key": "data", "kind": "field", "namespace": "BongoCat",
                 "class": "SteamItemRuntime", "field": "Data"},
                {"key": "equipped", "kind": "field", "namespace": "BongoCat",
                 "class": "SteamItemRuntime", "field": "IsEquipped"},
                {"key": "consumed", "kind": "field", "namespace": "BongoCat",
                 "class": "SteamItemRuntime", "field": "Consumed"},
                {"key": "id", "kind": "field", "namespace": "BongoCat.SteamJsonParser",
                 "class": "SteamItemBase", "field": "Id"},
                {"key": "name", "kind": "field", "namespace": "BongoCat.SteamJsonParser",
                 "class": "SteamItemBase", "field": "Name"},
            ])
        except Exception:
            return []

        list_obj = self.proc.read_u64(owner_instance + layout["items"]["offset"])
        if not list_obj:
            return []
        members = self._inventory_layout("consumable_items_list", [
            {"key": key, "kind": "field", "object": list_obj, "field": field}
            for key, field in (("items", "_items"), ("size", "_size"), ("version", "_version"))
        ])
        size = struct.unpack("<i", self.proc.read(list_obj + members["size"]["offset"], 4))[0]
        if not 0 <= size <= 50000:
            return []
        version = struct.unpack("<i", self.proc.read(list_obj + members["version"]["offset"], 4))[0]
        array = self.proc.read_u64(list_obj + members["items"]["offset"])
        if not array or not size <= self.proc.read_u64(array + 0x18) <= 50000:
            return []

        cache_key = (owner_instance, list_obj, array, size, version)
        cached = self._consumable_catalog_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        ptrs = struct.unpack(f"<{size}Q", self.proc.read(array + 0x20, size * 8)) if size else ()
        slot_off = layout["slot"]["offset"]
        data_off = layout["data"]["offset"]
        id_off = layout["id"]["offset"]
        name_off = layout["name"]["offset"]

        found = []
        seen_ids = set()
        for obj in ptrs:
            if not obj:
                continue
            slot_ptr = self.proc.read_u64(obj + slot_off)
            if not slot_ptr or self._read_managed_string(slot_ptr) != "consumable":
                continue
            data_ptr = self.proc.read_u64(obj + data_off)
            if not data_ptr:
                continue
            item_id = struct.unpack("<i", self.proc.read(data_ptr + id_off, 4))[0]
            if item_id <= 0 or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            name_ptr = self.proc.read_u64(data_ptr + name_off)
            raw_name = self._read_managed_string(name_ptr) if name_ptr else ""
            found.append({"obj": obj, "id": item_id, "raw_name": raw_name})

        if (struct.unpack("<i", self.proc.read(list_obj + members["version"]["offset"], 4))[0] != version
                or self.proc.read_u64(list_obj + members["items"]["offset"]) != array):
            raise OSError("inventory catalog changed while reading")

        self._consumable_catalog_cache = (cache_key, found)
        return found

    def consumable_inventory(self) -> list[dict]:
        """Read live consumable counts and equipped state passively without loading any DLL."""
        owner = self._inventory_ready()
        entries = self._discover_consumable_entries(owner[1])
        by_id = {entry["id"]: entry for entry in entries}
        for item_id, _label, raw_name, _behavior in KNOWN_CONSUMABLES:
            by_id.setdefault(item_id, {"obj": 0, "id": item_id, "raw_name": raw_name})

        quantities = self._inventory_quantities(tuple(by_id))
        layout = self._h.get("consumable_catalog")
        out = []
        for item_id, entry in by_id.items():
            total = int(quantities.get(item_id, 0))
            equipped = False
            consumed = 0
            obj = entry.get("obj", 0)
            if obj and layout:
                equipped = bool(self.proc.read(obj + layout["equipped"]["offset"], 1)[0])
                consumed = struct.unpack(
                    "<i", self.proc.read(obj + layout["consumed"]["offset"], 4))[0]
            known = KNOWN_CONSUMABLE_MAP.get(item_id)
            out.append({
                "id": item_id,
                "name": consumable_label(item_id, entry.get("raw_name", "")),
                "raw_name": entry.get("raw_name", ""),
                "quantity": max(0, total - max(0, consumed)),
                "equipped": equipped,
                "behavior": known["behavior"] if known is not None else BEHAVIOR_NONE,
            })
        if self._inventory_ready() != owner:
            raise OSError("inventory changed while reading")
        return sorted(
            out,
            key=lambda item: (
                not item["equipped"],
                item["quantity"] <= 0,
                item["id"] not in KNOWN_CONSUMABLE_MAP,
                item["id"],
            ),
        )

    def clear_cooldown(self, shops: list[dict] | None = None) -> list[dict]:
        """Clear idle shops using live fields; snapshots only select targets."""
        h = self.handles()
        out = []
        for s in self.shops() if shops is None else shops:
            inst = s["instance"]
            key = {"normal": "shop", "emote": "shop_emote"}.get(s["name"])
            if not inst or key is None or self._static_obj(key) != inst:
                continue
            offsets = {k: h[k]["offset"] for k in ("_stockRefreshTime", "stock", "opening")}
            start = min(offsets.values())
            end = max(offsets[k] + size for k, size in
                      (("_stockRefreshTime", 4), ("stock", 4), ("opening", 1)))
            raw = self.proc.read(inst + start, end - start)
            if raw[offsets["opening"] - start]:
                continue
            refresh = struct.unpack_from("<i", raw, offsets["_stockRefreshTime"] - start)[0]
            stock = struct.unpack_from("<i", raw, offsets["stock"] - start)[0]
            addr = inst + offsets["_stockRefreshTime"]
            if refresh:
                self._cooldowns.setdefault(addr, (s["name"], refresh))
                self.proc.write(addr, struct.pack("<i", 0))
            if stock > 0:
                self.proc.write(inst + offsets["stock"], struct.pack("<i", 0))
            out.append({"name": s["name"], "was_stock": stock})
        return out

    def restore_cooldown(self, seconds: int | None = None) -> list[dict]:
        """Restore this session's configured values; leave live countdowns alone.

        An explicit seconds value remains available for manual analysis probes.
        """
        if seconds is not None:
            h = self.handles()
            for s in self.shops():
                if s["instance"]:
                    addr = s["instance"] + h["_stockRefreshTime"]["offset"]
                    self._cooldowns[addr] = (s["name"], seconds)
        if not self._cooldowns:
            return []
        h = self.handles()
        out, errors = [], []
        for addr, (name, original) in list(self._cooldowns.items()):
            try:
                key = {"normal": "shop", "emote": "shop_emote"}[name]
                inst = self._static_obj(key)
                if not inst or inst + h["_stockRefreshTime"]["offset"] != addr:
                    # A scene reload can replace a shop while the process lives.
                    del self._cooldowns[addr]
                    continue
                before = struct.unpack("<i", self.proc.read(addr, 4))[0]
                if before != original:
                    self.proc.write(addr, struct.pack("<i", original))
                out.append({"name": name, "was_refresh": before, "now_refresh": original})
                del self._cooldowns[addr]
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        if errors:
            raise RuntimeError("; ".join(errors))
        return out

    # -- main-thread trampoline ----------------------------------------
    def _pool_key(self, kind, *signature):
        identity = self.proc.identity()
        if identity != self._pool_identity:
            self._trampoline_pool.clear()
            self._pool_identity = identity
        return (kind, *signature)

    def _reuse_trampoline(self, key, slot, gift=False):
        pair = self._trampoline_pool.get(key)
        if pair is None:
            if len(self._trampoline_pool) >= MAX_TRAMPOLINES:
                raise RuntimeError("game dispatch entry changed too often; restart the game to reconnect")
            return None
        marker, stub = pair
        active = G_ACTIVE if gift else M_ACTIVE
        if self.proc.read_u64(marker + active):
            return False
        marker_attr, stub_attr = (("_gift_marker", "_gift_stub") if gift
                                  else ("_marker", "_stub"))
        setattr(self, marker_attr, marker)
        setattr(self, stub_attr, stub)
        self._published.update(pair)
        try:
            self.proc.write(marker + (G_ARMED if gift else M_ARMED), bytes(8))
            self.proc.write(slot, struct.pack("<Q", stub))
        except Exception:
            self._reset_failed_install(gift)
            raise
        setattr(self, "_gift_installed" if gift else "_shop_installed", True)
        return True

    def _delegate_entry_slot(self) -> int:
        """Address of the delegate's native-entry pointer (its jump target)."""
        h = self.handles()
        hook = self._static_obj("kh")
        if not hook:
            return 0
        delegate = self.proc.read_u64(hook + h["onkey"]["offset"])
        return delegate + 0x18 if delegate else 0

    def _chain_forward(self, slot: int, current: int) -> int:
        """Target a new stub should forward to, recording the game's own entry.

        Both trampolines hang off the same delegate slot, so `current` is either
        the game entry (first install) or one of our stubs (a later install).
        The game entry is remembered in `_original_entry` and only ever written
        back by _uninstall(); forwarding to a stub we later free is what makes
        the delegate jump into released memory.
        """
        ours = {self._stub, self._gift_stub} - {0}
        if current not in ours:
            if not self._original_entry:
                self._original_entry = current
            self._delegate_slot = slot
        return current

    def _reset_failed_install(self, gift: bool = False):
        """Undo only an incomplete install, retaining every published page.

        If the entry write (including its rollback) fails, keep the addresses
        and forward target so the next attempt repairs the slot before retrying.
        The other trampoline and any request it owns stay intact.
        """
        if (self._gift_installed if gift else self._shop_installed):
            return
        stub, marker, forward = (("_gift_stub", "_gift_marker", "_gift_forward")
                                 if gift else ("_stub", "_marker", "_shop_forward"))
        if getattr(self, stub) in self._published:
            self.proc.write(self._delegate_slot, struct.pack("<Q", getattr(self, forward)))
        for attr in (stub, marker):
            addr = getattr(self, attr)
            if addr and addr not in self._published:
                self.proc.free(addr)
            setattr(self, attr, 0)
        setattr(self, forward, 0)

    def install(self) -> bool:
        """Redirect the OnKeyPressed entry to our stub (idempotent)."""
        if self._shop_installed:
            if self._dispatch_connected():
                return True
            self._uninstall()
        self._reset_failed_install()
        self._reset_failed_install(gift=True)
        slot = self._delegate_entry_slot()
        if not slot:
            return False
        current = self.proc.read_u64(slot)
        if not current:
            return False
        self._shop_forward = self._chain_forward(slot, current)
        invoke = self.mono.addr("mono_runtime_invoke")
        key = self._pool_key("shop", self._shop_forward, invoke)
        reused = self._reuse_trampoline(key, slot)
        if reused is not None:
            return reused

        try:
            self._marker = self.proc.alloc(M_SIZE)
            self._stub = self.proc.alloc(0x400)
            self.proc.write(self._marker, bytes(M_SIZE))
            asm = "\n".join([
                "push rbx",
                "push r12",
                "push r13",
                "sub rsp, 0x30",
                f"mov rbx, 0x{self._marker:x}",
                f"lock inc qword ptr [rbx + 0x{M_ACTIVE:x}]",
                "mov qword ptr [rbx], 1",
                "inc qword ptr [rbx + 8]",
                "mov [rbx + 0x10], rcx",
                "mov [rbx + 0x18], rdx",
                "mov r12, rcx",
                "mov r13, rdx",
                "cmp qword ptr [rbx + 0x20], 1",
                "jne forward",
                "mov qword ptr [rbx + 0x20], 0",
                "cmp qword ptr [rbx + 0x38], 0",
                "je forward",
                "mov rcx, [rbx + 0x30]",
                "mov rdx, [rbx + 0x38]",
                "xor r8d, r8d",
                "lea r9, [rbx + 0x40]",
                f"mov rax, 0x{invoke:x}",
                "call rax",
                "mov [rbx + 0x48], rax",
                "mov qword ptr [rbx + 0x28], 1",
                "forward:",
                "mov rcx, r12",
                "mov rdx, r13",
                f"mov rax, 0x{self._shop_forward:x}",
                "call rax",
                f"lock dec qword ptr [rbx + 0x{M_ACTIVE:x}]",
                "add rsp, 0x30",
                "pop r13",
                "pop r12",
                "pop rbx",
                "ret",
            ])
            self.proc.write(self._stub, bytes(keystone.Ks(keystone.KS_ARCH_X86,
                                                          keystone.KS_MODE_64).asm(asm)[0]))
            # A failed write can be partial; retain these pages before publishing.
            self._published.update((self._stub, self._marker))
            self._trampoline_pool[key] = (self._marker, self._stub)
            self.proc.write(slot, struct.pack("<Q", self._stub))
            self._shop_installed = True
            return True
        except Exception:
            self._reset_failed_install()
            raise

    def _uninstall(self):
        """Restore the entry without unmapping code a host call may still use."""
        if not self.proc:
            self._forget_trampolines()
            return
        error = None
        for cancel in (self.cancel_open, self.cancel_gift):
            try:
                cancel()
            except Exception as exc:
                error = error or exc
        if self._delegate_slot and self._original_entry:
            try:
                # Mono or the game may replace a delegate after lazy binding.
                # Restore only an entry this session still owns.
                if self.proc.read_u64(self._delegate_slot) in {self._stub, self._gift_stub} - {0}:
                    self.proc.write(self._delegate_slot, struct.pack("<Q", self._original_entry))
            except Exception as exc:
                error = error or exc
        # Restoring the pointer does not quiesce calls already inside a stub.
        # Keep immutable published code available for late host calls and reuse.
        for addr in (self._stub, self._marker, self._gift_stub, self._gift_marker):
            if addr and addr not in self._published:
                try:
                    self.proc.free(addr)
                except Exception as exc:
                    error = error or exc
        self._forget_trampolines()
        if error:
            raise error

    def _forget_trampolines(self):
        self._stub = self._marker = 0
        self._gift_stub = self._gift_marker = 0
        self._shop_forward = self._gift_forward = 0
        self._original_entry = self._delegate_slot = 0
        self._published.clear()
        self._shop_installed = self._gift_installed = False

    def _dispatch_connected(self) -> bool:
        slot = self._delegate_entry_slot()
        return bool(slot and slot == self._delegate_slot
                    and self.proc.read_u64(slot) in {self._stub, self._gift_stub} - {0})

    def cancel_open(self):
        if self._marker:
            self.proc.write(self._marker + M_ARMED, bytes(8))

    def cancel_gift(self):
        if self._gift_marker:
            self.proc.write(self._gift_marker + G_ARMED, bytes(8))

    def arm(self, instance: int | None = None) -> bool:
        """Prime the trampoline with the target method and receiver.

        `instance` selects which Shop to click; omit for NormalShop.
        """
        if not self._shop_installed:
            return False
        h = self.handles()
        shop = instance if instance is not None else self._static_obj("shop")
        method = h["onclick"]["member"]
        return self._arm_call(method, shop)

    def _arm_call(self, method: int, instance: int) -> bool:
        """Share the main-thread dispatcher; callers serialize shop/lobby work."""
        if (not self._shop_installed or not method or not instance
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        self.proc.write(self._marker + M_CLICKED, struct.pack("<5Q", 0, method, instance, 0, 0))
        self.proc.write(self._marker + M_ARMED, struct.pack("<Q", 1))
        return True

    def stats(self) -> dict:
        if not self._marker:
            return {}
        raw = self.proc.read(self._marker, M_SIZE)
        vals = struct.unpack_from("<10Q", raw, 0)
        keys = ["ran", "pulses", "target", "arg", "armed", "clicked",
                "method", "instance", "exception", "result"]
        return dict(zip(keys, vals), active=struct.unpack_from("<Q", raw, M_ACTIVE)[0])

    def exchange_state(self):
        if self._exchange is None:
            self._exchange = ManagedExchange(self.proc, self.mono)
        snapshot = self._exchange.snapshot()
        if snapshot["state"] == UNKNOWN:
            layout = self._inventory_layout("native_exchange_status", [
                {"key": "instance", "kind": "field", "namespace": "BongoCat",
                 "class": "ItemExchange", "field": "Instance", "static": True},
                {"key": "busy", "kind": "field", "namespace": "BongoCat",
                 "class": "ItemExchange", "field": "_isExchanging"},
            ])
            field = layout["instance"]
            slot = field["static_data"] + field["offset"]
            owner = self.proc.read_u64(slot)
            snapshot["native_busy"] = bool(
                owner and self.proc.read(owner + layout["busy"]["offset"], 1)[0])
            if self.proc.read_u64(slot) != owner:
                raise OSError("合成组件正在变化")
        return snapshot

    def arm_exchange(self):
        if (not self._shop_installed
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        if self._exchange is None:
            self._exchange = ManagedExchange(self.proc, self.mono)
        method, instance = self._exchange.request()
        return self._arm_call(method, instance)

    def arrange_loaded(self) -> bool:
        return self._arrange is not None and self._arrange.handles is not None

    def arrange_state(self):
        if self._arrange is None:
            self._arrange = ManagedArrange(self.proc, self.mono)
        return self._arrange.snapshot()

    def arm_arrange(self, *, pattern=0, size=1, include_main=False,
                    auto_reflow=True, template=None, action="Run") -> bool:
        if (not self._shop_installed
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        if self._arrange is None:
            self._arrange = ManagedArrange(self.proc, self.mono)
        method, instance = self._arrange.request(
            pattern=pattern, size=size, include_main=include_main,
            auto_reflow=auto_reflow, template=template, action=action)
        return self._arm_call(method, instance)

    def set_arrange_auto_reflow(self, enabled: bool) -> bool:
        if self._arrange is None:
            return False
        return self._arrange.set_auto_reflow(enabled)

    def stop_arrange_auto(self):
        if self._arrange is not None:
            self._arrange.set_auto_reflow(False)

    def chat_loaded(self) -> bool:
        return self._chat is not None and self._chat.handles is not None

    def poll_chat(self, last_seq: int = 0) -> dict:
        if self._chat is None:
            self._chat = ManagedChat(self.proc, self.mono)
        return self._chat.poll(last_seq)

    def stop_chat(self):
        if self._chat is not None:
            self._chat.shutdown()

    def consumable_loaded(self) -> bool:
        return self._consumable is not None and self._consumable.handles is not None

    def configure_consumable_lock(self, *, enabled: bool, lock_all: bool = False,
                                  locked_ids=()) -> dict:
        if not enabled and self._consumable is None:
            return {"loaded": False, "watcher_running": False, "needs_sync": False}
        if self._consumable is None:
            self._consumable = ManagedConsumable(self.proc, self.mono)
        return self._consumable.configure(
            enabled=enabled, lock_all=lock_all, locked_ids=locked_ids)

    def arm_consumable_sync(self) -> bool:
        if (not self._shop_installed
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        if self._consumable is None:
            self._consumable = ManagedConsumable(self.proc, self.mono)
        method, instance = self._consumable.request_sync()
        return self._arm_call(method, instance)

    def consumable_state(self) -> dict:
        if self._consumable is None:
            self._consumable = ManagedConsumable(self.proc, self.mono)
        return self._consumable.snapshot()

    def stop_consumable_lock(self) -> bool:
        if self._consumable is not None:
            return self._consumable.shutdown()
        return False

    def pawpass_loaded(self) -> bool:
        return self._pawpass is not None and self._pawpass.handles is not None

    def configure_pawpass(self, *, enabled: bool) -> dict:
        if not enabled and self._pawpass is None:
            return {"loaded": False, "watcher_running": False, "needs_sync": False}
        if self._pawpass is None:
            self._pawpass = ManagedPawPass(self.proc, self.mono)
        return self._pawpass.configure(enabled=enabled)

    def arm_pawpass_sync(self) -> bool:
        if (not self._shop_installed
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        if self._pawpass is None:
            self._pawpass = ManagedPawPass(self.proc, self.mono)
        method, instance = self._pawpass.request_sync()
        return self._arm_call(method, instance)

    def request_pawpass_claim(self) -> int:
        if self._pawpass is None:
            self._pawpass = ManagedPawPass(self.proc, self.mono)
        return self._pawpass.request_claim()

    def request_pawpass_refresh(self) -> int:
        if self._pawpass is None:
            self._pawpass = ManagedPawPass(self.proc, self.mono)
        return self._pawpass.request_refresh()

    def pawpass_state(self) -> dict:
        if self._pawpass is None:
            self._pawpass = ManagedPawPass(self.proc, self.mono)
        return self._pawpass.snapshot()

    def stop_pawpass(self) -> bool:
        if self._pawpass is not None:
            return self._pawpass.shutdown()
        return False

    def _read_managed_list_ptrs(self, list_obj: int, cache_key: str) -> list[int]:
        if not list_obj:
            return []
        members = self._inventory_layout(cache_key, [
            {"key": key, "kind": "field", "object": list_obj, "field": field}
            for key, field in (("items", "_items"), ("size", "_size"), ("version", "_version"))
        ])
        version = struct.unpack("<i", self.proc.read(list_obj + members["version"]["offset"], 4))[0]
        size = struct.unpack("<i", self.proc.read(list_obj + members["size"]["offset"], 4))[0]
        if not 0 <= size <= 5000:
            raise OSError("managed list size invalid")
        if not size:
            return []
        array = self.proc.read_u64(list_obj + members["items"]["offset"])
        if not array or not size <= self.proc.read_u64(array + 0x18) <= 5000:
            raise OSError("managed list backing array invalid")
        ptrs = list(struct.unpack(f"<{size}Q", self.proc.read(array + 0x20, size * 8)))
        if (struct.unpack("<i", self.proc.read(list_obj + members["version"]["offset"], 4))[0] != version
                or self.proc.read_u64(list_obj + members["items"]["offset"]) != array):
            raise OSError("managed list changed while reading")
        return ptrs

    def _discover_pawpass_catalog(self, manager: int, layout: dict) -> list[dict]:
        passes_list = self.proc.read_u64(manager + layout["passes"]["offset"])
        if not passes_list:
            return []
        members = self._inventory_layout("pawpass_list", [
            {"key": key, "kind": "field", "object": passes_list, "field": field}
            for key, field in (("items", "_items"), ("size", "_size"), ("version", "_version"))
        ])
        size = struct.unpack("<i", self.proc.read(passes_list + members["size"]["offset"], 4))[0]
        if not 0 <= size <= 200:
            return []
        version = struct.unpack("<i", self.proc.read(passes_list + members["version"]["offset"], 4))[0]
        array = self.proc.read_u64(passes_list + members["items"]["offset"])
        if not array or not size <= self.proc.read_u64(array + 0x18) <= 200:
            return []

        cache_key = (manager, passes_list, array, size, version)
        cached = self._pawpass_catalog_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        pass_ptrs = (struct.unpack(f"<{size}Q", self.proc.read(array + 0x20, size * 8))
                     if size else ())
        id_off = layout["item_id"]["offset"]
        tok_off = layout["claim_token"]["offset"]
        catalog = []
        for obj in pass_ptrs:
            if not obj:
                continue
            token = self.proc.read_u64(obj + layout["pass_token"]["offset"])
            free_key = self.proc.read_u64(obj + layout["free_key"]["offset"])
            prem_key = self.proc.read_u64(obj + layout["prem_key"]["offset"])
            unlock = self.proc.read_u64(obj + layout["unlock"]["offset"])
            if not (token and free_key and prem_key and unlock):
                continue
            free_id = struct.unpack("<i", self.proc.read(free_key + id_off, 4))[0]
            prem_id = struct.unpack("<i", self.proc.read(prem_key + id_off, 4))[0]
            code = self._read_managed_string(self.proc.read_u64(obj + layout["code"]["offset"]))
            start_date = self._read_managed_string(self.proc.read_u64(obj + layout["start"]["offset"]))
            end_date = self._read_managed_string(self.proc.read_u64(obj + layout["end"]["offset"]))
            tpm = struct.unpack("<i", self.proc.read(obj + layout["tpm"]["offset"], 4))[0]
            free_ms = self._read_managed_list_ptrs(
                self.proc.read_u64(obj + layout["free_ms"]["offset"]), "pawpass_ms_list")
            prem_ms = self._read_managed_list_ptrs(
                self.proc.read_u64(obj + layout["prem_ms"]["offset"]), "pawpass_ms_list")
            free_ids = []
            for ms in free_ms:
                ct = self.proc.read_u64(ms + tok_off) if ms else 0
                free_ids.append(struct.unpack("<i", self.proc.read(ct + id_off, 4))[0] if ct else 0)
            prem_ids = []
            for ms in prem_ms:
                ct = self.proc.read_u64(ms + tok_off) if ms else 0
                prem_ids.append(struct.unpack("<i", self.proc.read(ct + id_off, 4))[0] if ct else 0)
            catalog.append({
                "obj": obj,
                "season": code,
                "start_date": start_date,
                "end_date": end_date,
                "taps_per_milestone": max(0, tpm),
                "total_milestones": len(free_ids),
                "total_taps": max(0, tpm) * len(free_ids),
                "free_key_id": free_id,
                "prem_key_id": prem_id,
                "free_token_ids": tuple(free_ids),
                "prem_token_ids": tuple(prem_ids),
            })

        if (struct.unpack("<i", self.proc.read(passes_list + members["version"]["offset"], 4))[0] != version
                or self.proc.read_u64(passes_list + members["items"]["offset"]) != array):
            raise OSError("pawpass catalog changed while reading")

        self._pawpass_catalog_cache = (cache_key, catalog)
        return catalog

    def pawpass_passive_summary(self) -> list[dict]:
        """Read PawPass seasons & unclaimed counts passively without loading any DLL."""
        owner = self._inventory_ready()
        layout = self._inventory_layout("pawpass_passive", [
            {"key": "instance", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassManager", "field": "Instance", "static": True},
            {"key": "init", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassManager", "field": "IsInitialized"},
            {"key": "passes", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassManager", "field": "_passes"},
            {"key": "active", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassManager", "field": "ActivePass"},
            {"key": "code", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "SeasonCode"},
            {"key": "start", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "StartDate"},
            {"key": "end", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "EndDate"},
            {"key": "tpm", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "RequiredTapsPerMilestone"},
            {"key": "pass_token", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "PassToken"},
            {"key": "free_key", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "FreeKey"},
            {"key": "prem_key", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "PremiumKey"},
            {"key": "unlock", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "PremiumUnlockExchange"},
            {"key": "free_ms", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "FreePassMilestones"},
            {"key": "prem_ms", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassEntity", "field": "PremiumPassMilestones"},
            {"key": "claim_token", "kind": "field", "namespace": "BongoCat.PawPass",
             "class": "PawPassMilestone", "field": "ClaimToken"},
            {"key": "item_id", "kind": "field", "namespace": "BongoCat.SteamJsonParser",
             "class": "SteamItemBase", "field": "Id"},
        ])
        inst_field = layout["instance"]
        if not inst_field["static_data"]:
            raise OSError("pawpass manager is not initialized")
        slot = inst_field["static_data"] + inst_field["offset"]
        manager = self.proc.read_u64(slot)
        if not manager or not self.proc.read(manager + layout["init"]["offset"], 1)[0]:
            raise OSError("pawpass manager is not initialized")

        active_ptr = self.proc.read_u64(manager + layout["active"]["offset"])
        catalog = self._discover_pawpass_catalog(manager, layout)
        wanted_ids: set[int] = set()
        for row in catalog:
            if row["free_key_id"] > 0:
                wanted_ids.add(row["free_key_id"])
            if row["prem_key_id"] > 0:
                wanted_ids.add(row["prem_key_id"])
            for tid in row["free_token_ids"]:
                if tid > 0:
                    wanted_ids.add(tid)
            for tid in row["prem_token_ids"]:
                if tid > 0:
                    wanted_ids.add(tid)

        quantities = self._inventory_quantities(tuple(wanted_ids)) if wanted_ids else {}
        if self._inventory_ready() != owner or self.proc.read_u64(slot) != manager:
            raise OSError("pawpass state changed while reading")

        out = []
        for row in catalog:
            has_started, is_past = parse_season_window(row["start_date"], row["end_date"])
            has_free = quantities.get(row["free_key_id"], 0) > 0
            has_prem = quantities.get(row["prem_key_id"], 0) > 0
            total_ms = row["total_milestones"]
            free_unclaimed = (
                sum(1 for tid in row["free_token_ids"] if tid > 0 and quantities.get(tid, 0) > 0)
                if has_free else 0
            )
            prem_unclaimed = (
                sum(1 for tid in row["prem_token_ids"] if tid > 0 and quantities.get(tid, 0) > 0)
                if has_prem else 0
            )
            eligible_total = (total_ms if has_free else 0) + (total_ms if has_prem else 0)
            eligible_unclaimed = free_unclaimed + prem_unclaimed
            out.append({
                "season": row["season"],
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "has_started": has_started,
                "is_past": is_past,
                "has_free": has_free,
                "has_premium": has_prem,
                "is_joined": has_free or has_prem,
                "is_active": row["obj"] == active_ptr,
                "can_be_active": False,
                "taps": None,
                "total_taps": row["total_taps"],
                "taps_per_milestone": row["taps_per_milestone"],
                "total_milestones": total_ms,
                "eligible_total": eligible_total,
                "eligible_claimed": max(0, eligible_total - eligible_unclaimed),
                "eligible_claimable": 0,
                "eligible_locked": 0,
                "taps_needed_next": 0,
                "taps_needed_all": 0,
                "free_unclaimed": free_unclaimed,
                "premium_unclaimed": prem_unclaimed,
                "eligible_unclaimed": eligible_unclaimed,
            })
        return out

    # -- lobby controls and independent global search -------------------
    def _lobby_handles(self):
        if "hunt_lobby" not in self._h:
            ns = "BongoCat.Multiplayer"
            queries = [
                {"key": "current", "kind": "field", "assembly": "Heathen.Steamworks",
                 "namespace": "Heathen.SteamworksIntegration", "class": "LobbyData",
                 "field": "Current", "static": True},
                {"key": "id", "kind": "field", "assembly": "Heathen.Steamworks",
                 "namespace": "Heathen.SteamworksIntegration", "class": "LobbyData",
                 "field": "_id"},
                {"key": "native", "kind": "field", "assembly": "UnityEngine.CoreModule",
                 "namespace": "UnityEngine", "class": "Object", "field": "m_CachedPtr"},
                {"key": "code", "kind": "field", "namespace": ns, "class": "LobbyIdJoin",
                 "field": "_currentLobbyCodeInput"},
            ]
            for key, field in (("join_button", "_joinButton"),
                               ("code_button", "_createCodeLobbyButton"),
                               ("random_button", "_randomJoinButton"),
                               ("create_button", "_createLobbyButton"),
                               ("input", "_inputField")):
                queries.append({"key": key, "kind": "field", "namespace": ns,
                                "class": "LobbyIdJoin", "field": field})
            for key, assembly, namespace, cls in (
                    ("button", "UnityEngine.UI", "UnityEngine.UI", "Button"),
                    ("game_object", "UnityEngine.CoreModule", "UnityEngine", "GameObject"),
                    ("input_field", "Unity.TextMeshPro", "TMPro", "TMP_InputField")):
                queries.append({"key": key, "kind": "class", "assembly": assembly,
                                "namespace": namespace, "class": cls})
            for key, cls, method in (("join", "LobbyIdJoin", "JoinLobby"),
                                     ("reset", "LobbyIdJoin", "OnDisable"),
                                     ("leave", "LeaveLobby", "Leave")):
                queries.append({"key": key, "kind": "method", "namespace": ns,
                                "class": cls, "method": method, "params": 0})
            h = self.mono.resolve(queries)
            if (any(not h[q["key"]]["class"] or
                    (q["kind"] != "class" and not h[q["key"]]["member"])
                    for q in queries)
                    or not h["current"]["static_data"] or h["id"]["offset"] < OBJ_HEADER):
                raise RuntimeError("游戏的随机入房接口尚未就绪")
            for key in ("join", "leave", "button", "game_object", "input_field"):
                h[key + "_vtable"] = self._class_vtable(h[key]["class"])
            if any(not h[key + "_vtable"] for key in (
                    "join", "leave", "button", "game_object", "input_field")):
                raise RuntimeError("游戏的房间组件尚未就绪")
            self._h["hunt_lobby"] = h
        return self._h["hunt_lobby"]

    def lobby_id(self) -> int:
        h = self._lobby_handles()
        # Current is an inline LobbyData value, not a managed object pointer.
        address = (h["current"]["static_data"] + h["current"]["offset"]
                   + h["id"]["offset"] - OBJ_HEADER)
        return self.proc.read_u64(address)

    def lobby_loaded(self, lobby: int) -> bool:
        """Use the game's own all-members-instantiated condition."""
        if not lobby or self.lobby_id() != lobby:
            return False
        if "lobby_loading" not in self._h:
            h = self.mono.resolve([
                {"key": "instance", "kind": "field",
                 "namespace": "BongoCat.Multiplayer.Spawning", "class": "CatSpawnManager",
                 "field": "Instance", "static": True},
                {"key": "done", "kind": "field",
                 "namespace": "BongoCat.Multiplayer.Spawning", "class": "CatSpawnManager",
                 "field": "InitialSpawnDone"},
            ])
            if (any(not field["member"] for field in h.values())
                    or not h["instance"]["static_data"] or h["done"]["offset"] < OBJ_HEADER):
                raise RuntimeError("游戏的队友加载状态尚未就绪")
            self._h["lobby_loading"] = h
        h = self._h["lobby_loading"]
        obj = self.proc.read_u64(h["instance"]["static_data"] + h["instance"]["offset"])
        if not obj or not self.proc.read_u64(obj + self._member_handles()["native"]["offset"]):
            return False
        loaded = bool(self.proc.read(obj + h["done"]["offset"], 1)[0])
        return loaded and self.lobby_id() == lobby

    def _lobby_object_valid(self, key: str, obj: int) -> bool:
        """Reject stale heap headers whose serialized UI references were reused."""
        h = self._lobby_handles()
        native = h["native"]["offset"]
        try:
            if not obj or self.proc.read_u64(obj) != h[key + "_vtable"]:
                return False
            native_ptr = self.proc.read_u64(obj + native)
            if not native_ptr or native_ptr % 8:
                return False
            if key == "join":
                for field, cls in (("join_button", "button"),
                                   ("code_button", "game_object"),
                                   ("random_button", "game_object"),
                                   ("create_button", "button"),
                                   ("input", "input_field")):
                    ref = self.proc.read_u64(obj + h[field]["offset"])
                    if (not ref or self.proc.read_u64(ref) != h[cls + "_vtable"]
                            or not self.proc.read_u64(ref + native)):
                        return False
        except OSError:
            return False
        return True

    def invalidate_lobby(self):
        self._lobby_objects.clear()
        self._lobby_scan = None

    def prepare_lobby(self) -> bool:
        """Locate live UI components in bounded slices, including inactive UI."""
        h = self._lobby_handles()
        for key, obj in list(self._lobby_objects.items()):
            if not self._lobby_object_valid(key, obj):
                del self._lobby_objects[key]
        if len(self._lobby_objects) == 2:
            return True
        if self._lobby_scan is None:
            self._lobby_scan = deque(_heap_regions(self.proc))
        started, total = time.perf_counter(), 0
        while self._lobby_scan and total < GIFT_SCAN_BYTES:
            if total and time.perf_counter() - started >= GIFT_SCAN_SECONDS:
                break
            base, size = self._lobby_scan.popleft()
            take = min(size, GIFT_SCAN_BYTES - total)
            if take < size:
                self._lobby_scan.appendleft((base + take, size - take))
            total += take
            try:
                data = self.proc.read(base, take)
            except OSError:
                continue
            for key in ("join", "leave"):
                if key in self._lobby_objects:
                    continue
                needle, index = struct.pack("<Q", h[key + "_vtable"]), 0
                while True:
                    index = data.find(needle, index)
                    if index < 0:
                        break
                    obj, index = base + index, index + 8
                    if obj % 8:
                        continue
                    if self._lobby_object_valid(key, obj):
                        self._lobby_objects[key] = obj
                        break
            if len(self._lobby_objects) == 2:
                self._lobby_scan = None
                return True
        if not self._lobby_scan:
            self._lobby_scan = None
        return False

    def arm_lobby(self, action: str, *, lobby: int = 0) -> bool:
        if action not in ("leave", "reset", "search", "join"):
            raise ValueError("invalid lobby action")
        if action == "join" and (type(lobby) is not int or not 0 < lobby < 1 << 64):
            raise ValueError("a selected lobby is required")
        if (not self._shop_installed
                or self.proc.read_u64(self._marker + M_ACTIVE)
                or self.proc.read_u64(self._marker + M_ARMED)):
            return False
        if action in ("search", "join"):
            if self.lobby_id():
                raise RuntimeError("请先离开当前房间再搜索或加入新房间")
            if self._matchmaking is None:
                self._matchmaking = ManagedMatchmaking(self.proc, self.mono)
            method, instance = self._matchmaking.request(
                "Begin" if action == "search" else "Join", lobby)
            return self._arm_call(method, instance)
        if not self.prepare_lobby():
            return False
        h = self._lobby_handles()
        obj = self._lobby_objects["leave" if action == "leave" else "join"]
        return self._arm_call(h[action]["member"], obj)

    def lobby_search_result(self):
        if self._matchmaking is None:
            raise RuntimeError("global room search has not started")
        return self._matchmaking.result()

    def cancel_lobby_search(self):
        if self._matchmaking is not None:
            self.cancel_open()
            deadline = time.monotonic() + 1.0
            while self._marker and self.proc.read_u64(self._marker + M_ACTIVE):
                if time.monotonic() >= deadline:
                    raise RuntimeError("房间操作仍在执行，暂时无法取消选房")
                time.sleep(0.005)
            self._matchmaking.cancel()

    def invalidate_gifts(self):
        self._gift_buttons = []
        self._gift_scan = None
        self._gift_scan_at = None
        self._gift_ready_at = None
        self._gift_ready_cache.clear()
        self._gift_ready_keys.clear()

    def gift_scan_complete(self) -> bool:
        return self._gift_scan_at is not None and self._gift_scan is None

    def lobby_chest_flags(self, lobby: int, members) -> dict:
        """Check the lobby cache before spending time finding empty UI slots."""
        keys = {(lobby, sid, kind) for sid in members for kind in (0, 1)}
        if not keys:
            return {}
        try:
            now = time.monotonic()
            if (self._gift_ready_at is None or now - self._gift_ready_at >= 1.0
                    or not keys <= self._gift_ready_keys):
                if self._steam_chests is None:
                    self._steam_chests = SteamLobbyChests(self.proc)
                self._gift_ready_at = now
                self._gift_ready_keys = keys
                self._gift_ready_cache = self._steam_chests.read(keys)
            return {(sid, kind): ready for (room, sid, kind), ready
                    in self._gift_ready_cache.items() if room == lobby and sid in members}
        except (OSError, RuntimeError, TimeoutError):
            self._gift_ready_cache.clear()
            return {}

    # -- gifting to teammates -------------------------------------------
    def _member_handles(self) -> dict:
        if "members" not in self._h:
            h = self.mono.resolve([
                {"key": "roster", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "MultiplayerLobbyReferences", "field": "GameplayInstances",
                 "static": True},
                {"key": "data", "kind": "field", "assembly": "Heathen.Steamworks",
                 "namespace": "Heathen.SteamworksIntegration", "class": "SteamUserData",
                 "field": "_mData"},
                {"key": "local", "kind": "field", "assembly": "Heathen.Steamworks",
                 "namespace": "Heathen.SteamworksIntegration", "class": "SteamUserData",
                 "field": "localUser"},
                {"key": "id", "kind": "field", "assembly": "Heathen.Steamworks",
                 "namespace": "Heathen.SteamworksIntegration", "class": "UserData",
                 "field": "id"},
                {"key": "native", "kind": "field", "assembly": "UnityEngine.CoreModule",
                 "namespace": "UnityEngine", "class": "Object", "field": "m_CachedPtr"},
            ])
            if any(not v["member"] for v in h.values()) or not h["roster"]["static_data"]:
                raise RuntimeError("failed to resolve teammate identity layout")
            self._h["members"] = h
        return self._h["members"]

    def _user_id(self, user: int) -> str:
        h = self._member_handles()
        if not user or not self.proc.read_u64(user + h["native"]["offset"]):
            return ""
        if self.proc.read(user + h["local"]["offset"], 1)[0]:
            return ""
        # Mono reports value-type field offsets relative to a boxed object.
        address = user + h["data"]["offset"] + h["id"]["offset"] - OBJ_HEADER
        steam_id = self.proc.read_u64(address)
        return str(steam_id) if steam_id else ""

    def _roster_ids(self) -> set[str]:
        h = self._member_handles()["roster"]
        roster = self.proc.read_u64(h["static_data"] + h["offset"])
        if not roster:
            return set()
        if "roster_layout" not in self._h:
            layout = self.mono.resolve([
                {"key": key, "kind": "field", "object": roster, "field": field}
                for key, field in (("entries", "_entries"), ("count", "_count"),
                                   ("version", "_version"))
            ])
            if any(not v["member"] for v in layout.values()):
                raise RuntimeError("failed to resolve teammate collection layout")
            self._h["roster_layout"] = layout
        layout = self._h["roster_layout"]
        version = self.proc.read(roster + layout["version"]["offset"], 4)
        count = struct.unpack("<i", self.proc.read(roster + layout["count"]["offset"], 4))[0]
        if not 0 <= count <= 4096:
            raise OSError("invalid teammate collection size")
        if not count:
            self._roster_objects.clear()
            return set()
        entries = self.proc.read_u64(roster + layout["entries"]["offset"])
        if not entries:
            raise OSError("teammate collection changed while reading")
        capacity = self.proc.read_u64(entries + 0x18)
        if not count <= capacity <= 8192:
            raise OSError("invalid teammate entry array")
        if "roster_entry" not in self._h:
            fields = self.mono.resolve([
                {"key": key, "kind": "field", "object": entries, "element": True,
                 "field": key} for key in ("hashCode", "key", "value")
            ])
            if any(not v["member"] for v in fields.values()):
                raise RuntimeError("failed to resolve teammate entry layout")
            self._h["roster_entry"] = fields
        fields = self._h["roster_entry"]
        offsets = {key: field["offset"] - OBJ_HEADER for key, field in fields.items()}
        if any(off < 0 or off > 128 for off in offsets.values()):
            raise RuntimeError("invalid teammate entry offsets")
        stride = (max(offsets["key"], offsets["value"]) + 15) & ~7
        raw = self.proc.read(entries + 0x20, count * stride)
        result, objects = set(), set()
        for i in range(count):
            off = i * stride
            if struct.unpack_from("<i", raw, off + offsets["hashCode"])[0] < 0:
                continue
            steam_id = struct.unpack_from("<Q", raw, off + offsets["key"])[0]
            instance = struct.unpack_from("<Q", raw, off + offsets["value"])[0]
            if steam_id and instance:
                result.add(str(steam_id))
                objects.add(instance)
        if (self.proc.read(roster + layout["version"]["offset"], 4) != version
                or self.proc.read_u64(h["static_data"] + h["offset"]) != roster):
            raise OSError("teammate collection changed while reading")
        self._roster_objects = objects
        return result

    def teammate_ids(self) -> set[str]:
        """Current remote teammate Steam IDs without name or chest-flag I/O."""
        return self._roster_ids()

    def teammates(self) -> list[dict]:
        """Current remote teammates, keyed by account rather than heap address."""
        ids = self._roster_ids()
        if ids != self._roster_members:
            self._gift_scan_at = None
            self._gift_scan = None
            self._names_read_at = None
            self._teammate_names = {sid: name for sid, name in self._teammate_names.items()
                                    if sid in ids}
            self._roster_members = ids
        if ids:
            self._refresh_teammate_names(ids)
        else:
            self._gift_buttons = []
            self._gift_scan_at = None
            self._gift_scan = None
            self._names_read_at = None
            self._teammate_names.clear()
        if self._gift_sent and self._gift_buttons:
            # Keep observing completed chest cycles while gifting is switched off.
            self.refresh_gift_flags()
        return [{"steam_id": sid, "name": self._teammate_names.get(sid, f"队友 {sid}")}
                for sid in sorted(ids)]

    def _refresh_teammate_names(self, ids: set[str]):
        now = time.monotonic()
        max_age = 30.0 if ids <= self._teammate_names.keys() else 2.0
        if self._names_read_at is not None and now - self._names_read_at < max_age:
            return
        self._names_read_at = now
        if self._steam_names is None:
            self._steam_names = SteamNames(self.proc)
        try:
            names = self._steam_names.read(ids)
        except (OSError, RuntimeError, TimeoutError):
            return
        self._teammate_names.update({sid: name for sid, name in names.items() if sid in ids})

    def _read_managed_string(self, address: int) -> str:
        if not address:
            return ""
        length = struct.unpack("<i", self.proc.read(address + 0x10, 4))[0]
        if not 0 <= length <= 512:
            return ""
        text = self.proc.read(address + 0x14, length * 2).decode("utf-16-le", "replace")
        return " ".join(text.split())

    def gift_buttons(self, max_age: float = 30.0) -> list[dict]:
        """Live OpenChestForMember components, one per (teammate, chest type).

        Nothing in code keeps a reference to these - the lobby instantiates them
        per member row - so they are located by scanning the GC heap for objects
        whose header matches the class vtable.

        Read the candidate memory in bounded slices so taps and shutdown can
        run between slices. Completed scans, including empty results, are cached.
        max_age=0 starts a new scan.
        """
        now = time.monotonic()
        if self._gift_scan_at is not None and now - self._gift_scan_at < max_age:
            return self.refresh_gift_flags()
        if "gift" not in self._h:
            self._h["gift"] = self.mono.resolve([
                {"key": "klass", "kind": "class", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember"},
                {"key": "click", "kind": "method", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "method": "OnClicked", "params": 0},
                {"key": "ct", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "field": "_chestType"},
                {"key": "clicked", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "field": "_hasClicked"},
                {"key": "target", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "field": "_targetUser"},
            ])
        g = self._h["gift"]
        member_handles = self._member_handles()
        roster = self._roster_ids()
        if not g["klass"]["class"]:
            self._gift_buttons = []
            self._gift_scan_at = time.monotonic()
            return []
        if not self._gift_vtable:
            self._gift_vtable = self._class_vtable(g["klass"]["class"])
        vt = self._gift_vtable
        if not vt or any(not g[key]["member"] for key in ("ct", "clicked", "target")):
            raise RuntimeError("failed to resolve gift component layout")
        needle = struct.pack("<Q", vt)
        ct_off = g["ct"]["offset"]
        clicked_off = g["clicked"]["offset"]
        started = time.perf_counter()
        scan = self._gift_scan
        if (max_age == 0 or scan is None or scan["roster"] != roster
                or now - scan["touched"] >= 60):
            regions = _heap_regions(self.proc)
            regions.sort(key=lambda region: min(
                (abs(region[0] + region[1] // 2 - obj) for obj in self._roster_objects),
                default=0))
            scan = {"regions": deque(regions), "roster": set(roster), "touched": now,
                    "out": [], "seen": set(), "slots": set()}
            self._gift_scan = scan
            self._gift_scan_at = None
        scan["touched"] = now
        regions = scan["regions"]
        out, seen, slots = scan["out"], scan["seen"], scan["slots"]
        read_bytes = 0
        while regions and read_bytes < GIFT_SCAN_BYTES:
            if read_bytes and time.perf_counter() - started >= GIFT_SCAN_SECONDS:
                break
            base, size = regions.popleft()
            take = min(size, GIFT_SCAN_BYTES - read_bytes)
            if take < size:
                regions.appendleft((base + take, size - take))
            read_bytes += take
            try:
                data = self.proc.read(base, take)
            except Exception:
                continue
            idx = 0
            while True:
                if idx and time.perf_counter() - started >= GIFT_SCAN_SECONDS:
                    if idx < take:
                        regions.appendleft((base + idx, take - idx))
                    break
                idx = data.find(needle, idx)
                if idx < 0:
                    break
                obj = base + idx
                idx += 8
                if obj % 8 or obj in seen:
                    continue
                seen.add(obj)
                try:
                    if not self.proc.read_u64(obj + member_handles["native"]["offset"]):
                        continue
                    target = self.proc.read_u64(obj + g["target"]["offset"])
                    sid = self._user_id(target)
                    ctype = struct.unpack("<i", self.proc.read(obj + ct_off, 4))[0]
                    done = self.proc.read(obj + clicked_off, 1)[0]
                except OSError:
                    continue
                if sid in roster and ctype in (0, 1):
                    out.append({"object": obj, "target": target, "steam_id": sid,
                                "type": ctype, "clicked": bool(done)})
                    slots.add((sid, ctype))
            if roster and all((sid, kind) in slots for sid in roster for kind in (0, 1)):
                regions.clear()
                break
        for button in out:
            sid = button["steam_id"]
            button["name"] = self._teammate_names.get(sid, f"队友 {sid}")
        self._gift_buttons = list(out)
        if not regions:
            self._gift_scan = None
            self._gift_scan_at = time.monotonic()
        return self.refresh_gift_flags()

    def refresh_gift_flags(self) -> list[dict]:
        """Validate cached buttons and re-read _hasClicked without a heap scan."""
        if self._gift_pending_key is not None:
            self.gift_stats()
        g = self._h.get("gift")
        if not g or not self._gift_buttons:
            return self._gift_buttons
        off = g["clicked"]["offset"]
        native = self._member_handles()["native"]["offset"]
        ids = self._roster_ids()
        valid = []
        for b in self._gift_buttons:
            try:
                if self.proc.read_u64(b["object"]) != self._gift_vtable:
                    continue
                if not self.proc.read_u64(b["object"] + native):
                    continue
                sid = self._user_id(self.proc.read_u64(b["object"] + g["target"]["offset"]))
                if sid != b["steam_id"] or sid not in ids:
                    continue
                b["clicked"] = bool(self.proc.read(b["object"] + off, 1)[0])
                b["name"] = self._teammate_names.get(sid, f"队友 {sid}")
                valid.append(b)
            except OSError:
                continue
        if len(valid) != len(self._gift_buttons):
            self._gift_scan_at = None
        self._gift_buttons = valid
        if self.gift_scan_complete():
            self._gift_sent.intersection_update(self._gift_button_key(b) for b in valid)
        self._refresh_gift_ready(valid)
        return valid

    @staticmethod
    def _gift_button_key(button):
        return button["steam_id"], button["type"], button["object"]

    def _gift_lobby_handles(self) -> dict:
        if "gift_lobby" not in self._h:
            h = self.mono.resolve([
                {"key": "controller", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "field": "_setChestActive"},
                {"key": "member", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "SetActiveBasedOnLobbyMemberValue", "field": "_lobbyMemberData"},
                *[{"key": key, "kind": "field", "assembly": "Heathen.Steamworks",
                   "namespace": "Heathen.SteamworksIntegration", "class": cls, "field": field}
                  for key, cls, field in (("data", "SteamLobbyMemberData", "_mData"),
                                          ("lobby", "LobbyMemberData", "lobby"),
                                          ("user", "LobbyMemberData", "user"))],
            ])
            if any(not v["member"] or v["offset"] < OBJ_HEADER for v in h.values()):
                return {}
            self._h["gift_lobby"] = h
        return self._h["gift_lobby"]

    def _refresh_gift_ready(self, buttons):
        # The main-thread guard remains authoritative. This prefilter prevents
        # empty slots from consuming the queue ahead of a genuinely ready chest.
        for button in buttons:
            button["ready"] = None
            button["reset_clicked"] = False
            button["gift_blocked"] = self._gift_button_key(button) in self._gift_sent
        if not buttons:
            return
        try:
            h = self._gift_lobby_handles()
            if not h:
                return
            native = self._member_handles()["native"]["offset"]
            requests = {}
            for button in buttons:
                try:
                    controller = self.proc.read_u64(button["object"] + h["controller"]["offset"])
                    if not controller or not self.proc.read_u64(controller + native):
                        continue
                    member = self.proc.read_u64(controller + h["member"]["offset"])
                    if not member or not self.proc.read_u64(member + native):
                        continue
                    data = member + h["data"]["offset"] - OBJ_HEADER
                    lobby = self.proc.read_u64(data + h["lobby"]["offset"])
                    sid = str(self.proc.read_u64(data + h["user"]["offset"]))
                    if lobby and sid == button["steam_id"]:
                        requests[button["object"]] = (lobby, sid, button["type"])
                except OSError:
                    continue
            keys = set(requests.values())
            if not keys:
                return
            now = time.monotonic()
            if (self._gift_ready_at is None or now - self._gift_ready_at >= 1.0
                    or not keys <= self._gift_ready_keys):
                if self._steam_chests is None:
                    self._steam_chests = SteamLobbyChests(self.proc)
                self._gift_ready_at = now
                self._gift_ready_keys = keys
                self._gift_ready_cache = self._steam_chests.read(keys)
            for button in buttons:
                button["ready"] = self._gift_ready_cache.get(requests.get(button["object"]))
                key = self._gift_button_key(button)
                if button["ready"] is False:
                    self._gift_sent.discard(key)
                button["gift_blocked"] = key in self._gift_sent
                # Hidden parents suppress the game's OnEnable -> Reset callback.
                # Only advertised readiness can release that old UI latch.
                button["reset_clicked"] = (button["ready"] is True
                                          and button["clicked"]
                                          and not button["gift_blocked"])
        except (OSError, RuntimeError, TimeoutError):
            # An unavailable getter falls back to the existing execution guard.
            self._gift_ready_cache.clear()

    def _class_vtable(self, klass: int) -> int:
        ctx = code = 0
        try:
            ctx = self.proc.alloc(0x40)
            code = self.proc.alloc(0x200)
            self.proc.write(ctx, bytes(0x40))
            asm = "\n".join([
                "sub rsp, 0x28",
                f"mov rcx, 0x{self.mono.domain:x}",
                f"mov rax, 0x{self.mono.addr('mono_thread_attach'):x}",
                "call rax",
                f"mov rcx, 0x{self.mono.domain:x}",
                f"mov rdx, 0x{klass:x}",
                f"mov rax, 0x{self.mono.addr('mono_class_vtable'):x}",
                "call rax",
                f"mov rcx, 0x{ctx:x}",
                "mov [rcx], rax",
                "add rsp, 0x28",
                "xor eax, eax",
                "ret",
            ])
            self.proc.write(code, bytes(
                keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64).asm(asm)[0]))
            self.proc.run_thread(code, 0)
            return self.proc.read_u64(ctx)
        except TimeoutError:
            self.proc.retain_until_complete((code, ctx))
            code = ctx = 0
            raise
        finally:
            for addr in (code, ctx):
                if addr:
                    try:
                        self.proc.free(addr)
                    except Exception:
                        pass

    def _gift_guard_handles(self) -> dict:
        """Cache the actual lobby-controlled chest object layout and getter."""
        if "gift_guard" not in self._h:
            # Hidden cats can suppress Start and leave activeSelf at its prefab
            # value. Refresh through the game's controller before checking it.
            h = self.mono.resolve([
                {"key": "set_active", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "field": "_setChestActive"},
                {"key": "game_object", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "SetActiveBasedOnLobbyMemberValue", "field": "_gameObject"},
                {"key": "active", "kind": "method", "assembly": "UnityEngine.CoreModule",
                 "namespace": "UnityEngine", "class": "GameObject",
                 "method": "get_activeSelf", "params": 0},
                {"key": "frozen", "kind": "field", "namespace": "BongoCat.Multiplayer",
                 "class": "SetActiveBasedOnLobbyMemberValue", "field": "_frozen"},
                {"key": "reset", "kind": "method", "namespace": "BongoCat.Multiplayer",
                 "class": "OpenChestForMember", "method": "Reset", "params": 0},
                {"key": "refresh", "kind": "method", "namespace": "BongoCat.Multiplayer",
                 "class": "SetActiveBasedOnLobbyMemberValue",
                 "method": "UpdateActiveState", "params": 0},
            ])
            if (any(not h[key]["member"] for key in
                    ("set_active", "game_object", "active", "frozen", "reset", "refresh"))
                    or any(h[key]["offset"] < OBJ_HEADER
                           for key in ("set_active", "game_object", "frozen"))):
                return {}
            self._h["gift_guard"] = h
        return self._h["gift_guard"]

    def install_gift(self) -> bool:
        """Chain a main-thread gift stub with a live chest-availability guard."""
        if self._gift_installed:
            return True
        self._reset_failed_install(gift=True)
        self._reset_failed_install()
        g = self._h.get("gift")
        if not g or not g["click"]["member"]:
            return False
        guard = self._gift_guard_handles()
        if not guard:
            return False
        native = self._member_handles()["native"]["offset"]
        slot = self._delegate_entry_slot()
        if not slot:
            return False
        current = self.proc.read_u64(slot)
        if not current:
            return False
        self._gift_forward = self._chain_forward(slot, current)
        invoke = self.mono.addr("mono_runtime_invoke")
        key = self._pool_key(
            "gift", self._gift_forward, invoke, native,
            guard["set_active"]["offset"], guard["game_object"]["offset"],
            guard["active"]["member"], guard["frozen"]["offset"], guard["reset"]["member"],
            guard["refresh"]["member"], g["clicked"]["offset"])
        reused = self._reuse_trampoline(key, slot, gift=True)
        if reused is not None:
            return reused

        try:
            self._gift_marker = self.proc.alloc(G_SIZE)
            self._gift_stub = self.proc.alloc(0x400)
            self.proc.write(self._gift_marker, bytes(G_SIZE))
            asm = "\n".join([
                "push rbx", "push r12", "push r13", "sub rsp, 0x30",
                f"mov rbx, 0x{self._gift_marker:x}",
                f"lock inc qword ptr [rbx + 0x{G_ACTIVE:x}]",
                "mov r12, rcx",
                "mov r13, rdx",
                "cmp qword ptr [rbx], 1",
                "jne gforward",
                "mov qword ptr [rbx], 0",
                # Read OnClicked's _setChestActive._gameObject at execution
                # time, not the component's own GameObject or an arm-time copy.
                "mov rdx, [rbx + 0x18]",
                "test rdx, rdx",
                "je gdone",
                f"cmp qword ptr [rdx + 0x{native:x}], 0",
                "je gdone",
                f"mov rdx, [rdx + 0x{guard['set_active']['offset']:x}]",
                "test rdx, rdx",
                "je gdone",
                f"cmp qword ptr [rdx + 0x{native:x}], 0",
                "je gdone",
                f"cmp byte ptr [rdx + 0x{guard['frozen']['offset']:x}], 0",
                "jne gdone",
                f"mov rax, [rdx + 0x{guard['game_object']['offset']:x}]",
                "test rax, rax",
                "je gdone",
                f"cmp qword ptr [rax + 0x{native:x}], 0",
                "je gdone",
                f"mov rcx, 0x{guard['refresh']['member']:x}",
                "xor r8d, r8d",
                "lea r9, [rbx + 0x20]",
                f"mov rax, 0x{invoke:x}",
                "call rax",
                "cmp qword ptr [rbx + 0x20], 0",
                "jne gdone",
                # SetActive can run callbacks. Re-read the live objects after
                # synchronization, and keep frozen slots protected throughout.
                "mov rdx, [rbx + 0x18]",
                "test rdx, rdx",
                "je gdone",
                f"cmp qword ptr [rdx + 0x{native:x}], 0",
                "je gdone",
                f"mov rdx, [rdx + 0x{guard['set_active']['offset']:x}]",
                "test rdx, rdx",
                "je gdone",
                f"cmp qword ptr [rdx + 0x{native:x}], 0",
                "je gdone",
                f"cmp byte ptr [rdx + 0x{guard['frozen']['offset']:x}], 0",
                "jne gdone",
                f"mov rdx, [rdx + 0x{guard['game_object']['offset']:x}]",
                "test rdx, rdx",
                "je gdone",
                f"cmp qword ptr [rdx + 0x{native:x}], 0",
                "je gdone",
                f"mov rcx, 0x{guard['active']['member']:x}",
                "xor r8d, r8d",
                "lea r9, [rbx + 0x20]",
                f"mov rax, 0x{invoke:x}",
                "call rax",
                "cmp qword ptr [rbx + 0x20], 0",
                "jne gdone",
                "test rax, rax",
                "je gdone",
                # mono_runtime_invoke returns a boxed bool, not a raw bool.
                f"cmp byte ptr [rax + 0x{OBJ_HEADER:x}], 0",
                "je gdone",
                f"mov qword ptr [rbx + 0x{G_READY:x}], 1",
                f"cmp qword ptr [rbx + 0x{G_RESET:x}], 1",
                "jne gclick",
                f"mov rcx, 0x{guard['reset']['member']:x}",
                "mov rdx, [rbx + 0x18]",
                "xor r8d, r8d",
                "lea r9, [rbx + 0x20]",
                f"mov rax, 0x{invoke:x}",
                "call rax",
                "cmp qword ptr [rbx + 0x20], 0",
                "jne gdone",
                "gclick:",
                "mov rcx, [rbx + 0x10]",
                "mov rdx, [rbx + 0x18]",
                "xor r8d, r8d",
                "lea r9, [rbx + 0x20]",
                f"mov qword ptr [rbx + 0x{G_INVOKED:x}], 1",
                f"mov rax, 0x{invoke:x}",
                "call rax",
                "mov [rbx + 0x28], rax",
                "mov rdx, [rbx + 0x18]",
                f"cmp byte ptr [rdx + 0x{g['clicked']['offset']:x}], 0",
                "je gdone",
                f"mov qword ptr [rbx + 0x{G_ACCEPTED:x}], 1",
                "gdone:",
                "mov qword ptr [rbx + 0x8], 1",
                "gforward:",
                "mov rcx, r12",
                "mov rdx, r13",
                f"mov rax, 0x{self._gift_forward:x}",
                "call rax",
                f"lock dec qword ptr [rbx + 0x{G_ACTIVE:x}]",
                "add rsp, 0x30",
                "pop r13", "pop r12", "pop rbx", "ret",
            ])
            self.proc.write(self._gift_stub, bytes(
                keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64).asm(asm)[0]))
            self._published.update((self._gift_stub, self._gift_marker))
            self._trampoline_pool[key] = (self._gift_marker, self._gift_stub)
            self.proc.write(slot, struct.pack("<Q", self._gift_stub))
            self._gift_installed = True
            return True
        except Exception:
            self._reset_failed_install(gift=True)
            raise

    def arm_gift(self, button_object: int, steam_id: str | None = None) -> bool:
        """Queue a gift only while its recipient still matches the current roster."""
        g = self._h.get("gift")
        cached = next((b for b in self._gift_buttons if b["object"] == button_object), None)
        expected = str(steam_id) if steam_id is not None else (cached or {}).get("steam_id")
        if not g or not expected:
            return False
        if not self._gift_installed and not self.install_gift():
            return False
        if self.proc.read_u64(self._gift_marker + G_ACTIVE):
            return False
        self.gift_stats()
        key = self._gift_button_key(cached) if cached else None
        if key in self._gift_sent:
            return False
        reset_clicked = bool(cached and cached.get("ready") is True
                             and cached.get("reset_clicked") is True)
        try:
            if self.proc.read_u64(button_object) != self._gift_vtable:
                self._gift_scan_at = None
                return False
            native = self._member_handles()["native"]["offset"]
            if not self.proc.read_u64(button_object + native):
                self._gift_scan_at = None
                return False
            target = self.proc.read_u64(button_object + g["target"]["offset"])
            if self._user_id(target) != expected or expected not in self._roster_ids():
                self._gift_scan_at = None
                return False
            if (self.proc.read(button_object + g["clicked"]["offset"], 1)[0]
                    and not reset_clicked):
                return False
        except OSError:
            self._gift_scan_at = None
            return False
        self.proc.write(self._gift_marker + G_DONE,
                        struct.pack("<7Q", 0, g["click"]["member"], button_object, 0, 0, 0, 0))
        self.proc.write(self._gift_marker + G_RESET, struct.pack("<2Q", int(reset_clicked), 0))
        self._gift_pending_key = key
        self.proc.write(self._gift_marker + G_ARMED, struct.pack("<Q", 1))
        return True

    def gift_stats(self) -> dict:
        """Local request status; done/invoked do not acknowledge remote receipt."""
        if not self._gift_marker:
            return {}
        raw = self.proc.read(self._gift_marker, G_SIZE)
        armed, done, method, inst, exc, res, invoked, ready = struct.unpack_from("<8Q", raw, 0)
        accepted = struct.unpack_from("<Q", raw, G_ACCEPTED)[0]
        if (invoked and (accepted or exc) and self._gift_pending_key
                and self._gift_pending_key[2] == inst):
            self._gift_sent.add(self._gift_pending_key)
            self._gift_pending_key = None
        return {"armed": armed, "done": done, "method": method,
                "instance": inst, "exception": exc, "result": res,
                "invoked": invoked, "ready": ready, "accepted": accepted}


def _heap_regions(proc):
    """Committed private RW regions - where the Mono GC heap lives."""
    import ctypes
    import ctypes.wintypes as wt

    MEM_COMMIT, TYPE_PRIVATE = 0x1000, 0x20000

    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                    ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]

    k32 = proc.k32
    out, addr, guard = [], 0, 0
    while addr < 0x7FFFFFFFFFFF and guard < 200_000:
        guard += 1
        mbi = MBI()
        if not k32.VirtualQueryEx(ctypes.c_void_p(proc.handle), ctypes.c_void_p(addr),
                                  ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        if not mbi.RegionSize:
            break
        if (mbi.State == MEM_COMMIT and mbi.Type == TYPE_PRIVATE
                and mbi.Protect == PAGE_READWRITE):
            for offset in range(0, mbi.RegionSize, 8 << 20):
                out.append((mbi.BaseAddress + offset, min(8 << 20, mbi.RegionSize - offset)))
        addr = (mbi.BaseAddress or 0) + mbi.RegionSize
    return out
