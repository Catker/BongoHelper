import ctypes
import re
import struct
import subprocess
import unittest
from unittest.mock import Mock, patch

import bongo_engine as E
from bongo_tokens import TokenTracker

GAME_ENTRY = 0x7FF700001000
SLOT = 0x1000


class FakeProc:
    def __init__(self):
        self.mem = {SLOT: bytearray(struct.pack("<Q", GAME_ENTRY))}
        self.next = 0x20000000
        self.events = []
        self.closed = False
        self.running = True
        self.retained = set()

    def identity(self):
        return id(self.mem)

    def retain_until_complete(self, pages):
        self.retained.update(pages)

    def alloc(self, size):
        addr = self.next
        self.next += max(0x1000, (size + 0xFFF) & ~0xFFF)
        self.mem[addr] = bytearray(size)
        self.events.append(("alloc", addr))
        return addr

    def free(self, addr):
        self.events.append(("free", addr))
        del self.mem[addr]

    def _block(self, addr, size):
        for base, data in self.mem.items():
            if base <= addr and addr + size <= base + len(data):
                return data, addr - base
        raise OSError(f"invalid fake address {addr:#x}")

    def read(self, addr, size):
        data, off = self._block(addr, size)
        return bytes(data[off:off + size])

    def read_u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def write(self, addr, data):
        self.events.append(("write", addr))
        block, off = self._block(addr, len(data))
        block[off:off + len(data)] = data

    def close(self):
        self.closed = True

    def is_running(self):
        return self.running and not self.closed


class FakeMono:
    domain = 0x123000

    def __init__(self):
        self.queries = []

    def addr(self, name):
        return {"mono_runtime_invoke": 0xDEAD0000,
                "mono_thread_attach": 0xDEAD1000,
                "mono_class_vtable": 0xDEAD2000}[name]

    def resolve(self, queries):
        self.queries.append(queries)
        offsets = {"set_active": 40, "game_object": 24, "native": 16, "frozen": 48}
        methods = {"reset": 0xAC7200, "refresh": 0xAC7300}
        return {q["key"]: {"member": methods.get(q["key"], 0xAC7100)
                           if q["kind"] == "method" else 1,
                           "offset": offsets.get(q["key"], 0),
                           "static_data": 0xA000} for q in queries}


def bridge():
    b = E.Bridge()
    b.proc = FakeProc()
    b.mono = FakeMono()
    b._delegate_entry_slot = lambda: SLOT
    b._h["gift"] = {"click": {"member": 0xABC}, "clicked": {"offset": 8}}
    return b


def cooldown_bridge():
    b = bridge()
    statics = b.proc.alloc(16)
    shops = [b.proc.alloc(40), b.proc.alloc(40)]
    b.proc.write(statics, struct.pack("<QQ", *shops))
    b._h["core"] = {
        "shop": {"static_data": statics, "offset": 0},
        "shop_emote": {"static_data": statics, "offset": 8},
        "_stockRefreshTime": {"offset": 24},
        "stock": {"offset": 28},
        "opening": {"offset": 32},
    }
    for inst in shops:
        b.proc.write(inst + 24, struct.pack("<iiB", 900, 30, 0))
    snapshots = [{"name": name, "instance": inst, "refresh": 900,
                  "stock": 30, "opening": False}
                 for name, inst in zip(("normal", "emote"), shops)]
    b.shops = lambda: [dict(s) for s in snapshots]
    return b, snapshots, statics


def lobby_bridge():
    b = bridge()
    current = b.proc.alloc(8)
    join, leave = b.proc.alloc(80), b.proc.alloc(64)
    b.proc.write(current, struct.pack("<Q", 123))
    for obj, vtable in ((join, 0xA100), (leave, 0xA200)):
        b.proc.write(obj, struct.pack("<Q8xQ", vtable, 0xF00))
    b._h["hunt_lobby"] = {
        "current": {"static_data": current, "offset": 0},
        "id": {"offset": E.OBJ_HEADER}, "native": {"offset": 16},
        "code": {"offset": 24},
        "join": {"member": 0xB100}, "reset": {"member": 0xB200},
        "leave": {"member": 0xB300},
        "join_vtable": 0xA100, "leave_vtable": 0xA200,
        "button_vtable": 0xA300, "game_object_vtable": 0xA400,
        "input_field_vtable": 0xA500,
    }
    for offset, key, vtable in ((32, "join_button", 0xA300), (40, "code_button", 0xA400),
                                (48, "random_button", 0xA400), (56, "create_button", 0xA300),
                                (64, "input", 0xA500)):
        ref = b.proc.alloc(24)
        b.proc.write(ref, struct.pack("<Q8xQ", vtable, 0xF00))
        b.proc.write(join + offset, struct.pack("<Q", ref))
        b._h["hunt_lobby"][key] = {"offset": offset}
    return b, current, join, leave


def inventory_bridge():
    b = bridge()
    slot, index = b.proc.alloc(8), b.proc.alloc(80)
    entries = b.proc.alloc(0x20 + 4 * 24)
    b.proc.write(slot, struct.pack("<Q", index))
    b.proc.write(index + 24, struct.pack("<Q", entries))
    b.proc.write(index + 64, struct.pack("<i", 4))
    b.proc.write(index + 76, struct.pack("<i", 3))
    b.proc.write(entries + 0x18, struct.pack("<Q", 4))

    def fields(**offsets):
        return {key: {"member": 1, "offset": value} for key, value in offsets.items()}

    b._h["inventory"] = fields(detail=16, last=48, definition=24, quantity=28)
    b._h["inventory"]["index"] = {"member": 1, "offset": 0, "static_data": slot}
    b._h["inventory_dictionary"] = fields(entries=24, count=64, version=76)
    b._h["inventory_entry"] = fields(hashCode=16, key=24, value=32)
    b._h["inventory_list"] = fields(items=16, size=24, version=28)
    status_slot, status = b.proc.alloc(8), b.proc.alloc(18)
    b.proc.write(status_slot, struct.pack("<Q", status))
    b.proc.write(status + 16, b"\x00\x01")
    b._h["inventory_status"] = fields(fetching=16, initialized=17)
    b._h["inventory_status"]["instance"] = {
        "member": 1, "offset": 0, "static_data": status_slot}
    lists = []
    for i, (item, quantities) in enumerate(((98, (2, 3)), (90, (65535, 3)))):
        details = b.proc.alloc(32)
        array = b.proc.alloc(0x20 + 40 * len(quantities))
        b.proc.write(details + 16, struct.pack("<Qii", array, len(quantities), 1))
        b.proc.write(array + 0x18, struct.pack("<Q", len(quantities)))
        for n, quantity in enumerate(quantities):
            b.proc.write(array + 0x20 + n * 40 + 8, struct.pack("<iH", item, quantity))
        b.proc.write(entries + 0x20 + i * 24, struct.pack("<iii4xQ", item, -1, item, details))
        lists.append(details)
    b.proc.write(entries + 0x20 + 2 * 24, struct.pack("<iii4xQ", -1, -1, 98, 0))
    b.proc.write(entries + 0x20 + 3 * 24, struct.pack("<iii4xQ", 97, -1, 97, 0))
    return b, index, entries, lists


def run_gift_asm(source, proc, invoke, original=GAME_ENTRY):
    """Interpret generated guard control flow with fake memory and Mono calls."""
    lines = source.splitlines()
    labels = {line[:-1]: i for i, line in enumerate(lines) if line.endswith(":")}
    regs = {"rcx": 0xCA7, "rdx": 0xA26, "rsp": 0x800008,
            "rbx": 0xB, "r12": 0x12, "r13": 0x13}
    initial, stack, forwarded, calls = dict(regs), [], [], []
    equal = False

    def memory(operand):
        match = re.search(r"\[(\w+)(?: \+ (0x[0-9a-f]+|\d+))?\]", operand)
        return regs[match[1]] + int(match[2] or "0", 0)

    def value(operand):
        if "[" in operand:
            size = 1 if operand.startswith("byte ptr") else 8
            return int.from_bytes(proc.read(memory(operand), size), "little")
        return regs[operand] if operand in regs else int(operand, 0)

    def store(operand, result):
        if "[" in operand:
            proc.write(memory(operand), struct.pack("<Q", result))
        else:
            regs[operand] = result

    pc = 0
    while pc < len(lines):
        line = lines[pc]
        pc += 1
        if line.endswith(":"):
            continue
        op, _, args = line.partition(" ")
        args = args.split(", ")
        if op == "push":
            stack.append(regs[args[0]])
            regs["rsp"] -= 8
        elif op == "pop":
            regs[args[0]] = stack.pop()
            regs["rsp"] += 8
        elif op in ("sub", "add"):
            regs[args[0]] += (-1 if op == "sub" else 1) * value(args[1])
        elif op == "mov":
            store(args[0], value(args[1]))
        elif op == "lock":
            action, _, operand = args[0].partition(" ")
            store(operand, value(operand) + (1 if action == "inc" else -1))
        elif op == "inc":
            store(args[0], value(args[0]) + 1)
        elif op == "lea":
            regs[args[0]] = memory(args[1])
        elif op == "xor":
            regs[{"r8d": "r8", "eax": "rax"}.get(args[0], args[0])] = 0
        elif op in ("test", "cmp"):
            left, right = map(value, args)
            equal = (left & right) == 0 if op == "test" else left == right
        elif op in ("je", "jne"):
            if equal == (op == "je"):
                pc = labels[args[0]]
        elif op == "call":
            if regs["rsp"] % 16:
                raise AssertionError("unaligned Windows x64 call stack")
            target = regs[args[0]]
            calls.append(target)
            if target == original:
                forwarded.append((regs["rcx"], regs["rdx"]))
            else:
                invoke(regs)
            # Both calls may freely destroy Windows x64 volatile registers.
            for reg in ("rcx", "rdx", "r8", "r9"):
                regs[reg] = 0xBAD
        elif op == "ret":
            break
        else:
            raise AssertionError(f"unsupported generated instruction: {line}")
    for reg in ("rbx", "r12", "r13", "rsp"):
        if regs[reg] != initial[reg]:
            raise AssertionError(f"{reg} was not restored")
    return forwarded, calls


