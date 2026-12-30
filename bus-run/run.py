"""Try the app against stand-ins on a bus of its own, and take that bus away.

    python3 run.py APP OUT ROUNDS

Writes OUT/round-N.json with what was seen, step by step. Nothing here decides what
is right: two builds are compared by what they do. It deletes the app's data and
opens a keyring, so it runs only on GitHub's machines.
"""
import datetime
import json
import os
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/photographs"))
import demo_mailbox as demo  # noqa: E402
import demo_server  # noqa: E402
from PIL import ImageChops, ImageGrab  # noqa: E402

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
    sys.exit("This would delete Flectar Mail's data on this computer. It runs only on GitHub's machines.")

APP, OUT, ROUNDS = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), int(sys.argv[3])
DATA = Path.home() / ".local/share/flectar-mail"
STORE = DATA / "flectar-mail.db"
WORK = Path("/tmp/bus-run")
ADDRESS = f"unix:path={WORK}/bus"
DISPLAY = ":97"
os.environ.update(DISPLAY=DISPLAY, DBUS_SESSION_BUS_ADDRESS=ADDRESS, GSETTINGS_BACKEND="memory", XDG_SESSION_TYPE="x11",
                  XDG_RUNTIME_DIR=str(WORK / "runtime"), XDG_CURRENT_DESKTOP="Stand-in")
for name in ("WAYLAND_DISPLAY", "AT_SPI_BUS_ADDRESS"):
    os.environ.pop(name, None)
BEGAN = time.monotonic()
kept, seen, notes = {}, {}, {}


def say(*words):
    print(f"{time.monotonic() - BEGAN:6.1f}", *words, flush=True)


def fact(name, value):
    seen[name] = value
    say(f"{name}:", json.dumps(value))


def idle(self, rest, by_uid):
    """IDLE that tells of new mail, which the photographs' server has no need of."""
    box, count = self.folder, len(self.folder)
    self.say("+ idling")
    while not select.select([self.connection], [], [], 0.3)[0]:
        if len(box) != count:
            count = len(box)
            self.say(f"* {count} EXISTS")
    self.rfile.readline()


demo_server.Session.do_idle = idle


def keep(name, *command, orders=False):
    log = open(WORK / f"{name}.log", "a")
    kept[name] = subprocess.Popen([str(c) for c in command], stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.PIPE if orders else subprocess.DEVNULL, text=True)
    return kept[name]


def end(name, how=signal.SIGKILL):
    program = kept.pop(name, None)
    if program and program.poll() is None:
        program.send_signal(how)
        program.wait(20)


def within(seconds, what):
    """How long it took until this was so, or None."""
    began = time.monotonic()
    while time.monotonic() - began < seconds:
        try:
            if found := what():
                notes["last"] = found
                return round(time.monotonic() - began, 1)
        except (sqlite3.Error, subprocess.SubprocessError, ValueError):
            pass
        time.sleep(0.25)
    return None


def events(name, since, event):
    file = WORK / f"{name}.log"
    lines = [json.loads(one) for one in file.read_text().splitlines() if one.startswith("{")] if file.exists() else []
    return [one for one in lines if one["at"] >= since and one["event"] == event]


def stand_in(name):
    since = time.time()
    keep(name, sys.executable, HERE / "stand_ins.py", name, orders=True)
    if within(15, lambda: events(name, since, "ready")) is None:
        sys.exit(f"the stand-in {name} didn't start: {(WORK / f'{name}.log').read_text()[-800:]}")


def order(name, *words):
    kept[name].stdin.write("\t".join(words) + "\n")
    kept[name].stdin.flush()


def helper(*words):
    done = subprocess.run([sys.executable, HERE / "stand_ins.py", *words], capture_output=True, text=True, timeout=90)
    if done.returncode:
        notes["helper"] = done.stderr.strip().splitlines()[-1:]
        return None
    return json.loads(done.stdout)


