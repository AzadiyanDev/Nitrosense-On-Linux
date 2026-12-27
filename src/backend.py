"""Read-only telemetry and the hardware operations used by nitrosensed.

The GUI and CLI only read telemetry. All changes go through the service, which
authorizes and serializes requests before calling apply_request().
"""
import csv
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time


# Prefer the profile used by earlier releases on Nitro models supporting both.
PROFILES = {
    "quiet": ("Quiet", ("quiet", "whisper")),
    "balanced": ("Balanced", ("balanced",)),
    "performance": ("Performance", ("balanced-performance", "performance")),
    "eco": ("Eco", ("low-power", "eco")),
}
NORM_MAP = {raw: key for key, (_, aliases) in PROFILES.items() for raw in aliases}
FAN_MODES = {"auto": 2, "max": 0, "custom": 1}
DEFAULT_CONFIG = {"profile": "", "fan_mode": "", "ac_profile": "", "battery_profile": ""}
GPU_FIELDS = ("name", "driver", "utilization", "mem_used", "mem_total",
              "temp", "power", "clock_graphics", "clock_memory")


def _number(value, *, integer=False, maximum=None):
    """Treat unavailable or malformed values differently from a measured zero."""
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result) or result < 0 or (maximum is not None and result > maximum):
        return None
    return int(result) if integer else result


def _read(path):
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeError):
        return None


def _integer(path, maximum=None):
    try:
        value = int(_read(path))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 and (maximum is None or value <= maximum) else None


def _write(path, value):
    # Never create a missing sysfs attribute or follow a replaced attribute.
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(str(value))


def _valid_speed(value):
    return type(value) is int and 25 <= value <= 100


def valid_request(request):
    """Validate the entire command before authorization and before execution."""
    if not isinstance(request, dict):
        return False
    fields = request.keys()
    if fields == {"profile"}:
        return isinstance(request["profile"], str) and request["profile"] in PROFILES
    if fields == {"ac_profile", "battery_profile"}:
        return all(isinstance(v, str) and (not v or v in PROFILES) for v in request.values())
    if fields == {"restore"}:
        return request["restore"] is True
    if fields == {"fan_mode"}:
        return request["fan_mode"] in ("max", "auto")
    if request.get("fan_mode") == "custom" and fields in (
            {"fan_mode", "fan_speed"}, {"fan_mode", "fan_speed", "gpu_fan_speed"}):
        return _valid_speed(request["fan_speed"]) and _valid_speed(
            request.get("gpu_fan_speed", request["fan_speed"]))
    return False


def _validate_config(data):
    """Accept the old single-speed format, without trusting arbitrary JSON."""
    if not isinstance(data, dict) or set(data) - DEFAULT_CONFIG.keys() - {"fan_speed", "gpu_fan_speed"}:
        raise ValueError("Unexpected configuration fields")
    cfg = {**DEFAULT_CONFIG, **data}
    for key in ("profile", "ac_profile", "battery_profile"):
        raw = cfg[key]
        if not isinstance(raw, str) or (raw and raw != "perf" and raw not in NORM_MAP):
            raise ValueError("Invalid saved profile")
        cfg[key] = "performance" if raw == "perf" else NORM_MAP.get(raw, "")
    if not isinstance(cfg["fan_mode"], str) or cfg["fan_mode"] not in ("", *FAN_MODES):
        raise ValueError("Invalid saved fan mode")
    if "fan_speed" in cfg:
        cfg.setdefault("gpu_fan_speed", cfg["fan_speed"])
    if cfg["fan_mode"] == "custom" or "fan_speed" in cfg or "gpu_fan_speed" in cfg:
        if not all(_valid_speed(cfg.get(k)) for k in ("fan_speed", "gpu_fan_speed")):
            raise ValueError("Invalid saved fan speed")
    return cfg


