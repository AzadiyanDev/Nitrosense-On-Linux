<div align="center">
  <img src="assets/icon.png" width="128" height="128" alt="NitroSense On Linux icon">
  <h1>NitroSense On Linux</h1>
  <p><strong>Modern thermal monitoring, independent dual-fan control, power automation, and GNOME Quick Settings for supported Acer laptops on Linux.</strong></p>

  <p>
    <img src="https://img.shields.io/badge/Platform-Linux-1b2028?style=flat-square&logo=linux&logoColor=57d5f7" alt="Linux">
    <img src="https://img.shields.io/badge/UI-GTK4%20%2B%20Libadwaita-1b2028?style=flat-square&logo=gnome&logoColor=51dbab" alt="GTK4 and Libadwaita">
    <img src="https://img.shields.io/badge/GNOME%20Shell-45%20--%2051-1b2028?style=flat-square&logo=gnome&logoColor=white" alt="GNOME Shell 45-51">
    <img src="https://img.shields.io/badge/Python-3.9%2B-1b2028?style=flat-square&logo=python&logoColor=57d5f7" alt="Python 3.9+">
    <img src="https://img.shields.io/badge/License-MIT-e62235?style=flat-square" alt="MIT License">
  </p>

  <p>
    <a href="#whats-new-in-20">What's New</a> •
    <a href="#screenshots">Screenshots</a> •
    <a href="#hardware-support">Hardware Support</a> •
    <a href="#installation">Installation</a> •
    <a href="#command-line">CLI</a> •
    <a href="#architecture--tests">Architecture</a>
  </p>
</div>

<br>

<p align="center">
  <img src="assets/screenshots/dashboard-dark.png" alt="NitroSense 2.0 GTK4 Dark Dashboard" width="100%">
</p>

<p align="center">
  <em>NitroSense 2.0 desktop dashboard (rendered with simulated telemetry). Available controls adapt automatically to your laptop, kernel, and Acer WMI driver.</em>
</p>

---

## What's New in 2.0

NitroSense On Linux 2.0 is a ground-up architectural and visual overhaul designed for reliability, native Linux desktop craft, and security:

- **Adaptive GTK 4 & Libadwaita Dashboard** — Scales cleanly from a compact `360px` mini monitor overlay up to `1920px+` widescreen desktops, with full **Dark**, **Light**, **System**, and **High Contrast** theme support.
- **Live Telemetry & 1-Hour History Charts** — Real-time CPU/GPU temperature and RPM graphing over `5 min`, `15 min`, and `1 h` windows with tabular Min / Avg / Peak stats and one-click UTC CSV export.
- **Independent Dual-Fan Control** — Choose firmware **Auto**, **Max**, or **Custom** speeds (`25–100%`). Link both fans or tune CPU and GPU independently, save named speed presets, and preview 5-point thermal responses in the **Fan Curve Simulator**. Manual targets are only sent when you click **Apply speed**.
- **Hardened D-Bus + Polkit Daemon** — Replaces legacy world-writable sysfs/config permissions with a single-writer system service (`org.nitrosense.Control`), Polkit authorization, atomic config writes, `systemd-logind` sleep/resume recovery, and automatic fallback to firmware Auto on partial fan-write failure.
- **Opt-In Power Automation & Alerts** — Automatically switch profiles on AC/battery transitions and wake, plus optional sustained-temperature desktop notifications.
- **GNOME Shell 45–51 Quick Settings** — Native Quick Settings toggle synced over D-Bus with an optional top-bar CPU temperature indicator.
- **Non-Blocking Performance & Automated Tests** — Off-thread sensor polling, cached GPU/battery queries (avoiding unnecessary dGPU wakeups), `nitrosense doctor` diagnostics, and a 50-test automated suite.

---

## Screenshots

### Independent Dual-Fan Control & RPM History
<p align="center">
  <img src="assets/screenshots/dashboard-custom-fans.png" alt="Independent CPU and GPU fan control with RPM history" width="100%">
</p>

