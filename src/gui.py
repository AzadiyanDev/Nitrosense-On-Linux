#!/usr/bin/python3
"""NitroSense GTK dashboard. Hardware operations never run on the GTK thread."""
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import client
from backend import NitroBackend
from chart import Chart
from controls import Controls
from curve import CurveEditor
from history import History, TemperatureAlert
from preferences import Preferences
from widgets import H, V, Details, DevicePanel, box, icon_button, label, reading, segments, title


class Monitor(Gtk.Box):
    def __init__(self, history, export):
        super().__init__(orientation=V, spacing=16)
        self.history = history
        self.add_css_class("panel")
        self.minutes = 5
        self.metric = "temp"
        self.chart = Chart()
        self.export = icon_button("document-save-symbolic", "Export visible history as CSV", export)
        self.append(title("History", self.export))
        metric, _ = segments({"temp": "°C", "fan_rpm": "RPM"}, self.metric, self._metric)
        times, _ = segments({5: "5 min", 15: "15 min", 60: "1 h"}, self.minutes, self._range)
        self.toolbar = box(metric, Gtk.Box(hexpand=True), times)
        self.append(self.toolbar)
        self.append(self.chart)
        self.append(Gtk.Separator())
        self.stats = {}
        for key in ("header", "cpu", "gpu"):
            values = [label(s, "figure summary subtle" if key == "header" else "figure summary",
                            expand=True, align=1)
                      for s in (("Min", "Avg", "Peak") if key == "header" else ("—",) * 3)]
            self.stats[key] = values
            self.append(box(label("" if key == "header" else key.upper(), key + " device"),
                            *values, homogeneous=True))

    def _range(self, minutes):
        self.minutes = minutes
        self.refresh()

    def _metric(self, metric):
        self.metric = metric
        self.refresh()

    def refresh(self):
        rows = self.history.window(self.minutes)
        keys = [device + "_" + self.metric for device in ("cpu", "gpu")]
        self.chart.update(rows, keys, self.minutes)
        self.export.set_sensitive(bool(rows))
        for device, key in zip(("cpu", "gpu"), keys):
            stats = self.history.stats(rows, key) or (None,) * 3
            for field, value in zip(self.stats[device], stats):
                field.set_label(reading(value, digits=1 if self.metric == "temp" else 0))


