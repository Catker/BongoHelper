"""Exercise Steam name queries with fake memory and interpreted native calls."""
import re
import struct
import unittest
from unittest.mock import Mock, patch

import bongo_steam as S


BASE = 0x70000000
INTERFACE, NICKNAME, PERSONA, RELEASE = (BASE + n for n in (0x100, 0x200, 0x300, 0x400))
EXPORTS = dict(zip((
    "SteamAPI_SteamFriends_v018", "SteamAPI_ISteamFriends_GetPlayerNickname",
    "SteamAPI_ISteamFriends_GetFriendPersonaName", "SteamAPI_ReleaseCurrentThreadMemory",
), (0x100, 0x200, 0x300, 0x400)))


class FakeProc:
    def __init__(self):
        self.memory = {}
        self.freed = []
        self.next = 0x10000
        self.module_base = Mock(return_value=BASE)
        self.run_thread = Mock()
        self.poll_pending = Mock(return_value=False)
        self.retained = set()

    def retain_until_complete(self, pages):
        self.retained.update(pages)

    def alloc(self, size):
        address = self.next
        self.next += size + 0x1000
        self.memory[address] = bytearray(size)
        return address

    def block(self, address, size):
        for base, data in self.memory.items():
            if base <= address and address + size <= base + len(data):
                return data, address - base
        raise OSError(f"invalid fake address {address:#x}+{size}")

    def read(self, address, size):
        data, offset = self.block(address, size)
        return bytes(data[offset:offset + size])

    def write(self, address, value):
        data, offset = self.block(address, len(value))
        data[offset:offset + len(value)] = value

    def free(self, address):
        self.freed.append(address)
        del self.memory[address]


def run_query(source, proc, context, invoke):
    """Check Windows ABI, bounded copies and branch behavior without host I/O."""
    lines = [line.strip() for line in source.splitlines()]
    labels = {line[:-1]: i for i, line in enumerate(lines) if line.endswith(":")}
    regs = dict(rcx=context, rsp=0x800008, rbp=10, rbx=11, rsi=12, rdi=13, r12=14,
                rax=0, rdx=0, r8=0, r9=0)
    initial, stack, equal = dict(regs), [], False
    aliases = {"eax": "rax", "ecx": "rcx", "edx": "rdx",
               "r8d": "r8", "al": "rax"}

    def memory(operand):
        match = re.search(r"\[(\w+)(?: \+ (0x[0-9a-f]+|\d+))?\]", operand)
        return regs[match[1]] + int(match[2] or "0", 0)

    def value(operand):
        if "[" in operand:
            size = 1 if operand.startswith("byte ptr") else 8
            return int.from_bytes(proc.read(memory(operand), size), "little")
        if operand in aliases:
            return regs[aliases[operand]] & (255 if operand == "al" else 0xFFFFFFFF)
        return regs[operand] if operand in regs else int(operand, 0)

    def store(operand, result):
        if "[" in operand:
            size = 1 if operand.startswith("byte ptr") else 8
            proc.write(memory(operand), result.to_bytes(size, "little"))
        elif operand == "al":
            regs["rax"] = (regs["rax"] & ~255) | (result & 255)
        else:
            regs[aliases.get(operand, operand)] = result

    pc = 0
    for _ in range(100000):
        line = lines[pc]
        pc += 1
        if line.endswith(":"):
            continue
        op, _, arguments = line.partition(" ")
        args = arguments.split(", ")
        if op == "push":
            stack.append(value(args[0]))
            regs["rsp"] -= 8
        elif op == "pop":
            store(args[0], stack.pop())
            regs["rsp"] += 8
        elif op == "mov":
            store(args[0], value(args[1]))
        elif op == "lea":
            store(args[0], memory(args[1]))
        elif op in ("sub", "add"):
            store(args[0], value(args[0]) + (-1 if op == "sub" else 1) * value(args[1]))
        elif op in ("inc", "dec"):
            result = value(args[0]) + (1 if op == "inc" else -1)
            store(args[0], result)
            equal = result == 0
        elif op == "xor":
            store(args[0], value(args[0]) ^ value(args[1]))
        elif op in ("test", "cmp"):
            left, right = map(value, args)
            equal = (left & right) == 0 if op == "test" else left == right
        elif op in ("je", "jne"):
            if equal == (op == "je"):
                pc = labels[args[0]]
        elif op == "call":
            assert regs["rsp"] % 16 == 0, "unaligned Windows x64 stack"
            invoke(value(args[0]), regs)
            for register in ("rcx", "rdx", "r8", "r9"):
                regs[register] = 0xBAD
        elif op == "ret":
            break
        else:
            raise AssertionError(line)
    else:
        raise AssertionError("native copy did not terminate")
    for register in ("rbp", "rbx", "rsi", "rdi", "r12", "rsp"):
        assert regs[register] == initial[register], f"{register} was not restored"