### Adaptive Light Theme
<p align="center">
  <img src="assets/screenshots/dashboard-light.png" alt="NitroSense Light Theme" width="100%">
</p>

### Fan Curve Simulator & Hardware Diagnostics
<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/screenshots/fan-curve-simulator.png" alt="Fan Curve Simulator">
      <p align="center"><sub><strong>Fan Curve Simulator</strong> — 5-point monotonic PWM preview against live CPU/GPU temperatures with local saved curves.</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/screenshots/hardware-details.png" alt="Hardware Details and Diagnostics">
      <p align="center"><sub><strong>Hardware &amp; Diagnostics</strong> — Live CPU frequencies, governor, RAM, NVIDIA VRAM/clocks/power, battery health, and service diagnostics.</sub></p>
    </td>
  </tr>
</table>

### Compact Mini Monitor & GNOME Quick Settings
<table>
  <tr>
    <td width="50%" align="center" valign="middle">
      <img src="assets/screenshots/compact-monitor.png" alt="Compact Mini Monitor" width="360">
      <p align="center"><sub><strong>Compact Monitor</strong> — Minimal floating HUD for gaming or side-by-side workloads.</sub></p>
    </td>
    <td width="50%" align="center" valign="middle">
      <img src="assets/screenshots/quick-settings.png" alt="GNOME Quick Settings Integration" width="360">
      <p align="center"><sub><strong>GNOME Quick Settings</strong> — Switch thermal profiles and toggle top-bar CPU temperature right from the system menu.</sub></p>
    </td>
  </tr>
</table>

---

## Quick Start (Monitor Without Installing)

You can inspect hardware capabilities and run the desktop dashboard straight from the repository as your regular user. The GUI requires GTK 4, Libadwaita, PyGObject, and Cairo.

```sh
/usr/bin/python3 bin/nitrosense doctor
/usr/bin/python3 bin/nitrosense status
/usr/bin/python3 src/gui.py
```

When `nitrosensed.service` is not running, the app and CLI gracefully fall back to **read-only monitoring**. A dash (`—`) in the dashboard or `null` in JSON indicates an unavailable sensor; a measured `0` stays `0`.

---

## Hardware Support

| Subsystem | How NitroSense Detects & Controls It |
| --- | --- |
| **Dual Fans** | Acer WMI hwmon device named `acer` exposing `pwm1`, `pwm2`, `pwm1_enable`, and `pwm2_enable`. Writes are verified by reading back both channels. |
| **Power Profiles** | Kernel ACPI `/sys/firmware/acpi/platform_profile` and advertised `platform_profile_choices` (`quiet`, `balanced`, `performance`, `eco`). Where available, Performance prefers `balanced-performance` for Nitro V 15 compatibility. |
| **CPU Temperature** | Acer WMI thermal sensor with automatic fallback to `coretemp`, `k10temp`, or `zenpower`. |
| **Discrete GPU** | Acer WMI GPU sensor plus optional `nvidia-smi` telemetry (utilization, VRAM, power draw, core/memory clocks, driver version). Skips polling while a hybrid NVIDIA dGPU is runtime-suspended. |
| **Battery** | Primary system battery charge, status, cycle count, and health percentage (`energy_full` / `charge_full` vs. design capacity). |

> **Note:** Built and verified on the **Acer Nitro V 15 (ANV15-51)**. Run `nitrosense doctor` to see exactly what your laptop and kernel expose. Unsupported write controls stay disabled automatically.

---

## Installation

### Quick Install (Recommended)

```sh
sudo bash ./install.sh
```

