#!/usr/bin/env python3
"""AimLinux receiver: point your phone at the screen and the cursor follows.

Linux port of AimMac's receiver (https://github.com/Coolerwave/AimMac).
Speaks the same Bluetooth LE protocol (see PROTOCOL.md) as a BlueZ GATT
server, and drives a virtual absolute mouse through /dev/uinput.

No third-party Python packages: only PyGObject (Gio) from the system.
"""
import argparse
import ctypes
import json
import math
import os
import signal
import struct
import subprocess
import sys
import threading
import time
import fcntl
import uuid as uuidlib

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

SERVICE = "7e1a0001-3c2b-4f7d-9b61-2a9e5d0c4f10"
INPUT = "7e1a0002-3c2b-4f7d-9b61-2a9e5d0c4f10"
STATUS = "7e1a0003-3c2b-4f7d-9b61-2a9e5d0c4f10"

HELLO, AIM, PRESS, RELEASE, RIGHT, SCROLL, CENTER, PAUSE, INFO, MOVE = range(1, 11)
WAITING, APPROVED, DENIED = 0, 1, 2

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "aimlinux")
TRUST_FILE = os.path.join(CONFIG_DIR, "trusted.json")


# --------------------------------------------------------------------------
# uinput
# --------------------------------------------------------------------------
EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
BTN_LEFT, BTN_RIGHT = 0x110, 0x111
REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES = 6, 8, 0x0B, 0x0C
ABS_X, ABS_Y = 0, 1
ABS_MAX = 32767

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_SET_ABSBIT = 0x40045567
UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502


def _open_uinput():
    try:
        return os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    except PermissionError:
        sys.exit("Cannot open /dev/uinput. Add yourself to the 'input' group "
                 "(or run: sudo setfacl -m u:$USER:rw /dev/uinput).")


def _create(fd, name, evbits, keys=(), rels=(), abss=()):
    for ev in evbits:
        fcntl.ioctl(fd, UI_SET_EVBIT, ev)
    for k in keys:
        fcntl.ioctl(fd, UI_SET_KEYBIT, k)
    for r in rels:
        fcntl.ioctl(fd, UI_SET_RELBIT, r)
    for ax in abss:
        fcntl.ioctl(fd, UI_SET_ABSBIT, ax)
        fcntl.ioctl(fd, UI_ABS_SETUP, struct.pack("<H2x6i", ax, 0, 0, ABS_MAX, 0, 0, 0))
    fcntl.ioctl(fd, UI_DEV_SETUP, struct.pack("<4H80sI", 0x06, 0x1209, 0xA1A1, 1, name.encode().ljust(80, b"\0"), 0))
    fcntl.ioctl(fd, UI_DEV_CREATE)


def _write(fd, events):
    # struct input_event: native layout (24 bytes on 64-bit). The kernel stamps the time itself.
    buf = b"".join(struct.pack("llHHi", 0, 0, t, c, v) for t, c, v in events + [(EV_SYN, 0, 0)])
    try:
        os.write(fd, buf)
    except BlockingIOError:
        pass


class UInput:
    """One virtual absolute mouse: ABS_X/ABS_Y span the whole desktop, plus buttons and wheel.

    Absolute axes + BTN_LEFT is how VM tablets look, so udev/libinput treat it as a mouse and the
    compositor sends real motion to clients (hover, drag). Hyprland maps it onto all monitors.
    """

    def __init__(self):
        self.fd = _open_uinput()
        _create(self.fd, "AimLinux pointer", (EV_KEY, EV_REL, EV_ABS), keys=(BTN_LEFT, BTN_RIGHT),
                rels=(REL_WHEEL, REL_HWHEEL, REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES), abss=(ABS_X, ABS_Y))
        time.sleep(0.3)  # let the compositor notice the new device
        self._wheel_acc = [0.0, 0.0]
        self._last = None

    def move(self, nx, ny):
        """nx, ny in 0..1 across the whole desktop. Only writes when the position changes."""
        p = (round(min(max(nx, 0.0), 1.0) * ABS_MAX), round(min(max(ny, 0.0), 1.0) * ABS_MAX))
        if p != self._last:
            self._last = p
            _write(self.fd, [(EV_ABS, ABS_X, p[0]), (EV_ABS, ABS_Y, p[1])])

    def button(self, code, down):
        _write(self.fd, [(EV_KEY, code, 1 if down else 0)])

    def scroll(self, dx_px, dy_px):
        """Pixels, natural direction (content follows the finger): dy > 0 scrolls up."""
        ev = []
        for axis, hi, lo, px in ((1, REL_WHEEL_HI_RES, REL_WHEEL, dy_px), (0, REL_HWHEEL_HI_RES, REL_HWHEEL, -dx_px)):
            if px == 0:
                continue
            ev.append((EV_REL, hi, int(round(px * 3))))  # 120 units per 40 px notch
            self._wheel_acc[axis] += px / 40.0
            whole = int(self._wheel_acc[axis])
            if whole:
                self._wheel_acc[axis] -= whole
                ev.append((EV_REL, lo, whole))
        if ev:
            _write(self.fd, ev)

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


