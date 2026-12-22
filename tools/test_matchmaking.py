"""Room selection, managed snapshots and loader verification without game I/O."""
from pathlib import Path
import random
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

import bongo_matchmaking as M
from test_steam import FakeProc, run_query


class RoomPickerTests(unittest.TestCase):
    def picker(self, seed=5):
        return M.RoomPicker(random.Random(seed))

    def test_candidate_pool_is_shuffled_without_duplicate_draws(self):
        picker = self.picker()
        rooms = list(range(1, 31))
        picker.update(rooms + rooms + [0, -1, 1 << 64, True, "1"], 100)
        result = [picker.choose(100) for _ in rooms]
        self.assertCountEqual(result, rooms)
        self.assertNotEqual(result, rooms)
        self.assertEqual(picker.choose(100), 0)
        self.assertEqual(picker.total, len(rooms))

    def test_fresh_rooms_are_preferred_and_recent_visits_survive_pool_refresh(self):
        picker = self.picker()
        picker.entered(1, 100)
        picker.update([1, 2], 101)
        self.assertEqual(picker.skipped, 1)
        self.assertEqual(picker.choose(101), 2)
        self.assertEqual(picker.choose(101), 0)
        picker.clear_pool()
        picker.update([1], 102)
        self.assertEqual(picker.choose(102), 0)
        picker.update([1], 100 + M.VISIT_COOLDOWN)
        self.assertEqual(picker.choose(100 + M.VISIT_COOLDOWN), 1)

    def test_expired_visits_do_not_displace_new_rooms(self):
        picker = self.picker()
        picker.entered(1, 0)
        picker.entered(2, 10)
        picker.update([1, 2, 3], 1000)
        self.assertEqual(picker.choose(1000), 3)
        self.assertEqual(picker.choose(1000), 1)
        self.assertEqual(picker.choose(1000), 2)

    def test_failed_targets_are_temporarily_excluded_without_marking_a_visit(self):
        picker = self.picker()
        picker.rejected(1, 100)
        picker.update([1, 2], 101)
        self.assertEqual(picker.choose(101), 2)
        self.assertEqual(picker.choose(101), 0)
        self.assertNotIn(1, picker.visited)
        picker.update([1], 100 + M.FAILURE_COOLDOWN)
        self.assertEqual(picker.choose(100 + M.FAILURE_COOLDOWN), 1)
        self.assertFalse(picker.failed)

    def test_stale_candidate_ids_are_not_joined(self):
        picker = self.picker()
        picker.update([1], 100)
        self.assertEqual(picker.choose(100 + M.POOL_TTL), 0)
        self.assertFalse(picker.pool)

    def test_history_is_bounded_and_revisits_move_to_the_end(self):
        picker = self.picker()
        with patch.object(M, "HISTORY_LIMIT", 3):
            for room in (1, 2, 3, 1, 4):
                picker.entered(room, room * 10)
        self.assertEqual(list(picker.visited), [3, 1, 4])

    def test_system_random_is_the_production_default(self):
        self.assertIsInstance(M.RoomPicker().rng, random.SystemRandom)


