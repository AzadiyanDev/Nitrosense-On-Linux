"""GTK integration tests with an in-memory controller and temporary preferences."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
try:
    from gui import Adw, Gdk, GLib, Gtk, NitroSenseWindow
except ImportError:
    Gdk = None

METRICS = dict(cpu_temp=40, gpu_temp=0, cpu_util=20, cpu_fan_rpm=2140, gpu_fan_rpm=0,
               fan_mode="auto", fan_supported=True, independent=True,
               cpu_pwm_pct=55, gpu_pwm_pct=45, power_source="ac", model="Long model " * 12,
               profile=dict(display="Balanced", normalized="balanced",
                            choices=["performance", "balanced", "eco", "quiet"]),
               nvidia=dict(utilization=0, power=7), battery=dict(capacity=80, present=True))


@unittest.skipUnless(Gdk and Gdk.Display.get_default(), "GTK display required")
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()
        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).resolve().parents[1] / "src/style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, 600)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "preferences.json"
        self.backend, self.controller = Mock(), Mock()
        self.controller.get_state.return_value = METRICS
        self.controller.apply.return_value = True, "Applied"
        self.backend.get_all_metrics.return_value = METRICS
        self.win = NitroSenseWindow(backend=self.backend, controller=self.controller,
                                    preferences_path=self.path)
        self.win.update_stats(METRICS, True)
        self.c = self.win.controls

    def tearDown(self):
        self.win.close_monitor()
        self.win.destroy()

    def until(self, condition):
        limit = time.monotonic() + 3
        while not condition():
            GLib.MainContext.default().iteration(False)
            time.sleep(.002)
            self.assertLess(time.monotonic(), limit)

    def test_no_passive_writes_or_stale_controls(self):
        for mode in ("auto", "max"):
            self.win.update_stats(dict(METRICS, fan_mode=mode), True)
            self.assertFalse(self.c.manual.is_sensitive())
            self.c._preset(None, 30)
            self.c._apply_speed(None)
        self.win.update_stats(dict(METRICS, fan_mode="custom"), True)
        self.assertEqual(self.c._targets(), [55, 45])
        self.assertEqual(self.win.panels[1].rpm.get_label(), "0 RPM")
        self.win.update_stats({}, False)
        self.assertFalse(self.c.modes.is_sensitive())
        self.assertEqual(self.win.panels[1].rpm.get_label(), "—")
        self.assertEqual(self.win.gpu.values["power"].get_label(), "—")
        self.controller.apply.assert_not_called()

    def test_edit_save_load_and_apply_once(self):
        self.c.buttons["custom"].emit("clicked")
        self.c._preset(None, 75)
        self.c.linked.set_active(False)
        self.c.sliders["GPU"].set_value(50)
        self.c.preset_name.set_text("Work")
        self.c._save_speed(None)
        self.c._preset(None, 30)
        self.c._load_speed(None, "Work")
        self.assertEqual(self.c._targets(), [75, 50])
        self.controller.apply.assert_not_called()
        self.c._apply_speed(None)
        self.c._apply_speed(None)
        self.until(lambda: not self.win.pending and not self.win.sampling)
        self.controller.apply.assert_called_once_with(
            {"fan_mode": "custom", "fan_speed": 75, "gpu_fan_speed": 50})

    def test_preferences_rules_and_layout(self):
        self.win.prefs.alerts.set_active(True)
        self.assertTrue(self.path.exists())
        self.win.prefs.ac.set_selected(3)
        self.win.update_stats(METRICS, True)
        self.assertEqual(self.win.prefs.ac.get_selected(), 3)
        for page in ("compact", "home", "settings", "curve", "details", "home"):
            self.win.show_page(page)
            self.assertEqual(self.win.stack.get_visible_child_name(), page)
        self.controller.apply.assert_not_called()

    def test_resizing_and_large_type(self):
        settings = Gtk.Settings.get_default()
        original = settings.get_property("gtk-font-name")
        self.addCleanup(settings.set_property, "gtk-font-name", original)
        for size in (11, 13.75, 16.5):
            settings.set_property("gtk-font-name", f"Sans {size}")
            while GLib.MainContext.default().iteration(False):
                pass
            self.win.update_stats(dict(METRICS, fan_mode="custom"), True)
            for width in (1140, 360, 480, 767, 768, 860, 1024, 1025, 1279, 1280, 1440, 1920):
                with self.subTest(width=width, size=size):
                    for _ in range(3):
                        self.win.overlay.allocate(width, 720, -1, None)
                        self.win._resize()
                    self.assertLessEqual(self.win.scroller.get_hadjustment().get_upper(), width + 1)
        self.controller.apply.assert_not_called()

    def test_denial_restores_confirmed_state(self):
        self.controller.apply.return_value = (False, "Cancelled")
        self.win.toast = Mock()
        self.c.buttons["max"].emit("clicked")
        self.assertTrue(self.win.close_monitor())
        self.until(lambda: not self.win.pending and not self.win.sampling)
        self.assertTrue(self.c.buttons["auto"].get_active())
        self.assertFalse(self.c.buttons["max"].get_active())
        self.win.toast.assert_called_with("Failed: Cancelled")
        self.controller.apply.assert_called_once_with({"fan_mode": "max"})

    def test_slow_reader_does_not_block_or_overlap(self):
        ready = threading.Event()
        self.addCleanup(ready.set)
        self.backend.get_all_metrics.side_effect = lambda state: (ready.wait(2), METRICS)[1]
        self.win.sample()
        self.win.sample()
        GLib.idle_add(ready.set)
        self.until(lambda: not self.win.sampling)
        self.backend.get_all_metrics.assert_called_once()
        self.assertTrue(ready.is_set())
