# Shared by install.sh and uninstall.sh, with cwd set to the project root.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
uuid=nitrosense-quicksettings@azadiyan
root=${DESTDIR:-}

fail() { printf 'NitroSense: %s\n' "$*" >&2; exit 1; }

if [[ -n $root ]]; then
    [[ $root == /* ]] || fail 'DESTDIR must be an absolute staging path.'
    [[ $(realpath -ms -- "$root") == "$(realpath -m -- "$root")" ]] ||
        fail 'Refusing a symlinked staging root.'
    root=$(realpath -m -- "$root")
    [[ $root != / ]] || fail 'Refusing / as a staging directory.'
    mkdir -p -- "$root"
    # Never follow links out of a staging tree, even when removing old files.
    for directory in etc/systemd/system etc/tmpfiles.d etc/modprobe.d etc/modules-load.d \
        usr/lib/systemd/system-sleep \
        usr/local/bin usr/local/share/{applications,nitrosense,icons/hicolor/scalable/apps,icons/hicolor/512x512/apps} \
        usr/share/{dbus-1/system.d,polkit-1/actions,gnome-shell/extensions/"$uuid"}; do
        [[ $(realpath -m -- "$root/$directory") == "$root/$directory" ]] ||
            fail "Unsafe staging path: $directory"
    done
else
    (( EUID == 0 )) || fail 'Run as root, or set DESTDIR for a staged installation.'
    [[ -d /run/systemd/system ]] || fail 'The live installer requires systemd.'
fi

conf="$root/etc/nitrosense"
unit="$root/etc/systemd/system/nitrosensed.service"
modprobe_conf="$root/etc/modprobe.d/nitrosense-acer-wmi.conf"
modules_load_conf="$root/etc/modules-load.d/nitrosense-acer-wmi.conf"

# Avoid silently trusting a v1 world-writable configuration, link or special file.
trusted_config() {
    local path mode
    for path in "$conf" "$conf/config.json"; do
        [[ ! -L $path ]] || return 1
        [[ -e $path ]] || continue
        if [[ $path == "$conf" ]]; then
            [[ -d $path ]] || return 1
        else
            [[ -f $path && $(stat -c %h -- "$path") == 1 ]] || return 1
        fi
        [[ $(stat -c %u -- "$path") == "$EUID" ]] || return 1
        mode=$(stat -c %a -- "$path") || return 1
        (( (8#$mode & 0022) == 0 )) || return 1
    done
}

# One explicit manifest for both directions. No recursive deletion of user files.
package_files() {
    local file
    for file in bin/nitrosense bin/nitrosensed; do
        package_file 0755 "$file" "/usr/local/$file"
    done
    for file in src/*.py src/*.css; do
        [[ -f $file && $file != src/gui.py ]] || continue
        package_file 0644 "$file" "/usr/local/share/nitrosense/${file##*/}"
    done
    package_file 0755 src/gui.py /usr/local/share/nitrosense/gui.py
    package_file 0644 desktop/nitrosense.desktop /usr/local/share/applications/com.acer.nitrosense.desktop
    package_file 0644 desktop/nitrosense.png /usr/local/share/icons/hicolor/512x512/apps/nitrosense.png
    package_file 0644 systemd/nitrosensed.service /etc/systemd/system/nitrosensed.service
    package_file 0644 data/org.nitrosense.Control.conf /usr/share/dbus-1/system.d/org.nitrosense.Control.conf
    package_file 0644 data/org.nitrosense.control.policy /usr/share/polkit-1/actions/org.nitrosense.control.policy
    for file in "extension/$uuid/"*; do
        [[ -f $file ]] || continue
        package_file 0644 "$file" "/usr/share/gnome-shell/extensions/$uuid/${file##*/}"
    done
}

remove_legacy_files() {
    rm -f -- "$root/usr/local/share/applications/nitrosense.desktop" \
        "$root/usr/local/share/icons/hicolor/scalable/apps/nitrosense.svg" \
        "$root/etc/tmpfiles.d/nitro-platform-profile.conf" \
        "$root/usr/lib/systemd/system-sleep/nitrosense-sleep.sh"
}
