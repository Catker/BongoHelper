"""Read cached Steam persona names without depending on Unity UI activation.
By Lvv
"""
from __future__ import annotations

import re
import struct

import keystone

from bongo_core import remote_export_rvas


NAME_BYTES = 1024
CHEST_BYTES = 16
CHEST_KEYS = ("chest_ready", "emote_chest_ready")


class SteamNames:
    def __init__(self, proc):
        self.proc = proc
        self._exports = None
        self._timed_out = False

    def _handles(self):
        if self._exports is None:
            base = self.proc.module_base("steam_api64.dll")
            exports = remote_export_rvas(self.proc, base)
            interfaces = [name for name in exports
                          if re.fullmatch(r"SteamAPI_SteamFriends_v\d+", name)]
            if not interfaces:
                raise RuntimeError("Steam friends interface unavailable")
            interface = max(interfaces, key=lambda name: int(name.rsplit("_v", 1)[1]))
            names = (interface, "SteamAPI_ISteamFriends_GetPlayerNickname",
                     "SteamAPI_ISteamFriends_GetFriendPersonaName",
                     "SteamAPI_ReleaseCurrentThreadMemory")
            if any(name not in exports for name in names):
                raise RuntimeError("Steam name getters unavailable")
            self._exports = tuple(base + exports[name] for name in names)
        return self._exports

    def read(self, steam_ids) -> dict[str, str]:
        ids = sorted(set(steam_ids))
        if not ids:
            return {}
        if any(not 0 < int(sid) < 1 << 64 for sid in ids):
            raise ValueError("invalid SteamID")
        if self._timed_out:
            if not self.proc.poll_pending():
                raise RuntimeError("previous Steam name query has not confirmed completion")
            self._timed_out = False
        interface, nickname, persona, release = self._handles()
        context = code = 0
        try:
            context = self.proc.alloc(8 + len(ids) * NAME_BYTES)
            self.proc.write(context, bytes(8 + len(ids) * NAME_BYTES))
            lines = [
                "push rbx", "push rsi", "push rdi", "push r12", "sub rsp, 0x28",
                "mov rbx, rcx", f"mov rax, 0x{interface:x}", "call rax",
                "mov [rbx], rax", "mov r12, rax", "test rax, rax", "je finish",
            ]
            for index, sid in enumerate(ids):
                offset = 8 + index * NAME_BYTES
                lines.extend([
                    "mov rcx, r12", f"mov rdx, 0x{int(sid):x}",
                    f"mov rax, 0x{nickname:x}", "call rax",
                    "test rax, rax", f"je persona_{index}",
                    "cmp byte ptr [rax], 0", f"jne copy_{index}",
                    f"persona_{index}:", "mov rcx, r12", f"mov rdx, 0x{int(sid):x}",
                    f"mov rax, 0x{persona:x}", "call rax",
                    "test rax, rax", f"je next_{index}",
                    # Copy before another Steam call can invalidate its pointer.
                    f"copy_{index}:", "mov rsi, rax",
                    f"lea rdi, [rbx + 0x{offset:x}]", f"mov ecx, {NAME_BYTES}",
                    f"byte_{index}:", "mov al, byte ptr [rsi]", "mov byte ptr [rdi], al",
                    "test al, al", f"je next_{index}",
                    "inc rsi", "inc rdi", "dec ecx", f"jne byte_{index}",
                    f"mov byte ptr [rbx + 0x{offset:x}], 0",
                    f"next_{index}:",
                ])
            lines.extend([
                "finish:", f"mov rax, 0x{release:x}", "call rax",
                "add rsp, 0x28", "pop r12", "pop rdi", "pop rsi", "pop rbx",
                "xor eax, eax", "ret",
            ])
            payload = bytes(keystone.Ks(
                keystone.KS_ARCH_X86, keystone.KS_MODE_64).asm("\n".join(lines))[0])
            code = self.proc.alloc(len(payload))
            self.proc.write(code, payload)
            try:
                self.proc.run_thread(code, context)
            except TimeoutError:
                # Both pages remain owned by the unconfirmed thread.
                self.proc.retain_until_complete((code, context))
                self._timed_out = True
                context = code = 0
                raise
            raw = self.proc.read(context, 8 + len(ids) * NAME_BYTES)
            if not struct.unpack_from("<Q", raw)[0]:
                return {}
            result = {}
            for index, sid in enumerate(ids):
                offset = 8 + index * NAME_BYTES
                text = raw[offset:offset + NAME_BYTES].split(b"\0", 1)[0]
                name = " ".join(text.decode("utf-8", "replace").split())
                if name and name not in ("[unknown]", "[unknown name]"):
                    result[sid] = name
            return result
        finally:
            for address in (code, context):
                if address:
                    try:
                        self.proc.free(address)
                    except Exception:
                        pass


