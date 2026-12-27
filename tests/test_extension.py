"""Run extension logic under GJS with an isolated home, fake bus and Shell widgets."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "extension/nitrosense-quicksettings@azadiyan/extension.js"

# Use the real Gio asynchronous file APIs and GLib loop, but no Shell process or system D-Bus.
STUBS = """
const {Gio: NativeGio, GLib: NativeGLib} = imports.gi;
const timers = new Map();
const GLib = Object.create(NativeGLib, {
    timeout_add_seconds: {value(_priority, seconds, callback) {
        timers.set(callback, seconds);
        return callback;
    }},
    Source: {value: {remove(id) { timers.delete(id); }}},
});
const GObject = {registerClass: cls => cls};
class Extension {}
class SystemIndicator {}
class QuickMenuToggle {
    _init() {
        this.menu = {addMenuItem() {}, setHeader() {}, addAction() {}, connect() {}, open() {}};
    }
    connect(signal, callback) { this[signal] = callback; }
}
class Item {
    constructor(_label, state) { this.state = state; }
    connect(signal, callback) { this[signal] = callback; }
    setToggleState(value) { this.state = value; this.toggled?.(); }
    setSensitive(value) { this.sensitive = value; }
    setOrnament(value) { this.ornament = value; }
}
const PopupMenu = {
    PopupImageMenuItem: Item, PopupSwitchMenuItem: Item, PopupSeparatorMenuItem: Item,
    Ornament: {CHECK: 1, NONE: 0},
};
const errors = [];
const Main = {notifyError(_title, message) { errors.push(message); }};
let online, offline, changed;
const calls = [];
const bus = {
    signal_subscribe(...args) { changed = args.pop(); },
    signal_unsubscribe() {},
    call(...args) { calls.push(args); },
    call_finish(result) { return new GLib.Variant('(s)', [JSON.stringify(result)]); },
};
const Gio = {
    File: NativeGio.File, FileCreateFlags: NativeGio.FileCreateFlags,
    IOErrorEnum: NativeGio.IOErrorEnum, Cancellable: NativeGio.Cancellable,
    DBusCallFlags: NativeGio.DBusCallFlags, DBus: {system: bus}, BusType: {},
    BusNameWatcherFlags: {}, DBusSignalFlags: {},
    bus_watch_name(_type, _service, _flags, up, down) { online = up; offline = down; },
    bus_unwatch_name() {},
};
function check(value, message) { if (!value) throw new Error(message); }
function waitForSave(toggle) {
    const context = GLib.MainContext.default();
    while (!toggle._showTemp.sensitive)
        context.iteration(true);
}
function reply(state) { calls.shift().at(-1)(bus, state); }
"""

SCENARIO = """
const label = {};
const menu = new NitroSenseToggle();
menu._init(label);
waitForSave(menu);
check(!label.visible, 'Temperature was enabled by default');
check(timers.size === 1 && timers.get(menu._timer) === 15, 'Unexpected idle polling');
const sample = {profile: {normalized: 'eco', choices: ['eco', 'balanced']}, cpu_temp: 48.8};
online();
reply(sample);
check(menu.subtitle === 'Eco', 'Eco collapsed into Quiet');
check(!menu._items.get('quiet').visible, 'Unsupported profile shown');
menu._showTemp.setToggleState(true);
reply(sample);
waitForSave(menu);
check(label.visible && label.text === '49 °C', 'Temperature unavailable');
check(timers.size === 1 && timers.get(menu._timer) === 5, 'Expected one 5s timer');
menu._apply('quiet');
check(calls.length === 0, 'Unsupported profile submitted');
menu.clicked();
menu.clicked();
check(calls.length === 1 && calls[0][3] === 'Apply', 'Duplicate request');
check(calls[0][6] === Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, 'Authorization missing');
reply({ok: false, message: 'Denied'});
reply(sample);
check(errors[0] === 'Denied' && menu.subtitle === 'Eco', 'Failed switch misreported');
changed();
offline();
reply(sample);
check(label.text === '— °C', 'Stale temperature displayed while offline');
menu.destroy();

const restored = new NitroSenseToggle();
restored._init(label);
waitForSave(restored);
check(label.visible, 'Opt-in not persisted');
online();
reply({...sample, cpu_temp: 0});
check(label.text === '0 °C', 'Zero was treated as missing');
restored._showTemp.setToggleState(false);
waitForSave(restored);
check(!label.visible, 'Opt-out ignored');
check(timers.size === 1 && timers.get(restored._timer) === 15, 'Fast polling still enabled');
restored.destroy();
check(!timers.size, 'Timer leaked after disable');
check(errors.length === 1, 'Unexpected errors: ' + errors.join(', '));
"""


class ExtensionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("gjs"), "Requires GJS")
    def test_indicator(self):
        code = re.sub(r"^import .*?;$", "", SOURCE.read_text(), flags=re.MULTILINE)
        code = code.replace("export default class", "class")
        with tempfile.TemporaryDirectory() as home:
            subprocess.run(
                ["gjs", "-c", STUBS + code + SCENARIO],
                env={**os.environ, "HOME": home, "XDG_CONFIG_HOME": home},
                timeout=10, check=True,
            )
            self.assertIn('"showTemperature":false', (Path(home) / "nitrosense/quick-settings.json").read_text())