On supported distributions (`apt`, `dnf`, `pacman`, `zypper`, `eopkg`), `install.sh` automatically:
1. **Installs missing runtime dependencies** (Python 3, PyGObject, Cairo GI bindings, GTK 4, Libadwaita, Adwaita icons, and Polkit) if they are not already present. Pass `--no-deps` to skip package installation.
2. **Configures the `acer_wmi` kernel module** on Acer Nitro and Predator laptops when ACPI profiles or Acer fan PWM controls are not yet exposed by default — probing `predator_v4=1` first and adding `force_caps=0x1e00` only when it unlocks additional capabilities (such as dual-fan PWM on Linux 6.15+), then persisting the winning options in `/etc/modprobe.d/nitrosense-acer-wmi.conf` and `/etc/modules-load.d/nitrosense-acer-wmi.conf` without overwriting any existing user-created `/etc/modprobe.d/acer_wmi.conf`. Pass `--no-driver` to skip kernel module configuration.
3. **Installs NitroSense files & hardened service** (`nitrosense`, `nitrosensed`, D-Bus policy, Polkit action, desktop launcher, `512×512` icon, and `nitrosensed.service`).
4. **Installs and enables the GNOME Shell Quick Settings extension** (`nitrosense-quicksettings@azadiyan`) automatically when GNOME Shell is present (log out and back in once on GNOME Wayland to load it into the top-right Quick Settings menu; cleanly skipped on KDE, XFCE, Cinnamon, or wlroots desktops).
5. **Runs `nitrosense doctor`** so you can verify service, profile, driver, and fan support immediately.

Run the GUI and CLI as your normal user—Polkit prompts for authorization only when changing hardware settings:

```sh
nitrosense doctor
nitrosense gui
```

<details>
<summary><strong>Manual dependency installation &amp; driver notes</strong></summary>

If you use `--no-deps` or run directly from the repository without installing:

```sh
# Fedora / RHEL / Nobara
sudo dnf install python3-gobject python3-cairo gtk4 libadwaita adwaita-icon-theme polkit

# Debian / Ubuntu / Linux Mint / Pop!_OS
sudo apt install python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1 adwaita-icon-theme polkitd pkexec

# Arch Linux / Manjaro / CachyOS / EndeavourOS
sudo pacman -S python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit

# openSUSE Tumbleweed / Leap
sudo zypper install python3-gobject python3-gobject-cairo python3-gobject-Gdk python3-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 adwaita-icon-theme polkit

# Solus
sudo eopkg install python-gobject python-cairo gtk4 libadwaita adwaita-icon-theme polkit
```

- **Kernel driver requirements:** Mainline `acer_wmi` added `predator_v4` profiles in Linux 6.8+ and native hwmon PWM fan controls in Linux 6.15+. Many Nitro models (such as the **Acer Nitro ANV15-51**) are not in the upstream kernel DMI whitelist and require `predator_v4=1 force_caps=0x1e00`, which `install.sh` configures automatically.
- **No third-party power manager overrides:** NitroSense does **not** modify distribution TuneD profiles or install third-party power managers.

</details>

<details>
<summary><strong>Upgrading from v1? Read these notes</strong></summary>

- **Legacy config isolation:** World-writable v1 `/etc/nitrosense` directories are automatically quarantined under `/etc/nitrosense-legacy.*`. Re-select your preferred settings inside NitroSense 2.0.
- **Sysfs cleanup:** Legacy `tmpfiles.d` rules and sleep hooks are removed automatically. Reboot once after upgrading to clear any old runtime sysfs permission overrides.
- **GNOME Shell extension:** If you previously had a per-user v1 extension in `~/.local/share/gnome-shell/extensions/nitrosense-quicksettings@azadiyan`, move or remove it so the new system-wide v2 copy takes effect after logging out and back in.
- **Top-bar temperature:** Toggle **CPU temperature in top bar** from inside the NitroSense Quick Settings menu if desired.

</details>

---

## Using the Dashboard