class ManagedSnapshotTests(unittest.TestCase):
    def reader(self, state=2, rooms=(100, 200)):
        proc = FakeProc()
        proc.read_u64 = lambda address: struct.unpack("<Q", proc.read(address, 8))[0]
        slot = proc.alloc(8)
        instance = proc.alloc(64)
        array = proc.alloc(32 + len(rooms) * 8)
        proc.write(slot, struct.pack("<Q", instance))
        proc.write(instance + 16, struct.pack("<i", state))
        proc.write(instance + 24, struct.pack("<Q", array))
        proc.write(array + 24, struct.pack("<Q", len(rooms)))
        if rooms:
            proc.write(array + 32, struct.pack(f"<{len(rooms)}Q", *rooms))
        reader = M.ManagedMatchmaking(proc, Mock())
        reader.handles = {
            "Instance": {"static_data": slot, "offset": 0},
            "State": {"offset": 16},
            "Results": {"static_data": instance, "offset": 24},
            "Error": {"static_data": instance, "offset": 32}, "Target": {"offset": 40},
            "Begin": {"member": 0xB100}, "Join": {"member": 0xB200},
            "Cancel": {"member": 0xB300},
        }
        return reader, proc, instance, array

    def test_pending_and_complete_results_have_distinct_states(self):
        for state in (0, 1):
            reader, _, _, _ = self.reader(state)
            self.assertIsNone(reader.result())
        reader, _, _, _ = self.reader()
        self.assertEqual(reader.result(), [100, 200])
        reader, _, _, _ = self.reader(rooms=())
        self.assertEqual(reader.result(), [])

    def test_search_error_and_invalid_state_do_not_become_an_empty_pool(self):
        for state in (3, 4, -1):
            reader, _, _, _ = self.reader(state)
            with self.assertRaises(RuntimeError):
                reader.result()

    def test_oversized_missing_and_changing_arrays_are_rejected(self):
        reader, proc, instance, array = self.reader()
        proc.write(array + 24, struct.pack("<Q", M.MAX_ROOMS + 1))
        with self.assertRaisesRegex(RuntimeError, "count"):
            reader.result()
        proc.write(instance + 24, bytes(8))
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            reader.result()
        reader, proc, instance, array = self.reader()
        original = proc.read
        def read(address, size):
            result = original(address, size)
            if address == array + 32:
                proc.write(instance + 16, struct.pack("<i", 1))
            return result
        proc.read = read
        with self.assertRaisesRegex(RuntimeError, "changed"):
            reader.result()

    def test_only_an_explicit_valid_target_is_written_before_join(self):
        reader, proc, instance, _ = self.reader()
        for target in (0, -1, 1 << 64, True, "1"):
            with self.assertRaises(ValueError):
                reader.request("Join", target)
        self.assertEqual(proc.read_u64(instance + 40), 0)
        self.assertEqual(reader.request("Join", 987), (0xB200, instance))
        self.assertEqual(proc.read_u64(instance + 40), 987)
        self.assertEqual(reader.request("Begin"), (0xB100, instance))

    def test_packaged_and_source_assembly_paths(self):
        self.assertEqual(M.ManagedMatchmaking.assembly_path(),
                         Path(M.__file__).resolve().parent / "managed" / "BongoMatchmaking.dll")
        with patch.object(M.sys, "_MEIPASS", "C:/fake-package", create=True):
            self.assertEqual(M.ManagedMatchmaking.assembly_path(),
                             Path("C:/fake-package/managed/BongoMatchmaking.dll"))

    def test_missing_assembly_does_not_execute_remote_code(self):
        proc = FakeProc()
        reader = M.ManagedMatchmaking(proc, Mock())
        with patch.object(reader, "assembly_path", return_value=Path("missing-module.dll")):
            with self.assertRaisesRegex(RuntimeError, "missing"):
                reader.load()
        proc.run_thread.assert_not_called()
        self.assertFalse(proc.memory)


