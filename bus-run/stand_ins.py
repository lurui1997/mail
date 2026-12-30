"""Stand-ins for the parts of a desktop the app talks to over D-Bus.

  watcher  a tray (org.kde.StatusNotifierWatcher with a host)
  server   a notification server (org.freedesktop.Notifications)
  enable on|off   what a screen reader does as it starts and ends
  tree     what a screen reader reads of the app, as JSON
  press NAME      a screen reader's press on the first node of that name

The first two stay, write one JSON line per event and take orders on their input.
"""
import json
import sys
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

ITEM, MENU = "org.kde.StatusNotifierItem", "com.canonical.dbusmenu"
WATCHER, NOTIFY = "org.kde.StatusNotifierWatcher", "org.freedesktop.Notifications"
PROPERTIES, NODE = "org.freedesktop.DBus.Properties", "org.a11y.atspi.Accessible"


def tell(event, **more):
    print(json.dumps({"at": time.time(), "event": event, **more}, default=str), flush=True)


def orders(do):
    def ready(source, condition):
        line = sys.stdin.readline()
        if not line:
            return False
        try:
            do(*line.rstrip("\n").split("\t"))
        except Exception as error:
            tell("failed", order=line.strip(), error=str(error))
        return True
    GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP, ready)


class Watcher(dbus.service.Object):
    def __init__(self, bus):
        self.name = dbus.service.BusName(WATCHER, bus, do_not_queue=True)
        super().__init__(self.name, "/StatusNotifierWatcher")
        self.bus, self.items = bus, []
        bus.add_signal_receiver(self.owner, "NameOwnerChanged", "org.freedesktop.DBus", "org.freedesktop.DBus")
        orders(self.order)

    @dbus.service.method(WATCHER, in_signature="s", sender_keyword="sender")
    def RegisterStatusNotifierItem(self, service, sender):
        self.items = [(sender, service)]
        tell("registered", service=service)
        GLib.timeout_add(300, self.read)

    @dbus.service.method(WATCHER, in_signature="s")
    def RegisterStatusNotifierHost(self, service):
        pass

    @dbus.service.method(PROPERTIES, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        return self.GetAll(interface)[name]

    @dbus.service.method(PROPERTIES, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return {"IsStatusNotifierHostRegistered": True, "ProtocolVersion": dbus.Int32(0),
                "RegisteredStatusNotifierItems": dbus.Array([s for _, s in self.items], signature="s")}

    def owner(self, name, old, new):
        if new == "" and any(name == sender for sender, _ in self.items):
            self.items = []
            tell("gone")

    def object(self, path):
        return self.bus.get_object(self.items[0][0], path, introspect=False)

    def layout(self):
        _, root = self.object("/MenuBar").GetLayout(0, -1, dbus.Array([], signature="s"), dbus_interface=MENU, timeout=5)
        return {str(child[1].get("label", "")): int(child[0]) for child in root[2]}

    def read(self):
        try:
            all_ = self.object("/StatusNotifierItem").GetAll(ITEM, dbus_interface=PROPERTIES, timeout=5)
            tell("item", title=all_["Title"], tooltip=all_["ToolTip"][2], menu_path=all_["Menu"],
                 icons=[[int(i[0]), int(i[1]), len(i[2])] for i in all_["IconPixmap"]], menu=list(self.layout()))
        except Exception as error:
            tell("failed", order="read", error=str(error))
        return False

    def order(self, what, given=""):
        if what == "read":
            self.read()
        elif what == "activate":
            self.object("/StatusNotifierItem").Activate(0, 0, dbus_interface=ITEM, timeout=5)
            tell("activated")
        elif what == "menu":
            number = self.layout()[given]
            self.object("/MenuBar").Event(number, "clicked", dbus.String("", variant_level=1), dbus.UInt32(0),
                                          dbus_interface=MENU, timeout=5)
            tell("chosen", label=given)


class Server(dbus.service.Object):
    def __init__(self, bus):
        self.name = dbus.service.BusName(NOTIFY, bus, do_not_queue=True)
        super().__init__(self.name, "/org/freedesktop/Notifications")
        self.last = 0
        orders(self.order)

    @dbus.service.method(NOTIFY, out_signature="as")
    def GetCapabilities(self):
        return ["body", "body-markup", "actions", "persistence", "sound"]

    @dbus.service.method(NOTIFY, out_signature="ssss")
    def GetServerInformation(self):
        return "Stand-in", "Test", "1", "1.2"

    @dbus.service.method(NOTIFY, in_signature="susssasa{sv}i", out_signature="u")
    def Notify(self, app, replaces, icon, summary, body, actions, hints, timeout):
        if replaces:
            number = int(replaces)
        else:
            self.last += 1
            number = self.last
        tell("notified", id=number, summary=summary, body=body, actions=list(actions), hints=sorted(map(str, hints)))
        return dbus.UInt32(number)

    @dbus.service.method(NOTIFY, in_signature="u")
    def CloseNotification(self, number):
        tell("closed", id=int(number))
        self.NotificationClosed(number, 3)

    @dbus.service.signal(NOTIFY, signature="us")
    def ActionInvoked(self, number, key):
        pass

    @dbus.service.signal(NOTIFY, signature="us")
    def ActivationToken(self, number, token):
        pass

    @dbus.service.signal(NOTIFY, signature="uu")
    def NotificationClosed(self, number, reason):
        pass

    def order(self, what, number):
        self.ActivationToken(int(number), "stand-in-token")
        self.ActionInvoked(int(number), "default")
        self.NotificationClosed(int(number), 2)
        tell("clicked", id=int(number))


def reading(bus):
    address = bus.get_object("org.a11y.Bus", "/org/a11y/bus", introspect=False).GetAddress(dbus_interface="org.a11y.Bus", timeout=10)
    return dbus.bus.BusConnection(address)


def nodes(a11y, most=500):
    """The app's own nodes, from its root down."""
    def of(name, path):
        return a11y.get_object(name, path, introspect=False)

    def get(node, what):
        return node.Get(NODE, what, dbus_interface=PROPERTIES, timeout=10)
    desktop = of("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")
    waiting = []
    for name, path in desktop.GetChildren(dbus_interface=NODE, timeout=10):
        try:
            waiting.append((str(name), str(path), 0, str(get(of(name, path), "Name"))))
        except dbus.DBusException:
            pass
    while waiting and most:
        name, path, depth, called = waiting.pop(0)
        most -= 1
        node = of(name, path)
        yield node, {"depth": depth, "name": called, "role": int(node.GetRole(dbus_interface=NODE, timeout=10))}
        for child, place in node.GetChildren(dbus_interface=NODE, timeout=10):
            waiting.append((str(child), str(place), depth + 1, str(get(of(child, place), "Name"))))


def main(what, given=""):
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    if what in ("watcher", "server"):
        kept = {"watcher": Watcher, "server": Server}[what](bus)
        tell("ready")
        GLib.MainLoop().run()
        return kept
    if what == "enable":
        status = bus.get_object("org.a11y.Bus", "/org/a11y/bus", introspect=False)
        for name in ("IsEnabled", "ScreenReaderEnabled"):
            status.Set("org.a11y.Status", name, dbus.Boolean(given == "on", variant_level=1), dbus_interface=PROPERTIES, timeout=10)
        print(json.dumps(bool(status.Get("org.a11y.Status", "IsEnabled", dbus_interface=PROPERTIES, timeout=10))))
    elif what == "tree":
        print(json.dumps([one for _, one in nodes(reading(bus))]))
    elif what == "press":
        for node, one in nodes(reading(bus)):
            if one["name"] == given:
                try:
                    done = node.DoAction(0, dbus_interface="org.a11y.atspi.Action", timeout=10)
                except dbus.DBusException:
                    continue  # A label of the same name.
                return print(json.dumps(bool(done)))
        print("null")


main(*sys.argv[1:])
