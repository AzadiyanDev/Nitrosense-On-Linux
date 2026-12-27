"""Only explicit actions produce requests. Refreshes never write to the device."""
import json
from gi.repository import GLib, Gtk
from backend import valid_request
from widgets import PROFILES, V, box, icon, label, title, segments, reading


class Controls(Gtk.Box):
    def __init__(self, submit, settings, notify, presets_path):
        super().__init__(orientation=V, spacing=16)
        self.submit = submit
        self.notify = notify
        self.presets_path = presets_path
        self.mode = None
        self.drafting = False
        self.writable = False
        self.can_split = False
        self.profile_box = box(vertical=True, gap=4, style="panel")
        self.profile_box.append(title("Power profile"))
        self.grid = Gtk.Grid(column_homogeneous=True, column_spacing=4, row_spacing=4)
        self.profile_box.append(self.grid)
        self.columns = 1
        self.profiles = {}
        self.checks = {}
        for key, (name, symbol) in PROFILES.items():
            check = icon("object-select-symbolic")
            check.set_visible(False)
            button = Gtk.Button(child=box(icon(symbol), label(name, expand=True), check, gap=12))
            button.set_css_classes(["flat", "control"])
            button.connect("clicked", self._profile, key)
            self.profiles[key] = button
            self.checks[key] = check
            self.grid.attach(button, 0, len(self.profiles) - 1, 1, 1)
        self.profile_note = label("Checking available profiles…", "subtle", wrap=True)
        self.profile_box.append(self.profile_note)
        self.profile_box.append(Gtk.Separator())
        self.rules = Gtk.Button(child=box(icon("battery-good-charging-symbolic"),
                                label("Power rules", expand=True), icon("go-next-symbolic")))
        self.rules.add_css_class("flat")
        self.rules.connect("clicked", lambda b: settings())
        self.profile_box.append(self.rules)
        self.append(self.profile_box)

        self.fan_note = label("Checking fan control…", "subtle", wrap=True)
        self.modes, self.buttons = segments(
            {"auto": "Auto", "max": "Max", "custom": "Custom"}, None, self._select_mode)
        self.linked = Gtk.CheckButton(label="Link both fans", active=True)
        self.linked.connect("toggled", self._toggle_link)
        self.sliders = {}
        self.values = {}
        self.rows = {}
        for key in ("CPU", "GPU"):
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 25, 100, 1)
            scale.set_value(60)
            scale.set_draw_value(False)
            scale.update_property([Gtk.AccessibleProperty.LABEL], [f"{key} fan target, percent"])
            self.sliders[key] = scale
            self.values[key] = label("60%", "figure", True, align=1)
            self.rows[key] = box(box(label(key + " target"), self.values[key]), scale,
                                 vertical=True, gap=4)
            scale.connect("value-changed", self._changed, key)
        presets = box(homogeneous=True, gap=4)
        for pct in (30, 50, 75, 100):
            button = Gtk.Button(label=f"{pct}%")
            button.add_css_class("preset")
            button.connect("clicked", self._preset, pct)
            presets.append(button)
        apply = Gtk.Button(label="Apply speed")
        apply.add_css_class("suggested-action")
        apply.connect("clicked", self._apply_speed)
        self.manual = box(self.linked, self.rows["CPU"], self.rows["GPU"], presets,
                          self._saved_speeds(), apply,
                          vertical=True, gap=10)
        self.manual.set_visible(False)
        self.append(box(title("Fan control"), self.modes, self.fan_note, self.manual,
                        vertical=True, gap=14, style="panel"))

    def _saved_speeds(self):
        try:
            data = json.loads(self.presets_path.read_text())
        except (OSError, ValueError):
            data = {}
        self.saved = {key: pair for key, pair in data.items()
                      if 0 < len(key) <= 32 and isinstance(pair, list) and len(pair) == 2
                      and valid_request({"fan_mode": "custom", "fan_speed": pair[0],
                                         "gpu_fan_speed": pair[1]})} if isinstance(data, dict) else {}
        expander = Gtk.Expander(label="Saved speeds")
        self.saved_panel = box(vertical=True)
        self.preset_name = Gtk.Entry(placeholder_text="Name", max_length=32, hexpand=True,
                                     width_chars=8)
        save = Gtk.Button(label="Save")
        save.connect("clicked", self._save_speed)
        expander.set_child(box(self.saved_panel, box(self.preset_name, save), vertical=True))
        self._list_speeds()
        return expander

    def _list_speeds(self):
        while self.saved_panel.get_first_child():
            self.saved_panel.remove(self.saved_panel.get_first_child())
        for name, pair in self.saved.items():
            choose = Gtk.Button(child=box(label(name, expand=True), label(f"{pair[0]} / {pair[1]}%")))
            choose.connect("clicked", self._load_speed, name)
            remove = Gtk.Button(icon_name="edit-delete-symbolic", tooltip_text="Remove " + name)
            remove.connect("clicked", self._save_speed, name)
            self.saved_panel.append(box(choose, remove))

    def _load_speed(self, button, name):
        cpu, gpu = self.saved[name]
        if cpu != gpu and not self.can_split:
            self.notify("Independent fan control is unavailable.")
            return
        self.linked.set_active(cpu == gpu)
        self.sliders["CPU"].set_value(cpu)
        self.sliders["GPU"].set_value(gpu)
        self.preset_name.set_text(name)

    def _save_speed(self, button, remove=None):
        updated = dict(self.saved)
        if remove is not None:
            updated.pop(remove, None)
        else:
            name = self.preset_name.get_text().strip()
            if not name:
                self.notify("Enter a name for these speeds.")
                return
            updated[name] = self._targets()
        try:
            self.presets_path.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(self.presets_path), json.dumps(updated).encode())
        except (OSError, GLib.Error):
            self.notify("Could not save fan presets.")
            return
        self.saved = updated
        self.preset_name.set_text("")
        self._list_speeds()

    def arrange(self, columns):
        if self.columns == columns:
            return
        self.columns = columns
        for i, button in enumerate(self.profiles.values()):
            position = self.grid.get_layout_manager().get_layout_child(button)
            position.set_column(i % columns)
            position.set_row(i // columns)

    def _profile(self, button, key):
        if button.is_sensitive() and button.get_visible() and not self.checks[key].get_visible():
            self.submit({"profile": key})

    def _select_mode(self, mode):
        if not self.writable:
            return
        self.drafting = mode == "custom"
        self._show_manual(self.drafting)
        if self.drafting:
            self.fan_note.set_label("Choose a target, then apply to switch to manual control.")
        elif self.mode != mode:
            self.submit({"fan_mode": mode})
        else:
            self._describe_mode()

    def _show_manual(self, enabled):
        self.manual.set_visible(enabled)
        self.manual.set_sensitive(enabled and self.writable)

    def _toggle_link(self, button):
        self.rows["GPU"].set_visible(not button.get_active())

    def _changed(self, scale, key):
        self.values[key].set_label(reading(scale.get_value(), "%"))

    def _preset(self, button, pct):
        if self.manual.is_sensitive() and self.manual.get_visible():
            for scale in self.sliders.values():
                scale.set_value(pct)

    def _targets(self):
        cpu = round(self.sliders["CPU"].get_value())
        gpu = cpu if self.linked.get_active() else round(self.sliders["GPU"].get_value())
        return [cpu, gpu]

    def _apply_speed(self, button):
        if not (self.writable and self.manual.get_visible() and self.manual.is_sensitive()):
            return
        cpu, gpu = self._targets()
        self.submit({"fan_mode": "custom", "fan_speed": cpu, "gpu_fan_speed": gpu})

    def _describe_mode(self):
        message = {"auto": "The firmware adjusts both fans automatically.",
                   "max": "Both fans are set to maximum speed.",
                   "custom": "Manual control is active. Apply to change the targets."}
        self.fan_note.set_label(message.get(self.mode, "Fan status unavailable."))

    def update(self, state, online):
        profile = state.get("profile") or {}
        choices = profile.get("choices") or []
        selected = profile.get("normalized")
        for key, button in self.profiles.items():
            button.set_visible(key in choices)
            button.set_sensitive(online)
            active = selected == key
            self.checks[key].set_visible(active)
            button.update_property([Gtk.AccessibleProperty.LABEL],
                                   [PROFILES[key][0] + (" (active)" if active else "")])
            if active:
                button.set_state_flags(Gtk.StateFlags.CHECKED, False)
            else:
                button.unset_state_flags(Gtk.StateFlags.CHECKED)
        self.profile_note.set_visible(not choices or selected not in choices)
        self.profile_note.set_label("No supported profiles found." if not choices else
                                    "Current profile: " + (profile.get("display") or "Unknown"))
        self.mode = state.get("fan_mode")
        self.writable = bool(online and state.get("fan_supported"))
        self.modes.set_sensitive(self.writable)
        self.can_split = bool(state.get("independent"))
        self.linked.set_visible(self.can_split)
        if not self.can_split:
            self.linked.set_active(True)
        if not self.writable:
            self.drafting = False
        if not self.drafting:
            for key, button in self.buttons.items():
                button.set_active(self.mode == key)
            self._show_manual(self.writable and self.mode == "custom")
            targets = (state.get("cpu_pwm_pct"), state.get("gpu_pwm_pct"))
            if targets != getattr(self, "_last_targets", None) or self.mode != self._last_mode:
                self._last_targets, self._last_mode = targets, self.mode
                if self.mode == "custom":
                    for scale, value in zip(self.sliders.values(), targets):
                        if value is not None:
                            scale.set_value(value)
                    self.linked.set_active(not self.can_split or targets[0] == targets[1])
            self._describe_mode()
        if not state.get("fan_supported"):
            self.fan_note.set_label("Manual control is unavailable on this device.")
