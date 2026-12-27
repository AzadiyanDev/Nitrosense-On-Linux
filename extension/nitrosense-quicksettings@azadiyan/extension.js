import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {QuickMenuToggle, SystemIndicator} from 'resource:///org/gnome/shell/ui/quickSettings.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const SERVICE = 'org.nitrosense.Control';
const PATH = '/org/nitrosense/Control';
const PROFILES = new Map([
    ['performance', ['Performance', 'power-profile-performance-symbolic']],
    ['balanced', ['Balanced', 'power-profile-balanced-symbolic']],
    ['quiet', ['Quiet', 'power-profile-power-saver-symbolic']],
    ['eco', ['Eco', 'battery-level-100-symbolic']],
]);

const NitroSenseToggle = GObject.registerClass(
class NitroSenseToggle extends QuickMenuToggle {
    _init(temperature) {
        super._init({
            title: 'NitroSense',
            menuButtonAccessibleName: 'NitroSense profiles',
        });
        this.menu.setHeader('power-profile-balanced-symbolic', 'Thermal profile', null);
        this._items = new Map();
        for (const [key, [title, icon]] of PROFILES) {
            const item = new PopupMenu.PopupImageMenuItem(title, icon);
            item.connect('activate', () => this._apply(key));
            this.menu.addMenuItem(item);
            this._items.set(key, item);
        }
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._temperature = temperature;
        this._showTemp = new PopupMenu.PopupSwitchMenuItem('CPU temperature in top bar', false);
        this._showTemp.setSensitive(false);
        this.menu.addMenuItem(this._showTemp);
        this.menu.addAction('Open NitroSense', () => {
            Main.panel.closeQuickSettings();
            try {
                GLib.spawn_command_line_async('/usr/local/bin/nitrosense gui');
            } catch (error) {
                Main.notifyError('Cannot open NitroSense', error.message);
            }
        });
        this.connect('clicked', () => {
            const choices = this._choices();
            const next = this._current() !== 'balanced' && choices.includes('balanced')
                ? 'balanced'
                : choices.find(key => key === this._lastOther) ??
                  choices.find(key => key !== this._current());
            if (next)
                this._apply(next);
            else
                this.menu.open();
        });

        this._state = null;
        this._lastOther = 'performance';
        this._pending = false;
        this._online = false;
        this._cancellable = new Gio.Cancellable();
        this._generation = 0;
        this._render();
        this._watch = Gio.bus_watch_name(Gio.BusType.SYSTEM, SERVICE,
            Gio.BusNameWatcherFlags.NONE,
            () => {
                this._online = true;
                this._refresh();
            }, () => this._offline());
        this._signal = Gio.DBus.system.signal_subscribe(
            SERVICE, SERVICE, 'Changed', PATH, null,
            Gio.DBusSignalFlags.NONE, () => this._refresh());
        this._scheduleRefresh();
        this._loadPreference();
        this.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this._refresh();
        });
        this.connect('destroy', () => {
            this._cancellable.cancel();
            Gio.bus_unwatch_name(this._watch);
            Gio.DBus.system.signal_unsubscribe(this._signal);
            GLib.Source.remove(this._timer);
        });
    }

    _scheduleRefresh() {
        if (this._timer)
            GLib.Source.remove(this._timer);
        // Keep a slower profile check for changes made outside NitroSense.
        const seconds = this._showTemp.state ? 5 : 15;
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_LOW, seconds, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _loadPreference() {
        const path = GLib.build_filenamev([GLib.get_user_config_dir(), 'nitrosense', 'quick-settings.json']);
        this._file = Gio.File.new_for_path(path);
        this._file.load_contents_async(this._cancellable, (file, result) => {
            if (this._cancellable.is_cancelled())
                return;
            try {
                const [, bytes] = file.load_contents_finish(result);
                const pref = JSON.parse(new TextDecoder().decode(bytes));
                this._showTemp.setToggleState(pref.showTemperature === true);
            } catch {
                // Missing or damaged settings always default to opt-out.
            }
            this._showTemp.setSensitive(true);
            this._showTemp.connect('toggled', () => {
                this._scheduleRefresh();
                this._render();
                if (this._showTemp.state)
                    this._refresh();
                this._savePreference();
            });
            this._scheduleRefresh();
            this._render();
        });
    }

    _savePreference() {
        this._showTemp.setSensitive(false);
        const text = JSON.stringify({showTemperature: this._showTemp.state});
        const bytes = new GLib.Bytes(new TextEncoder().encode(text));
        const failed = error => {
            if (!this._cancellable.is_cancelled()) {
                this._showTemp.setSensitive(true);
                Main.notifyError('Could not save NitroSense preference', error.message);
            }
        };
        this._file.get_parent().make_directory_async(GLib.PRIORITY_DEFAULT, this._cancellable, (dir, res) => {
            try {
                dir.make_directory_finish(res);
            } catch (error) {
                if (!error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.EXISTS)) {
                    failed(error);
                    return;
                }
            }
            if (this._cancellable.is_cancelled())
                return;
            const flags = Gio.FileCreateFlags.PRIVATE | Gio.FileCreateFlags.REPLACE_DESTINATION;
            this._file.replace_contents_bytes_async(bytes, null, false, flags, this._cancellable, (file, result) => {
                try {
                    file.replace_contents_finish(result);
                    if (!this._cancellable.is_cancelled())
                        this._showTemp.setSensitive(true);
                } catch (error) {
                    failed(error);
                }
            });
        });
    }

    _choices() {
        return (this._state?.profile?.choices ?? []).filter(key => PROFILES.has(key));
    }

    _current() {
        return this._state?.profile?.normalized;
    }

    _render() {
        const degrees = this._state?.cpu_temp;
        this._temperature.visible = this._showTemp.state;
        this._temperature.text = Number.isFinite(degrees) ? `${Math.round(degrees)} °C` : '— °C';
        this._temperature.accessible_name = `CPU temperature: ${this._temperature.text}`;
        const current = this._current();
        const choices = this._choices();
        const info = PROFILES.get(current);
        if (info && current !== 'balanced')
            this._lastOther = current;
        this.iconName = info?.[1] ?? 'power-profile-balanced-symbolic';
        this.subtitle = this._pending ? 'Applying…'
            : info?.[0] ?? (this._state ? 'No profile' : 'Service offline');
        this.checked = Boolean(info) && current !== 'balanced';
        for (const [key, item] of this._items) {
            item.visible = choices.includes(key);
            item.setSensitive(!this._pending);
            item.setOrnament(key === current ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
        }
    }

    _offline() {
        this._online = false;
        this._generation++;
        this._state = null;
        this._render();
    }

    _call(method, request, finish) {
        const write = method === 'Apply';
        const params = write ? new GLib.Variant('(s)', [JSON.stringify(request)]) : null;
        const flags = write ? Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION
            : Gio.DBusCallFlags.NO_AUTO_START;
        Gio.DBus.system.call(SERVICE, PATH, SERVICE, method, params,
            new GLib.VariantType('(s)'), flags, write ? 125000 : 3000, this._cancellable,
            (connection, result) => {
                if (this._cancellable.is_cancelled())
                    return;
                let data;
                try {
                    const [json] = connection.call_finish(result).deepUnpack();
                    data = JSON.parse(json);
                } catch (error) {
                    finish(null, error.message);
                    return;
                }
                finish(data, null);
            });
    }

    _refresh() {
        if (!this._online || this._cancellable.is_cancelled())
            return;
        const generation = ++this._generation;
        this._call('GetState', null, state => {
            if (generation !== this._generation)
                return;
            this._state = state;
            this._render();
        });
    }

    _apply(key) {
        if (this._pending || key === this._current() || !this._choices().includes(key))
            return;
        this._pending = true;
        this._generation++;
        this._render();
        this._call('Apply', {profile: key}, (result, error) => {
            this._pending = false;
            if (!result?.ok)
                Main.notifyError('NitroSense profile request failed', error ?? result?.message ?? 'Request failed');
            this._refresh();
        });
    }
});

const NitroSenseIndicator = GObject.registerClass(
class NitroSenseIndicator extends SystemIndicator {
    _init() {
        super._init();
        const icon = this._addIndicator();
        const temperature = new St.Label({visible: false, y_align: Clutter.ActorAlign.CENTER});
        this.add_child(temperature);
        temperature.connect('notify::visible', () => this._syncIndicatorsVisible());
        const toggle = new NitroSenseToggle(temperature);
        toggle.bind_property('icon-name', icon, 'icon-name', GObject.BindingFlags.SYNC_CREATE);
        toggle.bind_property('checked', icon, 'visible', GObject.BindingFlags.SYNC_CREATE);
        this.quickSettingsItems.push(toggle);
    }
});

export default class NitroSenseExtension extends Extension {
    enable() {
        this._indicator = new NitroSenseIndicator();
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator, 1);
    }

    disable() {
        for (const item of this._indicator.quickSettingsItems)
            item.destroy();
        this._indicator.destroy();
        this._indicator = null;
    }
}
