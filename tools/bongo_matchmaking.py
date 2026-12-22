"""Global room search bridge and visit-aware random selection.
By Lvv
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import random
import struct
import sys


MAX_ROOMS = 250
VISIT_COOLDOWN = 600.0
FAILURE_COOLDOWN = 120.0
POOL_TTL = 60.0
HISTORY_LIMIT = 4096


class RoomPicker:
    def __init__(self, rng=None):
        self.rng = rng or random.SystemRandom()
        self.visited = OrderedDict()
        self.failed = {}
        self.pool = []
        self.updated_at = -float("inf")
        self.total = 0
        self.skipped = 0

    def update(self, rooms, now):
        self.pool = list(dict.fromkeys(
            room for room in rooms if type(room) is int and 0 < room < 1 << 64))
        self.rng.shuffle(self.pool)
        self.total = len(self.pool)
        self.updated_at = now
        self.failed = {room: until for room, until in self.failed.items() if until > now}
        self.skipped = sum(self._blocked(room, now) for room in self.pool)

    def _blocked(self, room, now):
        return (self.failed.get(room, -float("inf")) > now
                or now - self.visited.get(room, -float("inf")) < VISIT_COOLDOWN)

    def choose(self, now):
        if now - self.updated_at >= POOL_TTL:
            self.pool.clear()
        eligible = [room for room in self.pool if not self._blocked(room, now)]
        if not eligible:
            return 0
        fresh = [room for room in eligible if room not in self.visited]
        # New rooms take priority even after an old visit's cooldown expires.
        room = fresh[0] if fresh else min(eligible, key=self.visited.__getitem__)
        self.pool.remove(room)
        return room

    def entered(self, room, now):
        if room:
            self.visited.pop(room, None)
            self.visited[room] = now
            self.failed.pop(room, None)
            if len(self.visited) > HISTORY_LIMIT:
                self.visited.popitem(last=False)

    def rejected(self, room, now):
        if room:
            self.failed[room] = now + FAILURE_COOLDOWN
            if room in self.pool:
                self.pool.remove(room)

    def clear_pool(self):
        self.pool.clear()
        self.updated_at = -float("inf")


class ManagedMatchmaking:
    """Load a pinned managed receiver; Steam callbacks remain owned by the game."""

    ASSEMBLY = "BongoMatchmaking"
    NAMESPACE = "BongoHelper"
    CLASS = "RandomMatchmakingV1"
    FIELDS = ("Instance", "State", "Results", "Error", "Target")
    STATIC_FIELDS = frozenset(("Instance", "Results", "Error"))
    METHODS = ("Begin", "Join", "Cancel")

    def __init__(self, proc, mono):
        self.proc = proc
        self.mono = mono
        self.handles = None

    @classmethod
    def assembly_path(cls):
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        return root / "managed" / f"{cls.ASSEMBLY}.dll"

    def load(self):
        if self.handles is not None:
            return
        from bongo_core import ShellcodeBuilder

        path = self.assembly_path()
        if not path.is_file():
            raise RuntimeError("global matchmaking module is missing")
        texts = [str(path.resolve()), self.NAMESPACE, self.CLASS, "Initialize"]
        strings = bytearray()
        offsets = []
        for text in texts:
            offsets.append(len(strings))
            strings.extend(text.encode("utf-8") + b"\0")
        pages = []
        try:
            context = self.proc.alloc(64)
            pages.append(context)
            self.proc.write(context, bytes(64))
            blob = self.proc.alloc(len(strings))
            pages.append(blob)
            self.proc.write(blob, strings)
            builder = ShellcodeBuilder()
            builder.call(self.mono.addr("mono_domain_assembly_open"),
                         self.mono.domain, blob + offsets[0])
            builder.store_rax(0)
            builder.add("test rax, rax")
            builder.add("je done")
            builder.add("mov rcx, rax")
            builder.call(self.mono.addr("mono_assembly_get_image"))
            builder.add("test rax, rax")
            builder.add("je done")
            builder.add("mov rcx, rax")
            builder.mov_imm("rdx", blob + offsets[1])
            builder.mov_imm("r8", blob + offsets[2])
            builder.call(self.mono.addr("mono_class_from_name"))
            builder.add("test rax, rax")
            builder.add("je done")
            builder.add("mov rcx, rax")
            builder.mov_imm("rdx", blob + offsets[3])
            builder.mov_imm("r8", 0)
            builder.call(self.mono.addr("mono_class_get_method_from_name"))
            builder.store_rax(8)
            builder.add("test rax, rax")
            builder.add("je done")
            builder.add("mov rcx, rax")
            builder.add("xor edx, edx")
            builder.add("xor r8d, r8d")
            builder.add("lea r9, [rbx + 16]")
            builder.call(self.mono.addr("mono_runtime_invoke"))
            builder.add("done:")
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
            assembly, initialize, exception = struct.unpack("<3Q", self.proc.read(context, 24))
            if not assembly or not initialize or exception:
                raise RuntimeError("could not initialize global matchmaking module")
        finally:
            for address in reversed(pages):
                try:
                    self.proc.free(address)
                except Exception:
                    pass

        queries = []
        for name in self.FIELDS:
            queries.append({"key": name, "kind": "field", "assembly": self.ASSEMBLY,
                            "namespace": self.NAMESPACE, "class": self.CLASS,
                            "field": name, "static": name in self.STATIC_FIELDS})
        for name in self.METHODS:
            queries.append({"key": name, "kind": "method", "assembly": self.ASSEMBLY,
                            "namespace": self.NAMESPACE, "class": self.CLASS,
                            "method": name, "params": 0})
        handles = self.mono.resolve(queries)
        if (any(not h["member"] for h in handles.values())
                or not handles["Instance"]["static_data"]):
            raise RuntimeError("global matchmaking handles are unavailable")
        self.handles = handles
        if not self.instance():
            self.handles = None
            raise RuntimeError("global matchmaking receiver is unavailable")

    def instance(self):
        h = self.handles["Instance"]
        return self.proc.read_u64(h["static_data"] + h["offset"])

    def request(self, action, target=0):
        self.load()
        instance = self.instance()
        if action == "Join":
            if type(target) is not int or not 0 < target < 1 << 64:
                raise ValueError("invalid target lobby")
            self.proc.write(instance + self.handles["Target"]["offset"],
                            struct.pack("<Q", target))
        return self.handles[action]["member"], instance

    def cancel(self):
        if self.handles is None:
            return
        from bongo_core import ShellcodeBuilder

        pages = []
        try:
            context = self.proc.alloc(32)
            pages.append(context)
            self.proc.write(context, bytes(32))
            builder = ShellcodeBuilder()
            builder.call(self.mono.addr("mono_runtime_invoke"),
                         self.handles["Cancel"]["member"], self.instance(), 0, context)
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
                raise RuntimeError("could not cancel global room search")
        finally:
            for address in reversed(pages):
                try:
                    self.proc.free(address)
                except Exception:
                    pass

    def _static_slot(self, name):
        h = self.handles[name]
        return h["static_data"] + h["offset"]

    def result(self):
        self.load()
        instance = self.instance()
        state = instance + self.handles["State"]["offset"]
        value = struct.unpack("<i", self.proc.read(state, 4))[0]
        if value in (0, 1):
            return None
        if value == 3:
            pointer = self.proc.read_u64(self._static_slot("Error"))
            error = ""
            if pointer:
                length = struct.unpack("<i", self.proc.read(pointer + 16, 4))[0]
                if 0 <= length <= 4096:
                    error = self.proc.read(pointer + 20, length * 2).decode("utf-16-le", "replace")
            raise RuntimeError(error or "Steam global room search failed")
        if value != 2:
            raise RuntimeError("invalid global room search state")
        pointer_slot = self._static_slot("Results")
        array = self.proc.read_u64(pointer_slot)
        if not array:
            raise RuntimeError("global room results are unavailable")
        count = self.proc.read_u64(array + 0x18)
        if count > MAX_ROOMS:
            raise RuntimeError("invalid global room result count")
        raw = self.proc.read(array + 0x20, count * 8) if count else b""
        if (struct.unpack("<i", self.proc.read(state, 4))[0] != 2
                or self.proc.read_u64(pointer_slot) != array):
            raise RuntimeError("global room results changed during read")
        return list(struct.unpack(f"<{count}Q", raw))