class NitroSenseWindow(Adw.ApplicationWindow):
    def __init__(self, application=None, backend=None, controller=client, preferences_path=None):
        super().__init__(application=application, title="NitroSense", default_width=1140,
                         default_height=772)
        self.backend = backend
        self.controller = controller
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nitro")
        self.closed = self.sampling = self.pending = self.online = False
        self.generation = 0
        self.timer = 0
        self.history = History()
        self.alerts = {name: TemperatureAlert() for name in ("CPU", "GPU")}
        self.add_css_class("nitro")
        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        self.stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.back = icon_button("go-previous-symbolic", "Dashboard", lambda _: self.show_page("home"))
        self.settings = icon_button("emblem-system-symbolic", "Settings and power rules",
                                    lambda _: self.show_page("settings"))
        self.details_btn = icon_button("view-list-symbolic", "Hardware details",
                                       lambda _: self.show_page("details"))
        self.mini = icon_button("view-restore-symbolic", "Compact monitor",
                                lambda _: self.show_page("compact"))
        self.name = label("NitroSense", "device")
        self.model = label("", "subtle aside")
        self.header = Adw.HeaderBar()
        self.header.set_title_widget(box(self.name, self.model, vertical=True, gap=0))
        self.header.pack_start(self.back)
        self.header.pack_start(self.mini)
        self.header.pack_end(self.settings)
        self.header.pack_end(self.details_btn)
        self.status = label("Connecting…", "subtle aside", True)
        self.power = label("", "subtle aside")
        self.banner = label("", "notice", wrap=True)
        self.banner.set_visible(False)
        self.overlay.set_child(box(self.header, self.stack, vertical=True, gap=0))
        self.panels = [DevicePanel(key) for key in ("cpu", "gpu")]
        self.devices = box(*self.panels, gap=16, homogeneous=True)
        self.monitor = Monitor(self.history, self.export_csv)
        self.prefs = Preferences(self.submit, self.toast, preferences_path)
        self.controls = Controls(self.submit, lambda: self.show_page("settings"), self.toast,
                                 self.prefs.path.with_name("fan-presets.json"))
        self.controls.set_hexpand(False)
        self.controls.set_sensitive(False)
        self.overview = Details("System", {"mem": "Memory", "power": "GPU power", "bat": "Battery"})
        self.controls.append(self.overview)
        self.left = box(self.devices, self.monitor, vertical=True, gap=16, hexpand=True)
        self.controls.set_valign(Gtk.Align.START)
        self.columns = Gtk.Grid(row_spacing=16, column_spacing=20)
        self.columns.attach(self.left, 0, 0, 1, 1)
        self.columns.attach(self.controls, 1, 0, 1, 1)
        self.home = box(box(self.status, self.power), self.banner, self.columns,
                        vertical=True, gap=16)
        self.scroller = self._page("home", self.home, 1440)
        self._page("settings", self.prefs, 660)
        self.curve = CurveEditor(self.toast, self.prefs.path.with_name("curves.json"))
        self._page("curve", self.curve, 720)
        simulator = Gtk.Button(label="Fan curve simulator")
        simulator.connect("clicked", lambda b: self.show_page("curve"))
        self.prefs.append(simulator)
        self._build_details()
        self.compact_fields = []
        compact = box(vertical=True, style="compact")
        for device in ("CPU", "GPU"):
            temp, rpm = label("—", "figure device", True, align=1), label("—", "figure", True, align=1)
            compact.append(box(label(device, device.lower() + " device"), temp, rpm, homogeneous=True))
            self.compact_fields.append((temp, rpm))
        self.stack.add_named(compact, "compact")
        self.show_page("home")
        self.style = Adw.StyleManager.get_default()
        self.style_ids = [self.style.connect("notify::" + prop, self._appearance)
                          for prop in ("dark", "high-contrast")]
        self._appearance()
        self._layout = None
        self.scroller.get_hadjustment().connect("changed", self._schedule_resize)
        self._resize_queued = False
        self._resize()
        self.connect("map", self._mapped)
        self.connect("unmap", self._unmapped)
        self.connect("close-request", self.close_monitor)

    def _page(self, key, content, width):
        clamp = Adw.Clamp(maximum_size=width, tightening_threshold=int(width * .86))
        clamp.set_child(content)
        for side in ("start", "end", "top", "bottom"):
            getattr(content, "set_margin_" + side)(20)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        scroll.set_child(clamp)
        self.stack.add_named(scroll, key)
        return scroll

    def _appearance(self, *_):
        for style, enabled in (("dark", self.style.get_dark()), ("contrast", self.style.get_high_contrast())):
            (self.add_css_class if enabled else self.remove_css_class)(style)
        self.monitor.chart.queue_draw()
        self.curve.plot.queue_draw()

    def _schedule_resize(self, *_):
        # Never change a size request during allocation of the scrolled child.
        if not self._resize_queued:
            self._resize_queued = True
            GLib.idle_add(self._resize)

    def _resize(self, *_):
        self._resize_queued = False
        if self.closed:
            return
        width = self.scroller.get_width() or 1140
        font = self.get_pango_context().get_font_description()
        base = 14.67 if font.get_size_is_absolute() else 11
        font_scale = max(1, font.get_size() / 1024 / base)
        narrow = width < 768 * font_scale
        wide = width >= 1025 * font_scale
        if self._layout == (width, font_scale):
            return
        self._layout = (width, font_scale)
        if wide and self.monitor.get_parent() == self.home:
            self.home.remove(self.monitor)
            self.left.append(self.monitor)
        elif not wide and self.monitor.get_parent() == self.left:
            self.left.remove(self.monitor)
            self.home.append(self.monitor)
        self.controls.arrange(1 if wide or width < 400 * font_scale else 2 if narrow else 4)
        position = self.columns.get_layout_manager().get_layout_child(self.controls)
        position.set_column(int(wide))
        position.set_row(int(not wide))
        self.devices.set_orientation(V if narrow else H)
        self.controls.set_size_request(min(472, int(width * .36)) if wide else -1, -1)
        self.columns.set_column_spacing(24 if width >= 1280 else 16)
        self.monitor.toolbar.set_orientation(V if width < 520 * font_scale else H)
        self.monitor.toolbar.get_first_child().get_next_sibling().set_visible(
            self.monitor.toolbar.get_orientation() == H)
        (self.add_css_class if narrow else self.remove_css_class)("narrow")
        for side in ("start", "end"):
            getattr(self.home, "set_margin_" + side)(16 if narrow else 24 if width < 1280 else 32)

    def _build_details(self):
        self.system = Details("System", {"model": "Device", "cpu_model": "CPU", "freq": "Frequency",
                                          "gov": "Governor", "ram": "Memory"})
        self.gpu = Details("Graphics", {"name": "GPU", "driver": "Driver", "vram": "VRAM",
                                         "power": "Power", "core": "Core clock", "mem": "Memory clock"})
        self.battery = Details("Battery", {"capacity": "Charge", "status": "Status",
                                           "health": "Health", "cycles": "Cycles"})
        self.diagnostic = Details("Diagnostics", {"service": "Service", "profile": "ACPI profile",
            "fan": "Fan mode", "cpu": "CPU target", "gpu": "GPU target", "error": "Last service error"})
        self._page("details", box(self.system, self.gpu, self.battery, self.diagnostic,
                                 vertical=True, gap=16), 740)

    def show_page(self, page):
        previous = self.stack.get_visible_child_name()
        home = page == "home"
        self.stack.set_visible_child_name(page)
        self.name.set_label({"home": "NitroSense", "settings": "Settings", "details": "Hardware",
                             "compact": "NitroSense", "curve": "Fan curve simulator"}[page])
        self.model.set_visible(home)
        self.back.set_visible(not home)
        for button in (self.mini, self.settings, self.details_btn):
            button.set_visible(home)
        if page == "compact":
            self.full_size = (self.get_width(), self.get_height(), self.is_maximized())
            if self.full_size[2]:
                self.unmaximize()
            self.set_default_size(360, 140)
        elif previous == "compact":
            w, h, maximized = self.full_size
            self.set_default_size(w, h)
            if maximized:
                self.maximize()

    def toast(self, text):
        toast = Adw.Toast.new(GLib.markup_escape_text(text))
        toast.set_timeout(4)
        self.overlay.add_toast(toast)

    def _mapped(self, *_):
        if not self.timer and not self.closed:
            self.sample()
            self.timer = GLib.timeout_add(1000, self.sample)

    def _unmapped(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def close_monitor(self, *_):
        if self.pending:
            self.toast("Complete or cancel the authorization before closing.")
            return True
        if not self.closed:
            self.closed = True
            self._unmapped()
            for handler in self.style_ids:
                self.style.disconnect(handler)
            self.pool.shutdown(wait=False, cancel_futures=True)
        return False

    def _collect(self):
        if self.backend is None:
            self.backend = NitroBackend()
        state = self.controller.get_state()
        return self.backend.get_all_metrics(state), bool(state)

    def sample(self):
        if self.closed:
            return GLib.SOURCE_REMOVE
        surface = self.get_surface()
        if surface and surface.get_state() & Gdk.ToplevelState.MINIMIZED:
            return GLib.SOURCE_CONTINUE
        if not self.sampling:
            self.sampling = True
            generation = self.generation
            self.pool.submit(self._collect).add_done_callback(
                lambda result: GLib.idle_add(self._sampled, result, generation))
        return GLib.SOURCE_CONTINUE

    def _sampled(self, result, generation):
        self.sampling = False
        if self.closed:
            return
        if generation != self.generation:
            self.sample()
            return
        try:
            metrics, online = result.result()
        except Exception:
            logging.exception("Could not read sensors")
            self.update_stats({}, False, "Sensor read failed. Retrying…")
            return
        self.update_stats(metrics, online)

    def submit(self, request):
        if self.pending or self.closed or not self.online:
            return
        self.pending = True
        self.generation += 1
        self.controls.set_sensitive(False)
        self.prefs.rule_panel.set_sensitive(False)
        self.status.set_label("Applying changes…")
        self.pool.submit(self.controller.apply, request).add_done_callback(
            lambda result: GLib.idle_add(self._applied, result))

    def _applied(self, result):
        if self.closed:
            return
        self.pending = False
        self.generation += 1
        self.controls.drafting = False
        self.controls._last_targets = None
        self.prefs.rule_state = None
        try:
            ok, message = result.result()
        except Exception:
            logging.exception("Control request failed")
            ok, message = False, "Could not apply changes."
        self.toast(message if ok else "Failed: " + message)
        self.sample()

    def update_stats(self, m, online, error=""):
        self.online = online
        self.model.set_label(m.get("model") or "")
        profile = (m.get("profile") or {}).get("display")
        power = {"ac": "Plugged in", "battery": "On battery"}.get(m.get("power_source"))
        self.power.set_label("  ·  ".join(filter(None, (power, profile))))
        if not self.pending:
            self.status.set_label("Service connected" if online else "Read only")
            self.controls.set_sensitive(True)
            self.controls.update(m, online)
            self.prefs.update(m, online)
        message = error or (m.get("last_error") if online else
                            "Monitoring only. Start nitrosensed.service to enable controls.")
        self.banner.set_visible(bool(message))
        self.banner.set_label(message or "")
        for panel, fields in zip(self.panels, self.compact_fields):
            panel.update(m)
            temp = m.get(panel.key + "_temp")
            fields[0].set_label(reading(temp, " °C", 1))
            fields[1].set_label(reading(m.get(panel.key + "_fan_rpm"), " RPM"))
            self._check_alert(panel.key.upper(), temp)
        self.history.append(m)
        self.monitor.refresh()
        self.curve.update(m)
        self._update_details(m, online)

    def _check_alert(self, device, value):
        alert = self.alerts[device]
        threshold = self.prefs.threshold.get_value_as_int()
        enabled = self.prefs.alerts.get_active()
        hot = enabled and value is not None and value >= threshold
        panel = self.panels[0 if device == "CPU" else 1]
        (panel.temp.add_css_class if hot else panel.temp.remove_css_class)("warning")
        if not enabled:
            alert.reset()
        elif alert.update(value, threshold, time.monotonic()):
            message = f"{device} temperature reached {value:.1f} °C"
            self.toast(message)
            if self.get_application():
                notification = Gio.Notification.new("NitroSense")
                notification.set_body(message)
                self.get_application().send_notification("heat-" + device, notification)

    def _update_details(self, m, online):
        nv, bat = m.get("nvidia") or {}, m.get("battery") or {}
        self.overview.update(dict(mem=reading(m.get("mem_util"), "%"),
                                  power=reading(nv.get("power"), " W", 1),
                                  bat=reading(bat.get("capacity"), "%")))
        def usage(used, total):
            return "—" if used is None or total is None else f"{used:,} / {total:,} MiB"
        self.system.update(dict(model=m.get("model"), cpu_model=m.get("cpu_model"),
            freq=reading(m.get("cpu_freq_ghz"), " GHz", 2), gov=m.get("cpu_governor"),
            ram=usage(m.get("mem_used_mb"), m.get("mem_total_mb"))))
        self.gpu.update(dict(name=nv.get("name"), driver=nv.get("driver"),
            vram=usage(nv.get("mem_used"), nv.get("mem_total")), power=reading(nv.get("power"), " W", 1),
            core=reading(nv.get("clock_graphics"), " MHz"), mem=reading(nv.get("clock_memory"), " MHz")))
        self.battery.update(dict(capacity=reading(bat.get("capacity"), "%"), status=bat.get("status"),
            health=reading(bat.get("health_pct"), "%"), cycles=reading(bat.get("cycle_count"))))
        self.diagnostic.update(dict(service="Connected" if online else "Unavailable",
            profile=(m.get("profile") or {}).get("raw"), fan=m.get("fan_mode"),
            cpu=reading(m.get("cpu_pwm_pct"), "%"), gpu=reading(m.get("gpu_pwm_pct"), "%"),
            error=m.get("last_error")))

    def export_csv(self, *_):
        rows = self.history.window(self.monitor.minutes)
        dialog = Gtk.FileChooserNative.new("Export history", self, Gtk.FileChooserAction.SAVE, "Save", "Cancel")
        dialog.set_current_name("nitrosense-history.csv")
        def chosen(chooser, response):
            if response == Gtk.ResponseType.ACCEPT:
                path = chooser.get_file().get_path()
                try:
                    if not path:
                        raise ValueError
                    with open(path, "w", encoding="utf-8", newline="") as stream:
                        History.export(rows, stream)
                    self.toast("History exported")
                except (OSError, ValueError):
                    self.toast("Could not save CSV. Choose a writable local folder.")
            chooser.destroy()
        dialog.connect("response", chosen)
        dialog.show()


class NitroSenseApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="com.acer.nitrosense")

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gtk.Window.set_default_icon_name("nitrosense")
        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        win = self.props.active_window or NitroSenseWindow(application=self)
        win.present()


if __name__ == "__main__":
    sys.exit(NitroSenseApp().run(sys.argv))