class SteamLobbyChestTests(unittest.TestCase):
    exports = {
        "SteamAPI_SteamMatchmaking_v009": 0x100,
        "SteamAPI_ISteamMatchmaking_GetLobbyMemberData": 0x200,
        "SteamAPI_ReleaseCurrentThreadMemory": 0x400,
    }

    def query(self, values, interface=0xCA7):
        proc = FakeProc()
        reader = S.SteamLobbyChests(proc)
        strings, calls = {}, []
        for key, value in values.items():
            if value is not None:
                raw = value.encode("ascii") + b"\0"
                address = proc.alloc(len(raw))
                proc.write(address, raw)
                strings[key] = address
        scratch = set(proc.memory)

        def invoke(target, regs):
            calls.append(target)
            if target == INTERFACE:
                regs["rax"] = interface
            elif target == NICKNAME:
                self.assertEqual(regs["rcx"], interface)
                key = bytes(proc.read(regs["r9"], 18)).split(b"\0")[0].decode()
                request = (regs["rdx"], str(regs["r8"]), S.CHEST_KEYS.index(key))
                self.assertIn(request, values)
                regs["rax"] = strings.get(request, 0)
            else:
                self.assertEqual(target, RELEASE)
                for address in strings.values():
                    proc.write(address, bytes(len(proc.memory[address])))
                regs["rax"] = 0

        ks = S.keystone.Ks(S.keystone.KS_ARCH_X86, S.keystone.KS_MODE_64)
        with patch.object(S, "remote_export_rvas", return_value=self.exports), \
                patch.object(S.keystone, "Ks", return_value=ks), \
                patch.object(ks, "asm", wraps=ks.asm) as assembly:
            proc.run_thread.side_effect = lambda _, context: run_query(
                assembly.call_args.args[0], proc, context, invoke)
            result = reader.read(list(values) + list(values))
        self.assertEqual(set(proc.memory), scratch)
        self.assertEqual(len(proc.freed), 2)
        self.assertEqual(calls[-1], RELEASE)
        return result, calls

    def test_batch_reads_both_types_and_lobbies_before_releasing_steam_strings(self):
        values = {(100, "123", 0): "true", (100, "123", 1): "false",
                  (200, "456", 0): " TRUE ", (200, "456", 1): "False"}
        result, calls = self.query(values)
        self.assertEqual(result, {key: value.strip().lower() == "true"
                                  for key, value in values.items()})
        self.assertEqual(calls, [INTERFACE] + [NICKNAME] * 4 + [RELEASE])

    def test_missing_null_invalid_and_overlong_ready_values_remain_unknown(self):
        values = {(100, "123", i % 2): text
                  for i, text in enumerate(("true", "false"))}
        for value in (None, "", "maybe", "t" * (S.CHEST_BYTES + 2)):
            with self.subTest(value=value):
                values[(200, "456", 0)] = value
                result, _ = self.query(values)
                self.assertNotIn((200, "456", 0), result)
                self.assertEqual(result[(100, "123", 0)], True)
                self.assertEqual(result[(100, "123", 1)], False)
        result, calls = self.query(values, interface=0)
        self.assertEqual(result, {})
        self.assertEqual(calls, [INTERFACE, RELEASE])

    def test_empty_and_invalid_requests_do_not_allocate_or_query(self):
        proc = FakeProc()
        reader = S.SteamLobbyChests(proc)
        self.assertEqual(reader.read([]), {})
        for request in ((0, "123", 0), (1 << 64, "123", 0), (1, "0", 0),
                        (1, "-1", 0), (1, str(1 << 64), 0), (1, "bad", 0), (1, "123", 2)):
            with self.subTest(request=request), self.assertRaises(ValueError):
                reader.read([request])
        self.assertFalse(proc.memory)
        proc.module_base.assert_not_called()
        proc.run_thread.assert_not_called()

    def test_missing_exports_fail_before_allocating(self):
        for name in self.exports:
            with self.subTest(name=name):
                proc = FakeProc()
                exports = {key: value for key, value in self.exports.items() if key != name}
                with patch.object(S, "remote_export_rvas", return_value=exports):
                    with self.assertRaises(RuntimeError):
                        S.SteamLobbyChests(proc).read([(100, "123", 0)])
                self.assertFalse(proc.memory)
                proc.run_thread.assert_not_called()

    def test_timeout_retains_pages_blocks_reentry_and_recovers_after_completion(self):
        proc = FakeProc()
        reader = S.SteamLobbyChests(proc)
        proc.run_thread.side_effect = TimeoutError("still running")
        with patch.object(S, "remote_export_rvas", return_value=self.exports):
            with self.assertRaises(TimeoutError):
                reader.read([(100, "123", 0)])
            self.assertEqual(set(proc.memory), proc.retained)
            self.assertEqual(len(proc.retained), 2)
            with self.assertRaisesRegex(RuntimeError, "previous Steam lobby query"):
                reader.read([(100, "123", 0)])
            self.assertEqual(proc.run_thread.call_count, 1)
            proc.poll_pending.return_value = True
            proc.run_thread.side_effect = None
            self.assertEqual(reader.read([(100, "123", 0)]), {})
            self.assertEqual(proc.run_thread.call_count, 2)
            self.assertEqual(set(proc.memory), proc.retained)