class NitroBackend:
    def __init__(self, *, root="/"):
        # A separate filesystem root makes the entire driver testable without
        # opening any device, configuration or proc files on the running host.
        self.root = Path(root).resolve()
        self.sys = self.root / "sys"
        self.proc = self.root / "proc"
        self.config = self.root / "etc/nitrosense/config.json"
        self.acpi = self.sys / "firmware/acpi"
        self.power = self.sys / "class/power_supply"
        self._last_cpu = None
        self._gpu_cache = None
        self._battery_cache = None
        self.cpu_model = next((line.partition(":")[2].strip()
                               for line in (_read(self.proc / "cpuinfo") or "").splitlines()
                               if line.startswith("model name")), None)
        self.model = _read(self.sys / "class/dmi/id/product_name")

    def _check_config_path(self):
        # The old installer used 0777/0666. The installer must secure or
        # quarantine legacy files before they may supply privileged commands.
        owner = 0 if self.root == Path("/") else os.geteuid()
        for path in (self.config.parent, self.config):
            try:
                info = path.lstat()
            except FileNotFoundError:
                return
            expected = stat.S_ISREG if path == self.config else stat.S_ISDIR
            if (not expected(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022
                    or (path == self.config and (info.st_nlink != 1 or info.st_size > 16384))):
                raise ValueError("Unsafe configuration path or permissions")

    def _read_config(self):
        self._check_config_path()
        try:
            text = self.config.read_text(encoding="utf-8")
        except FileNotFoundError:
            return dict(DEFAULT_CONFIG)
        try:
            return _validate_config(json.loads(text))
        except (ValueError, RecursionError) as err:
            raise ValueError("Invalid NitroSense settings") from err

    def load_config(self):
        try:
            return self._read_config()
        except (OSError, ValueError):
            return dict(DEFAULT_CONFIG)

    def _save(self, **updates):
        if self.root == Path("/") and os.geteuid() != 0:
            raise PermissionError("Service access required")
        self.config.parent.mkdir(mode=0o755, exist_ok=True)
        cfg = _validate_config({**self._read_config(), **updates})
        tmp = tempfile.NamedTemporaryFile(mode="w", dir=self.config.parent,
                                          encoding="utf-8", delete=False)
        try:
            with tmp:
                json.dump(cfg, tmp, indent=2)
                tmp.write("\n")
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o644)
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self.config)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def _profile_choices(self):
        available = (_read(self.acpi / "platform_profile_choices") or "").split()
        return {key: next(raw for raw in aliases if raw in available)
                for key, (_, aliases) in PROFILES.items() if any(raw in available for raw in aliases)}

    def get_platform_profile(self):
        raw = _read(self.acpi / "platform_profile")
        key = NORM_MAP.get(raw)
        return {
            "raw": raw,
            "normalized": key,
            "display": PROFILES[key][0] if key else raw,
            "choices": list(self._profile_choices()) if raw else [],
        }

    def set_platform_profile(self, target, save=True):
        if self.root == Path("/") and os.geteuid() != 0:
            return False, "Service access required"
        choices = self._profile_choices()
        if not isinstance(target, str) or target not in choices:
            return False, "This power profile is unavailable"
        path = self.acpi / "platform_profile"
        try:
            _write(path, choices[target])
            if _read(path) != choices[target]:
                return False, "The system did not confirm the requested profile"
        except OSError:
            return False, "Could not set the power profile"
        if save:
            try:
                self._save(profile=target)
            except (OSError, ValueError):
                return False, "Profile applied but could not be saved"
        return True, f"{PROFILES[target][0]} profile applied"

    def _acer(self):
        # A PWM attribute on a different hwmon driver has no implied Acer semantics.
        base = self.sys / "devices/platform/acer-wmi/hwmon"
        return next((p for p in base.glob("hwmon[0-9]*")
                     if not p.is_symlink() and _read(p / "name") == "acer"), None)

    @staticmethod
    def _fan_state(device):
        if device is None:
            return None, None, None, False
        modes = [_integer(device / f"pwm{i}_enable", 2) for i in (1, 2)]
        speeds = [_integer(device / f"pwm{i}", 255) for i in (1, 2)]
        mode = next((key for key, value in FAN_MODES.items() if modes == [value, value]), None)
        supported = None not in modes and None not in speeds
        if supported:
            try:
                supported = all((device / name).lstat().st_mode & stat.S_IWUSR
                                and not (device / name).is_symlink()
                                for name in ("pwm1", "pwm2", "pwm1_enable", "pwm2_enable"))
            except OSError:
                supported = False
        cpu, gpu = (round(v * 100 / 255) if v is not None else None for v in speeds)
        return mode, cpu, gpu, supported

    def get_driver_status(self):
        """Inspect loaded acer_wmi module parameters without requiring root."""
        mod = self.sys / "module/acer_wmi"
        loaded = mod.is_dir()
        predator_raw = _read(mod / "parameters/predator_v4") if loaded else None
        predator_v4 = (predator_raw.lower() in ("y", "1", "true")
                       if predator_raw is not None else None)
        caps_raw = _read(mod / "parameters/force_caps") if loaded else None
        try:
            force_caps = int(caps_raw, 0) if caps_raw is not None else None
        except ValueError:
            force_caps = None
        return {
            "module_loaded": loaded,
            "predator_v4": predator_v4,
            "force_caps": force_caps,
            "pwm_cap_forced": bool(force_caps is not None and force_caps >= 0
                                   and (force_caps & 0x1000)),
        }

    def get_control_state(self):
        device = self._acer()
        mode, cpu, gpu, supported = self._fan_state(device)
        cfg = self.load_config()
        return {
            "cpu_temp": self._cpu_celsius(device),
            "profile": self.get_platform_profile(),
            "fan_mode": mode, "cpu_pwm_pct": cpu, "gpu_pwm_pct": gpu,
            "fan_supported": supported, "independent": supported,
            "ac_profile": cfg["ac_profile"], "battery_profile": cfg["battery_profile"],
        }

    @staticmethod
    def _recover_auto(device):
        for i in (1, 2):
            try:
                _write(device / f"pwm{i}_enable", FAN_MODES["auto"])
            except OSError:
                continue  # Still attempt the other channel.
        return all(_integer(device / f"pwm{i}_enable") == FAN_MODES["auto"] for i in (1, 2))

    def _set_fans(self, mode, cpu=None, gpu=None, *, save=True):
        if self.root == Path("/") and os.geteuid() != 0:
            return False, "Service access required"
        if not isinstance(mode, str) or mode not in FAN_MODES:
            return False, "Unknown fan mode"
        if mode == "custom" and not (_valid_speed(cpu) and _valid_speed(gpu)):
            return False, "Both fan speeds must be integers between 25 and 100"
        device = self._acer()
        if not self._fan_state(device)[3]:
            return False, "Dual fan control is unavailable on this device"
        updates = {"fan_mode": mode}
        try:
            for i, pct in enumerate((cpu, gpu), start=1):
                _write(device / f"pwm{i}_enable", FAN_MODES[mode])
                if mode == "custom":
                    _write(device / f"pwm{i}", round(pct * 255 / 100))
            actual, cpu_pct, gpu_pct, _ = self._fan_state(device)
            if actual != mode:
                raise OSError("Unconfirmed fan mode")
            if mode == "custom":
                if (cpu_pct, gpu_pct) != (cpu, gpu):
                    raise OSError("Unconfirmed fan speed")
                updates.update(fan_speed=cpu, gpu_fan_speed=gpu)
        except OSError:
            if self._recover_auto(device):
                return False, "Fan change failed. Automatic cooling restored"
            return False, "Fan change failed. Could not confirm automatic cooling"
        if save:
            try:
                self._save(**updates)
            except (OSError, ValueError):
                return False, "Fan settings applied but could not be saved"
        return True, f"Fan mode set to {mode}"

    def apply_saved_config(self, *, skip_profile=False):
        try:
            cfg = self._read_config()
        except (OSError, ValueError):
            return False, "Cannot restore invalid or inaccessible settings"
        results = []
        if not skip_profile and cfg["profile"]:
            results.append(self.set_platform_profile(cfg["profile"], save=False))
        if cfg["fan_mode"]:
            results.append(self._set_fans(cfg["fan_mode"], cfg.get("fan_speed"),
                                          cfg.get("gpu_fan_speed"), save=False))
        return all(ok for ok, _ in results), ". ".join(msg for _, msg in results) or "No saved settings"

    def apply_request(self, request):
        if not valid_request(request):
            return False, "Invalid request"
        if "profile" in request:
            return self.set_platform_profile(request["profile"])
        if "restore" in request:
            return self.apply_saved_config()
        if "ac_profile" in request:
            choices = self._profile_choices()
            if any(v and v not in choices for v in request.values()):
                return False, "Invalid automatic power profile"
            try:
                self._save(**request)
            except (OSError, ValueError):
                return False, "Could not save automatic power profiles"
            return True, "Power preferences saved"
        cpu = request.get("fan_speed")
        return self._set_fans(request["fan_mode"], cpu, request.get("gpu_fan_speed", cpu))

    def get_cpu_utilization(self):
        try:
            with (self.proc / "stat").open(encoding="ascii") as stream:
                # Guest time is already counted in user and nice.
                fields = [int(x) for x in stream.readline().split()[1:9]]
            idle, total = fields[3] + fields[4], sum(fields)
        except (OSError, ValueError, IndexError):
            self._last_cpu = None
            return None
        previous = self._last_cpu
        self._last_cpu = total, idle
        if not previous or total <= previous[0]:
            return None
        pct = 100 * (1 - (idle - previous[1]) / (total - previous[0]))
        return round(max(0, min(100, pct)), 1)

    def get_cpu_frequency_ghz(self):
        files = (self.sys / "devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq")
        freqs = [freq for file in files if (freq := _integer(file)) is not None]
        return round(sum(freqs) / len(freqs) / 1e6, 2) if freqs else None

    def get_mem_utilization(self):
        try:
            data = {line.split(":")[0]: int(line.split()[1])
                    for line in (_read(self.proc / "meminfo") or "").splitlines()
                    if line.startswith(("MemTotal:", "MemAvailable:"))}
            total = data["MemTotal"]
            used = total - data["MemAvailable"]
            if total > 0 and 0 <= used <= total:
                return round(100 * used / total, 1), used // 1024, total // 1024
        except (IndexError, ValueError, KeyError):
            pass
        return None, None, None

    def _query_gpu(self):
        unavailable = dict.fromkeys(GPU_FIELDS)
        unavailable["available"] = False
        # Polling nvidia-smi can wake a suspended discrete GPU on hybrid laptops.
        cards = [p for p in (self.sys / "class/drm").glob("card[0-9]*/device")
                 if _read(p / "vendor") == "0x10de"]
        if cards and all(_read(p / "power/runtime_status") == "suspended" for p in cards):
            return unavailable
        try:
            result = subprocess.run([
                "nvidia-smi",
                "--query-gpu=name,driver_version,utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,power.draw,clocks.current.graphics,clocks.current.memory",
                "--format=csv,noheader,nounits"
            ], capture_output=True, text=True, timeout=1.5)
            if result.returncode:
                return unavailable
            row = next(csv.reader(result.stdout.splitlines(), skipinitialspace=True))
        except (OSError, UnicodeError, subprocess.TimeoutExpired, csv.Error, StopIteration):
            return unavailable
        if len(row) != len(GPU_FIELDS):
            return unavailable
        values = {}
        for key, field in zip(GPU_FIELDS, row):
            value = field.strip()
            if key in ("name", "driver"):
                values[key] = value if value not in ("", "N/A", "[N/A]") else None
            else:
                values[key] = _number(value, integer=key != "power",
                                      maximum=100 if key == "utilization" else None)
        values["available"] = any(v is not None for v in values.values())
        return values

    def get_nvidia_stats(self):
        now = time.monotonic()
        if not self._gpu_cache or now - self._gpu_cache[0] >= 5:
            self._gpu_cache = now, self._query_gpu()
        return self._gpu_cache[1].copy()

    def _battery(self):
        return next((p for p in sorted(self.power.glob("*"))
                     if (p.name.startswith("BAT") or _read(p / "type") == "Battery")
                     and _read(p / "scope") != "Device" and _read(p / "present") != "0"), None)

    def get_power_source(self):
        # USB-C source and peripheral power supplies can report unrelated online states.
        mains = [_read(p / "online") for p in self.power.glob("*")
                 if _read(p / "type") == "Mains"]
        if "1" in mains:
            return "ac"
        battery = self._battery()
        status = _read(battery / "status") if battery else None
        if status == "Charging":
            return "ac"
        if status == "Discharging" or (battery and "0" in mains):
            return "battery"
        return None

    def get_battery_stats(self):
        bat = self._battery()
        now = time.monotonic()
        if self._battery_cache:
            stamp, device, values = self._battery_cache
            if device == bat and now - stamp < 30 and (not bat or _read(bat / "status") == values["status"]):
                return values.copy()
        values = {"present": bat is not None, "capacity": None, "status": None,
                  "health_pct": None, "cycle_count": None}
        if bat:
            values.update(capacity=_integer(bat / "capacity", 100), status=_read(bat / "status"),
                          cycle_count=_integer(bat / "cycle_count"))
            for key in ("energy", "charge"):
                full = _integer(bat / f"{key}_full")
                design = _integer(bat / f"{key}_full_design")
                if full and design:
                    values["health_pct"] = min(100, round(100 * full / design))
                    break
        self._battery_cache = now, bat, values
        return values.copy()

    def _cpu_temperature(self):
        for device in (self.sys / "class/hwmon").glob("hwmon*"):
            if _read(device / "name") in ("coretemp", "k10temp", "zenpower"):
                value = _integer(device / "temp1_input")
                if value is not None:
                    return value
        return None

    def _cpu_celsius(self, device):
        cpu_temp = _integer(device / "temp1_input") if device else None
        if cpu_temp is None:
            cpu_temp = self._cpu_temperature()
        return round(cpu_temp / 1000, 1) if cpu_temp is not None else None

    def get_all_metrics(self, control_state=None):
        """Reuse the service's control readings, or sample locally when offline."""
        state = control_state or self.get_control_state()
        device = self._acer()
        gpu_temp = _integer(device / "temp3_input") if device else None
        mem_pct, mem_used, mem_total = self.get_mem_utilization()
        gpu = self.get_nvidia_stats()
        return {
            **state,
            "model": self.model,
            "cpu_fan_rpm": _integer(device / "fan1_input") if device else None,
            "gpu_fan_rpm": _integer(device / "fan2_input") if device else None,
            "cpu_temp": state["cpu_temp"] if "cpu_temp" in state else self._cpu_celsius(device),
            "gpu_temp": round(gpu_temp / 1000, 1) if gpu_temp is not None else gpu["temp"],
            "cpu_util": self.get_cpu_utilization(),
            "cpu_freq_ghz": self.get_cpu_frequency_ghz(),
            "cpu_model": self.cpu_model,
            "cpu_governor": _read(self.sys / "devices/system/cpu/cpu0/cpufreq/scaling_governor"),
            "mem_util": mem_pct, "mem_used_mb": mem_used, "mem_total_mb": mem_total,
            "nvidia": gpu, "battery": self.get_battery_stats(),
            "power_source": state["power_source"] if "power_source" in state else self.get_power_source(),
            "daemon_active": bool(control_state) if control_state is not None else None,
        }
