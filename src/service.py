"""Single writer for NitroSense. All backend calls run on the GLib main context."""
import json
import logging

from gi.repository import Gio, GLib

from backend import NitroBackend, valid_request
from client import BUS_NAME, INTERFACE, OBJECT_PATH

ACTION = "org.nitrosense.control.apply"
INTROSPECTION = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="GetState"><arg name="state" type="s" direction="out"/></method>
    <method name="Apply">
      <arg name="request" type="s" direction="in"/>
      <arg name="result" type="s" direction="out"/>
    </method>
    <signal name="Changed"/>
  </interface>
</node>
"""


def parse_request(payload):
    """Reject malformed requests before showing an authentication dialog."""
    if len(payload) > 1024:
        raise ValueError
    req = json.loads(payload)
    if not valid_request(req):
        raise ValueError
    return req


class ControlService:
    def __init__(self, backend, bus):
        self.backend = backend
        self.bus = bus
        self.power_source = None
        self.power_timer = None
        self.last_error = ""
        self.pending = set()

    def changed(self):
        self.bus.emit_signal(None, OBJECT_PATH, INTERFACE, "Changed", None)

    def perform(self, operation):
        try:
            ok, message = operation()
        except Exception:
            logging.exception("Control operation failed")
            ok, message = False, "Control operation failed. See the nitrosensed journal."
        self.last_error = "" if ok else message
        if not ok:
            logging.warning("%s", message)
        self.changed()
        return ok, message

    def current_rule(self):
        config = self.backend.load_config()
        enabled = config.get("ac_profile") or config.get("battery_profile")
        if enabled and self.power_timer is None:
            self.power_timer = GLib.timeout_add_seconds(5, self.poll_power)
        elif not enabled and self.power_timer is not None:
            GLib.source_remove(self.power_timer)
            self.power_timer = None
        self.power_source = self.backend.get_power_source()
        if self.power_source:
            return config.get(self.power_source + "_profile")
        return None

    def restore(self):
        target = self.current_rule()
        ok, message = self.backend.apply_saved_config(skip_profile=bool(target))
        if target:
            applied, detail = self.backend.set_platform_profile(target, save=False)
            if not applied:
                return False, detail if ok else f"{message} {detail}"
            if ok:
                return True, detail
        return ok, message

    def apply(self, request):
        if request.get("restore"):
            return self.restore()
        ok, message = self.backend.apply_request(request)
        if ok and "ac_profile" in request:
            target = self.current_rule()
            if target:
                applied, detail = self.backend.set_platform_profile(target, save=False)
                if not applied:
                    return False, f"Rules saved, but the current profile failed. {detail}"
        return ok, message

    def poll_power(self):
        # A manual override persists until the next real AC/battery transition.
        try:
            source = self.backend.get_power_source()
            if source and source != self.power_source:
                target = self.backend.load_config().get(source + "_profile")
                self.power_source = source
                if target:
                    self.perform(lambda: self.backend.set_platform_profile(target, save=False))
                else:
                    self.changed()
        except Exception:
            logging.exception("Power source check failed")
        return GLib.SOURCE_CONTINUE

    def on_sleep(self, _bus, _sender, _path, _interface, _member, parameters):
        if not parameters.unpack()[0]:
            self.perform(self.restore)

    @staticmethod
    def reply(invocation, **result):
        invocation.return_value(GLib.Variant("(s)", (json.dumps(result, allow_nan=False),)))

    def on_method(self, bus, sender, _path, _interface, method, parameters, invocation):
        if method == "GetState":
            try:
                state = self.backend.get_control_state()
                state.update(power_source=self.backend.get_power_source(), last_error=self.last_error)
                self.reply(invocation, **state)
            except Exception:
                logging.exception("Cannot read hardware state")
                invocation.return_dbus_error(INTERFACE + ".Unavailable", "Cannot read hardware state")
            return

        try:
            request = parse_request(parameters.unpack()[0])
        except (ValueError, RecursionError):
            self.reply(invocation, ok=False, message="Invalid control request.")
            return
        if sender in self.pending or len(self.pending) >= 8:
            self.reply(invocation, ok=False, message="Authorization pending. Try again.")
            return

        # Use the caller's unique bus name, never a PID or user ID supplied by the client.
        interactive = invocation.get_message().get_flags() & Gio.DBusMessageFlags.ALLOW_INTERACTIVE_AUTHORIZATION
        subject = ("system-bus-name", {"name": GLib.Variant("s", sender)})
        args = GLib.Variant("((sa{sv})sa{ss}us)", (subject, ACTION, {}, int(bool(interactive)), ""))
        self.pending.add(sender)

        def authorized(connection, result):
            self.pending.discard(sender)
            try:
                allowed, _, _ = connection.call_finish(result).unpack()[0]
            except GLib.Error as exc:
                logging.warning("PolicyKit authorization failed: %s", exc)
                self.reply(invocation, ok=False, message="Cannot authorize action. Check polkit.")
                return
            if not allowed:
                self.reply(invocation, ok=False, message="Authorization denied or cancelled.")
                return
            ok, message = self.perform(lambda: self.apply(request))
            self.reply(invocation, ok=ok, message=message)

        bus.call(
            "org.freedesktop.PolicyKit1", "/org/freedesktop/PolicyKit1/Authority",
            "org.freedesktop.PolicyKit1.Authority", "CheckAuthorization", args,
            GLib.VariantType.new("((bba{ss}))"), Gio.DBusCallFlags.NONE,
            115_000, None, authorized,
        )

    def register(self):
        info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION).interfaces[0]
        self.bus.register_object(OBJECT_PATH, info, self.on_method, None, None)
        self.bus.signal_subscribe(
            "org.freedesktop.login1", "org.freedesktop.login1.Manager", "PrepareForSleep",
            "/org/freedesktop/login1", None, Gio.DBusSignalFlags.NONE, self.on_sleep,
        )


def main():
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    service = ControlService(NitroBackend(), bus)
    service.register()
    loop = GLib.MainLoop()

    def acquired(_bus, _name):
        service.perform(service.restore)

    def lost(_bus, _name):
        logging.error("Lost the NitroSense system bus name")
        loop.quit()

    Gio.bus_own_name_on_connection(bus, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE, acquired, lost)
    loop.run()
    raise SystemExit(1)
