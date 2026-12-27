#!/usr/bin/env bash
# Keep settings by default. Pass --purge to remove the trusted configuration.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
source ./data/packaging.sh
[[ $# == 0 || ( $# == 1 && $1 == --purge ) ]] || fail 'Usage: uninstall.sh [--purge]'

if [[ -z $root && -f $unit ]]; then
    systemctl disable --now nitrosensed.service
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
rmdir -- "$cache" "$root/usr/local/share/nitrosense" "$root/usr/share/gnome-shell/extensions/$uuid" 2>/dev/null || :
if [[ ${1:-} == --purge ]]; then
    trusted_config || fail 'Refusing to purge untrusted configuration.'
    rm -f -- "$conf/config.json"
    rmdir -- "$conf" 2>/dev/null || :
fi

if [[ -z $root ]]; then
    systemctl daemon-reload
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f -t /usr/local/share/icons/hicolor || true
    command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/local/share/applications || true
    echo 'NitroSense removed. Log out and back in to refresh GNOME Shell.'
else
    printf 'Removed staged NitroSense files from %s.\n' "$root"
fi
