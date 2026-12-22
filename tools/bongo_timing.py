"""Continuous tempo variation with independent, irregular pauses."""
import math
import random

CHEST_NAMES = {"normal": "普通宝箱", "emote": "表情宝箱"}


def chest_name(key):
    """Internal shop key -> the name people see."""
    return CHEST_NAMES.get(key, key)


def wait_text(seconds):
    """Cooldown seconds -> something a person reads at a glance."""
    seconds = int(seconds)
    if seconds <= 0:
        return "可开"
    if seconds < 60:
        return f"还剩 {seconds} 秒"
    if seconds < 3600:
        minutes, rest = divmod(seconds, 60)
        return f"还剩 {minutes} 分 {rest} 秒" if rest else f"还剩 {minutes} 分"
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    return f"还剩 {hours} 小时 {minutes} 分" if minutes else f"还剩 {hours} 小时"


class TapRhythm:
    def __init__(self, rng=None):
        self.rng = rng if rng is not None else random.Random()
        self.reset()

    def reset(self):
        self._rate = None
        self._pace = 0.0

    def delay(self, rate: float, simulate: bool = False) -> float:
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("rate must be finite and positive")
        if not math.isfinite((2.0 if simulate else 1.0) / rate):
            raise ValueError("rate is too small for a finite tap interval")
        period = 1.0 / rate
        if not simulate:
            if self._rate is not None:
                self.reset()
            return period
        if rate != self._rate:
            self.reset()
            self._rate = rate
            self._pace = self.rng.gauss(0.0, 1.0)

        decay = period / 2.5
        self._pace = (math.exp(-decay) * self._pace
                      + math.sqrt(-math.expm1(-2.0 * decay)) * self.rng.gauss(0.0, 1.0))
        short_probability = -math.expm1(-period / 9.0)
        long_probability = -math.expm1(-period / 65.0)
        # Account for expected pause time, never for a pause just taken. There
        # is no local click budget, scheduled boundary or post-rest catch-up.
        expected_pause = (long_probability * 1.55
                          + (1.0 - long_probability) * short_probability * 0.415)
        tempo = 1.0 + 0.25 * math.tanh(self._pace)
        interval = ((period - expected_pause) * tempo
                    * self.rng.triangular(0.92, 1.08, 1.0))
        interval = max(0.6 * period, interval)
        chance = self.rng.random()
        if chance < long_probability:
            interval += self.rng.uniform(0.9, 2.2)
        elif chance < long_probability + (1.0 - long_probability) * short_probability:
            interval += self.rng.uniform(0.18, 0.65)
        return interval