# --------------------------------------------------------------------------
# screen geometry
# --------------------------------------------------------------------------
class Screen:
    """Monitor layout in logical pixels. Hyprland is queried; otherwise one --size screen."""

    def __init__(self, monitor=None, size=None):
        self.monitors = []  # (name, x, y, w, h, focused)
        if size:
            w, h = size
            self.monitors = [("manual", 0, 0, w, h, True)]
        else:
            try:
                out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=3)
                for m in json.loads(out.stdout):
                    s = m.get("scale", 1) or 1
                    w, h = m["width"] / s, m["height"] / s
                    if m.get("transform", 0) % 2:
                        w, h = h, w
                    self.monitors.append((m["name"], m["x"], m["y"], w, h, bool(m.get("focused"))))
            except Exception:
                pass
        if not self.monitors:
            sys.exit("Could not detect monitors (only Hyprland is auto-detected). Pass --size WxH.")
        self.x0 = min(m[1] for m in self.monitors)
        self.y0 = min(m[2] for m in self.monitors)
        self.x1 = max(m[1] + m[3] for m in self.monitors)
        self.y1 = max(m[2] + m[4] for m in self.monitors)
        pick = [m for m in self.monitors if m[0] == monitor] or [m for m in self.monitors if m[5]] or self.monitors
        self.main = pick[0]

    def clamp(self, x, y):
        for _, mx, my, mw, mh, _ in self.monitors:
            if mx <= x < mx + mw and my <= y < my + mh:
                return x, y
        best, bd = (x, y), 1e18
        for _, mx, my, mw, mh, _ in self.monitors:
            qx, qy = min(max(x, mx), mx + mw - 1), min(max(y, my), my + mh - 1)
            d = math.hypot(qx - x, qy - y)
            if d < bd:
                best, bd = (qx, qy), d
        return best

    def to_norm(self, x, y):
        return (x - self.x0) / (self.x1 - self.x0), (y - self.y0) / (self.y1 - self.y0)

    def cursor_now(self):
        try:
            out = subprocess.run(["hyprctl", "cursorpos"], capture_output=True, text=True, timeout=1).stdout
            a, b = out.strip().split(",")
            return float(a), float(b)
        except Exception:
            _, mx, my, mw, mh, _ = self.main
            return mx + mw / 2, my + mh / 2


# --------------------------------------------------------------------------
# filter + engine
# --------------------------------------------------------------------------
class OneEuro:
    """1-euro filter: steady when the hand is still, quick when it moves."""

    def __init__(self, min_cutoff, beta):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, 1.0
        self.reset()

    def reset(self):
        self.xp = None
        self.dxp = 0.0
        self.tp = 0.0

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        if self.xp is None:
            self.xp, self.tp = x, t
            return x
        dt = min(max(t - self.tp, 0.001), 0.1)
        self.tp = t
        dx = (x - self.xp) / dt
        ad = self._alpha(self.d_cutoff, dt)
        self.dxp = ad * dx + (1 - ad) * self.dxp
        a = self._alpha(self.min_cutoff + self.beta * abs(self.dxp), dt)
        self.xp = a * x + (1 - a) * self.xp
        return self.xp