class ManagedLoaderTests(unittest.TestCase):
    def exercise(self, failure=None, timeout=False, cancel=False):
        import bongo_core as core
        reader, proc, instance, _ = ManagedSnapshotTests().reader()
        expected_handles = reader.handles
        for handle in expected_handles.values():
            handle.setdefault("member", 1)
        if not cancel:
            reader.handles = None
        mono = reader.mono
        exports = dict(zip((
            "mono_thread_attach", "mono_domain_assembly_open", "mono_assembly_get_image",
            "mono_class_from_name", "mono_class_get_method_from_name", "mono_runtime_invoke",
        ), range(0xA100, 0xA700, 0x100)))
        mono.domain = 0xD000
        mono.addr.side_effect = exports.__getitem__
        mono.resolve.return_value = expected_handles
        calls = []
        sources = []
        scratch = set(proc.memory)

        def string(pointer):
            data = bytearray()
            while True:
                char = proc.read(pointer + len(data), 1)
                if char == b"\0":
                    return data.decode("utf-8")
                data.extend(char)

        def invoke(target, regs):
            name = next(name for name, address in exports.items() if address == target)
            calls.append(name)
            if name == "mono_thread_attach":
                self.assertEqual(regs["rcx"], mono.domain)
                result = 0xD001
            elif name == "mono_domain_assembly_open":
                self.assertEqual(regs["rcx"], mono.domain)
                self.assertTrue(string(regs["rdx"]).endswith("BongoMatchmaking.dll"))
                result = 0xA55
            elif name == "mono_assembly_get_image":
                self.assertEqual(regs["rcx"], 0xA55)
                result = 0xA56
            elif name == "mono_class_from_name":
                self.assertEqual(regs["rcx"], 0xA56)
                self.assertEqual((string(regs["rdx"]), string(regs["r8"])),
                                 (reader.NAMESPACE, reader.CLASS))
                result = 0xA57
            elif name == "mono_class_get_method_from_name":
                self.assertEqual(regs["rcx"], 0xA57)
                self.assertEqual(string(regs["rdx"]), "Initialize")
                self.assertEqual(regs["r8"], 0)
                result = 0xA58
            else:
                self.assertEqual(regs["rcx"], 0xB300 if cancel else 0xA58)
                self.assertEqual(regs["rdx"], instance if cancel else 0)
                self.assertEqual(regs["r8"], 0)
                proc.write(regs["r9"], struct.pack("<Q", 0xE11 if failure == "managed" else 0))
                result = 0
            regs["rax"] = 0 if failure == name else result

        ks = core.keystone.Ks(core.keystone.KS_ARCH_X86, core.keystone.KS_MODE_64)
        def assemble(source):
            sources.append(source)
            return ks.asm(source)
        def execute(_, context):
            if timeout:
                raise TimeoutError("unconfirmed remote initialization")
            run_query(sources[-1], proc, context, invoke)
        proc.run_thread.side_effect = execute
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "BongoMatchmaking.dll"
            path.write_bytes(b"fixture")
            with patch.object(reader, "assembly_path", return_value=path), \
                    patch.object(core.keystone, "Ks") as factory:
                factory.return_value.asm.side_effect = assemble
                operation = reader.cancel if cancel else reader.load
                if timeout:
                    with self.assertRaises(TimeoutError):
                        operation()
                elif failure:
                    with self.assertRaises(RuntimeError):
                        operation()
                else:
                    operation()
        if timeout:
            self.assertEqual(set(proc.memory) - scratch, proc.retained)
            self.assertEqual(len(proc.retained), 2 if cancel else 3)
        else:
            self.assertEqual(set(proc.memory), scratch)
        return reader, mono, calls

    def test_loader_uses_utf8_paths_guarded_lookups_and_a_static_initializer(self):
        reader, mono, calls = self.exercise()
        self.assertEqual(len(calls), 6)
        self.assertIsNotNone(reader.handles)
        mono.resolve.assert_called_once()
        queries = mono.resolve.call_args.args[0]
        self.assertEqual({q["key"] for q in queries if q.get("static")},
                         {"Instance", "Results", "Error"})

    def test_failed_mono_lookup_never_calls_a_dependent_null_handle(self):
        for failed, count in (
                ("mono_domain_assembly_open", 2), ("mono_assembly_get_image", 3),
                ("mono_class_from_name", 4), ("mono_class_get_method_from_name", 5)):
            with self.subTest(failed=failed):
                reader, mono, calls = self.exercise(failure=failed)
                self.assertEqual(len(calls), count)
                self.assertIsNone(reader.handles)
                mono.resolve.assert_not_called()

    def test_managed_initialization_exception_is_reported_without_publishing_handles(self):
        reader, mono, _ = self.exercise(failure="managed")
        self.assertIsNone(reader.handles)
        mono.resolve.assert_not_called()

    def test_unconfirmed_loader_or_cancel_keeps_all_remote_thread_pages(self):
        self.exercise(timeout=True)
        self.exercise(timeout=True, cancel=True)

    def test_cancel_invokes_only_the_initialized_receiver_without_steam_or_unity_calls(self):
        _, mono, calls = self.exercise(cancel=True)
        self.assertEqual(calls, ["mono_thread_attach", "mono_runtime_invoke"])
        mono.resolve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
