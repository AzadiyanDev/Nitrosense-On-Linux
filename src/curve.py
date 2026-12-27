"""Local fan curve simulator. No control service or hardware access."""
import json
from math import isfinite, tau
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gtk, PangoCairo

from chart import COLORS, color
from widgets import V, box, label, reading, title

TEMPS = (40, 55, 70, 85, 100)
DEFAULT = (25, 40, 60, 80, 100)


def target_at(points, temp):
    """Interpolate linearly and hold the nearest endpoint outside the range."""
    if type(temp) not in (int, float) or not isfinite(temp):
        return None
    if temp <= TEMPS[0]:
        return points[0]
    for i, high in enumerate(TEMPS[1:]):
        if temp <= high:
            fraction = (temp - TEMPS[i]) / (high - TEMPS[i])
            return points[i] + fraction * (points[i + 1] - points[i])
    return points[-1]


def load_curves(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError
    for name, points in data.items():
        if not (name.strip() and len(name) <= 32 and name.isprintable()
                and isinstance(points, list) and len(points) == len(TEMPS)
                and all(type(p) is int and 25 <= p <= 100 for p in points)
                and points == sorted(points)):
            raise ValueError
    return data


class CurveEditor(Gtk.Box):
    def __init__(self, notify, path=None):
        super().__init__(orientation=V, spacing=16)
        self.notify = notify
        self.path = Path(path) if path else Path(GLib.get_user_config_dir()) / "nitrosense/curves.json"
        self.points = list(DEFAULT)
        self.temps = (None, None)
        self.plot = Gtk.DrawingArea(content_height=168, hexpand=True)
        self.plot.set_draw_func(self._draw)
        self.plot.set_accessible_role(Gtk.AccessibleRole.IMG)
        self.plot.update_property([Gtk.AccessibleProperty.LABEL],
                                  ["Simulated fan targets by temperature. Values below."])
        self.preview = [label("—", "figure", True, align=1) for _ in self.temps]
        self.append(box(title("Fan curve simulator"),
                        label("Preview only. This curve never changes fan speeds.",
                              "subtle", wrap=True), self.plot,
                        box(label("CPU", "cpu device"), self.preview[0]),
                        box(label("GPU", "gpu device"), self.preview[1]),
                        gap=12, vertical=True, style="panel"))
        editor = box(title("PWM targets"),
                     label("Targets increase or stay level as temperature rises. "
                           "Moving a point adjusts its neighbors if needed.", "subtle", wrap=True),
                     vertical=True, gap=12, style="panel")
        self.scales = []
        self.values = []
        for i, temp in enumerate(TEMPS):
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 25, 100, 1)
            scale.set_hexpand(True)
            scale.set_draw_value(False)
            scale.set_round_digits(0)
            scale.set_value(DEFAULT[i])
            scale.update_property([Gtk.AccessibleProperty.LABEL], [f"Fan percent at {temp} °C"])
            scale.connect("value-changed", self._change, i)
            value = label(f"{DEFAULT[i]}%", "figure", align=1)
            value.set_width_chars(5)
            self.scales.append(scale)
            self.values.append(value)
            editor.append(box(label(f"{temp} °C", "figure"), scale, value))
        self.append(editor)

        self.name = Gtk.Entry(placeholder_text="Curve name", max_length=32, hexpand=True)
        self.name.set_width_chars(6)
        self.name.update_property([Gtk.AccessibleProperty.LABEL], ["Curve name"])
        self.save = Gtk.Button(label="Save")
        self.save.add_css_class("suggested-action")
        self.save.set_sensitive(False)
        self.save.connect("clicked", self._save)
        self.name.connect("changed", self._edited)
        self.name.connect("activate", self._save)
        self.saved = box(vertical=True, gap=4)
        storage = box(title("Local curves"), box(self.name, self.save), self.saved,
                      vertical=True, gap=12, style="panel")
        self.append(storage)
        try:
            self.curves = load_curves(self.path)
        except (OSError, ValueError, RecursionError):
            self.curves = None
            storage.append(label("Saved curves could not be read. Saving is disabled to "
                                 "protect the original file.", "warning", wrap=True))
        else:
            for name in self.curves:
                self._add_curve(name)

    def _add_curve(self, name):
        button = Gtk.Button()
        button.add_css_class("flat")
        button.set_child(box(label(name, expand=True), label("Load", "subtle")))
        button.connect("clicked", lambda _: self._load(name))
        self.saved.append(button)

    def _edited(self, *_):
        name = self.name.get_text().strip()
        self.save.set_sensitive(self.curves is not None and bool(name) and name.isprintable())
        self.save.set_label("Update" if self.curves and name in self.curves else "Save")

    def _save(self, *_):
        if not self.save.get_sensitive():
            return
        name = self.name.get_text().strip()
        curves = {**self.curves, name: self.points.copy()}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(self.path), json.dumps(curves, indent=2).encode())
        except (GLib.Error, OSError):
            self.notify("Could not save this curve.")
            return
        if name not in self.curves:
            self._add_curve(name)
        self.curves = curves
        self._edited()
        self.notify("Curve saved locally.")

    def _load(self, name):
        self.name.set_text(name)
        self._sync(self.curves[name].copy())

    def _change(self, scale, i):
        p = round(scale.get_value())
        if self.points[i] != p:
            self._sync([min(v, p) if j < i else max(v, p) if j > i else p
                        for j, v in enumerate(self.points)])

    def _sync(self, points):
        self.points = points
        for scale, value, p in zip(self.scales, self.values, points):
            scale.set_value(p)
            value.set_label(f"{p}%")
        self._refresh()

    def update(self, metrics):
        temps = (metrics.get("cpu_temp"), metrics.get("gpu_temp"))
        if self.temps != temps:
            self.temps = temps
            self._refresh()

    def _refresh(self):
        for widget, temp in zip(self.preview, self.temps):
            pct = target_at(self.points, temp)
            widget.set_label("—" if pct is None else
                             f"{reading(temp, ' °C', 1)}  →  {reading(pct, '%')}")
        self.plot.queue_draw()

    def _draw(self, widget, cr, width, height):
        palette = COLORS[Adw.StyleManager.get_default().get_dark()]
        layout = widget.create_pango_layout("100%")
        w, h = layout.get_pixel_size()
        left, right, top, bottom = w + 10, width - 6, h / 2 + 1, height - h - 12
        if left >= right or top >= bottom:
            return

        def x(temp):
            return left + (right - left) * min(1, max(0, (temp - TEMPS[0]) / (TEMPS[-1] - TEMPS[0])))

        def y(pct):
            return bottom - (bottom - top) * (pct - 25) / 75

        def text(value, pos, baseline, align):
            layout.set_text(value, -1)
            color(cr, palette[2])
            cr.move_to(round(pos - align * layout.get_pixel_size()[0]), round(baseline - h / 2))
            PangoCairo.show_layout(cr, layout)

        for p in (25, 50, 75, 100):
            text(f"{p}%", left - 8, y(p), 1)
            color(cr, palette[3])
            cr.set_line_width(1)
            cr.move_to(left, y(p))
            cr.line_to(right, y(p))
            cr.stroke()
        text(f"{TEMPS[0]} °C", left, height - h / 2, 0)
        text(f"{TEMPS[-1]} °C", right, height - h / 2, 1)
        color(cr, palette[2])
        cr.set_line_width(2)
        cr.new_path()
        for temp, p in zip(TEMPS, self.points):
            cr.line_to(x(temp), y(p))
        cr.stroke()
        for temp, p in zip(TEMPS, self.points):
            cr.arc(x(temp), y(p), 3, 0, tau)
            cr.fill()
        for i, temp in enumerate(self.temps):
            p = target_at(self.points, temp)
            if p is not None:
                color(cr, palette[i])
                cr.arc(x(temp), y(p), 5 if i == 0 else 4, 0, tau)
                if i == 0:
                    cr.stroke()
                else:
                    cr.fill()