class Engine:
    """Owns the cursor. A thread eases it to the target 240 times a second."""

    def __init__(self, ui, screen, range_deg):
        self.ui, self.screen, self.range_deg = ui, screen, range_deg
        self.lock = threading.Lock()
        self.target = None
        self.current = None
        self.history = []
        self.frozen = self.pressed = self.dragging = False
        self.press_point = None
        self.press_id = 0
        self.enabled = True
        self.last_sent = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            self._tick()
            time.sleep(1 / 240)

    def _tick(self):
        with self.lock:
            if not self.enabled or self.frozen or self.target is None:
                return
            tx, ty = self.target
            cx, cy = self.current or (tx, ty)
            dx, dy = tx - cx, ty - cy
            if abs(dx) < 0.05 and abs(dy) < 0.05 and self.current is not None:
                return
            cx, cy = cx + dx * 0.42, cy + dy * 0.42
            self.current = (cx, cy)
        self._post(cx, cy)

    def _post(self, x, y):
        try:
            self.ui.move(*self.screen.to_norm(x, y))
        except OSError:
            pass

    def set_enabled(self, on):
        with self.lock:
            self.enabled = on
            self.target = self.current = None
            self.history.clear()
        if not on:
            self._cancel_press()

    def project(self, x_deg, y_deg):
        """Laser-pointer projection onto the main monitor; other monitors are reached by turning further."""
        _, mx, my, mw, mh, _ = self.screen.main
        r = math.radians(min(max(self.range_deg, 5), 80))
        d = mw / 2 / math.tan(r)
        ax = math.radians(min(max(x_deg, -80), 80))
        ay = math.radians(min(max(y_deg, -80), 80))
        return self.screen.clamp(mx + mw / 2 + d * math.tan(ax), my + mh / 2 + d * math.tan(ay))

    def feed(self, t, point):
        with self.lock:
            self.target = point
            self.history.append((t, point))
            self.history = [h for h in self.history[-400:] if t - h[0] <= 1.0]

    def _point_at(self, t):
        if t is not None:
            for ht, hp in reversed(self.history):
                if ht <= t:
                    return hp
        return self.current or self.target or self.screen.cursor_now()

    def press(self, t):
        with self.lock:
            self.pressed = self.frozen = True
            self.press_point = self._point_at(t)
            self.press_id += 1
            pid = self.press_id
        threading.Timer(0.33, self._begin_drag, (pid,)).start()

    def _begin_drag(self, pid):
        with self.lock:
            if not self.pressed or self.press_id != pid or self.press_point is None:
                return
            self.dragging, self.frozen = True, False
            self.current = self.press_point
            p = self.press_point
        self._post(*p)
        self.ui.button(BTN_LEFT, True)

    def release(self, t):
        with self.lock:
            if not self.pressed:
                return
            self.pressed = False
            self.press_id += 1
            was_drag, self.dragging = self.dragging, False
            p = (self.current if was_drag else self.press_point) or self.press_point or self.screen.cursor_now()
        if was_drag:
            self.ui.button(BTN_LEFT, False)
            return
        self._post(*p)
        self.ui.button(BTN_LEFT, True)
        self.ui.button(BTN_LEFT, False)

        def unfreeze():
            with self.lock:
                if not self.pressed:
                    self.frozen = False
                    self.current = p
        threading.Timer(0.12, unfreeze).start()

    def _cancel_press(self):
        with self.lock:
            was_drag = self.dragging
            self.pressed = self.dragging = self.frozen = False
            self.press_id += 1
        if was_drag:
            self.ui.button(BTN_LEFT, False)

    def right_click(self, t):
        with self.lock:
            p = self._point_at(t)
        self._post(*p)
        self.ui.button(BTN_RIGHT, True)
        self.ui.button(BTN_RIGHT, False)

    def nudge(self, dx, dy):
        with self.lock:
            if not self.enabled:
                return
            bx, by = self.current or self.screen.cursor_now()
            p = self.screen.clamp(bx + dx, by + dy)
            self.history.clear()
            self.target = self.current = p
            skip = self.frozen
        if not skip:
            self._post(*p)


# --------------------------------------------------------------------------
# trust store
# --------------------------------------------------------------------------
def load_trusted():
    try:
        with open(TRUST_FILE) as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_trusted(s):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(TRUST_FILE, "w") as f:
        json.dump(sorted(s), f)


