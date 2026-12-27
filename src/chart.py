"""GTK rendering for two sensor series on a shared time axis."""
from math import ceil
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gtk, PangoCairo

COLORS = {
    False: ("#00698b", "#007750", "#536171", "#dce1e6"),
    True: ("#57d5f7", "#51dbab", "#a9b5c5", "#363d48"),
}


def color(cr, value):
    cr.set_source_rgb(*(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)))


class Chart(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(content_height=164, hexpand=True)
        self.rows = []
        self.keys = ("cpu_temp", "gpu_temp")
        self.minutes = 5
        self.set_draw_func(self.draw_chart)
        self.set_accessible_role(Gtk.AccessibleRole.IMG)

    def update(self, rows, keys, minutes):
        self.rows, self.keys, self.minutes = rows, keys, minutes
        title = "Temperature" if keys[0] == "cpu_temp" else "Fan speed"
        self.update_property([Gtk.AccessibleProperty.LABEL],
                             [f"{title} over the last {minutes} minutes. Statistics below."])
        self.queue_draw()

    def draw_chart(self, widget, cr, width, height):
        palette = COLORS[Adw.StyleManager.get_default().get_dark()]
        layout = self.create_pango_layout("")
        font = self.get_pango_context().get_font_description().copy()
        font.set_size(round(font.get_size() * .86))
        layout.set_font_description(font)

        def label(value, x, y, align=0):
            layout.set_text(value, -1)
            w, h = layout.get_pixel_size()
            color(cr, palette[2])
            cr.move_to(round(x - align * w), round(y - h / 2))
            PangoCairo.show_layout(cr, layout)

        peak = max((row[key] for _, row in self.rows for key in self.keys
                    if row[key] is not None), default=None)
        thermal = self.keys[0] == "cpu_temp"
        step = 25 if thermal else 1000
        high = max(step * 4, ceil((peak or 0) / (4 * step)) * 4 * step)
        layout.set_text(str(high), -1)
        w, h = layout.get_pixel_size()
        left, right, top, bottom = w + 12, width - 6, h / 2 + 1, height - h * 2
        if left >= right or top >= bottom:
            return

        for i in range(5):
            y = top + (bottom - top) * i / 4
            label(str(int(high * (4 - i) / 4)), left - 10, y, 1)
            color(cr, palette[3])
            cr.set_line_width(1)
            cr.move_to(left, int(y) + .5)
            cr.line_to(right, int(y) + .5)
            cr.stroke()
        label(f"−{self.minutes} min", left, height - h / 2)
        label("Now", right, height - h / 2, 1)
        if peak is None:
            label("No samples yet", (left + right) / 2, (top + bottom) / 2 - (bottom - top) / 8, .5)
            return
        end = self.rows[-1][0]
        for index, key in enumerate(self.keys):
            color(cr, palette[index])
            cr.set_line_width(2)
            cr.set_line_join(1)
            cr.set_dash([6, 3] if index else [])
            prior = None
            for t, row in self.rows:
                value = row[key]
                if value is None:
                    prior = None
                    continue
                x = right - (end - t) / (60 * self.minutes) * (right - left)
                y = bottom - max(0, value) / high * (bottom - top)
                if prior is None or t - prior > 4:
                    cr.move_to(x, y)
                    cr.arc(x, y, 1, 0, 6.284)
                    cr.move_to(x, y)
                else:
                    cr.line_to(x, y)
                prior = t
            cr.stroke()
            if prior is not None:
                cr.arc(x, y, 3, 0, 6.284)
                cr.fill()
