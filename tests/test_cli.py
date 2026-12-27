"""CLI tests use fake telemetry and D-Bus clients. No hardware access."""
from contextlib import redirect_stderr, redirect_stdout
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


loader = SourceFileLoader("nitrosense_cli", str(Path(__file__).resolve().parents[1] / "bin/nitrosense"))
cli = module_from_spec(spec_from_loader(loader.name, loader))
with patch.object(sys, "path", sys.path.copy()):
    loader.exec_module(cli)


class CliTests(unittest.TestCase):
    def setUp(self):
        backend = patch.object(cli, "NitroBackend")
        self.factory = backend.start()
        self.addCleanup(backend.stop)
        self.backend = self.factory.return_value
        self.backend.get_all_metrics.side_effect = lambda service: {
            "cpu_temp": None, "cpu_fan_rpm": 0, "mem_util": 0,
            "nvidia": None, "battery": None, "profile": None,
            "daemon_active": bool(service), **service,
        }
        client = patch.object(cli, "client")
        self.client = client.start()
        self.addCleanup(client.stop)
        self.client.apply.return_value = (True, "Saved")
        self.client.get_state.return_value = {
            "profile": {"normalized": "eco", "choices": ["quiet", "eco"]},
            "fan_supported": True, "independent": True, "ac_profile": "quiet",
        }

    def invoke(self, argv):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = cli.main(argv.split())
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_requests_go_only_to_service(self):
        cases = {
            "whisper": {"profile": "quiet"}, "quiet": {"profile": "quiet"},
            "eco": {"profile": "eco"}, "balanced": {"profile": "balanced"},
            "PERF": {"profile": "performance"}, "performance": {"profile": "performance"},
            "auto": {"fan_mode": "auto"}, "max": {"fan_mode": "max"},
            "fan 25": {"fan_mode": "custom", "fan_speed": 25, "gpu_fan_speed": 25},
            "fan 45 100": {"fan_mode": "custom", "fan_speed": 45, "gpu_fan_speed": 100},
            "apply-saved": {"restore": True},
            "rules perf eco": {"ac_profile": "performance", "battery_profile": "eco"},
            "rules off quiet": {"ac_profile": "", "battery_profile": "quiet"},
            "rules off off": {"ac_profile": "", "battery_profile": ""},
        }
        for args, expected in cases.items():
            with self.subTest(args=args):
                self.client.reset_mock()
                self.assertEqual(self.invoke(args), (0, "Saved\n", ""))
                self.client.apply.assert_called_once_with(expected)
        self.factory.assert_not_called()

    def test_invalid_commands_never_apply(self):
        for args in ("fan", "fan 24", "fan 50 101", "fan 30 55 60", "fan 65.5", "max 60",
                     "perf --watch", "gui --json", "rules", "rules off", "rules off fast", "bogus"):
            with self.subTest(args=args):
                code, _, error = self.invoke(args)
                self.assertEqual(code, 2)
                self.assertIn("error:", error)
        self.client.apply.assert_not_called()
        self.factory.assert_not_called()

    def test_failure_is_reported_in_both_formats(self):
        self.client.apply.return_value = (False, "Authorization denied")
        self.assertEqual(self.invoke("auto"), (1, "", "Authorization denied\n"))
        code, out, err = self.invoke("--json fan 80")
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(json.loads(out), {"ok": False, "message": "Authorization denied"})

    def test_missing_values_are_distinct_from_zero(self):
        self.client.get_state.return_value = {}
        code, out, err = self.invoke("")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("monitor only", out)
        self.assertIn("0 RPM", out)
        self.assertNotIn("0 °C", out)
        data = json.loads(self.invoke("status --json")[1])
        self.assertFalse(data["daemon_active"])
        self.assertIsNone(data["cpu_temp"])
        self.assertEqual(data["cpu_fan_rpm"], 0)
        self.client.apply.assert_not_called()

    def test_watch_stream_has_one_json_object_per_sample(self):
        with patch.object(cli.time, "sleep", side_effect=[None, KeyboardInterrupt()]):
            code, out, err = self.invoke("-w --json")
        self.assertEqual((code, err), (0, ""))
        samples = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(len(samples), 2)
        self.assertTrue(samples[0]["daemon_active"])
        self.assertEqual(samples[1]["ac_profile"], "quiet")
        self.client.apply.assert_not_called()

    def test_doctor_reports_failures_without_sampling_or_writing(self):
        self.assertEqual(self.invoke("doctor")[0], 0)
        self.client.get_state.return_value = {}
        self.backend.get_control_state.return_value = {"profile": None, "fan_supported": False}
        code, out, err = self.invoke("doctor --json")
        self.assertEqual((code, err), (1, ""))
        report = json.loads(out)
        self.assertFalse(report["daemon_active"])
        self.assertEqual(len(report["issues"]), 3)
        self.backend.get_all_metrics.assert_not_called()
        self.client.apply.assert_not_called()

    def test_doctor_emits_acer_wmi_hint_when_predator_v4_disabled(self):
        self.client.get_state.return_value = {
            "profile": {"normalized": None, "choices": []},
            "fan_supported": False, "independent": False,
        }
        self.backend.get_driver_status.return_value = {
            "module_loaded": True, "predator_v4": False,
            "force_caps": -1, "pwm_cap_forced": False,
        }
        code, out, err = self.invoke("doctor")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("acer_wmi (predator_v4=off, force_caps=default)", out)
        self.assertIn("Hint:", out)
        self.assertIn("predator_v4=1 force_caps=0x1e00", out)
        code, out, err = self.invoke("doctor --json")
        self.assertEqual((code, err), (1, ""))
        report = json.loads(out)
        self.assertEqual(report["driver"]["predator_v4"], False)
        self.assertEqual(len(report["hints"]), 1)

    def test_profile_is_read_locally_even_without_daemon(self):
        self.backend.get_control_state.return_value = {"profile": {"normalized": "eco"}}
        self.assertEqual(self.invoke("get-profile"), (0, "eco\n", ""))
        self.backend.get_control_state.return_value = {}
        self.assertEqual(self.invoke("get-profile")[0], 1)
        self.client.get_state.assert_not_called()
        self.client.apply.assert_not_called()

    def test_gui_does_not_sample(self):
        with patch.object(cli.os, "execv") as launch:
            self.assertEqual(self.invoke("gui")[0], 0)
            launch.assert_called_once_with(sys.executable, [sys.executable, str(cli.APP_DIR / "gui.py")])
        self.factory.assert_not_called()
        self.client.apply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
