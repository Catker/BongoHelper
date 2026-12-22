"""Managed native exchange receiver and stable, read-only progress snapshots.
By Lvv
"""
import struct

from bongo_matchmaking import ManagedMatchmaking

IDLE, PENDING, SUCCESS, BLOCKED, FAILED, UNKNOWN = range(6)


class ManagedExchange(ManagedMatchmaking):
    ASSEMBLY = "BongoExchangeV5"
    CLASS = "DuplicateExchangeV5"
    FIELDS = ("Instance", "State", "Serial", "Completed", "CosmeticSpare",
              "EmoteSpare", "OutputId", "Submitted", "OutputOwnedBefore", "Message",
              "OutputName")
    STATIC_FIELDS = frozenset(("Instance", "Message", "OutputName"))
    METHODS = ("Run",)

    def request(self):
        self.load()
        return self.handles["Run"]["member"], self.instance()

    def snapshot(self):
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("合成模块实例不可用")

        def integer(name):
            return struct.unpack("<i", self.proc.read(
                instance + self.handles[name]["offset"], 4))[0]

        def text(name):
            slot = self._static_slot(name)
            pointer = self.proc.read_u64(slot)
            if not pointer:
                return ""
            size = struct.unpack("<i", self.proc.read(pointer + 16, 4))[0]
            if not 0 <= size <= 4096:
                raise RuntimeError("合成模块返回的文字长度无效")
            return self.proc.read(pointer + 20, size * 2).decode("utf-16-le", "replace")

        state, serial = integer("State"), integer("Serial")
        result = {name: integer(name) for name in (
            "Completed", "CosmeticSpare", "EmoteSpare", "OutputId", "Submitted",
            "OutputOwnedBefore")}
        result.update(state=state, serial=serial, receiver=instance, message=text("Message"),
                      output=text("OutputName"), identity=(self.proc.identity(), instance))
        if (state not in range(6) or integer("State") != state
                or integer("Serial") != serial or self.instance() != instance):
            raise OSError("合成状态正在更新，稍后重新读取")
        return result
