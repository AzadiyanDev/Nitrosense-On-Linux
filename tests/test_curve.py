"""Simulated fan targets use telemetry supplied by the UI and only local storage."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gtk
except (ImportError, ValueError) as err:
    raise unittest.SkipTest("The GTK test needs PyGObject, GTK 4, libadwaita and Cairo") from err

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "src"), *sys.path]):
    from curve import CurveEditor, DEFAULT, target_at


class InterpolationTests(unittest.TestCase):
    def test_interpolation_and_endpoint_hold(self):
        for temp, expected in ((None, None), (float("nan"), None), ("N/A", None),
                               (15, 25), (55, 40), (62.5, 50), (100, 100), (110, 100)):
            self.assertEqual(target_at(DEFAULT, temp), expected)


@unittest.skipUnless(Gdk.Display.get_default(), "GTK display unavailable")
class CurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "curves.json"
        self.messages = []
        self.editor = CurveEditor(self.messages.append, self.path)

    def test_changes_are_monotonic_and_update_preview_only(self):
        self.editor.update({"cpu_temp": 70, "gpu_temp": None})
        self.assertIn("60%", self.editor.preview[0].get_label())
        self.assertEqual(self.editor.preview[1].get_label(), "—")
        self.editor.scales[1].set_value(90)
        self.assertEqual(self.editor.points, [25, 90, 90, 90, 100])
        self.assertIn("90%", self.editor.preview[0].get_label())
        self.editor.scales[3].set_value(30)
        self.assertEqual(self.editor.points, [25, 30, 30, 30, 100])
        self.editor.update({})
        self.assertEqual(self.editor.preview[0].get_label(), "—")
        self.assertFalse(self.path.exists())

    def test_save_reload_and_update(self):
        w = self.editor
        w.name.set_text("   ")
        self.assertFalse(w.save.get_sensitive())
        w.name.set_text("کار")
        w.save.emit("clicked")
        w.scales[0].set_value(35)
        w.name.set_text("Game")
        w.save.emit("clicked")
        self.assertEqual(w.curves["کار"], list(DEFAULT))
        other = CurveEditor(self.messages.append, self.path)
        other.saved.get_last_child().emit("clicked")
        self.assertEqual(other.name.get_text(), "Game")
        self.assertEqual(other.points[0], 35)
        other.scales[0].set_value(28)
        other.save.emit("clicked")
        data = json.loads(self.path.read_text())
        self.assertEqual(set(data), {"Game", "کار"})
        self.assertEqual(data["Game"][0], 28)

    def test_corrupted_curves_are_not_overwritten(self):
        for data in ("[", '{"A":[30,30,30,25,90]}', '{"A":[23,35,60,90,100]}'):
            self.path.write_text(data)
            w = CurveEditor(self.messages.append, self.path)
            w.name.set_text("New")
            w.save.emit("clicked")
            self.assertEqual(self.path.read_text(), data)

    def test_narrow_layout_and_drawing(self):
        w = self.editor
        w.update({"cpu_temp": 68.5, "gpu_temp": 53.9})
        w.name.set_text("Wide" * 8)
        w.save.emit("clicked")
        self.assertLessEqual(w.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 320)
        for width in (256, 620):
            context = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, width, 168))
            w._draw(w.plot, context, width, 168)