def bus_up():
    (WORK / "bus").unlink(missing_ok=True)
    keep("bus", "dbus-daemon", f"--config-file={WORK}/bus.conf", "--nofork", "--nopidfile")
    if within(10, (WORK / "bus").exists) is None:
        sys.exit("no bus")
    subprocess.run(["gnome-keyring-daemon", "--unlock", "--components=secrets"], input="demo", text=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
    stand_in("watcher")
    stand_in("server")


def bus_down():
    """The bus goes at once, and with it all that lives on it."""
    end("bus")
    for name in ("watcher", "server"):
        end(name)
    for name in ("at-spi-bus-launcher", "at-spi2-registryd", "gnome-keyring-daemon"):
        subprocess.run(["pkill", "-9", "-f", name])


def window():
    lines = subprocess.run(["wmctrl", "-lp"], capture_output=True, text=True, timeout=10).stdout.splitlines()
    return next((one.split()[0] for one in lines if one.split()[2] == str(kept["app"].pid)), None)


def close_window():
    subprocess.run(["wmctrl", "-i", "-c", window()], timeout=10)
    return within(10, lambda: window() is None)


def picture(name=None):
    shot = ImageGrab.grab(xdisplay=DISPLAY)
    if name:
        shot.save(OUT / f"{name}.png")
    return shot


def answers():
    """Whether the window still draws what the pointer does."""
    subprocess.run(["xdotool", "mousemove", "1", "1"], timeout=10)
    time.sleep(1.5)
    before, changed = picture(), 0
    for y in range(200, 700, 60):
        subprocess.run(["xdotool", "mousemove", "480", str(y)], timeout=10)
        time.sleep(0.4)
        changed += ImageChops.difference(before.convert("RGB"), picture().convert("RGB")).getbbox() is not None
    subprocess.run(["xdotool", "mousemove", "1", "1"], timeout=10)
    return changed > 3


def load():
    """What the app costs at rest."""
    def used():
        fields = Path(f"/proc/{kept['app'].pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    before = used()
    time.sleep(15)
    place = Path(f"/proc/{kept['app'].pid}")
    return {"cpu_percent": round((used() - before) / 15 * 100, 1), "threads": len(list((place / "task").iterdir())),
            "files": len(list((place / "fd").iterdir()))}


def mail(box, words):
    """One new unread message in the first account's Inbox."""
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Maya Chen <maya@example.com>", demo.ACCOUNTS["Flectar"], words
    message.set_content("Hello Alex,\n\nplease have a look.\n")
    box.put(demo.ACCOUNTS["Flectar"], "INBOX", message, datetime.datetime.now())
    date, raw, flags = box.folders[demo.ACCOUNTS["Flectar"]]["INBOX"][-1]
    folder = box.server.accounts[demo.ACCOUNTS["Flectar"]]["INBOX"]
    folder.append(demo_server.Message(len(folder) + 1, raw, date, flags))


def in_store(words, read=False):
    return demo.ask(STORE, f"SELECT 1 FROM messages WHERE subject = ? {'AND is_read = 1' if read else ''}", words)


def notification(box, words, name):
    """New mail while the window is hidden, and a click on its notification."""
    since = time.time()
    mail(box, words)
    fact(f"{name}: the mail is fetched", within(40, lambda: in_store(words)) is not None)
    came = within(20, lambda: events("server", since, "notified"))
    fact(f"{name}: a notification comes", came is not None)
    if came is None:
        return
    told = events("server", since, "notified")[-1]
    fact(f"{name}: it says", [told["summary"], told["body"], told["actions"], told["hints"]])
    order("server", "click", str(told["id"]))
    fact(f"{name}: the click brings the window", within(15, window) is not None)
    fact(f"{name}: and opens the mail", within(15, lambda: in_store(words, True)) is not None)
    time.sleep(2)
    picture(f"{notes['round']}-{name.replace(' ', '-')}")


def reader(name, seconds=30):
    """What a screen reader finds."""
    def found():
        tree = helper("tree")
        return tree if tree and len(tree) > 20 else None
    came = within(seconds, found)
    fact(f"{name}: it finds the app", came is not None)
    if came is not None:
        tree = notes["last"]
        (OUT / f"{notes['round']}-{name.replace(' ', '-')}.json").write_text(json.dumps(tree, indent=0))
        fact(f"{name}: with names", sum(bool(one["name"]) for one in tree) > 10)
        notes["nodes"] = len(tree)
        say("nodes:", len(tree))
    return came is not None


def start_app():
    since = time.time()
    keep("app", APP)
    return since


def tray(since, name, seconds=20):
    came = within(seconds, lambda: events("watcher", since, "item"))
    fact(f"{name}: the icon is there", came is not None)
    return events("watcher", since, "item")[-1] if came is not None else None


def prepare():
    for name in ("at-spi", "runtime", "services"):
        (WORK / name).mkdir(parents=True, exist_ok=True)
    os.chmod(WORK / "runtime", 0o700)
    # Only the screen reader's own service, so that no other part of a desktop starts.
    launcher = next(p for p in ("/usr/libexec/at-spi-bus-launcher", "/usr/lib/at-spi2-core/at-spi-bus-launcher") if Path(p).exists())
    (WORK / "services/org.a11y.Bus.service").write_text(f"[D-BUS Service]\nName=org.a11y.Bus\nExec={launcher}\n")
    (WORK / "bus.conf").write_text(f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>{ADDRESS}</listen><auth>EXTERNAL</auth><servicedir>{WORK}/services</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
""")
    keep("screen", "Xvfb", DISPLAY, "-screen", "0", "1280x900x24", "-nolisten", "tcp")
    time.sleep(2)
    keep("manager", "openbox")
    time.sleep(1)


def fresh(box):
    """The app's own first start, then the accounts and all their mail."""
    shutil.rmtree(DATA, ignore_errors=True)
    start_app()
    if within(60, lambda: STORE.exists() and demo.ask(STORE, "SELECT 1 FROM sqlite_master WHERE name = 'labels'")) is None:
        sys.exit("the app made no store")
    time.sleep(5)
    end("app", signal.SIGTERM)
    demo.add_accounts(STORE)
    settings = demo.SETTINGS | {"loadRemoteImages": False, "showTrayIcon": True, "keepRunningOnClose": True, "startInBackground": False,
                                "notificationsEnabled": True, "notificationScope": "all", "checkForUpdates": False}
    con = sqlite3.connect(STORE)
    con.execute("INSERT OR REPLACE INTO app_settings VALUES ('settings', ?)", (json.dumps(settings),))
    con.commit()
    con.close()
    service = json.loads((DATA / "keyring.json").read_text())["service"]
    for number in range(1, len(demo.ACCOUNTS) + 1):
        subprocess.run(["secret-tool", "store", "--label", "Flectar Mail", "service", service, "username", f"{number}:password",
                        "target", "default"], input=demo.PASSWORD, text=True, check=True, timeout=30)
    since = start_app()
    if within(90, lambda: demo.fetched(STORE, box.count)) is None:
        sys.exit(f"the mail wasn't fetched: {demo.ask(STORE, 'SELECT name, sync_state, sync_error FROM accounts')}")
    time.sleep(5)
    return since


def round_(number):
    notes["round"] = number
    box = demo.Mailbox(HERE.parent / "resources/screenshots", WORK / "mail.log")
    box.start()
    bus_up()
    since = fresh(box)
    picture(f"{number}-start")

    item = tray(since, "tray")
    if item:
        fact("tray: it says", [item["title"], item["tooltip"].split("\n")[0], item["icons"], item["menu_path"], item["menu"]])
        fact("tray: closing hides the window", close_window() is not None)
        order("watcher", "activate")
        fact("tray: a click brings it back", within(15, window) is not None)
        time.sleep(2)
        close_window()
        order("watcher", "menu", "Show Flectar Mail")
        fact("tray: the menu brings it back", within(15, window) is not None)
        end("watcher")
        time.sleep(2)
        since = time.time()
        stand_in("watcher")
        tray(since, "tray, after the tray went and came")

    close_window()
    notification(box, f"First letter {number}", "notification")
    end("server")
    time.sleep(2)
    stand_in("server")
    close_window()
    notification(box, f"Second letter {number}", "notification, after the server went and came")
    since = time.time()
    order("watcher", "read")
    if within(5, lambda: events("watcher", since, "item")):
        fact("tray: the tooltip after the mail", events("watcher", since, "item")[-1]["tooltip"])

    fact("load without a screen reader", load())
    fact("reader: it is on", helper("enable", "on"))
    if reader("reader"):
        fact("reader: a press on Settings is taken", helper("press", "Settings"))
        time.sleep(3)
        after = helper("tree") or []
        fact("reader: and Settings open", any(one["name"] == "Appearance" for one in after))
        picture(f"{number}-reader-press")
        subprocess.run(["xdotool", "key", "Escape"], timeout=10)
        fact("reader: it is off", helper("enable", "off"))
        time.sleep(4)
        fact("reader: the app has left", helper("tree"))
        helper("enable", "on")
        reader("reader, after it went and came")
    fact("load with a screen reader", load())

    say("the bus goes")
    bus_down()
    time.sleep(5)
    fact("bus gone: the app runs", kept["app"].poll() is None)
    fact("bus gone: load", load())
    fact("bus gone: the window answers", answers())
    words = f"Third letter {number}"
    mail(box, words)
    fact("bus gone: new mail is fetched", within(40, lambda: in_store(words)) is not None)
    picture(f"{number}-bus-gone")

    say("the bus comes back")
    since = time.time()
    bus_up()
    time.sleep(20)
    fact("bus back: the app runs", kept["app"].poll() is None)
    tray(since, "bus back", 15)
    fact("bus back: the reader is on", helper("enable", "on"))
    reader("bus back, reader")
    close_window()
    notification(box, f"Fourth letter {number}", "bus back, notification")
    fact("bus back: load", load())
    if window() is None:
        # A second start brings the first one's window.
        again = subprocess.Popen([str(APP)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        fact("bus back: a second start brings the window", within(20, window) is not None)
        fact("bus back: and ends itself", within(10, lambda: again.poll() is not None) is not None)
        if again.poll() is None:
            again.kill()
    fact("bus back: the window answers", window() is not None and answers())

    def quit_(name):
        if window() is None:
            fact(f"{name}: no window to quit from", True)
            return end("app", signal.SIGTERM)
        subprocess.run(["wmctrl", "-i", "-a", window()], timeout=10)
        time.sleep(1)
        subprocess.run(["xdotool", "key", "ctrl+q"], timeout=10)
        took = within(30, lambda: kept["app"].poll() is not None)
        say("quit took", took)
        fact(f"{name}: it quits", [took is not None and took < 10, kept["app"].returncode])
        end("app")

    quit_("bus back")
    since = start_app()
    tray(since, "started again")
    close_window()
    notification(box, f"Fifth letter {number}", "started again, notification")
    fact("started again: the reader finds it", reader("started again, reader"))
    bus_down()
    time.sleep(3)
    quit_("bus gone again")
    box.stop()
    box.server.server_close()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True)
    failed = False
    try:
        prepare()
        for number in range(1, ROUNDS + 1):
            seen.clear()
            say(f"--- round {number}")
            try:
                round_(number)
            except (Exception, SystemExit) as problem:
                failed = True
                fact("stopped", repr(problem))
                picture(f"{number}-stopped")
            (OUT / f"round-{number}.json").write_text(json.dumps(seen, indent=1))
            end("app")
            bus_down()
            time.sleep(2)
    finally:
        for log in WORK.glob("*.log"):
            shutil.copy(log, OUT)
        for name in list(kept):
            end(name)
    text = (WORK / "app.log").read_text(errors="replace")
    say("the app's own output:", text[-3000:])
    say("panics:", text.count("panicked at"))
    sys.exit(failed)


main()
