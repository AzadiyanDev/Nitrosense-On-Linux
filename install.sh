#!/usr/bin/env bash
# Install NitroSense files, missing runtime dependencies, Acer WMI options, and GNOME Quick Settings.
# DESTDIR stages only NitroSense-owned files without touching packages, drivers, or services.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

auto_deps=1
auto_driver=1
for arg in "$@"; do
    case "$arg" in
        --no-deps) auto_deps=0 ;;
        --no-driver) auto_driver=0 ;;
        -h|--help)
            cat <<'USAGE'
Usage: install.sh [--no-deps] [--no-driver]
  --no-deps    Skip automatic installation of missing system packages.
  --no-driver  Skip automatic acer_wmi kernel module configuration.
USAGE
            exit 0
            ;;
        *) printf 'NitroSense: Unknown option: %s (use --help for usage)\n' "$arg" >&2; exit 1 ;;
    esac
done

source ./data/packaging.sh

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

check_deps() {
    command -v pkaction >/dev/null && [[ -x /usr/bin/python3 ]] && /usr/bin/python3 -I - <<'PY' >/dev/null 2>&1
import gi
import cairo
gi.require_foreign("cairo")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk
PY
}

install_deps() {
    echo 'Installing missing NitroSense runtime dependencies...'
    if command -v apt-get >/dev/null; then
        local -a polkit_pkgs=(polkitd pkexec)
        if ! (apt-cache show polkitd >/dev/null 2>&1 && apt-cache show pkexec >/dev/null 2>&1); then
            polkit_pkgs=(policykit-1)
        fi
        DEBIAN_FRONTEND=noninteractive apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y \
            python3 python3-gi python3-gi-cairo python3-cairo \
            gir1.2-gtk-4.0 gir1.2-adw-1 adwaita-icon-theme "${polkit_pkgs[@]}"
    elif command -v dnf >/dev/null; then
        dnf install -y python3 python3-gobject python3-cairo gtk4 libadwaita adwaita-icon-theme polkit
    elif command -v pacman >/dev/null; then
        # Avoid partial upgrades on Arch when the local sync database is already populated.
        pacman -S --needed --noconfirm python python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit ||
            pacman -Sy --needed --noconfirm python python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit
    elif command -v zypper >/dev/null; then
        zypper --non-interactive install \
            python3 python3-gobject python3-gobject-cairo python3-gobject-Gdk python3-cairo \
            typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 adwaita-icon-theme polkit
    elif command -v eopkg >/dev/null; then
        eopkg install -y python3 python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit
    else
        return 1
    fi
}

has_platform_profile() {
    [[ -r /sys/firmware/acpi/platform_profile ]] &&
        [[ -n $(cat /sys/firmware/acpi/platform_profile_choices 2>/dev/null || true) ]]
}

has_acer_pwm() {
    local hw
    for hw in /sys/devices/platform/acer-wmi/hwmon/hwmon[0-9]*; do
        [[ -d $hw && ! -L $hw ]] || continue
        [[ $(cat "$hw/name" 2>/dev/null || true) == acer ]] || continue
        if [[ -w $hw/pwm1 && -w $hw/pwm2 && -w $hw/pwm1_enable && -w $hw/pwm2_enable ]]; then
            return 0
        fi
    done
    return 1
}

settle_udev() {
    if command -v udevadm >/dev/null; then
        udevadm settle --timeout=2 2>/dev/null || true
    else
        sleep 0.3
    fi
}

probe_acer_wmi() {
    local opts=$1
    local -a opt_args
    read -ra opt_args <<<"$opts"
    if [[ -d /sys/module/acer_wmi ]]; then
        modprobe -r acer_wmi 2>/dev/null || return 1
    fi
    modprobe acer_wmi "${opt_args[@]}" 2>/dev/null || return 1
    settle_udev
    return 0
}

