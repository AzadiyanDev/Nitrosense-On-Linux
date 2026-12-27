"""Local appearance and notifications, plus service-managed power rules."""
import json
from pathlib import Path
from gi.repository import Adw, Gtk, GLib
from widgets import PROFILES, V, box, label, title

SCHEMES = [Adw.ColorScheme.DEFAULT, Adw.ColorScheme.FORCE_DARK, Adw.ColorScheme.FORCE_LIGHT]


class Preferences(Gtk.Box):
    def __init__(self, submit, notify, path=None):
        super().__init__(orientation=V, spacing=16)
        self.path = path or Path(GLib.get_user_config_dir()) / "nitrosense" / "preferences.json"
        self.notify = notify
        self.rule_state = None
        self.options = []
        self.ac = Gtk.DropDown.new_from_strings(["Off"])
        self.battery = Gtk.DropDown.new_from_strings(["Off"])
        self.save = Gtk.Button(label="Save power rules")
        self.save.add_css_class("suggested-action")
        self.save.connect("clicked", lambda b: submit({
            "ac_profile": self.options[self.ac.get_selected()],
            "battery_profile": self.options[self.battery.get_selected()]}))
        self.rule_panel = box(title("Power rules"),
            label("Apply a profile when the power source changes or the laptop wakes. "
                  "Saving also applies the rule for the current source.", "subtle", wrap=True),
            box(label("Plugged in", expand=True), self.ac),
            box(label("On battery", expand=True), self.battery), self.save,
            vertical=True, style="panel", gap=16)
        self.append(self.rule_panel)
        self.rule_panel.set_sensitive(False)
        try:
            values = json.loads(self.path.read_text())
            if not isinstance(values, dict):
                values = {}
        except (OSError, ValueError):
            values = {}
        self.theme = Gtk.DropDown.new_from_strings(["System", "Dark", "Light"])
        scheme = values.get("theme")
        self.theme.set_selected(scheme if type(scheme) is int and scheme in range(3) else 0)
        self.alerts = Gtk.Switch(active=values.get("alerts") is True, valign=Gtk.Align.CENTER)
        self.threshold = Gtk.SpinButton.new_with_range(40, 110, 1)
        level = values.get("threshold")
        self.threshold.set_value(level if type(level) is int and 40 <= level <= 110 else 85)
        self.append(box(title("Preferences"), box(label("Appearance", expand=True), self.theme),
            Gtk.Separator(), box(label("Temperature alerts", expand=True, wrap=True), self.alerts),
            box(label("Alert above (°C)", expand=True), self.threshold),
            label("Notify when either sensor stays at the threshold for 10 seconds while "
                  "monitoring is open. Alerts do not change fan speeds.", "subtle", wrap=True),
            vertical=True, style="panel", gap=16))
        for widget, name, signal in [(self.theme, "Appearance", "notify::selected"),
                                      (self.alerts, "Temperature alerts", "notify::active"),
                                      (self.threshold, "Alert threshold in Celsius", "value-changed"),
                                      (self.ac, "Plugged in", None), (self.battery, "On battery", None)]:
            widget.update_property([Gtk.AccessibleProperty.LABEL], [name])
            if signal:
                widget.connect(signal, self._changed)
        self._apply_local()

    def _apply_local(self):
        Adw.StyleManager.get_default().set_color_scheme(SCHEMES[self.theme.get_selected()])
        self.threshold.set_sensitive(self.alerts.get_active())

    def _changed(self, *_):
        self._apply_local()
        data = {"theme": self.theme.get_selected(), "alerts": self.alerts.get_active(),
                "threshold": self.threshold.get_value_as_int()}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(self.path), json.dumps(data).encode())
        except (GLib.Error, OSError):
            self.notify("Could not save preferences.")

    def update(self, state, online):
        choices = [key for key in PROFILES if key in (state.get("profile") or {}).get("choices", [])]
        self.rule_panel.set_sensitive(online and bool(choices))
        rule = (choices, state.get("ac_profile"), state.get("battery_profile"))
        if self.rule_state == rule:
            return
        self.rule_state = rule
        self.options = [""] + choices
        names = ["Off"] + [PROFILES[key][0] for key in choices]
        for widget, target in zip((self.ac, self.battery), rule[1:]):
            widget.set_model(Gtk.StringList.new(names))
            widget.set_selected(self.options.index(target) if target in choices else 0)