class LobbyTests(unittest.TestCase):
    def loading_bridge(self):
        b, current, _, _ = lobby_bridge()
        statics, manager = b.proc.alloc(8), b.proc.alloc(40)
        b.proc.write(statics, struct.pack("<Q", manager))
        b.proc.write(manager + 16, struct.pack("<Q", 0xF00))
        b._member_handles = lambda: {"native": {"offset": 16}}
        b._h["lobby_loading"] = {
            "instance": {"member": 1, "static_data": statics, "offset": 0},
            "done": {"member": 1, "offset": 24},
        }
        return b, current, statics, manager

    def test_lobby_loading_waits_for_the_game_spawn_flag_without_submitting_actions(self):
        b, _, _, manager = self.loading_bridge()
        b.proc.events.clear()
        self.assertFalse(b.lobby_loaded(123))
        self.assertEqual(b.proc.events, [])
        b.proc.write(manager + 24, b"\1")
        b.proc.events.clear()
        self.assertTrue(b.lobby_loaded(123))
        self.assertFalse(b.lobby_loaded(456))
        self.assertFalse(b.lobby_loaded(0))
        self.assertEqual(b.proc.events, [])

    def test_lobby_loading_rejects_missing_destroyed_and_changed_room_state(self):
        for reason in ("missing", "destroyed", "changed"):
            with self.subTest(reason=reason):
                b, current, statics, manager = self.loading_bridge()
                b.proc.write(manager + 24, b"\1")
                if reason == "missing":
                    b.proc.write(statics, bytes(8))
                elif reason == "destroyed":
                    b.proc.write(manager + 16, bytes(8))
                read = b.proc.read

                def change(addr, size):
                    value = read(addr, size)
                    if reason == "changed" and addr == manager + 24:
                        b.proc.write(current, struct.pack("<Q", 456))
                    return value

                with patch.object(b.proc, "read", side_effect=change):
                    self.assertFalse(b.lobby_loaded(123))

    def test_lobby_loading_resolves_and_caches_actual_spawn_layout(self):
        b, _, statics, manager = self.loading_bridge()
        b.proc.write(manager + 24, b"\1")
        fields = b._h.pop("lobby_loading")
        with patch.object(b.mono, "resolve", return_value=fields) as resolve:
            self.assertTrue(b.lobby_loaded(123))
            self.assertTrue(b.lobby_loaded(123))
        resolve.assert_called_once()
        self.assertEqual({q["field"] for q in resolve.call_args.args[0]},
                         {"Instance", "InitialSpawnDone"})
        self.assertEqual(fields["instance"]["static_data"], statics)

    def test_missing_spawn_layout_cannot_be_reported_as_loaded(self):
        b, _, _, _ = self.loading_bridge()
        fields = b._h.pop("lobby_loading")
        fields["done"]["member"] = 0
        with patch.object(b.mono, "resolve", return_value=fields), \
                self.assertRaisesRegex(RuntimeError, "加载状态"):
            b.lobby_loaded(123)
        self.assertNotIn("lobby_loading", b._h)

    def test_lobby_id_reads_inline_value_and_zero_without_dereferencing_it(self):
        b, current, _, _ = lobby_bridge()
        self.assertEqual(b.lobby_id(), 123)
        b.proc.write(current, bytes(8))
        self.assertEqual(b.lobby_id(), 0)

    def test_discovery_is_incremental_and_reuses_live_inactive_components(self):
        b, _, join, leave = lobby_bridge()
        with patch.object(E, "_heap_regions", return_value=[(join, 64), (leave, 64)]) as heap, \
                patch.object(E, "GIFT_SCAN_BYTES", 64):
            self.assertFalse(b.prepare_lobby())
            self.assertTrue(b.prepare_lobby())
            self.assertTrue(b.prepare_lobby())
        heap.assert_called_once()
        self.assertEqual(b._lobby_objects, {"join": join, "leave": leave})

    def test_destroyed_component_is_removed_before_reuse(self):
        b, _, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b.proc.write(join + 16, bytes(8))
        with patch.object(E, "_heap_regions", return_value=[(join, 64), (leave, 64)]):
            self.assertFalse(b.prepare_lobby())
        self.assertNotIn("join", b._lobby_objects)

    def test_stale_header_before_real_ui_is_skipped_during_discovery(self):
        b, _, join, leave = lobby_bridge()
        stale = b.proc.alloc(80)
        b.proc.write(stale, struct.pack("<Q8xQ", 0xA100, 0xF00))
        with patch.object(E, "_heap_regions", return_value=[
                (stale, 80), (join, 80), (leave, 64)]):
            self.assertTrue(b.prepare_lobby())
        self.assertEqual(b._lobby_objects, {"join": join, "leave": leave})

    def test_each_ui_reference_must_be_live_and_have_the_expected_type(self):
        for key in ("join_button", "code_button", "random_button", "create_button", "input"):
            for failure in ("null", "unreadable", "wrong_type", "destroyed"):
                with self.subTest(key=key, failure=failure):
                    b, _, join, leave = lobby_bridge()
                    field = join + b._h["hunt_lobby"][key]["offset"]
                    ref = b.proc.read_u64(field)
                    if failure in ("null", "unreadable"):
                        b.proc.write(field, struct.pack("<Q", 0 if failure == "null" else 0xBAD000))
                    elif failure == "wrong_type":
                        b.proc.write(ref, struct.pack("<Q", 0xBAD000))
                    else:
                        b.proc.write(ref + 16, bytes(8))
                    b._lobby_objects = {"join": join, "leave": leave}
                    with patch.object(E, "_heap_regions", return_value=[(join, 80), (leave, 64)]):
                        self.assertFalse(b.prepare_lobby())
                    self.assertNotIn("join", b._lobby_objects)

    def test_cached_ui_is_replaced_when_a_referenced_button_is_destroyed(self):
        b, _, join, leave = lobby_bridge()
        replacement = b.proc.alloc(80)
        b.proc.write(replacement, b.proc.read(join, 80))
        new_button = b.proc.alloc(24)
        b.proc.write(new_button, struct.pack("<Q8xQ", 0xA300, 0xF00))
        b.proc.write(replacement + 32, struct.pack("<Q", new_button))
        old_button = b.proc.read_u64(join + 32)
        b.proc.write(old_button + 16, bytes(8))
        b._lobby_objects = {"join": join, "leave": leave}
        b.install()
        with patch.object(E, "_heap_regions", return_value=[(join, 80), (replacement, 80)]):
            self.assertTrue(b.arm_lobby("reset"))
        self.assertEqual(b.stats()["instance"], replacement)

    def test_unaligned_native_pointer_is_not_a_live_component(self):
        b, _, join, leave = lobby_bridge()
        b.proc.write(join + 16, struct.pack("<Q", 1))
        with patch.object(E, "_heap_regions", return_value=[(join, 80), (leave, 64)]):
            self.assertFalse(b.prepare_lobby())
        self.assertNotIn("join", b._lobby_objects)

    def test_lobby_invalidation_discards_objects_and_partial_scan(self):
        b, _, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b._lobby_scan = object()
        b.invalidate_lobby()
        self.assertEqual(b._lobby_objects, {})
        self.assertIsNone(b._lobby_scan)

    def test_all_actions_use_the_shared_main_thread_dispatcher(self):
        b, current, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b.proc.write(current, bytes(8))
        b._matchmaking = Mock()
        b._matchmaking.request.side_effect = lambda action, target: (
            0xB400 if action == "Begin" else 0xB500, join)
        b.install()
        for action, obj, method in (("leave", leave, 0xB300), ("reset", join, 0xB200),
                                    ("search", join, 0xB400), ("join", join, 0xB500)):
            with self.subTest(action=action):
                self.assertTrue(b.arm_lobby(action, lobby=456))
                self.assertEqual((b.stats()["instance"], b.stats()["method"]), (obj, method))
                self.assertFalse(b.arm_lobby("join", lobby=789),
                                 "must not overwrite a queued action or its target")
                b.cancel_open()
        with self.assertRaises(ValueError):
            b.arm_lobby("create")

    def test_selected_join_requires_a_target_and_leaving_the_current_room(self):
        b, current, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b.install()
        with self.assertRaises(ValueError):
            b.arm_lobby("join")
        with self.assertRaisesRegex(RuntimeError, "离开当前房间"):
            b.arm_lobby("join", lobby=456)
        self.assertEqual(b.stats()["armed"], 0)
        self.assertTrue(b.arm_lobby("reset"))

    def test_active_main_thread_call_blocks_a_new_lobby_action(self):
        b, _, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b.install()
        b.proc.write(b._marker + E.M_ACTIVE, struct.pack("<Q", 1))
        self.assertFalse(b.arm_lobby("leave"))
        self.assertEqual(b.stats()["armed"], 0)

    def test_pending_dispatcher_does_not_rewrite_the_selected_room(self):
        b, current, _, _ = lobby_bridge()
        b.proc.write(current, bytes(8))
        b._matchmaking = Mock()
        b.install()
        b.proc.write(b._marker + E.M_ARMED, struct.pack("<Q", 1))
        self.assertFalse(b.arm_lobby("join", lobby=456))
        self.assertFalse(b.arm_lobby("search"))
        b._matchmaking.request.assert_not_called()

    def test_search_results_and_cancellation_use_the_managed_callback_receiver(self):
        b = bridge()
        with self.assertRaises(RuntimeError):
            b.lobby_search_result()
        b.cancel_lobby_search()
        b._matchmaking = Mock()
        b._matchmaking.result.return_value = [123, 456]
        self.assertEqual(b.lobby_search_result(), [123, 456])
        b.cancel_lobby_search()
        b._matchmaking.cancel.assert_called_once_with()

    def test_closing_cancels_a_queued_begin_before_unregistering_the_callback(self):
        b = bridge()
        b.install()
        b._matchmaking = Mock()
        marker = b._marker
        b.proc.write(marker + E.M_ARMED, struct.pack("<Q", 1))
        checked = []
        def cancel():
            checked.append(b.proc.read_u64(marker + E.M_ARMED))
        b._matchmaking.cancel.side_effect = cancel
        b.close()
        self.assertEqual(checked, [0])

    def test_cancel_waits_for_an_active_dispatch_before_unregistering_the_callback(self):
        b = bridge()
        b.install()
        b._matchmaking = Mock()
        b.proc.write(b._marker + E.M_ACTIVE, struct.pack("<Q", 1))
        with patch.object(E.time, "sleep", side_effect=lambda _: b.proc.write(
                b._marker + E.M_ACTIVE, bytes(8))) as pause:
            b.cancel_lobby_search()
        pause.assert_called_once()
        b._matchmaking.cancel.assert_called_once_with()

    def test_generated_stub_calls_lobby_method_once_and_forwards_original_tap(self):
        b, current, join, leave = lobby_bridge()
        b._lobby_objects = {"join": join, "leave": leave}
        b.proc.write(current, bytes(8))
        b._matchmaking = Mock()
        b._matchmaking.request.return_value = (0xB500, join)
        sources = []
        ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
        def assemble(source):
            sources.append(source)
            return ks.asm(source)
        with patch.object(E.keystone, "Ks") as factory:
            factory.return_value.asm.side_effect = assemble
            b.install()
        self.assertTrue(b.arm_lobby("join", lobby=456))
        b._matchmaking.request.assert_called_once_with("Join", 456)
        invoked = []
        def invoke(regs):
            invoked.append((regs["rcx"], regs["rdx"]))
            self.assertEqual(regs["r8"], 0)
            regs["rax"] = 0
        forwarded, _ = run_gift_asm(sources[0], b.proc, invoke)
        self.assertEqual(invoked, [(0xB500, join)])
        self.assertEqual(forwarded, [(0xCA7, 0xA26)])
        self.assertEqual(b.stats()["clicked"], 1)
        self.assertEqual(b.stats()["armed"], 0)
        run_gift_asm(sources[0], b.proc, invoke)
        self.assertEqual(len(invoked), 1)

    def test_lobby_readiness_cache_scopes_by_room_and_missing_means_unknown(self):
        b, _, _, _ = lobby_bridge()
        b._steam_chests = Mock()
        b._steam_chests.read.side_effect = [
            {(123, "7", 0): False, (123, "7", 1): True},
            {(456, "7", 0): True},
            RuntimeError("Steam unavailable"),
        ]
        with patch.object(E.time, "monotonic", return_value=10):
            self.assertEqual(b.lobby_chest_flags(123, {"7"}), {("7", 0): False, ("7", 1): True})
            self.assertEqual(b.lobby_chest_flags(123, {"7"}), {("7", 0): False, ("7", 1): True})
            self.assertEqual(b._steam_chests.read.call_count, 1)
            self.assertEqual(b.lobby_chest_flags(456, {"7"}), {("7", 0): True})
        with patch.object(E.time, "monotonic", return_value=12):
            self.assertEqual(b.lobby_chest_flags(456, {"7"}), {})
            self.assertEqual(b._gift_ready_cache, {})