refresh_initramfs_if_needed() {
    local kver
    kver=$(uname -r 2>/dev/null || true)
    [[ -n $kver ]] || return 0
    if command -v lsinitramfs >/dev/null && [[ -r /boot/initrd.img-$kver ]]; then
        if lsinitramfs "/boot/initrd.img-$kver" 2>/dev/null | grep -q 'acer-wmi'; then
            command -v update-initramfs >/dev/null && update-initramfs -u -k "$kver" >/dev/null 2>&1 || true
        fi
    elif command -v lsinitrd >/dev/null && [[ -r /boot/initramfs-$kver.img ]]; then
        if lsinitrd "/boot/initramfs-$kver.img" 2>/dev/null | grep -q 'acer-wmi'; then
            command -v dracut >/dev/null && dracut --force "/boot/initramfs-$kver.img" "$kver" >/dev/null 2>&1 || true
        fi
    elif command -v lsinitcpio >/dev/null && command -v mkinitcpio >/dev/null; then
        local img
        for img in /boot/initramfs-*.img; do
            [[ -r $img ]] || continue
            if lsinitcpio "$img" 2>/dev/null | grep -q 'acer-wmi'; then
                mkinitcpio -P >/dev/null 2>&1 || true
                break
            fi
        done
    fi
}

write_acer_wmi_config() {
    local opts=$1
    install -d -m 0755 /etc/modprobe.d /etc/modules-load.d
    cat > "$modprobe_conf" <<EOF
# Managed by NitroSense On Linux — enables PredatorSense v4 profiles and fan controls.
options acer_wmi $opts
EOF
    chmod 0644 "$modprobe_conf"
    cat > "$modules_load_conf" <<'EOF'
# Managed by NitroSense On Linux
acer_wmi
EOF
    chmod 0644 "$modules_load_conf"
    refresh_initramfs_if_needed
}

driver_note=""
driver_needs_reboot=0