class SteamLobbyChests:
    """Read advertised chest readiness from Steam's local lobby cache."""

    def __init__(self, proc):
        self.proc = proc
        self._exports = None
        self._timed_out = False

    def _handles(self):
        if self._exports is None:
            base = self.proc.module_base("steam_api64.dll")
            exports = remote_export_rvas(self.proc, base)
            interfaces = [name for name in exports
                          if re.fullmatch(r"SteamAPI_SteamMatchmaking_v\d+", name)]
            if not interfaces:
                raise RuntimeError("Steam matchmaking interface unavailable")
            interface = max(interfaces, key=lambda name: int(name.rsplit("_v", 1)[1]))
            names = (interface, "SteamAPI_ISteamMatchmaking_GetLobbyMemberData",
                     "SteamAPI_ReleaseCurrentThreadMemory")
            if any(name not in exports for name in names):
                raise RuntimeError("Steam lobby getters unavailable")
            self._exports = tuple(base + exports[name] for name in names)
        return self._exports

    def read(self, requests) -> dict[tuple[int, str, int], bool]:
        requests = sorted(set(requests))
        if not requests:
            return {}
        if any(not 0 < lobby < 1 << 64 or not 0 < int(sid) < 1 << 64
               or kind not in (0, 1) for lobby, sid, kind in requests):
            raise ValueError("invalid lobby chest request")
        if self._timed_out:
            if not self.proc.poll_pending():
                raise RuntimeError("previous Steam lobby query has not confirmed completion")
            self._timed_out = False
        interface, getter, release = self._handles()
        context = code = 0
        size = 64 + len(requests) * CHEST_BYTES
        try:
            context = self.proc.alloc(size)
            self.proc.write(context, bytes(size))
            for offset, key in zip((8, 24), CHEST_KEYS):
                self.proc.write(context + offset, key.encode("ascii") + b"\0")
            lines = [
                "push rbx", "push rsi", "push rdi", "push r12", "sub rsp, 0x28",
                "mov rbx, rcx", f"mov rax, 0x{interface:x}", "call rax",
                "mov [rbx], rax", "mov r12, rax", "test rax, rax", "je finish",
            ]
            for index, (lobby, sid, kind) in enumerate(requests):
                offset = 64 + index * CHEST_BYTES
                lines.extend([
                    "mov rcx, r12", f"mov rdx, 0x{lobby:x}", f"mov r8, 0x{int(sid):x}",
                    f"lea r9, [rbx + {24 if kind else 8}]",
                    f"mov rax, 0x{getter:x}", "call rax", "test rax, rax",
                    f"je next_{index}", "mov rsi, rax", f"lea rdi, [rbx + 0x{offset:x}]",
                    f"mov ecx, {CHEST_BYTES}", f"byte_{index}:",
                    "mov al, byte ptr [rsi]", "mov byte ptr [rdi], al", "test al, al",
                    f"je next_{index}", "inc rsi", "inc rdi", "dec ecx", f"jne byte_{index}",
                    f"mov byte ptr [rbx + 0x{offset:x}], 0", f"next_{index}:",
                ])
            lines.extend([
                "finish:", f"mov rax, 0x{release:x}", "call rax",
                "add rsp, 0x28", "pop r12", "pop rdi", "pop rsi", "pop rbx",
                "xor eax, eax", "ret",
            ])
            payload = bytes(keystone.Ks(
                keystone.KS_ARCH_X86, keystone.KS_MODE_64).asm("\n".join(lines))[0])
            code = self.proc.alloc(len(payload))
            self.proc.write(code, payload)
            try:
                self.proc.run_thread(code, context)
            except TimeoutError:
                self.proc.retain_until_complete((code, context))
                self._timed_out = True
                context = code = 0
                raise
            raw = self.proc.read(context, size)
            if not struct.unpack_from("<Q", raw)[0]:
                return {}
            result = {}
            for index, request in enumerate(requests):
                offset = 64 + index * CHEST_BYTES
                value = raw[offset:offset + CHEST_BYTES].split(b"\0", 1)[0].strip().lower()
                if value in (b"true", b"false"):
                    result[request] = value == b"true"
            return result
        finally:
            for address in (code, context):
                if address:
                    try:
                        self.proc.free(address)
                    except Exception:
                        pass
