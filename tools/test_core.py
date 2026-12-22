"""Pure mock regressions; run explicitly with python -B tools/test_core.py."""
import ctypes
import struct
import sys
import unittest
from unittest.mock import Mock, call, patch

# Do not load the assembler DLL or create a real RemoteProcess in these tests.
with patch.dict(sys.modules, {"keystone": Mock(KS_ARCH_X86=4, KS_MODE_64=8)}):
    import bongo_core as core


class CoreTests(unittest.TestCase):
    def setUp(self):
        pending = patch.dict(core.RemoteProcess._pending_calls, clear=True)
        pending.start()
        self.addCleanup(pending.stop)
        guard = patch.object(ctypes, "WinDLL", side_effect=AssertionError("host API forbidden"))
        guard.start()
        self.addCleanup(guard.stop)
        errors = patch.object(ctypes, "get_last_error", return_value=5)
        errors.start()
        self.addCleanup(errors.stop)
        assembler = patch.object(core.keystone, "Ks")
        self.ks = assembler.start()
        self.addCleanup(assembler.stop)
        self.ks.return_value.asm.return_value = ([0x90, 0xC3], 2)

    def resolver(self):
        resolver = object.__new__(core.MonoResolver)
        resolver.proc = Mock()
        resolver.proc.alloc.side_effect = [0x10000, 0x20000, 0x30000]
        resolver.proc.read_u64.return_value = 0xABCDEF
        resolver.mono_base = 0x100000
        resolver.domain = 0xABCDEF
        names = ("mono_get_root_domain", "mono_thread_attach", "mono_image_loaded",
                 "mono_class_from_name", "mono_class_get_method_from_name",
                 "mono_compile_method", "mono_class_get_field_from_name",
                 "mono_field_get_offset", "mono_class_vtable",
                 "mono_vtable_get_static_field_data", "mono_object_get_class",
                 "mono_class_get_element_class")
        resolver.rvas = {name: 0x100 + i * 16 for i, name in enumerate(names)}
        return resolver

    def test_memory_requires_full_transfers_without_protection_changes(self):
        proc = object.__new__(core.RemoteProcess)
        proc.handle = 123
        proc.k32 = Mock()
        for operation in ("read", "write"):
            for ok, transferred in ((True, 4), (True, 2), (False, 0)):
                with self.subTest(operation=operation, ok=ok, transferred=transferred):
                    def transfer(handle, address, buffer, size, count):
                        self.assertEqual((handle.value, address.value, size), (123, 0x4000, 4))
                        if operation == "read":
                            buffer.raw = b"test"
                        else:
                            self.assertEqual(buffer.raw, b"test")
                        count._obj.value = transferred
                        return ok

                    api = proc.k32.ReadProcessMemory if operation == "read" else proc.k32.WriteProcessMemory
                    api.side_effect = transfer
                    args = (0x4000, 4 if operation == "read" else b"test")
                    if ok and transferred == 4:
                        result = getattr(proc, operation)(*args)
                        self.assertEqual(result, b"test" if operation == "read" else None)
                    else:
                        with self.assertRaises(OSError):
                            getattr(proc, operation)(*args)
        proc.k32.VirtualProtectEx.assert_not_called()

    def test_run_thread_keeps_unconfirmed_handles_until_completion(self):
        for wait in (0, 0x102, 0xFFFFFFFF):
            with self.subTest(wait=wait):
                proc = object.__new__(core.RemoteProcess)
                proc.handle = 123
                proc.k32 = Mock()
                proc.k32.CreateRemoteThread.return_value = 456
                proc.k32.WaitForSingleObject.return_value = wait
                if wait == 0:
                    self.assertTrue(proc.run_thread(0x1000, 0x2000, 25))
                else:
                    with self.assertRaises(TimeoutError):
                        proc.run_thread(0x1000, 0x2000, 25)
                proc.k32.CreateRemoteThread.assert_called_once()
                proc.k32.WaitForSingleObject.assert_called_once()
                args = proc.k32.WaitForSingleObject.call_args.args
                self.assertEqual((args[0].value, args[1]), (456, 25))
                if wait == 0:
                    self.assertEqual(proc.k32.CloseHandle.call_args.args[0].value, 456)
                    proc.k32.CloseHandle.assert_called_once()
                else:
                    proc.k32.CloseHandle.assert_not_called()
                    self.assertIs(core.RemoteProcess._pending_calls[proc], proc)
                    core.RemoteProcess._pending_calls.clear()
                proc.k32.TerminateThread.assert_not_called()

    def test_process_lifetime_query_is_nonblocking_and_requires_sync_access(self):
        self.assertTrue(core.ACCESS & 0x100000)
        proc = object.__new__(core.RemoteProcess)
        proc.handle = 123
        for wait, running in ((0, False), (0x102, True), (0xFFFFFFFF, None)):
            with self.subTest(wait=wait):
                proc.k32 = Mock()
                proc.k32.WaitForSingleObject.return_value = wait
                if running is None:
                    with self.assertRaises(OSError):
                        proc.is_running()
                else:
                    self.assertEqual(proc.is_running(), running)
                args = proc.k32.WaitForSingleObject.call_args.args
                self.assertEqual((args[0].value, args[1]), (123, 0))
                proc.k32.CloseHandle.assert_not_called()
        proc.k32.reset_mock()
        proc.handle = None
        self.assertFalse(proc.is_running())
        proc.k32.WaitForSingleObject.assert_not_called()

    def test_thread_creation_failure_is_not_retried(self):
        self.assertTrue(core.ACCESS & 0x0002)
        proc = object.__new__(core.RemoteProcess)
        proc.handle = 123
        proc.k32 = Mock()
        proc.k32.CreateRemoteThread.return_value = None
        with self.assertRaises(OSError):
            proc.run_thread(0x1000, 0)
        proc.k32.CreateRemoteThread.assert_called_once()
        proc.k32.WaitForSingleObject.assert_not_called()
        proc.k32.CloseHandle.assert_not_called()

    def pending_proc(self, handle=123, key=(42, 100)):
        proc = object.__new__(core.RemoteProcess)
        proc.handle = handle
        proc._resource_key = key
        proc._pending_thread = None
        proc._pending_pages = set()
        proc._close_requested = False
        proc.k32 = Mock()
        proc.k32.CreateRemoteThread.return_value = 456
        proc.k32.WaitForSingleObject.return_value = 0x102
        proc.k32.VirtualFreeEx.return_value = True
        proc.k32.VirtualAllocEx.return_value = 0x3000
        return proc

    def test_timeout_blocks_reconnect_queries_and_reaps_after_completion(self):
        original = self.pending_proc()
        with self.assertRaises(TimeoutError):
            original.run_thread(0x1000, 0x2000, 25)
        original.retain_until_complete((0x1000, 0x2000))
        original.close()
        self.assertEqual(original.handle, 123)
        original.k32.CloseHandle.assert_not_called()
        reconnect = self.pending_proc(handle=789)
        for _ in range(100):
            with self.assertRaisesRegex(RuntimeError, "still running"):
                reconnect.alloc(128)
            with self.assertRaisesRegex(RuntimeError, "still running"):
                reconnect.run_thread(0x4000, 0)
        reconnect.k32.VirtualAllocEx.assert_not_called()
        reconnect.k32.CreateRemoteThread.assert_not_called()
        original.k32.CreateRemoteThread.assert_called_once()
        original.k32.WaitForSingleObject.side_effect = (
            lambda handle, timeout: 0 if handle.value == 456 else 0x102)
        self.assertEqual(reconnect.alloc(128), 0x3000)
        self.assertIsNone(original.handle)
        self.assertFalse(core.RemoteProcess._pending_calls)
        self.assertEqual(original.k32.VirtualFreeEx.call_count, 2)
        self.assertEqual([c.args[0].value for c in original.k32.CloseHandle.call_args_list],
                         [456, 123])

    def test_exited_process_releases_pending_handles_without_freeing_addresses(self):
        proc = self.pending_proc()
        with self.assertRaises(TimeoutError):
            proc.run_thread(0x1000, 0x2000, 25)
        proc.retain_until_complete((0x1000, 0x2000))
        proc.k32.WaitForSingleObject.return_value = 0
        proc.close()
        proc.k32.VirtualFreeEx.assert_not_called()
        self.assertIsNone(proc.handle)
        self.assertFalse(core.RemoteProcess._pending_calls)
        self.assertEqual(proc.k32.CloseHandle.call_count, 2)

    def test_failed_pending_free_is_retried_before_new_queries(self):
        proc = self.pending_proc()
        with self.assertRaises(TimeoutError):
            proc.run_thread(0x1000, 0, 25)
        proc.retain_until_complete((0x1000,))
        proc.k32.WaitForSingleObject.side_effect = (
            lambda handle, timeout: 0 if handle.value == 456 else 0x102)
        proc.k32.VirtualFreeEx.return_value = False
        reconnect = self.pending_proc(handle=789)
        with self.assertRaisesRegex(RuntimeError, "still running"):
            reconnect.alloc(128)
        self.assertEqual(proc._pending_pages, {0x1000})
        reconnect.k32.VirtualAllocEx.assert_not_called()
        proc.k32.VirtualFreeEx.return_value = True
        self.assertEqual(reconnect.alloc(128), 0x3000)
        self.assertFalse(core.RemoteProcess._pending_calls)

    def test_recycled_pid_does_not_block_a_new_game_process(self):
        proc = self.pending_proc()
        with self.assertRaises(TimeoutError):
            proc.run_thread(0x1000, 0, 25)
        replacement = self.pending_proc(handle=789, key=(42, 200))
        self.assertEqual(replacement.alloc(128), 0x3000)
        self.assertIs(core.RemoteProcess._pending_calls[(42, 100)], proc)

    def test_process_identity_uses_creation_time_and_closes_on_query_failure(self):
        api = Mock()
        api.OpenProcess.return_value = 123
        creation = [100]

        def times(handle, created, *unused):
            created._obj.dwLowDateTime = creation[0]
            created._obj.dwHighDateTime = 2
            return True

        api.GetProcessTimes.side_effect = times
        with patch.object(ctypes, "WinDLL", return_value=api):
            original = core.RemoteProcess(42)
            creation[0] = 200
            replacement = core.RemoteProcess(42)
            self.assertNotEqual(original.identity(), replacement.identity())
            original.close()
            replacement.close()
            api.GetProcessTimes.side_effect = None
            api.GetProcessTimes.return_value = False
            with self.assertRaisesRegex(OSError, "GetProcessTimes"):
                core.RemoteProcess(42)
        self.assertEqual(api.CloseHandle.call_count, 3)

    def test_root_domain_timeout_keeps_code_and_slot(self):
        resolver = self.resolver()
        resolver.proc.run_thread.side_effect = TimeoutError("wait unconfirmed")
        with self.assertRaises(TimeoutError):
            resolver._get_root_domain()
        self.assertEqual(resolver.proc.alloc.call_count, 2)
        resolver.proc.free.assert_not_called()
        resolver.proc.retain_until_complete.assert_called_once_with((0x10000, 0x20000))
        resolver.proc.read_u64.assert_not_called()

    def test_root_domain_cleans_partial_setup_and_completed_call(self):
        for failure in ("second_alloc", "assembly", "write", None):
            with self.subTest(failure=failure):
                resolver = self.resolver()
                self.ks.return_value.asm.side_effect = None
                if failure == "second_alloc":
                    resolver.proc.alloc.side_effect = [0x10000, OSError("alloc")]
                elif failure == "assembly":
                    self.ks.return_value.asm.side_effect = ValueError("assembly")
                elif failure == "write":
                    resolver.proc.write.side_effect = OSError("write")
                if failure:
                    with self.assertRaises((OSError, ValueError)):
                        resolver._get_root_domain()
                    resolver.proc.run_thread.assert_not_called()
                else:
                    self.assertEqual(resolver._get_root_domain(), 0xABCDEF)
                expected = [call(0x10000)]
                if failure != "second_alloc":
                    expected.append(call(0x20000))
                self.assertCountEqual(resolver.proc.free.call_args_list, expected)

    def test_resolve_packs_strings_sizes_code_and_preserves_results(self):
        resolver = self.resolver()
        payload = [0x90] * 0x1100
        self.ks.return_value.asm.return_value = (payload, len(payload))
        queries = [
            {"key": "method", "kind": "method", "namespace": "BongoCat", "class": "Shop", "method": "Open"},
            {"key": "field", "kind": "field", "namespace": "BongoCat", "class": "Shop", "field": "Stock", "static": True},
            {"key": "missing", "kind": "method", "class": "Missing", "method": "Open"},
        ]
        raw = bytearray(0x100)
        struct.pack_into("<QQQQ", raw, 0x40, 11, 12, 13, 0)
        struct.pack_into("<QQQQ", raw, 0x80, 21, 22, 23, 24)
        resolver.proc.read.return_value = bytes(raw)
        self.assertEqual(resolver.resolve(queries), {
            "method": {"class": 11, "member": 12, "offset": 13, "static_data": 0, "code": 13},
            "field": {"class": 21, "member": 22, "offset": 23, "static_data": 24, "code": 23},
            "missing": {"class": 0, "member": 0, "offset": 0, "static_data": 0, "code": 0},
        })
        strings = b"Assembly-CSharp\0BongoCat\0Shop\0Open\0Stock\0\0Missing\0"
        self.assertEqual(resolver.proc.alloc.call_args_list,
                         [call(len(raw)), call(len(strings)), call(len(payload))])
        self.assertEqual(resolver.proc.write.call_args_list,
                         [call(0x20000, strings), call(0x30000, bytes(payload))])
        asm = self.ks.return_value.asm.call_args.args[0]
        for text in (b"Open\0", b"Stock\0"):
            self.assertIn(f"mov rdx, 0x{0x20000 + strings.index(text):x}", asm)
        resolver.proc.run_thread.assert_called_once_with(0x30000, 0x10000)
        self.assertCountEqual(resolver.proc.free.call_args_list,
                              [call(0x10000), call(0x20000), call(0x30000)])

    def test_resolve_switches_assemblies_and_guards_missing_images(self):
        resolver = self.resolver()
        queries = [
            {"key": "a", "kind": "field", "class": "SteamUserData",
             "assembly": "Heathen.Steamworks", "field": "_mData"},
            {"key": "b", "kind": "class", "class": "Shop"},
        ]
        resolver.proc.read.return_value = bytes(0xC0)
        resolver.resolve(queries)
        strings = resolver.proc.write.call_args_list[0].args[1]
        self.assertIn(b"Heathen.Steamworks\0", strings)
        asm = self.ks.return_value.asm.call_args.args[0]
        self.assertEqual(asm.count(f"mov rax, 0x{resolver.addr('mono_image_loaded'):x}"), 3)
        self.assertIn("test rcx, rcx", asm)
        self.assertIn("je q40_done", asm)
        self.assertIn("je q80_done", asm)

    def test_resolve_fields_of_live_generic_object_and_array_element(self):
        resolver = self.resolver()
        resolver.proc.read.return_value = bytes(0xC0)
        resolver.resolve([
            {"key": "entries", "kind": "field", "object": 0xAABB, "field": "_entries"},
            {"key": "key", "kind": "field", "object": 0xCCDD,
             "element": True, "field": "key"},
        ])
        asm = self.ks.return_value.asm.call_args.args[0]
        self.assertIn("mov rcx, 0xaabb", asm)
        self.assertIn("mov rcx, 0xccdd", asm)
        self.assertEqual(asm.count(f"mov rax, 0x{resolver.addr('mono_object_get_class'):x}"), 2)
        self.assertIn(f"mov rax, 0x{resolver.addr('mono_class_get_element_class'):x}", asm)
        self.assertNotIn(f"mov rax, 0x{resolver.addr('mono_class_from_name'):x}", asm)

    def test_resolve_cleans_setup_failures_and_keeps_timeout_pages(self):
        query = [{"key": "x", "kind": "method", "class": "Shop", "method": "Open"}]
        for failure in ("second_alloc", "strings_write", "assembly", "code_alloc", "code_write", "thread_create", "timeout"):
            with self.subTest(failure=failure):
                resolver = self.resolver()
                self.ks.return_value.asm.side_effect = None
                allocated = [0x10000, 0x20000, 0x30000]
                if failure == "second_alloc":
                    resolver.proc.alloc.side_effect = [0x10000, OSError("alloc")]
                    allocated = allocated[:1]
                elif failure == "strings_write":
                    resolver.proc.write.side_effect = OSError("write")
                    allocated = allocated[:2]
                elif failure == "assembly":
                    self.ks.return_value.asm.side_effect = ValueError("assembly")
                    allocated = allocated[:2]
                elif failure == "code_alloc":
                    resolver.proc.alloc.side_effect = [0x10000, 0x20000, OSError("alloc")]
                    allocated = allocated[:2]
                elif failure == "code_write":
                    resolver.proc.write.side_effect = [None, OSError("write")]
                elif failure == "thread_create":
                    resolver.proc.run_thread.side_effect = OSError("thread")
                else:
                    resolver.proc.run_thread.side_effect = TimeoutError("wait")
                    allocated = []
                with self.assertRaises((OSError, ValueError)):
                    resolver.resolve(query)
                self.assertCountEqual(resolver.proc.free.call_args_list, [call(addr) for addr in allocated])
                resolver.proc.read.assert_not_called()

    @staticmethod
    def export_image(magic=0x20B, count=2):
        image = bytearray(0x20000)
        image[:2] = b"MZ"
        struct.pack_into("<I", image, 0x3C, 0x80)
        image[0x80:0x84] = b"PE\0\0"
        opt_size = 240 if magic == 0x20B else 224
        struct.pack_into("<H", image, 0x80 + 20, opt_size)
        struct.pack_into("<H", image, 0x98, magic)
        struct.pack_into("<I", image, 0x98 + 56, len(image))
        ddir = 112 if magic == 0x20B else 96
        struct.pack_into("<III", image, 0x98 + ddir - 4, 16, 0x1000, 40)
        struct.pack_into("<IIIII", image, 0x1000 + 20, count + 1, count, 0x2000, 0x4000, 0x6000)
        for i in range(count + 1):
            struct.pack_into("<I", image, 0x2000 + i * 4, 0x18000 + i * 8)
        for i in range(count):
            struct.pack_into("<I", image, 0x4000 + i * 4, 0x8000 + i * 32)
            struct.pack_into("<H", image, 0x6000 + i * 2, count - i)
            name = f"mono_{i}".encode() + b"\0"
            image[0x8000 + i * 32:0x8000 + i * 32 + len(name)] = name
        return image

    def test_exports_batch_arrays_and_use_name_ordinals(self):
        for magic in (0x10B, 0x20B):
            with self.subTest(magic=magic):
                image = self.export_image(magic, count=1000)
                proc = Mock()
                proc.read.side_effect = lambda addr, size: bytes(image[addr - 0x100000:addr - 0x100000 + size])
                expected = {f"mono_{i}": 0x18000 + (1000 - i) * 8 for i in range(1000)}
                self.assertEqual(core.remote_export_rvas(proc, 0x100000), expected)
                self.assertEqual(proc.read.call_count, 1007)
                for rva, size in ((0x2000, 4004), (0x4000, 4000), (0x6000, 2000)):
                    self.assertIn(call(0x100000 + rva, size), proc.read.call_args_list)

    def test_exports_reject_invalid_headers_arrays_and_ordinals(self):
        for failure in ("signature", "magic", "array", "ordinal"):
            with self.subTest(failure=failure):
                image = self.export_image()
                if failure == "signature":
                    image[:2] = b"??"
                elif failure == "magic":
                    struct.pack_into("<H", image, 0x98, 0x999)
                elif failure == "array":
                    struct.pack_into("<I", image, 0x1000 + 28, len(image) - 4)
                else:
                    struct.pack_into("<H", image, 0x6000, 3)
                proc = Mock()
                proc.read.side_effect = lambda addr, size: bytes(image[addr:addr + size])
                with self.assertRaises(RuntimeError):
                    core.remote_export_rvas(proc, 0)


if __name__ == "__main__":
    unittest.main()