configure_acer_wmi() {
    if has_platform_profile && has_acer_pwm; then
        driver_note='Acer WMI driver already exposes power profiles and dual-fan PWM controls.'
        return 0
    fi

    local vendor product vendor_lc product_lc
    vendor=$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)
    product=$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)
    vendor_lc=${vendor,,}
    product_lc=${product,,}
    if [[ $vendor_lc != *acer* ]] || [[ $product_lc != *nitro* && $product_lc != *predator* ]]; then
        return 0
    fi

    if ! command -v modinfo >/dev/null || ! command -v modprobe >/dev/null; then
        return 0
    fi

    local parms has_predator_v4=0 has_force_caps=0
    parms=$(modinfo -F parm acer_wmi 2>/dev/null || true)
    if grep -q '^predator_v4:' <<<"$parms"; then has_predator_v4=1; fi
    if grep -q '^force_caps:' <<<"$parms"; then has_force_caps=1; fi
    if (( ! has_predator_v4 )); then
        driver_note='Kernel acer_wmi module lacks predator_v4 support (Linux 6.8+ recommended for profiles, 6.15+ for fan PWM).'
        return 0
    fi

    # Respect user-managed acer_wmi modprobe files outside NitroSense's own config.
    local existing="" f
    for f in /etc/modprobe.d/*.conf; do
        [[ -f $f && $f != "$modprobe_conf" ]] || continue
        if grep -Eq '^[[:space:]]*options[[:space:]]+acer[_-]wmi([[:space:]]|$)' "$f"; then
            existing=$f
            break
        fi
    done
    if [[ -n $existing ]]; then
        driver_note="Existing acer_wmi options found in $existing; left untouched. Ensure predator_v4=1 force_caps=0x1e00 are set if controls are missing."
        return 0
    fi

    echo "Configuring acer_wmi kernel module for $product..."
    if [[ -d /sys/module/acer_wmi ]]; then
        modprobe -r acer_wmi 2>/dev/null || true
    fi

    if [[ -d /sys/module/acer_wmi ]]; then
        # Module is in use; persist options for next reboot.
        local persist_opts='predator_v4=1'
        if (( has_force_caps )); then
            persist_opts='predator_v4=1 force_caps=0x1e00'
        fi
        write_acer_wmi_config "$persist_opts"
        driver_needs_reboot=1
        driver_note="Saved acer_wmi options ($persist_opts) in $modprobe_conf. Reboot to activate power profiles and fan controls."
        return 0
    fi

    # Probe minimal options first so older kernels (6.8-6.14) without ACER_CAP_PWM
    # don't receive an unnecessary force_caps override unless it unlocks PWM or profiles.
    local chosen="" pv4_profile=0 pv4_pwm=0
    if probe_acer_wmi 'predator_v4=1'; then
        if has_platform_profile; then pv4_profile=1; fi
        if has_acer_pwm; then pv4_pwm=1; fi
        if (( pv4_profile && pv4_pwm )); then
            chosen='predator_v4=1'
        fi
    fi

    if [[ -z $chosen ]] && (( has_force_caps )); then
        if probe_acer_wmi 'predator_v4=1 force_caps=0x1e00'; then
            local fc_profile=0 fc_pwm=0
            if has_platform_profile; then fc_profile=1; fi
            if has_acer_pwm; then fc_pwm=1; fi
            if (( fc_pwm > pv4_pwm || (fc_profile > pv4_profile && fc_pwm >= pv4_pwm) )); then
                chosen='predator_v4=1 force_caps=0x1e00'
            elif (( pv4_profile || pv4_pwm )); then
                # force_caps added nothing extra (e.g. Linux 6.8-6.14); keep cleaner predator_v4=1.
                if probe_acer_wmi 'predator_v4=1'; then
                    chosen='predator_v4=1'
                fi
            fi
        elif (( pv4_profile || pv4_pwm )); then
            if probe_acer_wmi 'predator_v4=1'; then
                chosen='predator_v4=1'
            fi
        fi
    elif [[ -z $chosen ]] && (( pv4_profile || pv4_pwm )); then
        chosen='predator_v4=1'
    fi

    if [[ -n $chosen ]]; then
        write_acer_wmi_config "$chosen"
        if has_platform_profile && has_acer_pwm; then
            driver_note="Configured acer_wmi ($chosen): power profiles and dual-fan PWM controls are active."
        elif has_platform_profile; then
            driver_note="Configured acer_wmi ($chosen): power profiles are active (fan PWM requires Linux 6.15+ or compatible firmware)."
        else
            driver_note="Configured acer_wmi ($chosen): fan PWM controls are active."
        fi
    else
        # Restore default module state without persisting ineffective options.
        if [[ -d /sys/module/acer_wmi ]]; then
            modprobe -r acer_wmi 2>/dev/null || true
        fi
        modprobe acer_wmi 2>/dev/null || true
        driver_note="acer_wmi did not expose profiles or fan PWM with predator_v4=1 on this kernel ($(uname -r))."
    fi
}

gnome_note=""

enable_gnome_extension() {
    command -v gnome-shell >/dev/null || return 0
    command -v runuser >/dev/null || return 0

    local real_user
    real_user=$(resolve_real_user) || {
        gnome_note='GNOME: log out and back in, then enable NitroSense Quick Settings in Extensions.'
        return 0
    }

    local real_uid user_home runtime_dir bus_addr user_ext
    real_uid=$(id -u "$real_user" 2>/dev/null) || return 0
    user_home=$(getent passwd "$real_user" | cut -d: -f6)
    [[ -n $user_home && -d $user_home ]] || return 0
    runtime_dir="/run/user/$real_uid"
    bus_addr="unix:path=$runtime_dir/bus"

    local -a run_as=(runuser -u "$real_user" -- env "HOME=$user_home")
    local has_bus=0
    if [[ -S $runtime_dir/bus ]]; then
        has_bus=1
        run_as+=("XDG_RUNTIME_DIR=$runtime_dir" "DBUS_SESSION_BUS_ADDRESS=$bus_addr")
    fi

    user_ext="$user_home/.local/share/gnome-shell/extensions/$uuid"
    if [[ -e $user_ext ]]; then
        gnome_note="Found a per-user extension at $user_ext which overrides the system copy. Remove it (rm -rf \"$user_ext\") and log out/in."
        return 0
    fi

    local enabled_live=0 enabled_gsettings=0
    if (( has_bus )) && command -v gnome-extensions >/dev/null; then
        if "${run_as[@]}" gnome-extensions enable "$uuid" >/dev/null 2>&1; then
            enabled_live=1
        fi
    fi

    if command -v gsettings >/dev/null; then
        local -a gsettings_runner=("${run_as[@]}")
        if (( ! has_bus )) && command -v dbus-run-session >/dev/null; then
            gsettings_runner+=(dbus-run-session --)
        fi
        if "${gsettings_runner[@]}" /usr/bin/python3 -I - "$uuid" <<'PY' >/dev/null 2>&1
import ast
import subprocess
import sys

uuid = sys.argv[1]

def read_list(key):
    res = subprocess.run(
        ["gsettings", "get", "org.gnome.shell", key],
        capture_output=True, text=True, check=True,
    )
    raw = res.stdout.strip()
    if raw.startswith("@as "):
        raw = raw[4:].strip()
    val = ast.literal_eval(raw)
    if not isinstance(val, list):
        raise ValueError(f"Unexpected {key}: {raw}")
    return val

def write_list(key, items):
    encoded = "@as []" if not items else repr(items)
    subprocess.run(
        ["gsettings", "set", "org.gnome.shell", key, encoded],
        check=True,
    )

enabled = read_list("enabled-extensions")
if uuid not in enabled:
    enabled.append(uuid)
    write_list("enabled-extensions", enabled)

disabled = read_list("disabled-extensions")
if uuid in disabled:
    disabled = [item for item in disabled if item != uuid]
    write_list("disabled-extensions", disabled)
PY
        then
            enabled_gsettings=1
        fi
    fi

    if (( enabled_live )) && "${run_as[@]}" gnome-extensions info "$uuid" 2>/dev/null | grep -q 'State: ACTIVE'; then
        gnome_note='GNOME Quick Settings extension is enabled and active.'
    elif (( enabled_live || enabled_gsettings )); then
        gnome_note='GNOME Quick Settings extension installed and enabled. Log out and back in (or reboot) to see NitroSense in the top-right Quick Settings menu.'
    else
        gnome_note='GNOME: log out and back in, then enable NitroSense Quick Settings in Extensions.'
    fi
}

if [[ -z $root ]]; then
    if [[ -d /usr/share && ! -w /usr/share ]]; then
        fail '/usr/share is read-only (immutable OS?). Stage with DESTDIR or overlay /usr before installing.'
    fi
    if ! check_deps; then
        if (( auto_deps )); then
            install_deps || true
        fi
    fi
    if ! check_deps; then
        cat >&2 <<'HELP'
Install Python 3, PyGObject, Cairo (including GI bindings), GTK 4, libadwaita and polkit first.
Fedora/RHEL: python3-gobject python3-cairo gtk4 libadwaita adwaita-icon-theme polkit
Debian/Ubuntu/Mint: python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1 adwaita-icon-theme polkitd pkexec
Arch/Manjaro/CachyOS: python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit
openSUSE: python3-gobject python3-gobject-cairo python3-gobject-Gdk python3-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 adwaita-icon-theme polkit
Solus: python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit
HELP
        exit 1
    fi
    if [[ -f $unit ]]; then
        systemctl stop nitrosensed.service
    fi
    if (( auto_driver )); then
        configure_acer_wmi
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

busctl call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 ||
    systemctl reload dbus.service 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now nitrosensed.service
systemctl is-active --quiet nitrosensed.service
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f -t /usr/local/share/icons/hicolor || true
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/local/share/applications || true
enable_gnome_extension

echo 'NitroSense installed.'
if [[ -n $driver_note ]]; then
    echo "$driver_note"
fi
if [[ -n $gnome_note ]]; then
    echo "$gnome_note"
fi
if (( ! driver_needs_reboot )); then
    echo ''
    /usr/local/bin/nitrosense doctor || true
fi