# --------------------------------------------------------------------------
# BlueZ GATT server
# --------------------------------------------------------------------------
BLUEZ = "org.bluez"
APP = "/org/aimlinux"
SVC = APP + "/service0"
CH_IN = SVC + "/char0"
CH_ST = SVC + "/char1"
ADV = APP + "/adv0"

XML = {
    "om": '<node><interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects">'
          '<arg type="a{oa{sa{sv}}}" direction="out"/></method></interface></node>',
    "svc": '<node><interface name="org.bluez.GattService1"><property name="UUID" type="s" access="read"/>'
           '<property name="Primary" type="b" access="read"/></interface></node>',
    "chr": '<node><interface name="org.bluez.GattCharacteristic1">'
           '<method name="ReadValue"><arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>'
           '<method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method>'
           '<method name="StartNotify"/><method name="StopNotify"/>'
           '<property name="UUID" type="s" access="read"/><property name="Service" type="o" access="read"/>'
           '<property name="Flags" type="as" access="read"/><property name="Notifying" type="b" access="read"/>'
           '</interface></node>',
    "adv": '<node><interface name="org.bluez.LEAdvertisement1"><method name="Release"/>'
           '<property name="Type" type="s" access="read"/><property name="ServiceUUIDs" type="as" access="read"/>'
           '</interface></node>',
}


def v(sig, val):
    return GLib.Variant(sig, val)


class Peer:
    def __init__(self, path):
        self.path = path
        self.device_id = None
        self.kind = 0
        self.name = "Unknown device"
        self.model = ""
        self.battery = None
        self.state = WAITING
        self.paused = False
        self.last_seen = time.time()
        # aim calibration
        self.az0 = self.el0 = None
        self.last_az = self.last_el = 0.0
        self.fx = self.fy = None