class EngineTests(unittest.TestCase):
    def setUp(self):
        for target in ((ctypes, "WinDLL"), (subprocess, "run"), (subprocess, "Popen")):
            guard = patch.object(*target, side_effect=AssertionError("host API forbidden"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_attach_waits_for_module_and_domain_then_recovers(self):
        b = E.Bridge()
        procs = [FakeProc() for _ in range(3)]
        empty_domain, ready = FakeMono(), FakeMono()
        empty_domain.domain = 0
        with patch.object(E, "find_pid", return_value=42), \
                patch.object(E, "RemoteProcess", side_effect=procs), \
                patch.object(E, "MonoResolver",
                             side_effect=[E.ModuleNotLoaded("mono-2.0-bdwgc.dll"),
                                          empty_domain, ready]):
            for proc in procs[:2]:
                self.assertFalse(b.attach())
                self.assertTrue(b.waiting_for_game)
                self.assertFalse(b.attached)
                self.assertTrue(proc.closed)
                self.assertEqual(proc.events, [])
                self.assertNotIn("unsupported", b.last_error)
            self.assertTrue(b.attach())
        self.assertTrue(b.attached)
        self.assertFalse(b.waiting_for_game)
        self.assertEqual(b.last_error, "")
        self.assertIs(b.proc, procs[-1])

    def test_attach_keeps_permission_and_export_errors_visible(self):
        for failure in ("permission", "export"):
            with self.subTest(failure=failure):
                b = E.Bridge()
                b.waiting_for_game = True
                proc = FakeProc()
                with patch.object(E, "find_pid", return_value=42), \
                        patch.object(E, "RemoteProcess",
                                     side_effect=OSError(5, "denied") if failure == "permission" else None,
                                     return_value=proc), \
                        patch.object(E, "MonoResolver",
                                     side_effect=KeyError("missing export")):
                    self.assertFalse(b.attach())
                self.assertFalse(b.waiting_for_game)
                self.assertIn("access denied" if failure == "permission" else "missing export",
                              b.last_error)
                if failure == "export":
                    self.assertTrue(proc.closed)

    def test_attach_waits_for_game_assembly_before_reporting_connected(self):
        b = E.Bridge()
        mono = FakeMono()
        resolve = mono.resolve
        mono.resolve = lambda queries: {
            q["key"]: {"class": 0, "member": 0, "static_data": 0, "offset": 0}
            for q in queries}
        with patch.object(E, "find_pid", return_value=42), \
                patch.object(E, "RemoteProcess", side_effect=[FakeProc(), FakeProc()]), \
                patch.object(E, "MonoResolver", return_value=mono):
            self.assertFalse(b.attach())
            self.assertTrue(b.waiting_for_game)
            self.assertFalse(b.attached)
            self.assertIn("等待游戏加载脚本", b.last_error)
            mono.resolve = resolve
            self.assertTrue(b.attach())
            self.assertIn("core", b._h)

    def test_close_exited_process_skips_all_memory_restoration(self):
        b = bridge()
        b.install()
        proc = b.proc
        b._cooldowns[0xDEAD] = ("normal", 1800)
        proc.running = False
        proc.events.clear()
        with patch.object(b, "restore_cooldown") as restore, \
                patch.object(b, "_uninstall") as uninstall:
            b.close()
        restore.assert_not_called()
        uninstall.assert_not_called()
        self.assertEqual(proc.events, [])
        self.assertTrue(proc.closed)
        self.assertFalse(b.attached)
        self.assertFalse(b._cooldowns or b._published or b._marker)

    def test_close_tolerates_exit_during_restore_but_preserves_live_errors(self):
        for exited in (False, True):
            with self.subTest(exited=exited):
                b = bridge()
                proc = b.proc

                def restore():
                    proc.running = not exited
                    raise OSError(5, "restore denied")

                with patch.object(b, "restore_cooldown", side_effect=restore), \
                        patch.object(b, "_uninstall") as uninstall:
                    if exited:
                        b.close()
                        uninstall.assert_not_called()
                    else:
                        with self.assertRaisesRegex(OSError, "restore denied"):
                            b.close()
                        uninstall.assert_called_once()
                self.assertTrue(proc.closed)
                self.assertFalse(b.attached)

    def test_failed_lifetime_query_does_not_hide_cleanup_errors(self):
        b = bridge()
        proc = b.proc
        with patch.object(proc, "is_running", side_effect=OSError(5, "query failed")), \
                patch.object(b, "restore_cooldown", side_effect=OSError(5, "restore denied")), \
                patch.object(b, "_uninstall") as uninstall:
            with self.assertRaisesRegex(OSError, "restore denied"):
                b.close()
        uninstall.assert_called_once()
        self.assertTrue(proc.closed)

    def test_install_waits_for_hook_delegate_and_entry_before_allocating(self):
        b = E.Bridge()
        b.proc, b.mono = FakeProc(), FakeMono()
        statics, hook, delegate = (b.proc.alloc(32) for _ in range(3))
        b._h["core"] = {"kh": {"static_data": statics, "offset": 0},
                        "onkey": {"offset": 8}}
        for addr, value in ((None, None), (statics, hook), (hook + 8, delegate)):
            if addr is not None:
                b.proc.write(addr, struct.pack("<Q", value))
            self.assertFalse(b.install())
            self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), 3)
        b.proc.write(delegate + 0x18, struct.pack("<Q", GAME_ENTRY))
        self.assertTrue(b.install())
        self.assertTrue(b._shop_installed)
        self.assertNotEqual(b.proc.read_u64(delegate + 0x18), GAME_ENTRY)

    def test_both_install_orders_restore_without_freeing_inflight_pages(self):
        for gift_first in (False, True):
            with self.subTest(gift_first=gift_first):
                b = bridge()
                if gift_first:
                    self.assertTrue(b.install_gift())
                    self.assertTrue(b.install())
                    self.assertEqual(b._shop_forward, b._gift_stub)
                    self.assertEqual(b._gift_forward, GAME_ENTRY)
                else:
                    self.assertTrue(b.install())
                    self.assertTrue(b.install_gift())
                    self.assertEqual(b._gift_forward, b._stub)
                    self.assertEqual(b._shop_forward, GAME_ENTRY)
                self.assertEqual(b._original_entry, GAME_ENTRY)
                pages = {b._stub, b._marker, b._gift_stub, b._gift_marker}
                b._uninstall()
                self.assertEqual(b.proc.read_u64(SLOT), GAME_ENTRY)
                self.assertTrue(pages.issubset(b.proc.mem))
                self.assertFalse(any(op == "free" for op, _ in b.proc.events))
                self.assertEqual((b._stub, b._gift_stub, b._original_entry), (0, 0, 0))
                before = list(b.proc.events)
                b._uninstall()
                self.assertEqual(b.proc.events, before)

    def test_install_recovers_replaced_entry_and_preserves_new_game_target(self):
        b = bridge()
        b.install()
        b.install_gift()
        old_pages = {b._stub, b._marker, b._gift_stub, b._gift_marker}
        replacement = GAME_ENTRY + 0x1000
        b.proc.write(SLOT, struct.pack("<Q", replacement))
        b.proc.events.clear()
        self.assertTrue(b.install())
        self.assertEqual(b._original_entry, replacement)
        self.assertEqual(b._shop_forward, replacement)
        self.assertFalse(b._gift_installed)
        self.assertTrue(old_pages.issubset(b.proc.mem))
        slot_values = [addr for op, addr in b.proc.events if op == "write" and addr == SLOT]
        self.assertEqual(len(slot_values), 1)
        self.assertEqual(b.proc.read_u64(SLOT), b._stub)
        b._uninstall()
        self.assertEqual(b.proc.read_u64(SLOT), replacement)

    def test_install_follows_replaced_delegate_object(self):
        b = bridge()
        b.install()
        next_slot = b.proc.alloc(8)
        replacement = GAME_ENTRY + 0x1000
        b.proc.write(next_slot, struct.pack("<Q", replacement))
        b._delegate_entry_slot = lambda: next_slot
        self.assertTrue(b.install())
        self.assertEqual(b._delegate_slot, next_slot)
        self.assertEqual(b.proc.read_u64(SLOT), GAME_ENTRY)
        self.assertEqual(b._shop_forward, replacement)
        b._uninstall()
        self.assertEqual(b.proc.read_u64(next_slot), replacement)

    def test_uninstall_leaves_an_externally_replaced_entry_intact(self):
        b = bridge()
        b.install()
        replacement = GAME_ENTRY + 0x2000
        b.proc.write(SLOT, struct.pack("<Q", replacement))
        b._uninstall()
        self.assertEqual(b.proc.read_u64(SLOT), replacement)

    def test_thousand_reconnects_reuse_both_trampolines_without_more_allocations(self):
        b = bridge()
        for _ in range(1000):
            b.install()
            b.install_gift()
            b._uninstall()
        self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), 4)
        self.assertEqual(len(b._trampoline_pool), 2)
        self.assertEqual(b.proc.read_u64(SLOT), GAME_ENTRY)
        self.assertEqual(len(b.proc.mem), 5)

    def test_reconnect_after_close_reuses_pages_but_new_process_does_not(self):
        b = bridge()
        b.install()
        pages, proc = (b._marker, b._stub), b.proc
        b.close()
        proc.closed = False
        b.proc, b.mono = proc, FakeMono()
        self.assertTrue(b.install())
        self.assertEqual((b._marker, b._stub), pages)
        self.assertEqual(sum(op == "alloc" for op, _ in proc.events), 2)
        b.close()
        b.proc, b.mono = FakeProc(), FakeMono()
        self.assertTrue(b.install())
        self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), 2)
        self.assertEqual(len(b._trampoline_pool), 1)

    def test_inflight_trampoline_is_kept_until_it_can_be_reused(self):
        for gift in (False, True):
            with self.subTest(gift=gift):
                b = bridge()
                install = b.install_gift if gift else b.install
                install()
                marker = b._gift_marker if gift else b._marker
                active = E.G_ACTIVE if gift else E.M_ACTIVE
                b.proc.write(marker + active, struct.pack("<Q", 1))
                b._uninstall()
                allocations = sum(op == "alloc" for op, _ in b.proc.events)
                self.assertFalse(install())
                self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), allocations)
                b.proc.write(marker + active, bytes(8))
                self.assertTrue(install())
                self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), allocations)

    def test_trampoline_pool_caps_allocations_when_entry_keeps_changing(self):
        b = bridge()
        with patch.object(E, "MAX_TRAMPOLINES", 3):
            for i in range(3):
                b.proc.write(SLOT, struct.pack("<Q", GAME_ENTRY + i * 0x1000))
                self.assertTrue(b.install())
                b._uninstall()
            b.proc.write(SLOT, struct.pack("<Q", GAME_ENTRY + 0x9000))
            with self.assertRaisesRegex(RuntimeError, "changed too often"):
                b.install()
        self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), 6)

    def test_failed_reused_marker_write_never_releases_published_pages(self):
        for gift in (False, True):
            with self.subTest(gift=gift):
                b = bridge()
                install = b.install_gift if gift else b.install
                install()
                marker = b._gift_marker if gift else b._marker
                armed = E.G_ARMED if gift else E.M_ARMED
                pages = set(b.proc.mem) - {SLOT}
                b._uninstall()
                proc, write = b.proc, b.proc.write

                def failing_write(address, data):
                    if address == marker + armed:
                        raise OSError("marker unavailable")
                    write(address, data)

                with patch.object(proc, "write", side_effect=failing_write):
                    with self.assertRaisesRegex(OSError, "marker unavailable"):
                        install()
                    b.close()
                self.assertTrue(pages <= proc.mem.keys())
                self.assertFalse(any(op == "free" for op, _ in proc.events))
                self.assertEqual(proc.read_u64(SLOT), GAME_ENTRY)

    def test_inventory_totals_sum_stacks_and_ignore_deleted_entries(self):
        b, _, _, _ = inventory_bridge()
        self.assertEqual(b.chest_tokens(), {"normal": 5, "emote": 65538})

    def test_inventory_missing_item_is_zero_but_empty_cache_is_unknown(self):
        b, index, entries, _ = inventory_bridge()
        b.proc.write(entries + 0x20, struct.pack("<i", -1))
        self.assertEqual(b.chest_tokens(), {"normal": 0, "emote": 65538})
        b.proc.write(index + 64, struct.pack("<i", 0))
        with self.assertRaisesRegex(OSError, "loading"):
            b.chest_tokens()

    def test_inventory_refresh_rejects_nonempty_partial_cache(self):
        for partial in ("missing_token", "empty_lists", "other_items"):
            with self.subTest(partial=partial):
                b, _, entries, lists = inventory_bridge()
                field = b._h["inventory_status"]["instance"]
                status = b.proc.read_u64(field["static_data"])
                b.proc.write(status + 16, b"\x01")
                if partial in ("missing_token", "other_items"):
                    b.proc.write(entries + 0x20, struct.pack("<i", -1))
                if partial == "other_items":
                    b.proc.write(entries + 0x20 + 24, struct.pack("<i", -1))
                if partial == "empty_lists":
                    for details in lists:
                        b.proc.write(details + 24, struct.pack("<i", 0))
                with self.assertRaisesRegex(OSError, "loading"):
                    b.chest_tokens()

    def test_inventory_requires_initialized_live_owner(self):
        for state in ("no_static_data", "no_instance", "uninitialized"):
            with self.subTest(state=state):
                b, _, _, _ = inventory_bridge()
                field = b._h["inventory_status"]["instance"]
                if state == "no_static_data":
                    field["static_data"] = 0
                elif state == "no_instance":
                    b.proc.write(field["static_data"], struct.pack("<Q", 0))
                else:
                    status = b.proc.read_u64(field["static_data"])
                    b.proc.write(status + 17, b"\x00")
                with self.assertRaisesRegex(OSError, "initialized"):
                    b.chest_tokens()

    def test_inventory_rejects_refresh_or_owner_change_during_read(self):
        for change in ("fetching", "initialized", "instance"):
            with self.subTest(change=change):
                b, _, entries, _ = inventory_bridge()
                field = b._h["inventory_status"]["instance"]
                status = b.proc.read_u64(field["static_data"])
                original = b.proc.read

                def read(addr, size):
                    result = original(addr, size)
                    if addr == entries + 0x20:
                        if change == "instance":
                            b.proc.write(field["static_data"], struct.pack("<Q", status + 1))
                        else:
                            offset = 16 if change == "fetching" else 17
                            value = b"\x01" if change == "fetching" else b"\x00"
                            b.proc.write(status + offset, value)
                    return result

                with patch.object(b.proc, "read", side_effect=read):
                    with self.assertRaises(OSError):
                        b.chest_tokens()

    def test_inventory_refresh_recovery_only_reports_actual_net_gain(self):
        for gain in (0, 1):
            with self.subTest(gain=gain):
                b, _, entries, lists = inventory_bridge()
                field = b._h["inventory_status"]["instance"]
                status = b.proc.read_u64(field["static_data"])
                normal_array, emote_array = (
                    b.proc.read_u64(details + 16) for details in lists)
                normal_quantity = normal_array + 0x20 + 12
                emote_quantity = emote_array + 0x20 + 12
                for details in lists:
                    b.proc.write(details + 24, struct.pack("<i", 1))
                b.proc.write(normal_quantity, struct.pack("<H", 0))
                b.proc.write(emote_quantity, struct.pack("<H", 90 - gain))
                tracker = TokenTracker()

                def observe(now):
                    try:
                        counts = b.chest_tokens()
                    except OSError:
                        counts = {"normal": None, "emote": None}
                    return tracker.observe(counts, now, 1_700_000_000 + now)

                self.assertEqual(observe(0), [])
                for cycle in range(3):
                    now = cycle * 4
                    b.proc.write(status + 16, b"\x01")
                    b.proc.write(entries + 0x20 + 24, struct.pack("<i", -1))
                    self.assertEqual(observe(now + 1), [])
                    b.proc.write(normal_quantity, struct.pack("<H", gain))
                    b.proc.write(emote_quantity, struct.pack("<H", 90))
                    b.proc.write(entries + 0x20 + 24, struct.pack("<i", 90))
                    b.proc.write(status + 16, b"\x00")
                    events = observe(now + 2)
                    expected = [("normal", 1), ("emote", 1)] if gain and cycle == 0 else []
                    self.assertEqual([(ev["name"], ev["gain"]) for ev in events], expected)
                    self.assertEqual(observe(now + 3), [])
                self.assertEqual(tracker.snapshot("emote", 11, 0)["samples"], 0)

    def test_other_inventory_items_do_not_produce_token_events(self):
        b, _, entries, _ = inventory_bridge()
        tracker = TokenTracker()
        self.assertEqual(tracker.observe(b.chest_tokens(), 0, 0), [])
        for now, item in enumerate((200, 201, 202), 1):
            b.proc.write(entries + 0x20 + 3 * 24,
                         struct.pack("<iii4xQ", item, -1, item, 0))
            self.assertEqual(tracker.observe(b.chest_tokens(), now, now), [])
        self.assertIsNone(tracker.snapshot("normal", 3, 3)["last_at"])
        self.assertIsNone(tracker.snapshot("emote", 3, 3)["last_at"])

    def test_inventory_rejects_concurrent_dictionary_or_list_changes(self):
        for target in ("dictionary", "list"):
            with self.subTest(target=target):
                b, index, _, lists = inventory_bridge()
                address = index + 76 if target == "dictionary" else lists[0] + 28
                original, calls = b.proc.read, 0

                def read(addr, size):
                    nonlocal calls
                    if addr == address:
                        calls += 1
                        if calls == 2:
                            return struct.pack("<i", 99)
                    return original(addr, size)

                with patch.object(b.proc, "read", side_effect=read):
                    with self.assertRaisesRegex(OSError, "changed"):
                        b.chest_tokens()

    def test_failed_entry_restore_does_not_release_published_memory(self):
        b = bridge()
        b.install()
        pages = {b._stub, b._marker}
        original_write = b.proc.write

        def fail_restore(addr, data):
            if addr == SLOT:
                raise OSError("restore failed")
            original_write(addr, data)

        b.proc.write = fail_restore
        with self.assertRaisesRegex(OSError, "restore failed"):
            b.close()
        self.assertTrue(pages.issubset(original_write.__self__.mem))
        self.assertTrue(original_write.__self__.closed)
        self.assertIsNone(b.proc)

    def test_failed_second_allocation_releases_unpublished_page(self):
        b = bridge()
        original_alloc = b.proc.alloc
        count = 0

        def fail_second(size):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("allocation failed")
            return original_alloc(size)

        b.proc.alloc = fail_second
        with self.assertRaisesRegex(OSError, "allocation failed"):
            b.install()
        allocations = [addr for op, addr in b.proc.events if op == "alloc"]
        self.assertTrue(allocations)
        self.assertTrue(all(addr not in b.proc.mem for addr in allocations))
        self.assertEqual(b.proc.read_u64(SLOT), GAME_ENTRY)

    def test_install_failure_stages_retry_without_disturbing_other_trampoline(self):
        stages = ("first_alloc", "second_alloc", "marker_write", "symbol", "assembly",
                  "stub_write", "entry_write", "partial_entry", "rollback_write")
        for gift in (False, True):
            for stage in stages:
                with self.subTest(gift=gift, stage=stage):
                    b = bridge()
                    other_install, install = ((b.install, b.install_gift) if gift
                                              else (b.install_gift, b.install))
                    other_install()
                    other_stub = b._stub if gift else b._gift_stub
                    other_marker = b._marker if gift else b._gift_marker
                    arm_offset = E.M_ARMED if gift else E.G_ARMED
                    b.proc.write(other_marker + arm_offset, struct.pack("<Q", 1))
                    other_raw = b.proc.read(other_marker, 0x80)
                    before = set(b.proc.mem)
                    alloc, write, addr, ks = b.proc.alloc, b.proc.write, b.mono.addr, E.keystone.Ks
                    allocations, entry_writes = [], []

                    def failing_alloc(size):
                        if stage == ("first_alloc" if not allocations else "second_alloc"):
                            raise OSError(stage)
                        result = alloc(size)
                        allocations.append(result)
                        return result

                    def failing_write(address, data):
                        if ((stage == "marker_write" and allocations and address == allocations[0])
                                or (stage == "stub_write" and len(allocations) == 2
                                    and address == allocations[1])):
                            raise OSError(stage)
                        if address == SLOT:
                            entry_writes.append(address)
                            if stage in ("entry_write", "partial_entry", "rollback_write"):
                                if stage in ("partial_entry", "rollback_write"):
                                    write(address, data[:3])
                                if len(entry_writes) == 1 or stage == "rollback_write":
                                    raise OSError(stage)
                        write(address, data)

                    with patch.object(b.proc, "alloc", side_effect=failing_alloc), \
                            patch.object(b.proc, "write", side_effect=failing_write), \
                            patch.object(b.mono, "addr", side_effect=(OSError(stage) if stage == "symbol" else addr)), \
                            patch.object(E.keystone, "Ks", side_effect=(ValueError(stage) if stage == "assembly" else ks)):
                        with self.assertRaisesRegex((OSError, ValueError), stage):
                            install()
                        self.assertFalse(b._gift_installed if gift else b._shop_installed)
                        self.assertTrue(b._shop_installed if gift else b._gift_installed)
                        self.assertEqual(b.proc.read(other_marker, 0x80), other_raw)
                        if stage == "rollback_write" and not gift:
                            self.assertFalse(b.arm(0x1234))
                    published = stage in ("entry_write", "partial_entry", "rollback_write")
                    self.assertTrue(all((a in b.proc.mem) == published for a in allocations))
                    if stage != "rollback_write":
                        self.assertEqual(b.proc.read_u64(SLOT), other_stub)
                    count = len([e for e in b.proc.events if e[0] == "alloc"])
                    self.assertTrue(install())
                    self.assertEqual(len([e for e in b.proc.events if e[0] == "alloc"]),
                                     count + (0 if published else 2))
                    new_stub = b._gift_stub if gift else b._stub
                    self.assertEqual(b.proc.read_u64(SLOT), new_stub)
                    self.assertEqual(b._gift_forward if gift else b._shop_forward, other_stub)
                    self.assertTrue(before <= b.proc.mem.keys())
                    self.assertEqual(b.proc.read(other_marker, 0x80), other_raw)
                    events = list(b.proc.events)
                    self.assertTrue(install())
                    self.assertEqual(b.proc.events, events)
                    b._uninstall()
                    self.assertEqual(b.proc.read_u64(SLOT), GAME_ENTRY)
                    if published:
                        self.assertTrue(all(a in b.proc.mem for a in allocations))

    def test_arm_gift_retries_failed_assembly_instead_of_publishing_to_orphan_marker(self):
        b, obj, _, _ = self.cached_gift_bridge()
        b._uninstall()
        b.install()
        shop_stub = b._stub
        with patch.object(E.keystone, "Ks", side_effect=ValueError("assembly")):
            with self.assertRaises(ValueError):
                b.arm_gift(obj)
        self.assertFalse(b._gift_installed)
        self.assertEqual(b._gift_marker, 0)
        self.assertEqual(b.proc.read_u64(SLOT), shop_stub)
        self.assertTrue(b.arm_gift(obj))
        self.assertTrue(b._gift_installed)
        self.assertEqual(b.proc.read_u64(SLOT), b._gift_stub)
        self.assertEqual(b._gift_forward, shop_stub)
        self.assertEqual(b.gift_stats()["armed"], 1)

    def test_gift_guard_metadata_is_cached_and_uses_lobby_controlled_game_object(self):
        b = bridge()
        self.assertTrue(b.install_gift())
        queries = b.mono.queries[0]
        self.assertEqual([(q["class"], q.get("field", q.get("method"))) for q in queries],
                         [("OpenChestForMember", "_setChestActive"),
                          ("SetActiveBasedOnLobbyMemberValue", "_gameObject"),
                          ("GameObject", "get_activeSelf"),
                          ("SetActiveBasedOnLobbyMemberValue", "_frozen"),
                          ("OpenChestForMember", "Reset"),
                          ("SetActiveBasedOnLobbyMemberValue", "UpdateActiveState")])
        self.assertEqual(queries[2]["assembly"], "UnityEngine.CoreModule")
        self.assertEqual(queries[2]["params"], 0)
        self.assertTrue(b.install_gift())
        b._uninstall()
        self.assertTrue(b.install_gift())
        self.assertEqual(sum(q == queries for q in b.mono.queries), 1)

    def test_missing_gift_guard_disables_only_gifting_and_can_retry_resolution(self):
        for key in ("set_active", "game_object", "active", "frozen", "reset", "refresh"):
            with self.subTest(key=key):
                b = bridge()
                b.install()
                stub, marker, events = b._stub, b._marker, list(b.proc.events)
                resolve = b.mono.resolve

                def missing(queries):
                    h = resolve(queries)
                    h[key]["member"] = 0
                    return h

                with patch.object(b.mono, "resolve", side_effect=missing):
                    self.assertFalse(b.install_gift())
                self.assertEqual((b._stub, b._marker), (stub, marker))
                self.assertEqual(b.proc.events, events)
                self.assertTrue(b._shop_installed)
                self.assertNotIn("gift_guard", b._h)
                self.assertEqual(b._gift_marker, 0)
                self.assertTrue(b.install_gift())

    def test_vtable_attaches_before_query_and_preserves_domain_after_call(self):
        b = bridge()
        ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
        with patch.object(E.keystone, "Ks", return_value=ks), \
                patch.object(ks, "asm", wraps=ks.asm) as assembly:
            b.proc.run_thread = lambda code, _: b.proc.write(
                next(a for op, a in b.proc.events if op == "alloc"), struct.pack("<Q", 0xC1A55))
            self.assertEqual(b._class_vtable(0xC1A), 0xC1A55)
        source = assembly.call_args.args[0]
        attach = f"mov rax, 0x{b.mono.addr('mono_thread_attach'):x}\ncall rax"
        query = f"mov rax, 0x{b.mono.addr('mono_class_vtable'):x}\ncall rax"
        self.assertLess(source.index(attach), source.index(query))
        self.assertIn(f"{attach}\nmov rcx, 0x{b.mono.domain:x}\nmov rdx, 0xc1a", source)
        self.assertEqual(sum(op == "free" for op, _ in b.proc.events), 2)

    def test_vtable_timeout_preserves_code_and_context(self):
        b = bridge()
        b.proc.run_thread = lambda *args: (_ for _ in ()).throw(TimeoutError())
        with self.assertRaises(TimeoutError):
            b._class_vtable(0xABC)
        self.assertEqual(sum(op == "alloc" for op, _ in b.proc.events), 2)
        self.assertFalse(any(op == "free" for op, _ in b.proc.events))
        self.assertEqual(b.proc.retained, set(b.proc.mem) - {SLOT})

    def test_empty_gift_result_obeys_cache_age(self):
        b = bridge()
        b._gift_vtable = 0x123
        b._h["gift"].update(klass={"class": 0x456},
                              ct={"member": 1, "offset": 16},
                              target={"member": 3, "offset": 24})
        b._h["gift"]["clicked"]["member"] = 2
        b._h["names"] = {"klass": {"class": 0}}
        b._member_handles = lambda: {"native": {"offset": 16}}
        b._roster_ids = lambda: set()
        with patch.object(E, "_heap_regions", return_value=[]) as regions:
            with patch.object(E.time, "monotonic", return_value=0.0):
                self.assertEqual(b.gift_buttons(), [])
                self.assertEqual(b.gift_buttons(), [])
            self.assertEqual(regions.call_count, 1)
            with patch.object(E.time, "monotonic", return_value=31.0):
                b.gift_buttons()
            self.assertEqual(regions.call_count, 2)

    def test_gift_scan_resumes_in_bounded_slices_and_caches_empty_completion(self):
        b = bridge()
        b._gift_vtable = 0x123
        b._h["gift"].update(
            klass={"class": 0x456}, ct={"member": 1, "offset": 16},
            target={"member": 1, "offset": 24}, clicked={"member": 1, "offset": 32})
        b._member_handles = lambda: {"native": {"offset": 16}}
        b._roster_ids = lambda: {"123"}
        region = b.proc.alloc(192)
        with patch.object(E, "_heap_regions", return_value=[(region, 192)]) as regions, \
                patch.object(E, "GIFT_SCAN_BYTES", 64), \
                patch.object(E.time, "monotonic", return_value=100), \
                patch.object(b.proc, "read", wraps=b.proc.read) as reads:
            for step in range(3):
                reads.reset_mock()
                self.assertEqual(b.gift_buttons(), [])
                bulk = [c for c in reads.call_args_list if c.args[0] >= region]
                self.assertEqual(sum(c.args[1] for c in bulk), 64)
                self.assertEqual(b._gift_scan is None, step == 2)
            regions.assert_called_once()
            reads.reset_mock()
            self.assertEqual(b.gift_buttons(), [])
            reads.assert_not_called()
            self.assertEqual(b._gift_scan_at, 100)

    def test_roster_refresh_never_starts_button_scans_even_after_cache_expiry(self):
        b = bridge()
        b._roster_ids = lambda: {"123"}
        b._steam_names = Mock()
        b._steam_names.read.return_value = {"123": "Alice"}
        b.gift_buttons = Mock(side_effect=AssertionError("roster must not scan buttons"))
        for step in range(1000):
            with patch.object(E.time, "monotonic", return_value=step * 31):
                self.assertEqual(b.teammates(), [{"steam_id": "123", "name": "Alice"}])
        b.gift_buttons.assert_not_called()
        self.assertEqual(b.proc.events, [])
        self.assertNotIn("members", b._h)

    def test_gift_scan_time_budget_yields_and_resumes_without_reenumerating(self):
        b = bridge()
        b._gift_vtable = 0x123
        b._h["gift"].update(
            klass={"class": 0x456}, ct={"member": 1, "offset": 16},
            target={"member": 1, "offset": 24}, clicked={"member": 1, "offset": 32})
        b._member_handles = lambda: {"native": {"offset": 16}}
        b._roster_ids = lambda: {"123"}
        addresses = [b.proc.alloc(64) for _ in range(2)]
        with patch.object(E, "_heap_regions",
                          return_value=[(addr, 64) for addr in addresses]) as regions, \
                patch.object(E.time, "perf_counter", side_effect=[0.0, 1.0]), \
                patch.object(b.proc, "read", wraps=b.proc.read) as reads:
            self.assertEqual(b.gift_buttons(), [])
            self.assertEqual(reads.call_args_list, [unittest.mock.call(addresses[0], 64)])
            self.assertIsNotNone(b._gift_scan)
        with patch.object(E, "_heap_regions") as enumerate_again:
            self.assertEqual(b.gift_buttons(), [])
            enumerate_again.assert_not_called()
        self.assertIsNone(b._gift_scan)
        regions.assert_called_once()

    def member_bridge(self):
        b = bridge()
        static, roster, entries = (b.proc.alloc(size) for size in (16, 96, 0x80))
        b.proc.write(static + 8, struct.pack("<Q", roster))
        b.proc.write(roster + 24, struct.pack("<Q", entries))
        b.proc.write(roster + 64, struct.pack("<i", 3))
        b.proc.write(entries + 24, struct.pack("<Q", 4))
        b._h["members"] = {
            "roster": {"static_data": static, "offset": 8}, "data": {"offset": 52},
            "id": {"offset": 16}, "local": {"offset": 48}, "native": {"offset": 16},
        }
        b._h["roster_layout"] = {key: {"offset": off} for key, off in
                               (("entries", 24), ("count", 64), ("version", 76))}
        b._h["roster_entry"] = {key: {"offset": off} for key, off in
                              (("hashCode", 16), ("key", 24), ("value", 32))}
        b.proc.write(entries + 32, struct.pack("<iiQQ", 12, -1, 76561198000000001, 0x1000))
        b.proc.write(entries + 56, struct.pack("<iiQQ", -1, -1, 76561198000000002, 0))
        b.proc.write(entries + 80, struct.pack("<iiQQ", 34, -1, 76561198000000003, 0x2000))
        return b, roster, entries

    def test_roster_reads_inline_steam_ids_and_excludes_removed_entries(self):
        b, _, _ = self.member_bridge()
        self.assertEqual(b._roster_ids(), {"76561198000000001", "76561198000000003"})

    def test_roster_rejects_mutation_and_invalid_array_size(self):
        b, roster, entries = self.member_bridge()
        read = b.proc.read

        def mutate(addr, size):
            result = read(addr, size)
            if addr == entries + 32:
                b.proc.write(roster + 76, struct.pack("<i", 1))
            return result

        with patch.object(b.proc, "read", side_effect=mutate):
            with self.assertRaisesRegex(OSError, "changed"):
                b._roster_ids()
        b.proc.write(entries + 24, struct.pack("<Q", 2))
        with self.assertRaisesRegex(OSError, "entry array"):
            b._roster_ids()

    def test_identity_reads_inline_value_type_and_excludes_local_or_destroyed_user(self):
        b, _, _ = self.member_bridge()
        user = b.proc.alloc(64)
        b.proc.write(user + 16, struct.pack("<Q", 0x1234))
        b.proc.write(user + 52, struct.pack("<Q", 76561198000000001))
        self.assertEqual(b._user_id(user), "76561198000000001")
        b.proc.write(user + 48, b"\1")
        self.assertEqual(b._user_id(user), "")
        b.proc.write(user + 48, b"\0")
        b.proc.write(user + 16, bytes(8))
        self.assertEqual(b._user_id(user), "")

    def cached_gift_bridge(self):
        b, roster, entries = self.member_bridge()
        b._gift_vtable = 0x1234
        b._h["gift"].update(klass={"class": 0x456},
                              ct={"member": 1, "offset": 24},
                              target={"member": 2, "offset": 32},
                              clicked={"member": 3, "offset": 56})
        b._h["names"] = {"klass": {"class": 0}}
        b.install_gift()
        user, obj = b.proc.alloc(64), b.proc.alloc(64)
        sid = "76561198000000001"
        b.proc.write(user + 16, struct.pack("<Q", 0xABCD))
        b.proc.write(user + 52, struct.pack("<Q", int(sid)))
        b.proc.write(obj, struct.pack("<Q", b._gift_vtable))
        b.proc.write(obj + 16, struct.pack("<Q", 0xABCD))
        b.proc.write(obj + 32, struct.pack("<Q", user))
        b._gift_buttons = [{"object": obj, "target": user, "steam_id": sid,
                            "type": 0, "clicked": False}]
        b._gift_scan_at = 100.0
        return b, obj, user, entries

    def test_destroyed_cached_button_is_removed_and_next_call_scans(self):
        b, obj, _, _ = self.cached_gift_bridge()
        replacement = b.proc.alloc(64)
        b.proc.write(replacement, b.proc.read(obj, 64))
        b.proc.write(obj + 16, bytes(8))
        b.proc.events.clear()
        with patch.object(E.time, "monotonic", return_value=101.0):
            with patch.object(E, "_heap_regions", return_value=[(replacement, 64)]) as regions:
                self.assertEqual(b.gift_buttons(), [])
                self.assertEqual(b._gift_buttons, [])
                self.assertIsNone(b._gift_scan_at)
                regions.assert_not_called()
                result = b.gift_buttons()
                regions.assert_called_once_with(b.proc)
        self.assertEqual([button["object"] for button in result], [replacement])
        self.assertEqual(b._gift_scan_at, 101.0)
        self.assertEqual(b.proc.events, [])

    def test_cached_gift_rejects_changed_identity_departure_and_read_errors(self):
        for reason in ("vtable", "recipient", "departure", "destroyed_user",
                       "object_read", "target_read", "clicked_read"):
            with self.subTest(reason=reason):
                b, obj, user, entries = self.cached_gift_bridge()
                if reason == "vtable":
                    b.proc.write(obj, struct.pack("<Q", 0xFFFF))
                elif reason == "recipient":
                    other = b.proc.alloc(64)
                    b.proc.write(other + 16, struct.pack("<Q", 0xABCD))
                    b.proc.write(other + 52, struct.pack("<Q", 76561198000000003))
                    b.proc.write(obj + 32, struct.pack("<Q", other))
                elif reason == "departure":
                    b.proc.write(entries + 32, struct.pack("<i", -1))
                elif reason == "destroyed_user":
                    b.proc.write(user + 16, bytes(8))
                failures = {"object_read": obj, "target_read": obj + 32,
                            "clicked_read": obj + 56}
                read = b.proc.read

                def fail_read(addr, size):
                    if addr == failures.get(reason):
                        raise OSError("fake read failure")
                    return read(addr, size)

                b.proc.events.clear()
                with patch.object(b.proc, "read", side_effect=fail_read):
                    self.assertEqual(b.refresh_gift_flags(), [])
                self.assertEqual(b._gift_buttons, [])
                self.assertIsNone(b._gift_scan_at)
                self.assertEqual(b.proc.events, [])

    def test_clicked_cached_button_survives_refresh_and_blocks_arm(self):
        b, obj, _, _ = self.cached_gift_bridge()
        cached = b._gift_buttons[0]
        b.proc.write(obj + 56, b"\1")
        b.proc.events.clear()
        self.assertEqual(b.refresh_gift_flags(), [cached])
        self.assertTrue(cached["clicked"])
        self.assertEqual(b._gift_scan_at, 100.0)
        self.assertFalse(b.arm_gift(obj))
        self.assertEqual(b._gift_scan_at, 100.0)
        self.assertEqual(b.gift_stats()["armed"], 0)
        self.assertEqual(b.proc.read(obj + 56, 1), b"\1")
        self.assertEqual(b.proc.events, [])

    def lobby_ready_bridge(self):
        b, obj, _, _ = self.cached_gift_bridge()
        controller, member = b.proc.alloc(64), b.proc.alloc(64)
        b.proc.write(obj + 40, struct.pack("<Q", controller))
        b.proc.write(controller + 16, struct.pack("<Q", 0xCA7))
        b.proc.write(controller + 32, struct.pack("<Q", member))
        b.proc.write(member + 16, struct.pack("<Q", 0xCA7))
        sid = b._gift_buttons[0]["steam_id"]
        lobby = 12345
        b.proc.write(member + 24, struct.pack("<QQ", lobby, int(sid)))
        b._h["gift_lobby"] = {
            key: {"member": 1, "offset": offset}
            for key, offset in (("controller", 40), ("member", 32), ("data", 24),
                                ("lobby", 16), ("user", 24))
        }
        b._steam_chests = Mock()
        b._steam_chests.read.return_value = {(lobby, sid, 0): False}
        return b, controller, member, (lobby, sid, 0)

    def test_gift_readiness_queries_live_lobby_tuple_and_refreshes_within_one_second(self):
        b, _, _, request = self.lobby_ready_bridge()
        buttons = b._gift_buttons
        with patch.object(E.time, "monotonic", return_value=100):
            b._refresh_gift_ready(buttons)
            self.assertIs(buttons[0]["ready"], False)
            b._refresh_gift_ready(buttons)
            b._steam_chests.read.assert_called_once_with({request})
        b._steam_chests.read.return_value = {request: True}
        with patch.object(E.time, "monotonic", return_value=101):
            b._refresh_gift_ready(buttons)
        self.assertIs(buttons[0]["ready"], True)
        self.assertEqual(b._steam_chests.read.call_count, 2)

    def test_hidden_click_latch_recovery_requires_known_readiness_and_is_read_only(self):
        for readiness in (True, False, None):
            with self.subTest(readiness=readiness):
                b, _, _, request = self.lobby_ready_bridge()
                button = b._gift_buttons[0]
                button["clicked"] = True
                b._steam_chests.read.return_value = (
                    {request: readiness} if readiness is not None else {})
                b.proc.events.clear()
                b._refresh_gift_ready([button])
                self.assertEqual(button["reset_clicked"], readiness is True)
                self.assertFalse(button["gift_blocked"])
                self.assertEqual(b.proc.events, [])

    def test_roster_poll_observes_finished_gift_cycle_without_gifting_enabled(self):
        b, _, _, request = self.lobby_ready_bridge()
        button = b._gift_buttons[0]
        b._gift_sent.add(b._gift_button_key(button))
        b._steam_chests.read.return_value = {request: False}
        with patch.object(b, "_refresh_teammate_names"):
            b.teammates()
        self.assertFalse(b._gift_sent)
        b._steam_chests.read.assert_called_once_with({request})

    def test_hidden_chest_generated_dispatch_resets_only_after_live_guard_and_claims_one_cycle(self):
        for chest_type in (0, 1):
            for case in ("ready", "inactive", "frozen", "reset_exception",
                         "spend_failed", "click_exception"):
                with self.subTest(chest_type=chest_type, case=case):
                    ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
                    with patch.object(E.keystone, "Ks", return_value=ks), \
                            patch.object(ks, "asm", wraps=ks.asm) as assembly:
                        b, controller, _, request = self.lobby_ready_bridge()
                    source = assembly.call_args.args[0]
                    button = b._gift_buttons[0]
                    button.update(type=chest_type, clicked=True)
                    request = (*request[:2], chest_type)
                    b._steam_chests.read.return_value = {request: True}
                    obj = button["object"]
                    b.proc.write(obj + 24, struct.pack("<i", chest_type))
                    b.proc.write(obj + 56, b"\1")
                    game_object, boxed = b.proc.alloc(64), b.proc.alloc(32)
                    b.proc.write(controller + 24, struct.pack("<Q", game_object))
                    b.proc.write(game_object + 16, struct.pack("<Q", 0xCA7))
                    with patch.object(E.time, "monotonic", return_value=100):
                        b._refresh_gift_ready([button])
                    self.assertTrue(button["reset_clicked"])
                    self.assertTrue(b.arm_gift(obj))
                    if case == "frozen":
                        b.proc.write(controller + 48, b"\1")
                    calls = []

                    def invoke(regs):
                        guard = b._h["gift_guard"]
                        method = regs["rcx"]
                        if method == guard.get("refresh", {}).get("member"):
                            calls.append("refresh")
                            self.assertEqual(regs["rdx"], controller)
                            regs["rax"] = 0
                        elif method == guard["active"]["member"]:
                            calls.append("active")
                            b.proc.write(boxed + E.OBJ_HEADER, bytes((case != "inactive",)))
                            regs["rax"] = boxed
                        elif method == guard["reset"]["member"]:
                            calls.append("reset")
                            self.assertEqual(calls, ["refresh", "active", "reset"])
                            self.assertEqual(regs["rdx"], obj)
                            if case == "reset_exception":
                                b.proc.write(regs["r9"], struct.pack("<Q", 0xE11))
                            else:
                                b.proc.write(obj + 56, b"\0")
                            regs["rax"] = 0
                        else:
                            calls.append("click")
                            self.assertEqual(method, b._h["gift"]["click"]["member"])
                            self.assertEqual(calls, ["refresh", "active", "reset", "click"])
                            self.assertEqual(b.proc.read(obj + 56, 1), b"\0")
                            if case == "click_exception":
                                b.proc.write(regs["r9"], struct.pack("<Q", 0xE22))
                            elif case != "spend_failed":
                                b.proc.write(obj + 56, b"\1")
                            regs["rax"] = 0

                    forwarded, _ = run_gift_asm(source, b.proc, invoke)
                    stats = b.gift_stats()
                    self.assertEqual(forwarded, [(0xCA7, 0xA26)])
                    self.assertEqual(stats["invoked"], int(case in (
                        "ready", "spend_failed", "click_exception")))
                    self.assertEqual(stats["accepted"], int(case == "ready"))
                    self.assertEqual(stats["exception"], {
                        "reset_exception": 0xE11, "click_exception": 0xE22}.get(case, 0))
                    key = b._gift_button_key(button)
                    self.assertEqual(key in b._gift_sent, case in ("ready", "click_exception"))
                    run_gift_asm(source, b.proc, lambda _: self.fail("unarmed invokes Mono"))
                    if case == "spend_failed":
                        b.refresh_gift_flags()
                        self.assertFalse(button["gift_blocked"])
                        self.assertFalse(button["clicked"])
                        self.assertTrue(b.arm_gift(obj))
                    if case != "ready":
                        continue
                    # Stale ready=True, UI re-enabling, and missing metadata must
                    # not turn this same advertised chest into another purchase.
                    for readiness in (True, None):
                        b.proc.write(obj + 56, b"\0")
                        b._steam_chests.read.return_value = (
                            {request: readiness} if readiness is not None else {})
                        b._gift_ready_at = None
                        b.refresh_gift_flags()
                        self.assertTrue(button["gift_blocked"])
                        self.assertFalse(button["reset_clicked"])
                        self.assertFalse(b.arm_gift(obj))
                    b._steam_chests.read.return_value = {request: False}
                    b._gift_ready_at = None
                    b.refresh_gift_flags()
                    self.assertFalse(button["gift_blocked"])
                    b.proc.write(obj + 56, b"\1")
                    b._steam_chests.read.return_value = {request: True}
                    b._gift_ready_at = None
                    b.refresh_gift_flags()
                    self.assertTrue(button["reset_clicked"])
                    self.assertTrue(b.arm_gift(obj))

    def test_dispatch_synchronizes_fresh_hidden_slots_before_spending(self):
        cases = ("fresh_hidden", "shown_then_hidden", "visible", "no_longer_ready",
                 "refresh_exception", "frozen", "frozen_after_refresh",
                 "destroyed_after_refresh", "replaced_chest_after_refresh")
        for chest_type in (0, 1):
            for case in cases:
                with self.subTest(chest_type=chest_type, case=case):
                    ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
                    with patch.object(E.keystone, "Ks", return_value=ks), \
                            patch.object(ks, "asm", wraps=ks.asm) as assembly:
                        b, controller, _, request = self.lobby_ready_bridge()
                    source = assembly.call_args.args[0]
                    button = b._gift_buttons[0]
                    obj = button["object"]
                    clicked = case == "shown_then_hidden"
                    button.update(type=chest_type, clicked=clicked)
                    b.proc.write(obj + 24, struct.pack("<i", chest_type))
                    b.proc.write(obj + 56, bytes((clicked,)))
                    request = (*request[:2], chest_type)
                    b._steam_chests.read.return_value = {request: True}
                    b._refresh_gift_ready([button])
                    chest, boxed = b.proc.alloc(64), b.proc.alloc(32)
                    b.proc.write(controller + 24, struct.pack("<Q", chest))
                    b.proc.write(chest + 16, struct.pack("<Q", 0xCA7))
                    # A never-shown prefab starts inactive despite ready=True.
                    # Showing it once runs Start; hiding it again loses Reset.
                    b.proc.write(chest + 24, bytes((case in ("visible", "shown_then_hidden"),)))
                    state = {"parent_visible": case == "visible",
                             "did_start": case != "fresh_hidden"}
                    original_state = dict(state)
                    self.assertTrue(b.arm_gift(obj))
                    if case == "frozen":
                        b.proc.write(controller + 48, b"\1")
                    calls = []

                    def invoke(regs):
                        nonlocal chest
                        guard = b._h["gift_guard"]
                        method = regs["rcx"]
                        if method == guard.get("refresh", {}).get("member"):
                            self.assertEqual(regs["rdx"], controller)
                            self.assertEqual(calls, [])
                            calls.append("refresh")
                            if case == "refresh_exception":
                                b.proc.write(regs["r9"], struct.pack("<Q", 0xE33))
                            else:
                                b.proc.write(chest + 24, bytes((case != "no_longer_ready",)))
                            if case == "frozen_after_refresh":
                                b.proc.write(controller + 48, b"\1")
                            elif case == "destroyed_after_refresh":
                                b.proc.write(obj + 16, bytes(8))
                            elif case == "replaced_chest_after_refresh":
                                chest = b.proc.alloc(64)
                                b.proc.write(chest + 16, struct.pack("<Q", 0xCA7))
                                b.proc.write(controller + 24, struct.pack("<Q", chest))
                            regs["rax"] = 0
                        elif method == guard["active"]["member"]:
                            self.assertEqual(calls, ["refresh"])
                            self.assertEqual(regs["rdx"], chest)
                            calls.append("active")
                            b.proc.write(boxed + E.OBJ_HEADER, b.proc.read(chest + 24, 1))
                            regs["rax"] = boxed
                        elif method == guard["reset"]["member"]:
                            self.assertEqual(calls, ["refresh", "active"])
                            self.assertTrue(clicked)
                            self.assertEqual(regs["rdx"], obj)
                            calls.append("reset")
                            b.proc.write(obj + 56, b"\0")
                            regs["rax"] = 0
                        else:
                            self.assertEqual(method, b._h["gift"]["click"]["member"])
                            self.assertEqual(regs["rdx"], obj)
                            self.assertEqual(calls, ["refresh", "active"]
                                             + (["reset"] if clicked else []))
                            self.assertEqual(b.proc.read(obj + 56, 1), b"\0")
                            calls.append("click")
                            b.proc.write(obj + 56, b"\1")
                            regs["rax"] = 0

                    forwarded, _ = run_gift_asm(source, b.proc, invoke)
                    stats = b.gift_stats()
                    success = case in ("fresh_hidden", "shown_then_hidden", "visible")
                    self.assertEqual(stats["done"], 1)
                    self.assertEqual(stats["invoked"], int(success))
                    self.assertEqual(stats["accepted"], int(success))
                    self.assertEqual(stats["exception"], 0xE33 if case == "refresh_exception" else 0)
                    self.assertEqual("click" in calls, success)
                    if case == "frozen":
                        self.assertEqual(calls, [])
                    self.assertEqual(state, original_state)
                    self.assertEqual(forwarded, [(0xCA7, 0xA26)])
                    run_gift_asm(source, b.proc, lambda _: self.fail("repeated request"))
                    if success:
                        self.assertIn(b._gift_button_key(button), b._gift_sent)
                        self.assertFalse(b.arm_gift(obj))

    def test_gift_readiness_does_not_reuse_another_lobby_or_recipient(self):
        b, _, member, request = self.lobby_ready_bridge()
        buttons = b._gift_buttons
        with patch.object(E.time, "monotonic", return_value=100):
            b._refresh_gift_ready(buttons)
            b.proc.write(member + 24, struct.pack("<Q", 99999))
            b._refresh_gift_ready(buttons)
            self.assertIsNone(buttons[0]["ready"])
            b._steam_chests.read.assert_called_with({(99999, request[1], 0)})
            b.proc.write(member + 32, struct.pack("<Q", int(request[1]) + 1))
            b._refresh_gift_ready(buttons)
            self.assertIsNone(buttons[0]["ready"])
            self.assertEqual(b._steam_chests.read.call_count, 2)

    def test_gift_readiness_unknown_or_failed_queries_are_throttled_and_do_not_stick(self):
        for failure in (None, OSError("read failed"), RuntimeError("no interface"),
                        TimeoutError("still running")):
            with self.subTest(failure=failure):
                b, _, _, request = self.lobby_ready_bridge()
                buttons = b._gift_buttons
                b._steam_chests.read.return_value = {}
                b._steam_chests.read.side_effect = failure
                with patch.object(E.time, "monotonic", return_value=100):
                    b._refresh_gift_ready(buttons)
                    b._refresh_gift_ready(buttons)
                    self.assertIsNone(buttons[0]["ready"])
                    b._steam_chests.read.assert_called_once()
                b._steam_chests.read.side_effect = None
                b._steam_chests.read.return_value = {request: True}
                with patch.object(E.time, "monotonic", return_value=101):
                    b._refresh_gift_ready(buttons)
                self.assertIs(buttons[0]["ready"], True)

    def test_gift_readiness_ignores_destroyed_components_and_bad_reads(self):
        for reason in ("controller", "member", "read"):
            with self.subTest(reason=reason):
                b, controller, member, _ = self.lobby_ready_bridge()
                if reason == "controller":
                    b.proc.write(controller + 16, bytes(8))
                elif reason == "member":
                    b.proc.write(member + 16, bytes(8))
                else:
                    b.proc.write(controller + 32, struct.pack("<Q", 0xBAD))
                b._refresh_gift_ready(b._gift_buttons)
                self.assertIsNone(b._gift_buttons[0]["ready"])
                b._steam_chests.read.assert_not_called()

    def test_destroyed_button_arm_invalidates_cache_without_writes(self):
        b, obj, _, _ = self.cached_gift_bridge()
        b.proc.write(obj + 16, bytes(8))
        b.proc.events.clear()
        self.assertFalse(b.arm_gift(obj))
        self.assertIsNone(b._gift_scan_at)
        self.assertEqual(b.gift_stats()["armed"], 0)
        self.assertEqual(b.proc.events, [])

    def test_gift_stub_guards_main_thread_consumption_and_always_forwards_original_args(self):
        cases = ("ready", "inactive", "null_result", "getter_exception", "click_exception",
                 "missing_button", "destroyed_button", "missing_controller", "destroyed_controller",
                 "missing_game_object", "destroyed_game_object", "changed_game_object", "unarmed")
        for chest_type in (0, 1):
            for case in cases:
                with self.subTest(chest_type=chest_type, case=case):
                    ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
                    with patch.object(E.keystone, "Ks", return_value=ks), \
                            patch.object(ks, "asm", wraps=ks.asm) as assembly:
                        b, obj, _, _ = self.cached_gift_bridge()
                        b._uninstall()
                        self.assertTrue(b.install_gift())
                    source = assembly.call_args.args[0]
                    controller, game_object, boxed = (b.proc.alloc(64) for _ in range(3))
                    b.proc.write(obj + 24, struct.pack("<i", chest_type))
                    b.proc.write(obj + 40, struct.pack("<Q", controller))
                    b.proc.write(controller + 16, struct.pack("<Q", 0xCA7))
                    b.proc.write(controller + 24, struct.pack("<Q", game_object))
                    b.proc.write(game_object + 16, struct.pack("<Q", 0xCA7))
                    self.assertTrue(b.arm_gift(obj))
                    self.assertEqual(b.gift_stats()["invoked"], 0)
                    # Change availability AFTER arm: only main-thread consumption
                    # may decide whether to spend; a Python pre-read is insufficient.
                    if case in ("inactive", "changed_game_object"):
                        b.proc.write(boxed + E.OBJ_HEADER, b"\0")
                    else:
                        b.proc.write(boxed + E.OBJ_HEADER, b"\1")
                    null_fields = {"missing_button": b._gift_marker + E.G_INSTANCE,
                                   "destroyed_button": obj + 16,
                                   "missing_controller": obj + 40,
                                   "destroyed_controller": controller + 16,
                                   "missing_game_object": controller + 24,
                                   "destroyed_game_object": game_object + 16}
                    if case in null_fields:
                        b.proc.write(null_fields[case], bytes(8))
                    if case == "changed_game_object":
                        game_object = b.proc.alloc(64)
                        b.proc.write(game_object + 16, struct.pack("<Q", 0xCA7))
                        b.proc.write(controller + 24, struct.pack("<Q", game_object))
                    if case == "unarmed":
                        b.cancel_gift()
                    invoked, checked = [], []

                    def invoke(regs):
                        self.assertEqual(regs["r8"], 0)
                        self.assertEqual(regs["r9"], b._gift_marker + E.G_EXC)
                        if regs["rcx"] == b._h["gift_guard"]["refresh"]["member"]:
                            self.assertEqual(regs["rdx"], controller)
                            self.assertFalse(checked)
                            self.assertFalse(invoked)
                            regs["rax"] = 0
                        elif regs["rcx"] == b._h["gift_guard"]["active"]["member"]:
                            self.assertFalse(invoked)
                            self.assertEqual(regs["rdx"], game_object)
                            checked.append(game_object)
                            regs["rax"] = 0 if case == "null_result" else boxed
                            if case == "getter_exception":
                                b.proc.write(regs["r9"], struct.pack("<Q", 0xE11))
                        else:
                            self.assertEqual(regs["rcx"], b._h["gift"]["click"]["member"])
                            self.assertEqual(regs["rdx"], obj)
                            self.assertEqual(checked, [game_object])
                            invoked.append(obj)
                            regs["rax"] = 0
                            if case == "click_exception":
                                b.proc.write(regs["r9"], struct.pack("<Q", 0xE22))

                    forwarded, calls = run_gift_asm(source, b.proc, invoke)
                    stats = b.gift_stats()
                    should_invoke = case in ("ready", "click_exception")
                    self.assertEqual(stats["armed"], 0)
                    self.assertEqual(stats["done"], int(case != "unarmed"))
                    self.assertEqual(stats["invoked"], int(should_invoke))
                    self.assertEqual(stats["ready"], int(should_invoke))
                    self.assertEqual(invoked, [obj] if should_invoke else [])
                    self.assertEqual(stats["exception"], {"getter_exception": 0xE11,
                                                          "click_exception": 0xE22}.get(case, 0))
                    self.assertEqual(forwarded, [(0xCA7, 0xA26)])
                    self.assertEqual(calls[-1], GAME_ENTRY)
                    # Inactive requests really finish; the next tap must not retry
                    # a spend or even call the getter when the marker is unarmed.
                    run_gift_asm(source, b.proc, lambda _: self.fail("unarmed invoked Mono"))
                    self.assertEqual(b.gift_stats(), stats)

    def test_gift_slot_readiness_does_not_depend_on_parent_panel_visibility(self):
        getters = {"get_activeSelf": 0xAC7101, "get_activeInHierarchy": 0xAC7102}
        for chest_type in (0, 1):
            for active_self, parent_active in ((True, False), (False, False),
                                               (True, True), (False, True)):
                with self.subTest(chest_type=chest_type, active_self=active_self,
                                  parent_active=parent_active):
                    b, obj, _, _ = self.cached_gift_bridge()
                    b._uninstall()
                    b._h.pop("gift_guard")
                    resolve = b.mono.resolve

                    def resolve_getters(queries):
                        handles = resolve(queries)
                        for query in queries:
                            if query.get("method") in getters:
                                handles[query["key"]]["member"] = getters[query["method"]]
                        return handles

                    ks = E.keystone.Ks(E.keystone.KS_ARCH_X86, E.keystone.KS_MODE_64)
                    with patch.object(b.mono, "resolve", side_effect=resolve_getters), \
                            patch.object(E.keystone, "Ks", return_value=ks), \
                            patch.object(ks, "asm", wraps=ks.asm) as assembly:
                        self.assertTrue(b.install_gift())
                    source = assembly.call_args.args[0]
                    controller, game_object, boxed = (b.proc.alloc(64) for _ in range(3))
                    b.proc.write(obj + 24, struct.pack("<i", chest_type))
                    b.proc.write(obj + 40, struct.pack("<Q", controller))
                    b.proc.write(controller + 16, struct.pack("<Q", 0xCA7))
                    b.proc.write(controller + 24, struct.pack("<Q", game_object))
                    b.proc.write(game_object + 16, struct.pack("<Q", 0xCA7))
                    self.assertTrue(b.arm_gift(obj))
                    checked, invoked = [], []

                    def invoke(regs):
                        method = regs["rcx"]
                        if method == b._h["gift_guard"]["refresh"]["member"]:
                            self.assertEqual(regs["rdx"], controller)
                            regs["rax"] = 0
                        elif method in getters.values():
                            self.assertEqual(regs["rdx"], game_object)
                            checked.append(method)
                            # The lobby writes the child's own state; hiding the
                            # surrounding panel only changes hierarchy visibility.
                            value = (active_self if method == getters["get_activeSelf"]
                                     else active_self and parent_active)
                            b.proc.write(boxed + E.OBJ_HEADER, bytes((value,)))
                            regs["rax"] = boxed
                        else:
                            self.assertEqual(method, b._h["gift"]["click"]["member"])
                            self.assertEqual(regs["rdx"], obj)
                            self.assertEqual(len(checked), 1)
                            invoked.append(obj)
                            regs["rax"] = 0

                    forwarded, _ = run_gift_asm(source, b.proc, invoke)
                    stats = b.gift_stats()
                    self.assertEqual(len(checked), 1)
                    self.assertEqual(stats["done"], 1)
                    self.assertEqual(stats["ready"], int(active_self))
                    self.assertEqual(stats["invoked"], int(active_self))
                    self.assertEqual(invoked, [obj] if active_self else [])
                    self.assertEqual(forwarded, [(0xCA7, 0xA26)])

    def test_gift_arm_resets_previous_local_outcome_without_extra_writes_or_resolution(self):
        b, obj, _, _ = self.cached_gift_bridge()
        b.proc.write(b._gift_marker + E.G_INVOKED, struct.pack("<2Q", 1, 1))
        b.proc.events.clear()
        with patch.object(b.mono, "resolve", side_effect=AssertionError("cached metadata only")):
            self.assertTrue(b.arm_gift(obj))
            stats = b.gift_stats()
        self.assertEqual((stats["done"], stats["exception"], stats["result"],
                          stats["invoked"], stats["ready"]), (0, 0, 0, 0, 0))
        self.assertEqual(b.proc.events, [("write", b._gift_marker + E.G_DONE),
                                        ("write", b._gift_marker + E.G_RESET),
                                        ("write", b._gift_marker + E.G_ARMED)])

    def test_gift_arm_publishes_target_and_reset_before_armed_flag(self):
        b, obj, _, _ = self.cached_gift_bridge()
        b.proc.events.clear()
        self.assertTrue(b.arm_gift(obj))
        self.assertEqual(b.proc.events, [("write", b._gift_marker + E.G_DONE),
                                         ("write", b._gift_marker + E.G_RESET),
                                         ("write", b._gift_marker + E.G_ARMED)])
        stats = b.gift_stats()
        self.assertEqual((stats["armed"], stats["method"], stats["instance"]),
                         (1, b._h["gift"]["click"]["member"], obj))

    def test_gift_arm_rejects_changed_recipient_departure_and_destroyed_button(self):
        b, _, _ = self.member_bridge()
        b.install_gift()
        b._gift_vtable = 0x1234
        b._h["gift"].update(target={"offset": 32}, clicked={"offset": 56})
        user, obj = b.proc.alloc(64), b.proc.alloc(64)
        b.proc.write(user + 16, struct.pack("<Q", 0xABCD))
        b.proc.write(user + 52, struct.pack("<Q", 76561198000000001))
        b.proc.write(obj, struct.pack("<Q", b._gift_vtable))
        b.proc.write(obj + 16, struct.pack("<Q", 0xABCD))
        b.proc.write(obj + 32, struct.pack("<Q", user))
        sid = "76561198000000001"
        self.assertFalse(b.arm_gift(obj, steam_id="76561198000000003"))
        with patch.object(b, "_roster_ids", return_value=set()):
            self.assertFalse(b.arm_gift(obj, steam_id=sid))
        self.assertEqual(b.gift_stats()["armed"], 0)
        self.assertTrue(b.arm_gift(obj, steam_id=sid))
        self.assertEqual(b.gift_stats()["instance"], obj)
        b.cancel_gift()
        b.proc.write(obj + 16, bytes(8))
        self.assertFalse(b.arm_gift(obj, steam_id=sid))
        self.assertEqual(b.gift_stats()["armed"], 0)

    def test_teammates_refreshes_when_roster_changes_and_keeps_names(self):
        b = bridge()
        b._roster_ids = lambda: {"123", "456"}
        b._gift_scan_at = 99
        b._teammate_names = {"123": "同名", "789": "已离队"}
        b._steam_names = Mock()
        b._steam_names.read.return_value = {}
        b.gift_buttons = lambda: []
        self.assertEqual(b.teammates(), [{"steam_id": "123", "name": "同名"},
                                       {"steam_id": "456", "name": "队友 456"}])
        self.assertIsNone(b._gift_scan_at)
        self.assertNotIn("789", b._teammate_names)
        b._roster_ids = lambda: set()
        self.assertEqual(b.teammates(), [])
        self.assertFalse(b._gift_buttons)
        self.assertFalse(b._teammate_names)

    def test_teammate_names_come_from_steam_without_reading_ui_labels(self):
        b = bridge()
        b._roster_ids = lambda: {"123", "456"}
        b._steam_names = Mock()
        b._steam_names.read.return_value = {"123": "Alice", "456": "Cat", "789": "Not here"}
        b.gift_buttons = Mock(return_value=[])
        self.assertEqual(b.teammates(), [{"steam_id": "123", "name": "Alice"},
                                       {"steam_id": "456", "name": "Cat"}])
        self.assertNotIn("789", b._teammate_names)
        b._steam_names.read.assert_called_once_with({"123", "456"})
        self.assertEqual(b.proc.events, [])

    def test_unknown_teammate_names_retry_before_gift_scan_cache_expires(self):
        b = bridge()
        b._roster_ids = lambda: {"123"}
        b._steam_names = Mock()
        b._steam_names.read.side_effect = [{}, {"123": "Alice"}, {"123": "Renamed"}]
        b.gift_buttons = Mock(return_value=[])
        with patch.object(E.time, "monotonic", return_value=0):
            self.assertEqual(b.teammates()[0]["name"], "队友 123")
        with patch.object(E.time, "monotonic", return_value=1):
            self.assertEqual(b.teammates()[0]["name"], "队友 123")
        with patch.object(E.time, "monotonic", return_value=2):
            self.assertEqual(b.teammates()[0]["name"], "Alice")
        with patch.object(E.time, "monotonic", return_value=31):
            self.assertEqual(b.teammates()[0]["name"], "Alice")
        with patch.object(E.time, "monotonic", return_value=32):
            self.assertEqual(b.teammates()[0]["name"], "Renamed")
        self.assertEqual(b._steam_names.read.call_count, 3)

    def test_name_query_failure_keeps_roster_and_retries_without_a_placeholder_label(self):
        b = bridge()
        b._roster_ids = lambda: {"123", "456"}
        b._teammate_names = {"123": "Alice"}
        b._steam_names = Mock()
        b._steam_names.read.side_effect = [OSError("unavailable"), {"456": "Bob"}]
        b.gift_buttons = Mock(return_value=[])
        with patch.object(E.time, "monotonic", return_value=0):
            self.assertEqual([m["name"] for m in b.teammates()], ["Alice", "队友 456"])
        with patch.object(E.time, "monotonic", return_value=2):
            self.assertEqual([m["name"] for m in b.teammates()], ["Alice", "Bob"])

    def test_teammate_ids_returns_live_ids_without_name_or_flag_io(self):
        b = bridge()
        b._roster_ids = Mock(return_value={"123", "456"})
        b._refresh_teammate_names = Mock(side_effect=AssertionError("must not query Steam names"))
        b.refresh_gift_flags = Mock(side_effect=AssertionError("must not refresh chest flags"))
        self.assertEqual(b.teammate_ids(), {"123", "456"})
        b._roster_ids.assert_called_once_with()
        b._refresh_teammate_names.assert_not_called()
        b.refresh_gift_flags.assert_not_called()

    def test_cooldown_restores_original_and_idle_restore_does_not_resolve(self):
        b, shops, _ = cooldown_bridge()
        inst = shops[0]["instance"] + 24
        b.clear_cooldown(shops)
        self.assertEqual(b.proc.read(inst, 8), bytes(8))
        b.clear_cooldown([dict(shops[0], refresh=0, stock=0)])
        restored = b.restore_cooldown()
        self.assertEqual(restored[0]["now_refresh"], 900)
        self.assertEqual(b.proc.read(inst, 8), struct.pack("<ii", 900, 0))
        b.handles = lambda: self.fail("idle cleanup must not resolve Mono")
        self.assertEqual(b.restore_cooldown(), [])

    def test_cooldown_reads_live_values_instead_of_stale_snapshot(self):
        b, shops, _ = cooldown_bridge()
        normal = shops[0]
        addr = normal["instance"] + 24
        stale = dict(normal, refresh=0, stock=0)
        b.clear_cooldown([stale])
        self.assertEqual(b.proc.read(addr, 8), bytes(8))
        b.restore_cooldown()
        self.assertEqual(b.proc.read(addr, 8), struct.pack("<ii", 900, 0))

    def test_cooldown_does_not_write_during_opening_or_repeat_zero_writes(self):
        b, shops, _ = cooldown_bridge()
        normal = shops[0]
        addr = normal["instance"] + 24
        b.proc.write(addr + 8, b"\x01")
        b.proc.events.clear()
        b.clear_cooldown([normal])
        self.assertFalse(b._cooldowns)
        self.assertFalse(b.proc.events)
        b.proc.write(addr + 8, b"\x00")
        b.clear_cooldown([normal])
        b.proc.events.clear()
        b.clear_cooldown([normal])
        self.assertFalse(b.proc.events)

    def test_cooldown_ignores_replaced_instances_when_pinning_and_restoring(self):
        b, shops, statics = cooldown_bridge()
        old = shops[0]["instance"]
        b.clear_cooldown([shops[0]])
        replacement = b.proc.alloc(40)
        b.proc.write(replacement + 24, struct.pack("<ii", 1800, 60))
        b.proc.write(statics, struct.pack("<Q", replacement))
        b.proc.events.clear()
        b.clear_cooldown([shops[0]])
        b.restore_cooldown()
        self.assertFalse(b._cooldowns)
        self.assertFalse(b.proc.events)
        self.assertEqual(b.proc.read(old + 24, 8), bytes(8))
        self.assertEqual(b.proc.read(replacement + 24, 8), struct.pack("<ii", 1800, 60))

    def test_cooldown_restore_failure_does_not_block_the_other_shop(self):
        b, shops, _ = cooldown_bridge()
        b.clear_cooldown(shops)
        failed = shops[0]["instance"] + 24
        write = b.proc.write

        def fail_normal(addr, data):
            if addr == failed:
                raise OSError("temporary write failure")
            write(addr, data)

        with patch.object(b.proc, "write", side_effect=fail_normal):
            with self.assertRaisesRegex(Exception, "temporary write failure"):
                b.restore_cooldown()
        self.assertEqual(b.proc.read(shops[1]["instance"] + 24, 4), struct.pack("<i", 900))
        self.assertEqual(set(b._cooldowns), {failed})
        b.restore_cooldown()
        self.assertFalse(b._cooldowns)
        self.assertEqual(b.proc.read(failed, 4), struct.pack("<i", 900))

    def test_batched_state_preserves_shop_fields_and_balance(self):
        b = bridge()
        normal, emote = b.proc.alloc(32), b.proc.alloc(32)
        normal_item, emote_item, pets = (b.proc.alloc(8) for _ in range(3))
        h = {key: {"offset": offset} for key, offset in
             (("ready", 0), ("opening", 1), ("stock", 4),
              ("_stockRefreshTime", 8), ("_shopItem", 16),
              ("Price", 0), ("waiting", 4), ("gained", 0), ("spent", 4))}
        b.handles = lambda: h
        objects = {"shop": normal, "shop_emote": emote, "pets": pets}
        b._static_obj = objects.__getitem__
        b.proc.write(normal, struct.pack("<BB2xii4xQ", 1, 0, 30, 900, normal_item))
        b.proc.write(emote, struct.pack("<BB2xii4xQ", 0, 1, 45, 1800, emote_item))
        b.proc.write(normal_item, struct.pack("<i", 2000))
        b.proc.write(emote_item, struct.pack("<i", 1000))
        b.proc.write(emote_item + 4, b"\x01")
        b.proc.write(pets, struct.pack("<ii", 1500, 500))
        with patch.object(b.proc, "read", wraps=b.proc.read) as reads:
            state = b.state()
        self.assertEqual(reads.call_count, 5)
        self.assertEqual((state["balance"], state["gained"], state["spent"]), (1000, 1500, 500))
        self.assertEqual((state["ready"], state["opening"], state["stock"]), (True, False, 30))
        self.assertEqual([(s["name"], s["price"], s["refresh"]) for s in state["shops"]],
                         [("normal", 2000, 900), ("emote", 1000, 1800)])
        self.assertTrue(state["shops"][1]["opening"])
        self.assertFalse(state["shops"][0]["waiting_for_server"])
        self.assertTrue(state["shops"][1]["waiting_for_server"])

    def test_pets_snapshot_reads_initialization_and_counters_without_writes(self):
        b = bridge()
        pets = b.proc.alloc(17)
        b.handles = lambda: {"gained": {"offset": 0}, "spent": {"offset": 4}}
        b._h["pets_status"] = {
            "initialized": {"offset": 16}, "achievement": {"offset": 8}}
        b._static_obj = lambda key: pets
        b.proc.write(pets, struct.pack("<iii4xB", 1500, 500, 1700, 1))
        b.proc.events.clear()
        self.assertEqual(b.pets_state(), {
            "pets": pets, "initialized": True, "gained": 1500,
            "achievement": 1700, "spent": 500, "balance": 1000})
        self.assertFalse(b.proc.events)
        b.proc.mem[pets][16] = 0
        self.assertFalse(b.pets_state()["initialized"])
        self.assertFalse(b.proc.events)
        b._static_obj = Mock(side_effect=[pets, pets + 100])
        with self.assertRaisesRegex(RuntimeError, "instance changed"):
            b.pets_state()

    def test_arm_publishes_target_before_flag_in_two_writes(self):
        b = bridge()
        b.install()
        b.handles = lambda: {"onclick": {"member": 0x1234}}
        b.proc.events.clear()
        self.assertTrue(b.arm(0x5678))
        self.assertEqual([addr for op, addr in b.proc.events if op == "write"],
                         [b._marker + E.M_CLICKED, b._marker + E.M_ARMED])
        stats = b.stats()
        self.assertEqual((stats["armed"], stats["method"], stats["instance"]),
                         (1, 0x1234, 0x5678))
        b.cancel_open()
        self.assertEqual(b.stats()["armed"], 0)


if __name__ == "__main__":
    unittest.main()
