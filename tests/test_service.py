"""No system bus, root privileges or real hardware are used."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import client
try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = None
else:
    from service import ACTION, ControlService, parse_request


@unittest.skipUnless(Gio, "Requires PyGObject")
class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.get_power_source.return_value = "ac"
        self.backend.load_config.return_value = {"ac_profile": "performance", "battery_profile": "eco"}
        self.backend.apply_saved_config.return_value = (True, "Saved settings applied")
        self.backend.apply_request.return_value = (True, "Applied")
        self.backend.set_platform_profile.return_value = (True, "Applied")
        self.service = ControlService(self.backend, Mock())

    def tearDown(self):
        if self.service.power_timer is not None:
            GLib.source_remove(self.service.power_timer)

    def test_validate_before_authorization(self):
        for req in (None, {}, {"profile": "invalid"}, {"restore": 1},
                    {"fan_mode": "auto", "fan_speed": 50},
                    {"fan_mode": "custom", "fan_speed": False},
                    {"fan_mode": "custom", "fan_speed": 25, "gpu_fan_speed": 101},
                    {"profile": "balanced", "fan_mode": "auto"}, {"ac_profile": "eco"}):
            with self.subTest(req=req), self.assertRaises(ValueError):
                parse_request(json.dumps(req))
        for req in ({"restore": True}, {"fan_mode": "max"}, {"profile": "performance"},
                    {"fan_mode": "custom", "fan_speed": 25, "gpu_fan_speed": 100},
                    {"ac_profile": "", "battery_profile": "eco"}):
            self.assertEqual(parse_request(json.dumps(req)), req)

    def test_resume_and_source_change_without_enforcement(self):
        self.service.on_sleep(None, None, None, None, None, GLib.Variant("(b)", (True,)))
        self.backend.apply_saved_config.assert_not_called()
        self.service.on_sleep(None, None, None, None, None, GLib.Variant("(b)", (False,)))
        self.backend.apply_saved_config.assert_called_once_with(skip_profile=True)
        self.assertIsNotNone(self.service.power_timer)
        self.backend.set_platform_profile.assert_called_once_with("performance", save=False)
        self.service.apply({"profile": "balanced"})
        for source in ("ac", None, "ac", "battery", "battery"):
            self.backend.get_power_source.return_value = source
            self.service.poll_power()
        self.assertEqual(self.backend.set_platform_profile.call_count, 2)
        self.backend.set_platform_profile.assert_called_with("eco", save=False)

    def test_power_rule_opt_in_and_failure(self):
        self.backend.load_config.return_value = {}
        self.service.restore()
        self.backend.apply_saved_config.assert_called_once_with(skip_profile=False)
        self.assertIsNone(self.service.power_timer)
        self.backend.get_power_source.return_value = "battery"
        self.service.poll_power()
        self.backend.set_platform_profile.assert_not_called()
        rules = {"ac_profile": "", "battery_profile": "eco"}
        self.backend.load_config.return_value = rules
        self.backend.set_platform_profile.return_value = (False, "device unavailable")
        with self.assertLogs(level="WARNING"):
            ok, msg = self.service.perform(lambda: self.service.apply(rules))
        self.assertFalse(ok)
        self.assertIn("device unavailable", msg)
        self.assertEqual(self.service.last_error, msg)
        self.backend.load_config.return_value = {"ac_profile": "", "battery_profile": ""}
        self.service.perform(lambda: self.service.apply(self.backend.load_config()))
        self.assertIsNone(self.service.power_timer)
        self.assertEqual(self.service.last_error, "")

    @unittest.skipUnless(shutil.which("dbus-daemon"), "Requires a private D-Bus daemon")
    def test_private_dbus_with_simulated_authority(self):
        # Exercise the real Gio wire signatures, including polkit sender identity.
        # A separate daemon avoids resetting GTK's process-wide session bus.
        with contextlib.ExitStack() as cleanup:
            private = cleanup.enter_context(subprocess.Popen(
                ["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                stdout=subprocess.PIPE, text=True))
            cleanup.callback(private.terminate)
            address = private.stdout.readline().strip()
            self.assertTrue(address)
            flags = (Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
                     Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
            bus = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
            peer = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
            cleanup.callback(bus.close_sync, None)
            cleanup.callback(peer.close_sync, None)
            for name in (client.BUS_NAME, "org.freedesktop.PolicyKit1"):
                bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                              "org.freedesktop.DBus", "RequestName", GLib.Variant("(su)", (name, 0)),
                              GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 1000, None)
            self.service.bus = bus
            self.backend.get_control_state.return_value = {"fan_mode": "auto"}
            self.service.register()
            checks = []

            def polkit(_bus, _sender, _path, _iface, _method, params, invocation):
                checks.append(params.unpack())
                invocation.return_value(GLib.Variant("((bba{ss}))", ((len(checks) == 2, False, {}),)))

            info = Gio.DBusNodeInfo.new_for_xml("""
              <node><interface name="org.freedesktop.PolicyKit1.Authority">
              <method name="CheckAuthorization">
                <arg type="(sa{sv})"/><arg type="s"/><arg type="a{ss}"/>
                <arg type="u"/><arg type="s"/><arg type="(bba{ss})" direction="out"/>
              </method></interface></node>""").interfaces[0]
            bus.register_object("/org/freedesktop/PolicyKit1/Authority", info, polkit, None, None)
            loop = GLib.MainLoop()
            replies = []

            def run_client():
                try:
                    replies.append(client.get_state())
                    for profile in ("invalid", "balanced", "quiet"):
                        replies.append(client.apply({"profile": profile}))
                finally:
                    GLib.idle_add(loop.quit)

            with patch.object(Gio, "bus_get_sync", return_value=peer):
                worker = threading.Thread(target=run_client, daemon=True)
                worker.start()
                timeout = GLib.timeout_add_seconds(5, loop.quit)
                loop.run()
                worker.join(timeout=1)
                self.assertFalse(worker.is_alive(), "Private bus request timed out")
                GLib.source_remove(timeout)
            self.assertEqual(replies[0]["fan_mode"], "auto")
            self.assertEqual([ok for ok, _ in replies[1:]], [False, False, True])
            self.assertEqual(len(checks), 2)
            for subject, action, _, flags, _ in checks:
                self.assertEqual(subject, ("system-bus-name", {"name": peer.get_unique_name()}))
                self.assertEqual(action, ACTION)
                self.assertEqual(flags, 1)
            self.backend.apply_request.assert_called_once_with({"profile": "quiet"})


class PackagingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "stage"
        self.conf = self.root / "etc/nitrosense"

    def run_script(self, script, *args):
        subprocess.run(["bash", str(ROOT / script), *args],
                       env=dict(os.environ, DESTDIR=str(self.root)), capture_output=True, check=True)

    def test_install_upgrade_remove(self):
        self.conf.mkdir(parents=True)
        cfg = self.conf / "config.json"
        cfg.write_text('{"profile":"quiet"}')
        applications = self.root / "usr/local/share/applications"
        applications.mkdir(parents=True)
        legacy = applications / "nitrosense.desktop"
        legacy.touch()
        self.run_script("install.sh")
        self.run_script("install.sh")
        self.assertEqual(cfg.read_text(), '{"profile":"quiet"}')
        daemon = self.root / "usr/local/bin/nitrosensed"
        self.assertTrue(os.access(daemon, os.X_OK))
        app = self.root / "usr/local/share/nitrosense"
        self.assertTrue(os.access(app / "gui.py", os.X_OK))
        for source in (ROOT / "src").glob("*"):
            if source.suffix in (".py", ".css"):
                self.assertTrue((app / source.name).exists(), source.name)
        self.assertFalse(legacy.exists())
        self.assertTrue((applications / "com.acer.nitrosense.desktop").is_file())
        self.assertTrue((self.root / "usr/share/polkit-1/actions/org.nitrosense.control.policy").exists())
        cache = app / "__pycache__"
        cache.mkdir()
        (cache / "client.cpython-313.pyc").touch()
        self.run_script("uninstall.sh")
        self.assertFalse(app.exists())
        self.assertFalse(daemon.exists())
        self.assertTrue(cfg.exists())
        self.run_script("uninstall.sh", "--purge")
        self.assertFalse(cfg.exists())

    def test_quarantine_legacy_and_symlinks(self):
        target = self.root.parent / "unrelated"
        target.write_text("unchanged")
        target.chmod(0o600)
        self.conf.mkdir(parents=True)
        cfg = self.conf / "config.json"
        cfg.symlink_to(target)
        self.run_script("install.sh")
        self.assertFalse(cfg.is_symlink())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.read_text(), "unchanged")
        self.conf.chmod(0o777)
        cfg.write_text('{"fan_mode":"max"}')
        self.run_script("install.sh")
        self.assertFalse(cfg.exists())
        self.assertEqual(len(list(self.conf.parent.glob("nitrosense-legacy.*"))), 2)

    def test_refuse_redirected_staging_tree(self):
        outside = self.root.parent / "unrelated"
        outside.mkdir()
        self.root.mkdir()
        (self.root / "usr").symlink_to(outside, target_is_directory=True)
        for script in ("install.sh", "uninstall.sh"):
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_script(script)
            self.assertEqual(list(outside.iterdir()), [])

    def test_installer_flags_and_driver_config_cleanup(self):
        self.run_script("install.sh", "--no-deps", "--no-driver")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_script("install.sh", "--bogus-flag")
        modprobe_dir = self.root / "etc/modprobe.d"
        modules_load_dir = self.root / "etc/modules-load.d"
        modprobe_dir.mkdir(parents=True)
        modules_load_dir.mkdir(parents=True)
        managed_mod = modprobe_dir / "nitrosense-acer-wmi.conf"
        managed_load = modules_load_dir / "nitrosense-acer-wmi.conf"
        user_mod = modprobe_dir / "acer_wmi.conf"
        managed_mod.write_text("options acer_wmi predator_v4=1 force_caps=0x1e00\n")
        managed_load.write_text("acer_wmi\n")
        user_mod.write_text("options acer_wmi predator_v4=1\n")
        self.run_script("uninstall.sh")
        self.assertFalse(managed_mod.exists())
        self.assertFalse(managed_load.exists())
        self.assertTrue(user_mod.exists())
