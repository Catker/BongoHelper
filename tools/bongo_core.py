"""BongoCat remote access core: process memory + Mono metadata resolution.
By Lvv


Design constraint: the game is a live Unity Mono process the user is playing.
Everything here is read-mostly and splits work by thread affinity:

  * Mono metadata lookups (class/method/field addresses) are pure runtime
    bookkeeping. They run on a temporary thread that calls mono_thread_attach
    first, which is the documented way for a foreign thread to use the API.
  * Game methods that touch Unity state (Shop.OnClick -> StartCoroutine ->
    SetActive) must run on Unity's main thread. Those are never invoked from
    here; see bongo_open.py, which routes them through the game's own update
    loop.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct

import keystone

ACCESS = 0x10043A  # SYNCHRONIZE | CREATE_THREAD | QUERY_INFORMATION | VM_OPERATION | VM_READ | VM_WRITE
MEM_COMMIT_RESERVE = 0x3000
PAGE_EXECUTE_READWRITE = 0x40
PAGE_READWRITE = 0x04

MONO_DLL = "mono-2.0-bdwgc.dll"
ASSEMBLY = "Assembly-CSharp"

# Mono object header: vtable pointer then synchronisation word.
OBJ_HEADER = 0x10
# MulticastDelegate layout after the header: _target, _methodBase, _methodPtr, _methodPtrAux
DEL_TARGET = 0x00
DEL_METHOD_BASE = 0x08
DEL_METHOD_PTR = 0x10
DEL_METHOD_AUX = 0x18


class ModuleNotLoaded(LookupError):
    """A target module has not appeared in the process loader list."""


class RemoteProcess:
    _pending_calls = {}

    def __init__(self, pid: int):
        self.reap_pending()
        self.pid = pid
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.OpenProcess.restype = ctypes.c_void_p
        self.handle = self.k32.OpenProcess(ACCESS, False, pid)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "OpenProcess failed")
        self._pending_thread = None
        self._pending_pages = set()
        self._close_requested = False
        try:
            times = [wt.FILETIME() for _ in range(4)]
            if not self.k32.GetProcessTimes(
                    ctypes.c_void_p(self.handle), *(ctypes.byref(t) for t in times)):
                raise OSError(ctypes.get_last_error(), "GetProcessTimes failed")
            created = times[0].dwLowDateTime | times[0].dwHighDateTime << 32
            self._resource_key = (pid, created)
        except Exception:
            self.close()
            raise

    def identity(self):
        """Include creation time so a recycled PID cannot reuse old addresses."""
        return self._resource_key

    @classmethod
    def reap_pending(cls):
        for proc in list(cls._pending_calls.values()):
            try:
                proc.poll_pending()
            except OSError:
                pass

    def poll_pending(self) -> bool:
        thread = getattr(self, "_pending_thread", None)
        if thread:
            if self.k32.WaitForSingleObject(ctypes.c_void_p(thread), 0) != 0:
                return False
            self.k32.CloseHandle(ctypes.c_void_p(thread))
            self._pending_thread = None
        pages = getattr(self, "_pending_pages", set())
        if pages:
            if self.is_running():
                for addr in list(pages):
                    self.free(addr)
                    pages.remove(addr)
            else:
                pages.clear()
        key = getattr(self, "_resource_key", self)
        if self._pending_calls.get(key) is self:
            del self._pending_calls[key]
        if getattr(self, "_close_requested", False) and self.handle:
            self.k32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None
        return True

    def retain_until_complete(self, pages):
        """Transfer buffers to the timed-out call until its thread has exited."""
        self._pending_pages.update(addr for addr in pages if addr)

    def _check_pending(self):
        self.reap_pending()
        if getattr(self, "_resource_key", self) in self._pending_calls:
            raise RuntimeError("previous remote query is still running; waiting for completion")

    def close(self):
        self._close_requested = True
        try:
            ready = self.poll_pending()
        except OSError:
            ready = False
        if not ready:
            return
        if self.handle:
            self.k32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None

    def is_running(self) -> bool:
        if not self.handle:
            return False
        wait = self.k32.WaitForSingleObject(ctypes.c_void_p(self.handle), 0)
        if wait == 0:
            return False
        if wait == 0x102:
            return True
        raise OSError(ctypes.get_last_error(), "cannot query process lifetime")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- memory ---------------------------------------------------------
    def read(self, addr: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t()
        ok = self.k32.ReadProcessMemory(ctypes.c_void_p(self.handle),
                                        ctypes.c_void_p(addr), buf, size, ctypes.byref(got))
        if not ok:
            raise OSError(ctypes.get_last_error(), f"ReadProcessMemory {addr:#x}+{size:#x}")
        if got.value != size:
            raise OSError(f"ReadProcessMemory {addr:#x}: read {got.value} of {size} bytes")
        return buf.raw

    def write(self, addr: int, data: bytes) -> None:
        """Write to a writable data page or a page returned by alloc()."""
        written = ctypes.c_size_t()
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        ok = self.k32.WriteProcessMemory(ctypes.c_void_p(self.handle), ctypes.c_void_p(addr),
                                         buf, len(data), ctypes.byref(written))
        if not ok:
            raise OSError(ctypes.get_last_error(), f"WriteProcessMemory {addr:#x}")
        if written.value != len(data):
            raise OSError(f"WriteProcessMemory {addr:#x}: wrote {written.value} of {len(data)} bytes")

    def read_u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def write_u64(self, addr: int, value: int) -> None:
        self.write(addr, struct.pack("<Q", value))

    def alloc(self, size: int) -> int:
        self._check_pending()
        self.k32.VirtualAllocEx.restype = ctypes.c_void_p
        addr = self.k32.VirtualAllocEx(ctypes.c_void_p(self.handle), None, size,
                                       MEM_COMMIT_RESERVE, PAGE_EXECUTE_READWRITE)
        if not addr:
            raise OSError(ctypes.get_last_error(), "VirtualAllocEx failed")
        return addr

    def free(self, addr: int) -> None:
        if not self.k32.VirtualFreeEx(
                ctypes.c_void_p(self.handle), ctypes.c_void_p(addr), 0, 0x8000):
            if not hasattr(self, "_pending_pages"):
                self._pending_pages = set()
            self._pending_pages.add(addr)
            self._pending_calls[getattr(self, "_resource_key", self)] = self
            raise OSError(ctypes.get_last_error(), "VirtualFreeEx failed")

    # -- modules --------------------------------------------------------
    def module_base(self, dll: str) -> int:
        k32, ntdll = self.k32, ctypes.WinDLL("ntdll")

        class PBI(ctypes.Structure):
            _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                        ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                        ("UniqueProcessId", ctypes.c_size_t),
                        ("InheritedUniqueProcessId", ctypes.c_size_t)]

        pbi = PBI()
        ntdll.NtQueryInformationProcess(ctypes.c_void_p(self.handle), 0, ctypes.byref(pbi),
                                        ctypes.sizeof(pbi), ctypes.byref(ctypes.c_size_t()))
        ldr = int.from_bytes(self.read(pbi.PebBaseAddress + 0x18, 8), "little")
        head = ldr + 0x20
        cur = int.from_bytes(self.read(head, 8), "little")
        for _ in range(4096):
            if not cur or cur == head:
                break
            entry = cur - 0x10
            base = int.from_bytes(self.read(entry + 0x30, 8), "little")
            nlen = int.from_bytes(self.read(entry + 0x58, 2), "little")
            nptr = int.from_bytes(self.read(entry + 0x60, 8), "little")
            name = self.read(nptr, nlen).decode("utf-16-le", "replace") if nptr and nlen else ""
            if name.lower() == dll.lower():
                return base
            cur = int.from_bytes(self.read(cur, 8), "little")
        raise ModuleNotLoaded(dll)

    # -- remote execution ----------------------------------------------
    def run_thread(self, code: int, param: int, timeout_ms: int = 20000) -> bool:
        """Run a remote function and wait for it to finish.

        Returns True only when the wait confirms the thread has exited. Any
        other wait result raises TimeoutError. The caller transfers its buffers
        with retain_until_complete(); further queries wait for this one to exit.
        """
        self._check_pending()
        k32 = self.k32
        k32.CreateRemoteThread.restype = ctypes.c_void_p
        th = k32.CreateRemoteThread(ctypes.c_void_p(self.handle), None, 0,
                                    ctypes.c_void_p(code), ctypes.c_void_p(param), 0, None)
        if not th:
            raise OSError(ctypes.get_last_error(), "CreateRemoteThread failed")
        wait = k32.WaitForSingleObject(ctypes.c_void_p(th), timeout_ms)
        # Only WAIT_OBJECT_0 proves completion; WAIT_FAILED also leaves it unknown.
        if wait != 0:
            self._pending_thread = th
            self._pending_pages = set()
            self._pending_calls[getattr(self, "_resource_key", self)] = self
            raise TimeoutError(
                f"remote thread completion unconfirmed after {timeout_ms} ms (wait={wait:#x})")
        k32.CloseHandle(ctypes.c_void_p(th))
        return True


def remote_export_rvas(proc: RemoteProcess, module_base: int) -> dict[str, int]:
    """Read the mapped PE export table and return a name -> RVA mapping."""
    dos = proc.read(module_base, 0x40)
    e_lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
    if dos[:2] != b"MZ" or not 0x40 <= e_lfanew <= 0x100000:
        raise RuntimeError("not a PE image")
    nt = proc.read(module_base + e_lfanew, 24)
    opt_size = struct.unpack_from("<H", nt, 20)[0]
    if nt[:4] != b"PE\0\0" or not 104 <= opt_size <= 0x1000:
        raise RuntimeError("invalid PE header")
    opt = proc.read(module_base + e_lfanew + 24, opt_size)
    magic = struct.unpack_from("<H", opt)[0]
    if magic not in (0x10B, 0x20B):
        raise RuntimeError("unsupported PE optional header")
    ddir = 112 if magic == 0x20B else 96
    if opt_size < ddir + 8 or not struct.unpack_from("<I", opt, ddir - 4)[0]:
        raise RuntimeError("no export directory")
    image_size = struct.unpack_from("<I", opt, 56)[0]
    if image_size < e_lfanew + 24 + opt_size:
        raise RuntimeError("invalid PE image size")

    def read_rva(rva: int, size: int) -> bytes:
        if not 0 < rva < image_size or size > image_size - rva:
            raise RuntimeError("export data outside PE image")
        return proc.read(module_base + rva, size)

    exp_rva, exp_size = struct.unpack_from("<II", opt, ddir)
    if not exp_rva or exp_size < 40 or exp_rva + exp_size > image_size:
        raise RuntimeError("invalid export directory")
    ed = read_rva(exp_rva, 40)
    functions, count, aof, aon, aoo = struct.unpack_from("<IIIII", ed, 20)
    if not count:
        return {}
    if not functions:
        raise RuntimeError("export names without functions")
    function_rvas = read_rva(aof, functions * 4)
    name_rvas = read_rva(aon, count * 4)
    ordinals = read_rva(aoo, count * 2)
    out: dict[str, int] = {}
    for i in range(count):
        ordinal = struct.unpack_from("<H", ordinals, i * 2)[0]
        if ordinal >= functions:
            raise RuntimeError("export ordinal outside function table")
        rva = struct.unpack_from("<I", function_rvas, ordinal * 4)[0]
        if rva >= image_size:
            raise RuntimeError("export address outside PE image")
        name_rva = struct.unpack_from("<I", name_rvas, i * 4)[0]
        raw = read_rva(name_rva, min(256, image_size - name_rva))
        name = raw.split(b"\0", 1)[0].decode("ascii", "replace")
        if name:
            out[name] = rva
    return out


class ShellcodeBuilder:
    """Generates a straight-line remote stub that performs Mono lookups."""

    def __init__(self, ctx_reg: str = "rbx"):
        self.lines: list[str] = []
        self.ctx = ctx_reg

    def add(self, line: str):
        self.lines.append("    " + line)

    def mov_imm(self, reg: str, value: int):
        self.add(f"mov {reg}, 0x{value:x}")

    def call(self, func_addr: int, *args: int):
        """Call func_addr with up to 4 integer args (rcx, rdx, r8, r9)."""
        regs = ["rcx", "rdx", "r8", "r9"]
        for reg, arg in zip(regs, args):
            self.mov_imm(reg, arg)
        self.mov_imm("rax", func_addr)
        self.add("call rax")

    def store_rax(self, offset: int):
        self.add(f"mov qword ptr [{self.ctx} + 0x{offset:x}], rax")

    def build(self, attach_addr: int, domain: int) -> bytes:
        asm = [
            "push rbx",
            "push rbp",
            "mov rbp, rsp",
            "sub rsp, 0x28",
            f"mov rbx, rcx",  # thread param -> ctx
            f"mov rcx, 0x{domain:x}",
            f"mov rax, 0x{attach_addr:x}",
            "call rax",
            *self.lines,
            "xor eax, eax",
            "mov rsp, rbp",
            "pop rbp",
            "pop rbx",
            "ret",
        ]
        return keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64).asm(
            "\n".join(asm))[0]


class MonoResolver:
    """Resolves the Mono handles the auto-open feature needs."""

    def __init__(self, proc: RemoteProcess, mono_dir: str | None = None):
        self.proc = proc
        self.mono_base = proc.module_base(MONO_DLL)
        # mono_dir is accepted for compatibility with analysis probes; it is
        # ignored because export RVAs always come from the mapped image.
        self.rvas = remote_export_rvas(proc, self.mono_base)
        self.domain = self._get_root_domain()

    def addr(self, name: str) -> int:
        if name not in self.rvas:
            raise KeyError(f"{name} not exported by {MONO_DLL}")
        return self.mono_base + self.rvas[name]

    def _get_root_domain(self) -> int:
        """mono_get_root_domain() on a remote thread; it takes no thread-local state."""
        code = slot = 0
        try:
            code = self.proc.alloc(0x100)
            slot = self.proc.alloc(0x40)
            ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
            stub, _ = ks.asm("\n".join([
                "sub rsp, 0x28",
                f"mov rax, 0x{self.mono_base + self.rvas['mono_get_root_domain']:x}",
                "call rax",
                f"mov rcx, 0x{slot:x}",
                "mov [rcx], rax",
                "add rsp, 0x28",
                "xor eax, eax",
                "ret",
            ]))
            self.proc.write(code, bytes(stub))
            try:
                self.proc.run_thread(code, 0)
            except TimeoutError:
                # Both pages may still be used by the remote thread.
                self.proc.retain_until_complete((code, slot))
                code = slot = 0
                raise
            return self.proc.read_u64(slot)
        finally:
            for addr in (code, slot):
                if addr:
                    try:
                        self.proc.free(addr)
                    except Exception:
                        pass

    def resolve(self, queries: list[dict]) -> dict[str, dict[str, int]]:
        """Run one remote stub that answers class/method/field queries.

        Every dereference is guarded inside the stub: if a lookup returns NULL the
        stub skips the dependent calls and reports 0 instead of handing a null
        handle back to Mono (which faults inside the runtime).
        """
        texts = [ASSEMBLY]
        for q in queries:
            if not q.get("object"):
                texts.extend((q.get("assembly", ASSEMBLY),
                              q.get("namespace", ""), q["class"]))
            if q["kind"] == "method":
                texts.append(q["method"])
            elif q["kind"] == "field":
                texts.append(q["field"])
        strings = bytearray()
        offsets: dict[str, int] = {}
        for text in texts:
            if text not in offsets:
                offsets[text] = len(strings)
                strings.extend(text.encode("ascii") + b"\0")

        ctx_size = 0x40 + len(queries) * 0x40
        pages: list[int] = []
        try:
            ctx = self.proc.alloc(ctx_size)
            pages.append(ctx)
            blob = self.proc.alloc(len(strings))
            pages.append(blob)
            self.proc.write(blob, bytes(strings))
            image_name = blob + offsets[ASSEMBLY]
            builder = ShellcodeBuilder()

            builder.call(self.addr("mono_image_loaded"), image_name)
            builder.store_rax(0x08)                 # ctx+0x08 = image
            image_slot = "[rbx + 0x8]"

            out = 0x40
            image = ASSEMBLY
            for q in queries:
                label = f"q{out:x}"
                if q.get("object"):
                    builder.call(self.addr("mono_object_get_class"), q["object"])
                    if q.get("element"):
                        builder.add("test rax, rax")
                        builder.add(f"je {label}_done")
                        builder.add("mov rcx, rax")
                        builder.mov_imm("rax", self.addr("mono_class_get_element_class"))
                        builder.add("call rax")
                else:
                    assembly = q.get("assembly", ASSEMBLY)
                    if assembly != image:
                        builder.call(self.addr("mono_image_loaded"), blob + offsets[assembly])
                        builder.store_rax(0x08)
                        image = assembly
                    ns = blob + offsets[q.get("namespace", "")]
                    cls = blob + offsets[q["class"]]
                    builder.add(f"mov rcx, {image_slot}")
                    builder.add("test rcx, rcx")
                    builder.add(f"je {label}_done")
                    builder.mov_imm("rdx", ns)
                    builder.mov_imm("r8", cls)
                    builder.mov_imm("rax", self.addr("mono_class_from_name"))
                    builder.add("call rax")
                builder.store_rax(out + 0x00)       # class
                builder.add(f"cmp rax, 0")
                builder.add(f"je {label}_done")

                if q["kind"] == "method":
                    mname = blob + offsets[q["method"]]
                    builder.add(f"mov rcx, [{builder.ctx} + 0x{out + 0x00:x}]")
                    builder.mov_imm("rdx", mname)
                    builder.mov_imm("r8", q.get("params", 0))
                    builder.mov_imm("rax", self.addr("mono_class_get_method_from_name"))
                    builder.add("call rax")
                    builder.store_rax(out + 0x08)   # method
                    builder.add("cmp rax, 0")
                    builder.add(f"je {label}_done")
                    builder.add(f"mov rcx, [{builder.ctx} + 0x{out + 0x08:x}]")
                    builder.mov_imm("rax", self.addr("mono_compile_method"))
                    builder.add("call rax")
                    builder.store_rax(out + 0x10)   # compiled code
                elif q["kind"] == "field":
                    fname = blob + offsets[q["field"]]
                    builder.add(f"mov rcx, [{builder.ctx} + 0x{out + 0x00:x}]")
                    builder.mov_imm("rdx", fname)
                    builder.mov_imm("rax", self.addr("mono_class_get_field_from_name"))
                    builder.add("call rax")
                    builder.store_rax(out + 0x08)   # field
                    builder.add("cmp rax, 0")
                    builder.add(f"je {label}_done")
                    builder.add(f"mov rcx, [{builder.ctx} + 0x{out + 0x08:x}]")
                    builder.mov_imm("rax", self.addr("mono_field_get_offset"))
                    builder.add("call rax")
                    builder.store_rax(out + 0x10)   # offset
                    if q.get("static"):
                        builder.mov_imm("rcx", self.domain)
                        builder.add(f"mov rdx, [{builder.ctx} + 0x{out + 0x00:x}]")
                        builder.mov_imm("rax", self.addr("mono_class_vtable"))
                        builder.add("call rax")
                        builder.add("cmp rax, 0")
                        builder.add(f"je {label}_done")
                        builder.add("mov rcx, rax")
                        builder.mov_imm("rax", self.addr("mono_vtable_get_static_field_data"))
                        builder.add("call rax")
                        builder.store_rax(out + 0x18)   # static field data
                builder.add(f"{label}_done:")
                out += 0x40

            payload = bytes(builder.build(self.addr("mono_thread_attach"), self.domain))
            code = self.proc.alloc(len(payload))
            pages.append(code)
            self.proc.write(code, payload)
            try:
                self.proc.run_thread(code, ctx)
            except TimeoutError:
                # Code, context and strings may all still be used by the thread.
                self.proc.retain_until_complete(pages)
                pages.clear()
                raise

            raw = self.proc.read(ctx, ctx_size)
            results = {}
            for i, q in enumerate(queries):
                base = 0x40 + i * 0x40
                vals = struct.unpack_from("<QQQQQQQQ", raw, base)
                results[q["key"]] = {
                    "class": vals[0], "member": vals[1], "offset": vals[2],
                    "static_data": vals[3], "code": vals[2],
                }
            return results
        finally:
            for addr in reversed(pages):
                try:
                    self.proc.free(addr)
                except Exception:
                    pass
