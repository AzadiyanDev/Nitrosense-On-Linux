import csv
import io
import unittest

from src.history import History, TemperatureAlert


class HistoryTests(unittest.TestCase):
    def test_stats_window_and_csv(self):
        history = History()
        history.append({"cpu_temp": 10}, now=0)
        history.append({"cpu_temp": 0, "nvidia": {"utilization": 0}}, now=10)
        history.append({}, now=20)
        history.append({"cpu_temp": 60}, now=310)
        rows = history.window(5)
        self.assertEqual(len(rows), 3)
        self.assertEqual(history.stats(rows, "cpu_temp"), (0, 30, 60))
        self.assertIsNone(history.stats(rows, "gpu_temp"))
        target = io.StringIO()
        History.export(rows, target)
        first = next(csv.DictReader(io.StringIO(target.getvalue())))
        self.assertEqual(first["gpu_temp"], "")
        self.assertEqual(first["gpu_util"], "0")
        self.assertTrue(first["timestamp_utc"].endswith("+00:00"))

    def test_bounded_and_clock_adjustment(self):
        history = History()
        for i in range(5000):
            history.append({}, now=i)
        self.assertEqual(len(history.samples), 3601)
        history.append({}, now=0)
        self.assertEqual(len(history.samples), 1)

    def test_sustained_heat_and_missing_samples(self):
        alert = TemperatureAlert()
        self.assertEqual([i for i in range(15) if alert.update(89, 85, i)], [10])
        self.assertFalse(alert.update(84, 85, 15))
        self.assertFalse(any(alert.update(88, 85, i) for i in range(16, 29)))
        self.assertFalse(alert.update(None, 85, 29))
        self.assertEqual([i for i in range(30, 42) if alert.update(90, 85, i)], [40])
        self.assertFalse(alert.update(90, 85, 80))
