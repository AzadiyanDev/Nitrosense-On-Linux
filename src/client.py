"""Small synchronous D-Bus client. GUI callers use a worker thread."""
import json

BUS_NAME = INTERFACE = "org.nitrosense.Control"
OBJECT_PATH = "/org/nitrosense/Control"


def _call(method, payload=None):
    # Keep telemetry and offline CLI commands usable without PyGObject.
    from gi.repository import Gio, GLib

    writing = payload is not None
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    response = bus.call_sync(
        BUS_NAME, OBJECT_PATH, INTERFACE, method,
        GLib.Variant("(s)", (json.dumps(payload, allow_nan=False),)) if writing else None,
        GLib.VariantType.new("(s)"),
        Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION if writing else Gio.DBusCallFlags.NONE,
        125_000 if writing else 2_000, None,
    )
    result = json.loads(response.unpack()[0])
    if not isinstance(result, dict):
        raise ValueError("Invalid service response")
    return result


def get_state():
    try:
        return _call("GetState")
    except Exception:
        return {}


def apply(request):
    if not isinstance(request, dict):
        return False, "Invalid control request."
    try:
        result = _call("Apply", request)
        return result["ok"] is True, str(result["message"])
    except Exception as exc:
        return False, f"NitroSense service unavailable. Check nitrosensed.service. ({exc})"
