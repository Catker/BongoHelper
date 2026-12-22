"""Observe token increases and estimate intervals within one game connection."""
from statistics import median


class TokenTracker:
    KINDS = ("normal", "emote")
    MAX_READ_GAP = 5.0
    MAX_INTERVALS = 5
    MIN_INTERVALS = 2

    def __init__(self):
        self._previous = None
        self._read_at = None
        self._eligible = False
        self._available = False
        self._records = {
            kind: {"last_at": None, "gain": 0, "anchor": None, "intervals": []}
            for kind in self.KINDS
        }

    def observe(self, counts, now, wall_time):
        """Return net increases; unknown or stale reads start a new baseline."""
        valid = all(type(counts.get(kind)) is int and counts[kind] >= 0
                    for kind in self.KINDS)
        self._available = valid
        if not valid:
            # Inventory refreshes briefly clear the cache. Bridge a short gap
            # within the same connection, but never infer across a long outage.
            if self._read_at is None or not 0 <= now - self._read_at <= self.MAX_READ_GAP:
                self._previous = None
                for record in self._records.values():
                    record["anchor"] = None
            return []
        continuous = (valid and self._previous is not None
                      and 0 < now - self._read_at <= self.MAX_READ_GAP)
        eligible = valid and any(counts[kind] < 10 for kind in self.KINDS)
        if not continuous or not self._eligible:
            for record in self._records.values():
                record["anchor"] = None
        increases = []
        if continuous:
            for kind, record in self._records.items():
                gain = counts[kind] - self._previous[kind]
                if gain <= 0:
                    continue
                anchor = record["anchor"]
                if anchor is not None:
                    record["intervals"].append(now - anchor)
                    record["intervals"] = record["intervals"][-self.MAX_INTERVALS:]
                record.update(last_at=wall_time, gain=gain, anchor=now)
                increases.append({"name": kind, "gain": gain,
                                  "before": self._previous[kind],
                                  "after": counts[kind], "at": wall_time})
        if not eligible:
            for record in self._records.values():
                record["anchor"] = None
        self._previous = dict(counts) if valid else None
        self._read_at = now
        self._eligible = eligible
        return increases

    def snapshot(self, kind, now, wall_time):
        record = self._records[kind]
        intervals = record["intervals"]
        result = {"last_at": record["last_at"], "gain": record["gain"],
                  "samples": len(intervals), "next_at": None, "remaining": None}
        if (not self._available or self._previous is None or self._read_at is None
                or now - self._read_at > self.MAX_READ_GAP):
            status = "loading"
        elif not self._eligible:
            status = "stocked"
        elif record["anchor"] is None and record["last_at"] is not None:
            status = "paused"
        elif len(intervals) < self.MIN_INTERVALS:
            status = "learning"
        else:
            interval = median(intervals)
            if max(intervals) - min(intervals) > interval * 0.5:
                status = "irregular"
            else:
                remaining = record["anchor"] + interval - now
                result.update(remaining=max(0, remaining),
                              next_at=wall_time + remaining)
                status = "estimating" if remaining > 0 else "overdue"
        result["status"] = status
        return result