- **Monitoring & System Overview** — View live CPU/GPU temperatures, utilization bars, measured RPM, RAM, GPU power draw, and battery level. Open **Hardware** for detailed frequencies, governor, VRAM, clocks, battery health/cycles, and service diagnostics.
- **History & CSV Export** — Switch between **°C** and **RPM** across `5 min`, `15 min`, or `1 h` windows. CPU is drawn solid cyan and GPU dashed mint; missing readings leave clean gaps. Export the visible range to UTC-timestamped CSV.
- **Fan Control** — Switch between **Auto**, **Max**, and **Custom**. In Custom mode, link both fans or adjust CPU and GPU sliders independently, load quick percentage shortcuts (`30%`, `50%`, `75%`, `100%`), and manage named **Saved speeds**. Nothing is written until you click **Apply speed**. Manual speeds persist across restarts and suspend/resume until you return to **Auto**.
- **Settings, Power Rules & Alerts** — Pick System/Dark/Light appearance, configure optional sustained-heat alerts (triggered after 10 seconds above threshold while monitoring is open), and opt in to automatic AC/battery profile switching.
- **Fan Curve Simulator** — Accessible from Settings: edit a 5-point monotonic PWM curve, save named curves locally, and preview target speeds against live CPU and GPU temperatures *(preview-only; does not write to fans)*.

User preferences, presets, and simulated curves are stored per-user in `$XDG_CONFIG_HOME/nitrosense` (`~/.config/nitrosense`). System hardware settings live in `/etc/nitrosense/config.json`.

---

## Command Line

| Command | Description |
| --- | --- |
| `nitrosense` / `nitrosense status [--json]` | Display a live telemetry snapshot |
| `nitrosense watch` / `nitrosense -w --json` | Continuously stream snapshots (NDJSON with `--json`) |
| `nitrosense doctor [--json]` | Verify daemon connectivity, capabilities, and hardware support |
| `nitrosense get-profile [--json]` | Print the active normalized ACPI power profile |
| `nitrosense quiet` / `balanced` / `performance` / `eco` | Switch ACPI power profile (aliases: `whisper`, `perf`) |
| `nitrosense auto` / `nitrosense max` | Set firmware automatic or maximum fan cooling |
| `nitrosense fan 55` / `nitrosense fan 55 65` | Set both fans or CPU and GPU independently (`25–100%`) |
| `nitrosense rules performance eco` | Configure automatic AC and battery profiles (use `off` to disable) |
| `nitrosense apply-saved` | Re-apply saved hardware configuration |
| `nitrosense gui` | Launch the GTK 4 desktop dashboard |

Control commands support `--json` and exit non-zero on error. For service logs, inspect `systemctl status nitrosensed.service` or `journalctl -u nitrosensed.service -b`.

---

## Architecture & Tests

```text
  GTK 4 Dashboard        GNOME Quick Settings        CLI (nitrosense)
         │                        │                         │
         └────────────────────────┼─────────────────────────┘
                                  │
                     System D-Bus + Polkit Auth
                      (org.nitrosense.Control)
                                  │
                        nitrosensed.service
                 (Single Writer · logind Resume Hook)
                                  │
          ┌───────────────────────┼───────────────────────┐
          │                       │                       │
     Acer WMI PWM           ACPI Platform           Read-Only Telemetry
   (Dual Fan Control)         Profiles          (hwmon · nvidia-smi · UPower)
```

- All hardware writes pass through `org.nitrosense.Control`, validated before Polkit authorization, serialized on the service main loop, verified by read-back, and saved atomically.
- GUI sensor sampling runs off the GTK main thread and pauses automatically while minimized or unmapped.

### Running the Test Suite

Run all 50 automated tests (mocked hardware sysfs tree, private D-Bus with simulated Polkit authority, offscreen GTK 4 layout/resizing checks, GNOME extension mocks, and staged `DESTDIR` install/upgrade/uninstall tests):

```sh
bash tests/run.sh -v
```

You can also inspect staged packaging without touching your live system:

```sh
stage=$(mktemp -d)
DESTDIR="$stage" bash ./install.sh
DESTDIR="$stage" bash ./uninstall.sh
```

---

## Uninstallation

Switch fans back to **Auto** first if you want firmware-managed cooling before removing the service:

```sh
# Remove program files while keeping /etc/nitrosense/config.json
sudo bash ./uninstall.sh

# Remove program files AND trusted system configuration
sudo bash ./uninstall.sh --purge
```

User preferences (`~/.config/nitrosense`) and any quarantined legacy backups are left untouched.

---

<div align="center">
  <sub>Released under the <a href="LICENSE">MIT License</a>.</sub>
</div>
