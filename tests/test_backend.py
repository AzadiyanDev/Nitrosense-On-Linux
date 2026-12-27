"""Driver-level regression tests. All devices and settings are temporary files."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src import backend


class BackendTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.backend = backend.NitroBackend(root=self.root)
        self.hwmon = self.root / "sys/devices/platform/acer-wmi/hwmon/hwmon9"
        self.cfg = self.backend.config
        self.cfg.parent.mkdir(mode=0o755, parents=True)
        self.profile = self.backend.acpi / "platform_profile"
        self.choices = self.backend.acpi / "platform_profile_choices"
        calls = patch.object(backend.subprocess, "run", side_effect=FileNotFoundError)
        self.run_tool = calls.start()
        self.addCleanup(calls.stop)

    def put(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value) + "\n", encoding="utf-8")
        if path == self.cfg:
            path.chmod(0o644)

    def mock_fans(self):
        self.put(self.hwmon / "name", "acer")
        for fan in (1, 2):
            self.put(self.hwmon / f"pwm{fan}_enable", 2)
            self.put(self.hwmon / f"pwm{fan}", 153)
            self.put(self.hwmon / f"fan{fan}_input", 2000)

    def test_no_devices_or_config(self):
        m = self.backend.get_all_metrics()
        for key in ("cpu_temp", "gpu_temp", "cpu_fan_rpm", "gpu_fan_rpm",
                    "model", "mem_util", "cpu_util", "cpu_model", "power_source"):
            self.assertIsNone(m[key], key)
        self.assertFalse(m["fan_supported"])
        self.assertFalse(m["battery"]["present"])
        self.assertIsNone(m["battery"]["health_pct"])
        self.assertIsNone(m["nvidia"]["mem_total"])
        self.assertEqual(m["profile"]["choices"], [])
        self.assertTrue(self.backend.apply_saved_config()[0])
        self.assertFalse(self.cfg.exists())
        json.dumps(m, allow_nan=False)

    def test_profile_choice_mapping_and_policy(self):
        self.put(self.choices, "quiet balanced low-power performance other")
        self.put(self.profile, "low-power")
        p = self.backend.get_platform_profile()
        self.assertEqual(p["normalized"], "eco")
        self.assertEqual(set(p["choices"]), {"quiet", "balanced", "eco", "performance"})
        self.assertTrue(self.backend.apply_request({"profile": "performance"})[0])
        self.assertEqual(self.profile.read_text(), "performance")
        self.put(self.choices, "quiet balanced-performance performance")
        self.assertTrue(self.backend.set_platform_profile("performance", save=False)[0])
        self.assertEqual(self.profile.read_text(), "balanced-performance")
        self.assertFalse(self.backend.apply_request({"profile": "eco"})[0])
        self.assertFalse(self.backend.apply_request({"profile": "other"})[0])
        self.assertFalse(self.backend.apply_request({"ac_profile": "eco", "battery_profile": ""})[0])
        policy = {"ac_profile": "performance", "battery_profile": "quiet"}
        self.assertTrue(self.backend.apply_request(policy)[0])
        self.assertEqual(self.backend.get_control_state()["battery_profile"], "quiet")
        self.assertTrue(self.backend.set_platform_profile("quiet", save=False)[0])
        self.assertTrue(self.backend.apply_saved_config(skip_profile=True)[0])
        self.assertEqual(self.profile.read_text(), "quiet")
        self.assertEqual(self.backend.load_config()["profile"], "performance")

    def test_service_state_avoids_duplicate_reads_and_falls_back_offline(self):
        state = {"fan_mode": "custom", "cpu_pwm_pct": 40, "power_source": "ac"}
        with patch.object(self.backend, "get_control_state") as local, \
                patch.object(self.backend, "get_power_source") as power:
            m = self.backend.get_all_metrics(state)
            local.assert_not_called()
            power.assert_not_called()
            self.assertTrue(m["daemon_active"])
            self.assertEqual(m["cpu_pwm_pct"], 40)
            local.return_value = {"fan_mode": "auto"}
            offline = self.backend.get_all_metrics({})
            self.assertFalse(offline["daemon_active"])
            self.assertEqual(offline["fan_mode"], "auto")
            local.assert_called_once()

    def test_profile_readback_failure_does_not_save(self):
        self.put(self.choices, "quiet balanced")
        self.put(self.profile, "quiet")
        with patch.object(backend, "_write"):
            self.assertFalse(self.backend.apply_request({"profile": "balanced"})[0])
        self.assertFalse(self.cfg.exists())

    def test_unprivileged_production_writes_denied_before_filesystem_access(self):
        # Only the privilege guard sees the production root. All actual paths
        # are still the temporary fixtures, even if the guard accidentally fails.
        self.mock_fans()
        self.put(self.choices, "quiet balanced")
        self.backend.root = Path("/")
        with patch.object(backend.os, "geteuid", return_value=1000), patch.object(backend, "_write") as write:
            for request in ({"profile": "balanced"}, {"fan_mode": "max"},
                            {"ac_profile": "quiet", "battery_profile": ""}):
                self.assertFalse(self.backend.apply_request(request)[0])
            write.assert_not_called()
        self.assertFalse(self.cfg.exists())

    def test_strict_requests(self):
        self.mock_fans()
        bad = [[], None, {"profile": []}, {"fan_mode": []}, {"restore": 1},
               {"fan_mode": "auto", "fan_speed": 25}, {"fan_mode": "custom"},
               {"fan_mode": "custom", "fan_speed": 45, "gpu_fan_speed": 0},
               {"fan_mode": "custom", "fan_speed": 55, "other": 1}]
        bad.extend({"fan_mode": "custom", "fan_speed": v}
                   for v in (None, {}, [], "50", True, 24, 101, 42.0))
        with patch.object(backend, "_write") as write:
            for request in bad:
                self.assertFalse(self.backend.apply_request(request)[0], request)
            write.assert_not_called()
        self.assertFalse(self.cfg.exists())

    def test_legacy_config_and_linked_fans(self):
        self.mock_fans()
        self.put(self.cfg, json.dumps({"fan_mode": "custom", "fan_speed": 75}))
        self.assertTrue(self.backend.apply_saved_config()[0])
        state = self.backend.get_control_state()
        self.assertTrue(state["independent"])
        self.assertEqual(state["cpu_pwm_pct"], 75)
        self.assertEqual(state["gpu_pwm_pct"], 75)
        self.assertTrue(self.backend.apply_request({"fan_mode": "max"})[0])
        self.assertEqual(self.backend.get_control_state()["fan_mode"], "max")
        self.assertTrue(self.backend.apply_request({"fan_mode": "auto"})[0])
        self.assertEqual(self.backend.get_control_state()["fan_mode"], "auto")

    def test_custom_independent_limits_and_atomic_save(self):
        self.mock_fans()
        request = {"fan_mode": "custom", "fan_speed": 25, "gpu_fan_speed": 100}
        self.assertTrue(self.backend.apply_request(request)[0])
        self.assertEqual((self.hwmon / "pwm1").read_text(), "64")
        self.assertEqual((self.hwmon / "pwm2").read_text(), "255")
        self.assertEqual(self.backend.load_config()["gpu_fan_speed"], 100)
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o644)
        with patch.object(backend.os, "replace", side_effect=OSError):
            ok, msg = self.backend.apply_request({"fan_mode": "auto"})
        self.assertFalse(ok)
        self.assertIn("applied", msg)
        self.assertEqual(self.backend.load_config()["fan_mode"], "custom")
        self.assertEqual(list(self.cfg.parent.iterdir()), [self.cfg])

    def test_second_channel_failure_recovers_auto(self):
        self.mock_fans()
        real_write = backend._write

        def write(path, value):
            if path.name == "pwm2":
                raise OSError("disconnected")
            real_write(path, value)

        with patch.object(backend, "_write", side_effect=write):
            ok, msg = self.backend.apply_request({"fan_mode": "custom", "fan_speed": 40})
        self.assertFalse(ok)
        self.assertIn("restored", msg)
        self.assertEqual(self.backend.get_control_state()["fan_mode"], "auto")
        self.assertFalse(self.cfg.exists())

    def test_readback_failure_and_failed_rollback_reported(self):
        self.mock_fans()
        real_write = backend._write

        def write(path, value):
            if path.name != "pwm2" and value != 2:
                real_write(path, value)

        with patch.object(backend, "_write", side_effect=write):
            ok, msg = self.backend.apply_request({"fan_mode": "custom", "fan_speed": 40})
        self.assertFalse(ok)
        self.assertIn("Could not confirm", msg)
        self.assertFalse(self.cfg.exists())

    def test_unrelated_or_incomplete_hardware_not_writable(self):
        self.mock_fans()
        self.put(self.hwmon / "name", "other")
        self.assertFalse(self.backend.apply_request({"fan_mode": "max"})[0])
        self.put(self.hwmon / "name", "acer")
        (self.hwmon / "pwm1").unlink()
        self.assertFalse(self.backend.apply_request({"fan_mode": "max"})[0])
        self.assertEqual((self.hwmon / "pwm1_enable").read_text().strip(), "2")

    def test_reject_unsafe_and_malformed_settings(self):
        self.mock_fans()
        for value in ("not json", "[]", '{"fan_mode":"custom","fan_speed":5}',
                      '{"fan_mode":"auto","extra":42}'):
            self.put(self.cfg, value)
            self.assertFalse(self.backend.apply_saved_config()[0])
        self.put(self.cfg, '{"fan_mode":"max"}')
        self.cfg.chmod(0o666)
        self.assertFalse(self.backend.apply_saved_config()[0])
        self.cfg.unlink()
        self.cfg.symlink_to(self.hwmon / "name")
        self.assertFalse(self.backend.apply_saved_config()[0])
        self.assertEqual(self.backend.get_control_state()["fan_mode"], "auto")

    def test_failed_restore_propagates_both_errors(self):
        self.put(self.cfg, '{"profile":"performance","fan_mode":"max"}')
        ok, msg = self.backend.apply_request({"restore": True})
        self.assertFalse(ok)
        self.assertIn("profile", msg)
        self.assertIn("fan", msg)

    def test_battery_health_source_and_disconnect(self):
        supply = self.backend.power
        self.put(supply / "BAT0/status", "Discharging")
        self.put(supply / "BAT0/capacity", 0)
        self.put(supply / "BAT0/energy_full", 400)
        self.put(supply / "BAT0/energy_full_design", 500)
        self.put(supply / "ACAD/type", "Mains")
        self.put(supply / "ACAD/online", 0)
        self.assertEqual(self.backend.get_power_source(), "battery")
        self.assertEqual(self.backend.get_battery_stats()["health_pct"], 80)
        self.assertEqual(self.backend.get_battery_stats()["capacity"], 0)
        self.put(supply / "ACAD/online", 1)
        self.put(supply / "BAT0/present", 0)
        self.assertEqual(self.backend.get_power_source(), "ac")
        self.assertFalse(self.backend.get_battery_stats()["present"])

    def test_gpu_partial_values_cache_and_timeout(self):
        row = "GPU, 123, N/A, 0, 4096, 48, N/A, 1200, 1300\n"
        self.run_tool.side_effect = [subprocess.CompletedProcess([], 0, row),
                                     subprocess.TimeoutExpired("nvidia-smi", 1.5)]
        with patch.object(backend.time, "monotonic", side_effect=[10, 11, 16]):
            g = self.backend.get_nvidia_stats()
            self.assertIsNone(g["utilization"])
            self.assertIsNone(g["power"])
            self.assertEqual(g["mem_used"], 0)
            self.assertEqual(g["mem_total"], 4096)
            self.assertEqual(g["clock_graphics"], 1200)
            self.assertEqual(g, self.backend.get_nvidia_stats())
            self.assertFalse(self.backend.get_nvidia_stats()["available"])
        self.assertEqual(self.run_tool.call_count, 2)

    def test_suspended_gpu_never_polled(self):
        card = self.backend.sys / "class/drm/card1/device"
        self.put(card / "vendor", "0x10de")
        self.put(card / "power/runtime_status", "suspended")
        self.assertFalse(self.backend.get_nvidia_stats()["available"])
        self.run_tool.assert_not_called()

    def test_cpu_first_sample_and_malformed_sensor(self):
        self.mock_fans()
        self.put(self.hwmon / "fan2_input", 0)
        self.put(self.hwmon / "temp1_input", "N/A")
        self.put(self.hwmon / "temp3_input", 45600)
        self.put(self.backend.proc / "stat", "cpu 10 0 0 10 0 0 0 0 5 0")
        self.put(self.backend.proc / "meminfo", "MemTotal: 2048 kB\nMemAvailable: 1024 kB")
        m = self.backend.get_all_metrics()
        self.assertIsNone(m["cpu_util"])
        self.assertIsNone(m["cpu_temp"])
        self.assertEqual(m["mem_util"], 50)
        self.assertEqual(m["gpu_temp"], 45.6)
        self.assertEqual(m["gpu_fan_rpm"], 0)
        self.put(self.backend.proc / "stat", "cpu 20 0 0 20 0 0 0 0 10 0")
        self.assertEqual(self.backend.get_cpu_utilization(), 50)

    def test_driver_status_inspection(self):
        self.assertEqual(self.backend.get_driver_status(), {
            "module_loaded": False,
            "predator_v4": None,
            "force_caps": None,
            "pwm_cap_forced": False,
        })
        params = self.backend.sys / "module/acer_wmi/parameters"
        self.put(params / "predator_v4", "N")
        self.put(params / "force_caps", "-1")
        self.assertEqual(self.backend.get_driver_status(), {
            "module_loaded": True,
            "predator_v4": False,
            "force_caps": -1,
            "pwm_cap_forced": False,
        })
        self.put(params / "predator_v4", "Y")
        self.put(params / "force_caps", "7680")
        self.assertEqual(self.backend.get_driver_status(), {
            "module_loaded": True,
            "predator_v4": True,
            "force_caps": 0x1e00,
            "pwm_cap_forced": True,
        })