class Server:
    def __init__(self, args):
        self.args = args
        self.mac_name = (os.uname().nodename or "Linux")[:24]
        self.paused = False
        self.peers = {}
        self.trusted = load_trusted()
        self.asking = set()
        self.last_peer = None
        self.screen = Screen(args.monitor, args.size)
        self.ui = UInput()
        self.engine = Engine(self.ui, self.screen, args.range)
        self.smooth = {"low": (2.5, 0.03), "medium": (1.2, 0.02), "high": (0.6, 0.01)}[args.smooth]
        self.conn = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.loop = GLib.MainLoop()
        self.exit_code = 0
        self.adapter = None
        self.registered = False
        self.notifiers = set()

    def fail(self, msg):
        """Fatal error inside a GLib callback: report it and leave the main loop with status 1."""
        print(msg, file=sys.stderr, flush=True)
        self.exit_code = 1
        self.loop.quit()

    # ---- D-Bus plumbing ---------------------------------------------------
    def reg(self, path, xml, on_call=None, props=None):
        info = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]

        def on_get(conn, sender, p, iface, name):
            return props[name]() if props and name in props else None

        self.conn.register_object(path, info, on_call or (lambda *a: None), on_get, None)

    def managed(self):
        svc = {"org.bluez.GattService1": {"UUID": v("s", SERVICE), "Primary": v("b", True)}}
        ci = {"org.bluez.GattCharacteristic1": {"UUID": v("s", INPUT), "Service": v("o", SVC),
                                                "Flags": v("as", ["write-without-response"])}}
        cs = {"org.bluez.GattCharacteristic1": {"UUID": v("s", STATUS), "Service": v("o", SVC),
                                                "Flags": v("as", ["read", "notify"])}}
        return {SVC: svc, CH_IN: ci, CH_ST: cs}

    def setup(self):
        def om_call(conn, sender, path, iface, method, params, inv):
            inv.return_value(GLib.Variant("(a{oa{sa{sv}}})", (self.managed(),)))

        self.reg(APP, XML["om"], om_call)
        self.reg(SVC, XML["svc"], props={"UUID": lambda: v("s", SERVICE), "Primary": lambda: v("b", True)})
        self.reg(CH_IN, XML["chr"], self.char_call, {
            "UUID": lambda: v("s", INPUT), "Service": lambda: v("o", SVC),
            "Flags": lambda: v("as", ["write-without-response"]), "Notifying": lambda: v("b", False)})
        self.reg(CH_ST, XML["chr"], self.char_call, {
            "UUID": lambda: v("s", STATUS), "Service": lambda: v("o", SVC),
            "Flags": lambda: v("as", ["read", "notify"]), "Notifying": lambda: v("b", True)})
        self.reg(ADV, XML["adv"], lambda *a: a[-1].return_value(None), {
            "Type": lambda: v("s", "peripheral"), "ServiceUUIDs": lambda: v("as", [SERVICE])})

        adapter = self.find_adapter()
        self.adapter = adapter
        # A phone that walks away or closes the app drops its BlueZ connection; say so,
        # so a front end (the shell plugin) can go back to "waiting".
        self.conn.signal_subscribe(BLUEZ, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                   "org.bluez.Device1", Gio.DBusSignalFlags.NONE, self.on_device_props)

        def register_adv(conn, res):
            try:
                conn.call_finish(res)
            except GLib.Error as e:
                self.fail(f"Could not register application: {e.message}")
                return
            self.registered = True
            self.call_async(adapter, "org.bluez.LEAdvertisingManager1", "RegisterAdvertisement",
                            GLib.Variant("(oa{sv})", (ADV, {})), self.on_ready)

        self.call_async(adapter, "org.bluez.GattManager1", "RegisterApplication",
                        GLib.Variant("(oa{sv})", (APP, {})), register_adv)

    def on_ready(self, conn, res):
        try:
            conn.call_finish(res)
        except GLib.Error as e:
            self.fail(f"Could not start advertising: {e.message}")
            return
        print(f"AimLinux ready as '{self.mac_name}'. Main screen: {self.screen.main[0]}. "
              f"Open the Android app and tap your computer.", flush=True)

    def on_device_props(self, conn, sender, path, iface, signal_name, params):
        _, changed, _ = params.unpack()
        if changed.get("Connected", True):
            return
        peer = self.peers.pop(path, None)
        if peer is None:
            return
        if self.last_peer is peer:
            self.last_peer = None
        self.engine._cancel_press()
        if peer.state == APPROVED:
            print(f"Disconnected: {peer.name}", flush=True)

    def call_async(self, path, iface, method, params, cb):
        # Must be async: BlueZ calls back into our objects while handling the request.
        self.conn.call(BLUEZ, path, iface, method, params, None, Gio.DBusCallFlags.NONE, 10000, None, cb)

    def call(self, path, iface, method, params):
        return self.conn.call_sync(BLUEZ, path, iface, method, params, None, Gio.DBusCallFlags.NONE, 5000, None)

    def find_adapter(self):
        res = self.conn.call_sync(BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None,
                                  None, Gio.DBusCallFlags.NONE, 5000, None)
        for path, ifaces in res.unpack()[0].items():
            if "org.bluez.GattManager1" in ifaces and "org.bluez.LEAdvertisingManager1" in ifaces:
                if not ifaces.get("org.bluez.Adapter1", {}).get("Powered", True):
                    sys.exit("Bluetooth adapter is off. Run: bluetoothctl power on")
                return path
        sys.exit("No Bluetooth adapter with LE peripheral support found.")

    # ---- characteristic handlers -----------------------------------------
    def char_call(self, conn, sender, path, iface, method, params, inv):
        if method == "ReadValue":
            opts = params.unpack()[0]
            inv.return_value(GLib.Variant("(ay)", (self.status_bytes(opts.get("device")),)))
        elif method == "WriteValue":
            data, opts = params.unpack()
            inv.return_value(None)
            if path == CH_IN:
                try:
                    self.handle(opts.get("device", "?"), bytes(data))
                except Exception as e:  # never let a bad packet kill the server
                    print("packet error:", e, file=sys.stderr)
        else:
            inv.return_value(None)

    def status_bytes(self, dev):
        p = self.peers.get(dev) or self.last_peer
        state = p.state if p else WAITING
        return bytes([state, 1 if self.paused else 0]) + self.mac_name.encode()

    def push_status(self, peer=None):
        self.last_peer = peer or self.last_peer
        data = self.status_bytes(self.last_peer.path if self.last_peer else None)
        self.conn.emit_signal(None, CH_ST, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", ("org.bluez.GattCharacteristic1",
                                                          {"Value": v("ay", data)}, [])))

    # ---- packets ----------------------------------------------------------
    def handle(self, dev, data):
        if not data:
            return
        peer = self.peers.setdefault(dev, Peer(dev))
        peer.last_seen = time.time()
        kind, body = data[0], data[1:]

        if kind == HELLO and len(body) >= 17:
            peer.device_id = str(uuidlib.UUID(bytes=body[:16]))
            peer.kind = body[16]
            name = _clean(body[17:].decode("utf-8", "replace"))
            if name:
                peer.name = name
            self.last_peer = peer
            if peer.device_id in self.trusted:
                peer.state = APPROVED
                print(f"Connected: {peer.name}", flush=True)
            else:
                self.ask_trust(peer)
            self.push_status(peer)
            return
        if kind == INFO and body:
            peer.battery = None if body[0] == 255 else body[0]
            peer.model = body[1:].decode("utf-8", "replace") or peer.model
            return
        if peer.state != APPROVED or self.paused:
            return

        try:
            if kind == AIM:
                t, az, el = struct.unpack("<dff", body[:16])
                self.on_aim(peer, t, az, el)
            elif kind == PRESS:
                self.engine.press(struct.unpack("<d", body[:8])[0])
            elif kind == RELEASE:
                self.engine.release(struct.unpack("<d", body[:8])[0])
            elif kind == RIGHT:
                self.engine.right_click(struct.unpack("<d", body[:8])[0])
            elif kind == SCROLL:
                self.ui.scroll(*struct.unpack("<ff", body[:8]))
            elif kind == MOVE:
                self.engine.nudge(*struct.unpack("<ff", body[:8]))
            elif kind == CENTER:
                self.center(peer)
            elif kind == PAUSE:
                peer.paused = bool(body and body[0])
        except struct.error:
            pass

    def on_aim(self, peer, t, az, el):
        if peer.paused:
            return
        if peer.fx is None:
            peer.fx, peer.fy = OneEuro(*self.smooth), OneEuro(*self.smooth)
        peer.last_az, peer.last_el = az, el
        if peer.az0 is None:
            peer.az0, peer.el0 = az, el
        d_az = (az - peer.az0 + 180) % 360 - 180
        # az grows turning left, el grows tilting up; screen x grows right, y grows down
        dx, dy = -d_az, -(el - peer.el0)
        if self.args.invert_x:
            dx = -dx
        if self.args.invert_y:
            dy = -dy
        self.engine.feed(t, self.engine.project(peer.fx(dx, t), peer.fy(dy, t)))

    def center(self, peer):
        peer.az0, peer.el0 = peer.last_az, peer.last_el
        if peer.fx:
            peer.fx.reset()
            peer.fy.reset()

    # ---- trust ------------------------------------------------------------
    def ask_trust(self, peer):
        if peer.path in self.asking:
            return
        if self.args.approve_all:
            self.decide(peer, True)
            return
        self.asking.add(peer.path)
        peer.state = WAITING
        if self.args.notify_approve and _which("notify-send"):
            def ask_notify():
                ok = False
                proc = None
                try:
                    proc = subprocess.Popen(["notify-send", "-a", "AimLinux", "-u", "critical", "-w", "-t", "30000",
                                             "-A", "allow=Allow", "-A", "deny=Deny",
                                             "Allow phone to control the cursor?", peer.name],
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                    self.notifiers.add(proc)
                    out, _ = proc.communicate(timeout=40)
                    ok = out.strip() == "allow"
                except Exception:
                    if proc:
                        proc.kill()
                finally:
                    self.notifiers.discard(proc)
                GLib.idle_add(self.decide, peer, ok)
            print(f"Approval needed: {peer.name}", flush=True)
            threading.Thread(target=ask_notify, daemon=True).start()
            return
        if _which("notify-send"):
            subprocess.Popen(["notify-send", "-a", "AimLinux", "New device wants to control the cursor",
                              f"{peer.name} — answer in the AimLinux terminal"],
                             stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

        def prompt():
            try:
                ans = input(f"\nAllow '{peer.name}' to control this computer? [y/N] ").strip().lower()
            except EOFError:
                ans = "n"
            GLib.idle_add(self.decide, peer, ans in ("y", "yes"))
        threading.Thread(target=prompt, daemon=True).start()

    def decide(self, peer, ok):
        self.asking.discard(peer.path)
        if self.peers.get(peer.path) is not peer:
            return False  # the phone disconnected while we were asking
        if ok and peer.device_id:
            self.trusted.add(peer.device_id)
            save_trusted(self.trusted)
        peer.state = APPROVED if ok else DENIED
        print(f"{'Allowed' if ok else 'Denied'}: {peer.name}", flush=True)
        self.push_status(peer)
        return False

    def run(self):
        # SIGINT may arrive ignored (Quickshell and other launchers inherit SIG_IGN), so handle
        # INT/TERM/HUP explicitly and leave the loop cleanly; a parent stop must always work.
        try:
            gi.require_version("GLibUnix", "2.0")
            from gi.repository import GLibUnix
            add_signal = GLibUnix.signal_add
        except (ImportError, ValueError):
            add_signal = GLib.unix_signal_add
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            add_signal(GLib.PRIORITY_HIGH, sig, self._on_signal)
        try:
            self.setup()
            self.loop.run()
        except KeyboardInterrupt:
            pass
        finally:
            for proc in list(self.notifiers):
                try:
                    proc.kill()
                except Exception:
                    pass
            if self.adapter:
                for iface, method, path in (("org.bluez.LEAdvertisingManager1", "UnregisterAdvertisement", ADV),
                                            ("org.bluez.GattManager1", "UnregisterApplication", APP)):
                    try:
                        self.call(self.adapter, iface, method, GLib.Variant("(o)", (path,)))
                    except Exception:
                        pass
            self.ui.close()
            print("AimLinux stopped.", flush=True)
        return self.exit_code

    def _on_signal(self):
        self.loop.quit()
        return GLib.SOURCE_REMOVE


def _clean(text, limit=64):
    """Device names come from the phone: keep them on one printable line (front ends parse our stdout)."""
    return "".join(c if c.isprintable() else " " for c in text).strip()[:limit]


def _die_with_parent():
    """Exit when the launching process dies (e.g. the shell restarts), so no receiver is orphaned."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        PR_SET_PDEATHSIG = 1
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
        if os.getppid() == 1:  # parent already gone before prctl took effect
            sys.exit(1)
    except (OSError, AttributeError):
        pass


def _single_instance():
    """Hold a lock for the life of the process: two receivers would fight over BlueZ and uinput."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/aimlinux-{os.getuid()}"
    os.makedirs(runtime, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(runtime, "aimlinux.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        other = os.pread(fd, 32, 0).decode(errors="replace").strip() or "?"
        sys.exit(f"AimLinux is already running (pid {other}).")
    os.ftruncate(fd, 0)
    os.pwrite(fd, str(os.getpid()).encode(), 0)
    return fd  # keep open: the lock lives as long as the descriptor


def _which(cmd):
    from shutil import which
    return which(cmd)


def main():
    ap = argparse.ArgumentParser(description="Use your phone as a laser pointer for this Linux desktop.")
    ap.add_argument("--range", type=float, default=28, help="degrees to turn to reach the screen edge: 18 fast, 28 normal, 40 precise")
    ap.add_argument("--smooth", choices=["low", "medium", "high"], default="medium")
    ap.add_argument("--monitor", help="monitor name to aim at (default: focused one)")
    ap.add_argument("--size", type=lambda s: tuple(int(x) for x in s.lower().split("x")), help="WxH when not on Hyprland")
    ap.add_argument("--invert-x", action="store_true")
    ap.add_argument("--invert-y", action="store_true")
    ap.add_argument("--approve-all", action="store_true", help="skip the approval prompt (insecure)")
    ap.add_argument("--notify-approve", action="store_true", help="approve new devices via a desktop notification (for the shell plugin)")
    ap.add_argument("--forget", action="store_true", help="forget all approved devices and exit")
    args = ap.parse_args()
    if args.forget:
        save_trusted(set())
        print("Forgot all devices.")
        return
    _die_with_parent()
    _lock = _single_instance()  # noqa: F841 (held until exit)
    sys.exit(Server(args).run())


if __name__ == "__main__":
    main()
