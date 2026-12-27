#!/usr/bin/env bash
# Keep settings by default. Pass --purge to remove the trusted configuration.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
source ./data/packaging.sh
[[ $# == 0 || ( $# == 1 && $1 == --purge ) ]] || fail 'Usage: uninstall.sh [--purge]'

resolve_real_user() {
    if [[ -n ${SUDO_USER:-} && ${SUDO_USER} != root ]]; then
        printf '%s\n' "$SUDO_USER"
        return 0
    fi
    if [[ -n ${PKEXEC_UID:-} && ${PKEXEC_UID} != 0 ]]; then
        local pk_user
        if pk_user=$(id -nu "$PKEXEC_UID" 2>/dev/null) && [[ -n $pk_user ]]; then
            printf '%s\n' "$pk_user"
            return 0
        fi
    fi
    return 1
}

if [[ -z $root && -f $unit ]]; then
    systemctl disable --now nitrosensed.service
fi

if [[ -z $root ]] && command -v gnome-shell >/dev/null &&
    command -v gnome-extensions >/dev/null && command -v runuser >/dev/null; then
    if real_user=$(resolve_real_user); then
        real_uid=$(id -u "$real_user" 2>/dev/null || true)
        if [[ -n $real_uid && -S /run/user/$real_uid/bus ]]; then
            runuser -u "$real_user" -- env \
                "XDG_RUNTIME_DIR=/run/user/$real_uid" \
                "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$real_uid/bus" \
                gnome-extensions disable "$uuid" >/dev/null 2>&1 || true
        fi
    fi
fi

cache="$root/usr/local/share/nitrosense/__pycache__"
package_file() {
    rm -f -- "$root$3"
    if [[ $2 == src/*.py && -d $cache && ! -L $cache ]]; then
        local module=${2##*/}
        rm -f -- "$cache/${module%.py}".cpython-*.pyc
    fi
}
package_files
remove_legacy_files
removed_driver_conf=0
if [[ -f $modprobe_conf || -f $modules_load_conf ]]; then
    removed_driver_conf=1
fi
rm -f -- "$modprobe_conf" "$modules_load_conf"
rmdir -- "$cache" "$root/usr/local/share/nitrosense" "$root/usr/share/gnome-shell/extensions/$uuid" 2>/dev/null || :
if [[ ${1:-} == --purge ]]; then
    trusted_config || fail 'Refusing to purge untrusted configuration.'
    rm -f -- "$conf/config.json"
    rmdir -- "$conf" 2>/dev/null || :
fi

if [[ -z $root ]]; then
    busctl call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 ||
        systemctl reload dbus.service 2>/dev/null || true
    systemctl daemon-reload
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f -t /usr/local/share/icons/hicolor || true
    command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/local/share/applications || true
    if command -v gnome-shell >/dev/null; then
        echo 'NitroSense removed. Log out and back in to refresh GNOME Shell.'
    else
        echo 'NitroSense removed.'
    fi
    if (( removed_driver_conf )); then
        echo 'Removed NitroSense acer_wmi module configuration. Reboot to restore default kernel module options.'
    fi
else
    printf 'Removed staged NitroSense files from %s.\n' "$root"
fi
