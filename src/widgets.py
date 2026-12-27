"""Small GTK building blocks shared by the dashboard and settings."""
from gi.repository import Gtk, Pango

PROFILES = {
    "quiet": ("Quiet", "power-profile-power-saver-symbolic"),
    "balanced": ("Balanced", "power-profile-balanced-symbolic"),
    "performance": ("Performance", "power-profile-performance-symbolic"),
    "eco": ("Eco", "battery-level-80-symbolic"),
}
V = Gtk.Orientation.VERTICAL
H = Gtk.Orientation.HORIZONTAL


def box(*children, vertical=False, gap=8, style="", **props):
    container = Gtk.Box(orientation=V if vertical else H, spacing=gap, **props)
    for name in style.split():
        container.add_css_class(name)
    for child in children:
        container.append(child)
    return container


def label(text="", style="", expand=False, wrap=False, align=0):
    item = Gtk.Label(label=text, xalign=align, hexpand=expand, wrap=wrap)
    if wrap:
        item.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        item.set_max_width_chars(55)
    else:
        item.set_ellipsize(Pango.EllipsizeMode.END)
    for name in style.split():
        item.add_css_class(name)
    return item


def icon(name):
    return Gtk.Image.new_from_icon_name(name)


def icon_button(name, hint, action):
    button = Gtk.Button(icon_name=name, tooltip_text=hint, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    button.update_property([Gtk.AccessibleProperty.LABEL], [hint])
    button.connect("clicked", action)
    return button


def title(text, *actions):
    return box(label(text, "heading", True), *actions)


def reading(value, suffix="", digits=0):
    return "—" if value is None else f"{value:.{digits}f}{suffix}"


def segments(items, selected, action):
    group = box(gap=0, style="linked", homogeneous=True, valign=Gtk.Align.CENTER)
    buttons = {}
    first = None
    for key, text in items.items():
        button = Gtk.ToggleButton(label=text)
        if first is None:
            first = button
        else:
            button.set_group(first)
        button.set_active(key == selected)
        button.connect("clicked", lambda b, k=key: action(k) if b.get_active() else None)
        group.append(button)
        buttons[key] = button
    return group, buttons


class DevicePanel(Gtk.Box):
    def __init__(self, key):
        super().__init__(orientation=V, spacing=12, hexpand=True)
        self.add_css_class("panel")
        self.key = key
        self.temp = label("—", "reading figure")
        self.rpm = label("—", "figure device", align=1)
        self.load = label("—", "figure", True, align=1)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class(key)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [f"{key.upper()} utilization"])
        symbol = "computer-symbolic" if key == "cpu" else "video-display-symbolic"
        self.append(box(icon(symbol), label(key.upper(), f"device {key}", True),
                        label("Fan", "subtle aside"), self.rpm))
        self.append(box(self.temp, label("°C", "unit subtle"), gap=6))
        self.append(box(label("Utilization", "subtle aside"), self.load))
        self.append(self.bar)

    def update(self, metrics):
        temp = metrics.get(self.key + "_temp")
        fan = metrics.get(self.key + "_fan_rpm")
        load = (metrics.get("cpu_util") if self.key == "cpu"
                else (metrics.get("nvidia") or {}).get("utilization"))
        self.temp.set_label(reading(temp, digits=1))
        self.rpm.set_label(reading(fan, " RPM"))
        self.load.set_label(reading(load, "%"))
        self.bar.set_visible(load is not None)
        self.bar.set_fraction(max(0, min((load or 0) / 100, 1)))


class Details(Gtk.Box):
    def __init__(self, name, items):
        super().__init__(orientation=V, spacing=12)
        self.add_css_class("panel")
        self.append(title(name))
        self.values = {}
        for key, text in items.items():
            value = label("—", "figure", True, wrap=True, align=1)
            self.values[key] = value
            self.append(box(label(text, "subtle"), value, gap=12))

    def update(self, data):
        for key, widget in self.values.items():
            widget.set_label(data.get(key) or "—")
