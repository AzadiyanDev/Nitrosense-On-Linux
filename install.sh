#!/usr/bin/env bash
# Install only NitroSense-owned files. DESTDIR stages files without touching services.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
source ./data/packaging.sh

if [[ -z $root ]]; then
    if ! command -v pkaction >/dev/null || ! /usr/bin/python3 -I - <<'PY'
import gi
import cairo
gi.require_foreign("cairo")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk
PY
    then
        cat >&2 <<'HELP'
Install Python 3, PyGObject, Cairo (including GI bindings), GTK 4, libadwaita and polkit first.
Fedora: python3-gobject python3-cairo gtk4 libadwaita polkit
Debian/Ubuntu: python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1 polkitd pkexec
Arch: python-gobject python-cairo gtk4 libadwaita polkit
openSUSE: python3-gobject python3-gobject-cairo python3-cairo typelib-Gtk-4_0 typelib-Adw-1 polkit
HELP
        exit 1
    fi
    if [[ -f $unit ]]; then
        systemctl stop nitrosensed.service
    fi
fi

if ! trusted_config; then
    quarantine=$(mktemp -d "$root/etc/nitrosense-legacy.XXXXXXXX")
    mv -T -- "$conf" "$quarantine/nitrosense"
    printf 'Untrusted legacy configuration isolated in %s. Re-select settings in NitroSense.\n' "$quarantine"
fi
install -d -m 0755 "$conf"
if [[ -f $conf/config.json ]]; then
    chmod 0644 "$conf/config.json"
fi

package_file() { install -D -T -m "$1" -- "$2" "$root$3"; }
package_files
if [[ -f $root/etc/tmpfiles.d/nitro-platform-profile.conf ]]; then
    echo 'Reboot after upgrading to clear old sysfs permission changes.'
fi
remove_legacy_files

if [[ -n $root ]]; then
    printf 'Staged NitroSense in %s. No services started.\n' "$root"
    exit 0
fi

systemctl daemon-reload
systemctl enable --now nitrosensed.service
systemctl is-active --quiet nitrosensed.service
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f -t /usr/local/share/icons/hicolor || true
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/local/share/applications || true
cat <<'HELP'
NitroSense installed. Run nitrosense doctor to check device support.
GNOME: log out and back in, then enable NitroSense Quick Settings in Extensions.
If upgrading, remove the old user copy of nitrosense-quicksettings@azadiyan
from ~/.local/share/gnome-shell/extensions/ so the system version takes effect.
HELP
