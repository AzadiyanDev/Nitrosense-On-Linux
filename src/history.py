"""Bounded session history and local, opt-in temperature notifications."""
import csv
import time
from collections import deque
from datetime import datetime, timezone
from statistics import mean

FIELDS = ("cpu_temp", "gpu_temp", "cpu_fan_rpm", "gpu_fan_rpm", "cpu_util", "gpu_util")


class History:
    def __init__(self):
        self.samples = deque(maxlen=4000)

    def append(self, metrics, now=None):
        now = time.time() if now is None else now
        if self.samples and now < self.samples[-1][0]:
            self.samples.clear()
        while self.samples and now - self.samples[0][0] > 3600:
            self.samples.popleft()
        values = {key: metrics.get(key) for key in FIELDS}
        values["gpu_util"] = (metrics.get("nvidia") or {}).get("utilization")
        self.samples.append((now, values))

    def window(self, minutes):
        if not self.samples:
            return []
        cutoff = self.samples[-1][0] - minutes * 60
        return [(t, row) for t, row in self.samples if t >= cutoff]

    @staticmethod
    def stats(rows, key):
        data = [row[key] for _, row in rows if row[key] is not None]
        if not data:
            return None
        return min(data), mean(data), max(data)

    @staticmethod
    def export(rows, stream):
        writer = csv.writer(stream)
        writer.writerow(("timestamp_utc", *FIELDS))
        for t, row in rows:
            writer.writerow((datetime.fromtimestamp(t, timezone.utc).isoformat(),
                             *(row[key] for key in FIELDS)))


class TemperatureAlert:
    """One notification per hot interval. Never change device settings."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.start = None
        self.last = None
        self.sent = False

    def update(self, value, threshold, now):
        if value is None or value < threshold - 3 or (self.last is not None and now - self.last > 5):
            self.reset()
        self.last = now
        if value is None or value < threshold:
            self.start = None
            return False
        if self.start is None:
            self.start = now
        if now - self.start >= 10 and not self.sent:
            self.sent = True
            return True
        return False