class SteamNameTests(unittest.TestCase):
    def query(self, ids, nicknames=None, personas=None, interface=0xCA7):
        proc = FakeProc()
        reader = S.SteamNames(proc)
        calls = []
        strings = {}
        for kind, entries in ((NICKNAME, nicknames or {}), (PERSONA, personas or {})):
            for sid, text in entries.items():
                raw = text.encode("utf-8") + b"\0"
                address = proc.alloc(len(raw))
                proc.write(address, raw)
                strings[kind, sid] = address
        scratch = set(proc.memory)

        def invoke(target, regs):
            calls.append((target, regs["rcx"], regs["rdx"]))
            if target == INTERFACE:
                regs["rax"] = interface
            elif target in (NICKNAME, PERSONA):
                self.assertEqual(regs["rcx"], interface)
                self.assertIn(str(regs["rdx"]), ids)
                regs["rax"] = strings.get((target, str(regs["rdx"])), 0)
            else:
                self.assertEqual(target, RELEASE)
                # Steam can invalidate its returned pointers after the query.
                for address in strings.values():
                    proc.write(address, bytes(len(proc.memory[address])))
                regs["rax"] = 0

        ks = S.keystone.Ks(S.keystone.KS_ARCH_X86, S.keystone.KS_MODE_64)
        with patch.object(S, "remote_export_rvas", return_value=EXPORTS), \
                patch.object(S.keystone, "Ks", return_value=ks), \
                patch.object(ks, "asm", wraps=ks.asm) as assembly:
            proc.run_thread.side_effect = lambda _, context: run_query(
                assembly.call_args.args[0], proc, context, invoke)
            result = reader.read(ids)
        self.assertEqual(set(proc.memory), scratch)
        self.assertEqual(len(proc.freed), 2)
        self.assertEqual(calls[-1][0], RELEASE)
        return result, calls

    def test_prefers_friend_nickname_and_copies_unicode_before_steam_releases_memory(self):
        result, calls = self.query(
            {"123", "456"}, {"123": "\u961f\u53cb \U0001f431"},
            {"123": "Account name", "456": "\u73a9\u5bb6\u4e8c"})
        self.assertEqual(result, {"123": "\u961f\u53cb \U0001f431", "456": "\u73a9\u5bb6\u4e8c"})
        self.assertNotIn((PERSONA, 0xCA7, 123), calls)
        self.assertIn((PERSONA, 0xCA7, 456), calls)

    def test_empty_nickname_falls_back_and_real_cat_name_is_valid(self):
        result, _ = self.query({"123", "456"}, {"123": "", "456": "Cat"},
                               {"123": "Alice", "456": "Bob"})
        self.assertEqual(result, {"123": "Alice", "456": "Cat"})

    def test_unknown_null_and_overlong_names_are_not_cached_or_copied_past_the_buffer(self):
        result, _ = self.query(
            {"123", "456", "789", "999"},
            personas={"123": "[unknown]", "456": "X" * (S.NAME_BYTES + 100),
                      "789": "valid"})
        self.assertEqual(result, {"789": "valid"})

    def test_missing_interface_skips_name_calls_and_releases_thread_memory(self):
        result, calls = self.query({"123"}, interface=0)
        self.assertEqual(result, {})
        self.assertEqual([target for target, _, _ in calls], [INTERFACE, RELEASE])

    def test_empty_and_invalid_ids_do_not_allocate_or_call_steam(self):
        proc = FakeProc()
        reader = S.SteamNames(proc)
        self.assertEqual(reader.read([]), {})
        for sid in ("0", "-1", str(1 << 64), "oops"):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                reader.read({sid})
        self.assertEqual(proc.memory, {})
        proc.module_base.assert_not_called()
        proc.run_thread.assert_not_called()

    def test_timeout_retains_live_pages_and_does_not_launch_another_thread(self):
        proc = FakeProc()
        reader = S.SteamNames(proc)
        proc.run_thread.side_effect = TimeoutError("unconfirmed")
        with patch.object(S, "remote_export_rvas", return_value=EXPORTS):
            with self.assertRaises(TimeoutError):
                reader.read({"123"})
            with self.assertRaisesRegex(RuntimeError, "completion"):
                reader.read({"123"})
        self.assertEqual(len(proc.memory), 2)
        self.assertEqual(proc.retained, set(proc.memory))
        self.assertEqual(proc.freed, [])
        proc.run_thread.assert_called_once()

    def test_name_queries_resume_after_timed_out_thread_has_completed(self):
        proc = FakeProc()
        reader = S.SteamNames(proc)
        proc.run_thread.side_effect = TimeoutError("unconfirmed")
        with patch.object(S, "remote_export_rvas", return_value=EXPORTS):
            with self.assertRaises(TimeoutError):
                reader.read({"123"})
            for address in proc.retained:
                proc.free(address)
            proc.poll_pending.return_value = True
            proc.run_thread.side_effect = None
            self.assertEqual(reader.read({"123"}), {})
        self.assertFalse(reader._timed_out)
        self.assertEqual(proc.run_thread.call_count, 2)
        self.assertFalse(proc.memory)

    def test_thread_creation_failure_frees_scratch_pages(self):
        proc = FakeProc()
        proc.run_thread.side_effect = OSError("CreateRemoteThread failed")
        with patch.object(S, "remote_export_rvas", return_value=EXPORTS):
            with self.assertRaises(OSError):
                S.SteamNames(proc).read({"123"})
        self.assertEqual(proc.memory, {})
        self.assertEqual(len(proc.freed), 2)

    def test_missing_exports_do_not_allocate_remote_memory(self):
        for missing in EXPORTS:
            with self.subTest(missing=missing):
                proc = FakeProc()
                with patch.object(S, "remote_export_rvas",
                                  return_value={k: v for k, v in EXPORTS.items() if k != missing}):
                    with self.assertRaises(RuntimeError):
                        S.SteamNames(proc).read({"123"})
                self.assertFalse(proc.memory)
                proc.run_thread.assert_not_called()


if __name__ == "__main__":
    unittest.main()
