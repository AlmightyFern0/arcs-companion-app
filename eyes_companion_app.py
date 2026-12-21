"""Companion Eyes: the album-cover app, as a menu-bar (macOS) or tray
(Windows, Linux) icon. No terminal needed: click the icon to pick your
unit, send a test picture, set the eyes' timers and Wi-Fi, or have it start
when you log in.

The work is done by eyes_companion.Engine, in a background thread; this
file is only the icon, its menu and the settings. The Settings window is a
small separate window (tkinter) started as a second copy of this program
(--settings-window): the menu-bar icon and a window can't share the main
thread on a Mac. The two talk over a private connection on this computer
(127.0.0.1, a one-time key), one line of JSON each way.
"""

import asyncio
import json
import os
import sys
import threading

import eyes_companion as core

APP_NAME = "Companion Eyes"


# --- settings (a small JSON file in the user's own settings folder) ---
def settings_folder():
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    elif sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    folder = os.path.join(base, APP_NAME)
    os.makedirs(folder, exist_ok=True)
    return folder


SETTINGS = os.path.join(settings_folder(), "settings.json")
LOG = os.path.join(settings_folder(), "log.txt")


def start_log():
    """Everything the app says goes to log.txt (menu: Open the log). A
    packaged app has no terminal to print to (on Windows printing would
    even fail)."""
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + ".old")
        log = open(LOG, "a", buffering=1, encoding="utf-8", errors="replace")
    except OSError:
        return
    sys.stdout = sys.stderr = log
    import time
    print("--- %s started %s ---" % (APP_NAME, time.strftime("%Y-%m-%d %H:%M:%S")))


def open_file(path):
    import subprocess
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-t", path])
    elif sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", path])
DEFAULTS = {"link": "auto", "unit": None, "paused": False,
            # (what the Settings window shows; the Wi-Fi password is never kept here)
            "pomodoro": {"work": 25, "break": 5, "long_break": 15, "rounds": 4},
            "timer": {"minutes": 10}, "wifi_ssid": ""}


def load_settings():
    try:
        with open(SETTINGS) as f:
            return dict(DEFAULTS, **json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(settings):
    with open(SETTINGS, "w") as f:
        json.dump(settings, f, indent=2)


# --- starting when the user logs in ---
def _launch_command():
    """How to start this app again: the packaged app itself, or Python with this file."""
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":  # (inside Companion Eyes.app/Contents/MacOS)
            app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            if app.endswith(".app"):
                return ["/usr/bin/open", "-a", app]
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def _launch_command_direct():
    """This program itself (not `open -a`): for its little windows."""
    command = _launch_command()
    return [sys.executable] if command[:2] == ["/usr/bin/open", "-a"] else command


_MAC_AGENT = os.path.expanduser("~/Library/LaunchAgents/com.companion-eyes.app.plist")
_LINUX_ENTRY = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                            "autostart", "companion-eyes.desktop")
_WIN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_at_login():
    if sys.platform == "darwin":
        return os.path.exists(_MAC_AGENT)
    if sys.platform.startswith("win"):
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_KEY) as key:
                winreg.QueryValueEx(key, APP_NAME)
            return True
        except OSError:
            return False
    return os.path.exists(_LINUX_ENTRY)


def set_start_at_login(on):
    command = _launch_command()
    if sys.platform == "darwin":
        if on:
            import plistlib

            os.makedirs(os.path.dirname(_MAC_AGENT), exist_ok=True)
            with open(_MAC_AGENT, "wb") as f:
                plistlib.dump({"Label": "com.companion-eyes.app", "ProgramArguments": command,
                               "RunAtLoad": True}, f)
        elif os.path.exists(_MAC_AGENT):
            os.remove(_MAC_AGENT)
    elif sys.platform.startswith("win"):
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, " ".join('"%s"' % c for c in command))
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except OSError:
                    pass
    else:
        if on:
            os.makedirs(os.path.dirname(_LINUX_ENTRY), exist_ok=True)
            with open(_LINUX_ENTRY, "w") as f:
                f.write("[Desktop Entry]\nType=Application\nName=%s\nExec=%s\nX-GNOME-Autostart-enabled=true\n"
                        % (APP_NAME, " ".join('"%s"' % c for c in command)))
        elif os.path.exists(_LINUX_ENTRY):
            os.remove(_LINUX_ENTRY)


# --- the icon ---
def icon_image(connected):
    """Two little eyes: lit when connected, grey when not."""
    from PIL import Image, ImageDraw

    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.ellipse((2, 2, size - 3, size - 3), fill=(20, 20, 20, 255))
    color = (255, 255, 255, 255) if connected else (130, 130, 130, 255)
    d.rounded_rectangle((16, 18, 27, 46), radius=5, fill=color)
    d.rounded_rectangle((37, 18, 48, 46), radius=5, fill=color)
    return image


class App:
    def __init__(self):
        import pystray

        self.pystray = pystray
        self.settings = load_settings()
        self.units = []  # unit names found by the last Bluetooth search
        self.searching = False
        self.engine = core.Engine(self.settings["link"], self.settings["unit"], on_change=self.refresh,
                                  paused=bool(self.settings.get("paused")), on_forget=self.forgotten,
                                  ask_pairing=self.ask_pairing)
        self.loop = asyncio.new_event_loop()
        self.connected = False
        self.window = None  # the Settings window's process, while open
        self.last_saved = None  # what the eyes said to the last settings sent
        self.icon = pystray.Icon("companion-eyes", icon_image(False), APP_NAME, menu=self.menu())

    # The menu is rebuilt from these each time it opens.
    def menu(self):
        Item, Menu = self.pystray.MenuItem, self.pystray.Menu
        e = self.engine

        def unit_item(name):
            return Item(name, lambda: self.pick_unit(name), checked=lambda _: self.settings["unit"] == name,
                        radio=True)

        def units():
            items = [Item("Any (the cable, or the first one found)", lambda: self.pick_unit(None),
                          checked=lambda _: self.settings["unit"] is None, radio=True)]
            names = sorted(set(self.units + ([self.settings["unit"]] if self.settings["unit"] else [])))
            items += [unit_item(n) for n in names]
            items.append(Menu.SEPARATOR)
            items.append(Item("Searching..." if self.searching else "Look for units nearby", self.search,
                              enabled=lambda _: not self.searching))
            return items

        def link_item(label, mode):
            return Item(label, lambda: self.pick_link(mode), checked=lambda _: self.settings["link"] == mode,
                        radio=True)

        def playing(_):
            if not e.song:
                return "Nothing playing"
            return ("%s: %s - %s" % ("Playing" if e.song.playing else "Paused", e.song.title, e.song.artist))[:60]

        return Menu(
            Item(lambda _: e.status, None, enabled=False),
            Item(playing, None, enabled=False),
            Menu.SEPARATOR,
            Item("My eyes", Menu(units)),
            Item("Connect by", Menu(link_item("Cable or Bluetooth", "auto"), link_item("Cable only", "usb"),
                                    link_item("Bluetooth only", "bluetooth"))),
            Item(lambda _: ("Last cover sent: %s" % e.sent)[:60] if e.sent else "No cover sent yet", None,
                 enabled=False),
            Item(lambda _: "Music: " + core.music_source(), None, enabled=False),
            Menu.SEPARATOR,
            Item("Send a test picture", self.test, enabled=lambda _: e.link is not None),
            Item("Settings (timers, Wi-Fi)...", self.open_settings),
            Item(lambda _: ("Settings: " + self.last_saved)[:70] if self.last_saved else "", None, enabled=False,
                 visible=lambda _: bool(self.last_saved)),
            Item("Start when I log in", self.toggle_login, checked=lambda _: starts_at_login()),
            Menu.SEPARATOR,
            Item("Open the log", lambda: open_file(LOG)),
            Item("%s %s" % (APP_NAME, core.APP_VERSION), None, enabled=False),
            Item("Quit", self.quit),
        )

    def refresh(self):
        connected = self.engine.link is not None
        if connected != self.connected:
            self.connected = connected
            self.icon.icon = icon_image(connected)
        self.icon.title = "%s: %s" % (APP_NAME, self.engine.status)
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def pick_unit(self, name):
        self.settings["unit"] = name
        self.settings["paused"] = False  # (picking a unit undoes a forget)
        save_settings(self.settings)
        self.engine.settings(unit=name)

    def forgotten(self):
        """The eyes said "forget me" (Forget device in their menu): stop
        connecting until a unit is picked again in My eyes."""
        self.settings["unit"] = None
        self.settings["paused"] = True
        save_settings(self.settings)
        self.notify("Your eyes asked to be forgotten. Pick a unit in My eyes to connect again.")
        self.refresh()

    def ask_pairing(self, code, unit):
        """A Bluetooth pairing code (Windows and Linux; a Mac shows its own
        pop-up): a notification, and a Yes/No window with the code."""
        self.notify("Pairing with %s: check the code %s" % (unit, code))
        core.LAUNCH = _launch_command_direct()
        return core.ask_pairing_dialog(code, unit)

    def notify(self, text):
        try:
            self.icon.notify(text, APP_NAME)
        except Exception:  # (not every desktop shows notifications)
            pass

    # --- the Settings window ---
    def open_settings(self):
        if self.window is not None and self.window.poll() is None:
            return  # (already open)
        try:
            import secrets
            import socket
            import subprocess

            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            server.settimeout(60)
            key = secrets.token_hex(16)
            command = _launch_command_direct()  # (on a Mac: its program directly, not a second app)
            self.window = subprocess.Popen(command + ["--settings-window", str(server.getsockname()[1]), key])
        except Exception as error:
            print("Settings window:", error)
            return
        threading.Thread(target=self._serve_window, args=(server, key), daemon=True).start()

    def _serve_window(self, server, key):
        """Talk to the Settings window: what to show, then each "send"."""
        try:
            conn, _ = server.accept()
        except OSError:
            server.close()
            return
        server.close()
        with conn:
            stream = conn.makefile("rw", encoding="utf-8", newline="\n")
            try:
                hello = json.loads(stream.readline() or "{}")
                if hello.get("key") != key:
                    return
                self._tell(stream, {"show": self.window_info()})
                for line in stream:
                    changes = json.loads(line)
                    try:
                        changes = core.check_settings(changes)
                    except ValueError as error:
                        self._tell(stream, {"ok": False, "why": str(error)})
                        continue
                    self.remember(changes)
                    try:
                        ok, why = self.engine.request_settings(changes).result(timeout=30)
                    except Exception as error:
                        ok, why = False, "No answer (%s)" % (error or "timed out")
                    self.last_saved = why
                    self.refresh()
                    self._tell(stream, {"ok": ok, "why": why, "show": self.window_info()})
            except (OSError, ValueError) as error:
                print("Settings window:", error)

    @staticmethod
    def _tell(stream, message):
        stream.write(json.dumps(message) + "\n")
        stream.flush()

    def window_info(self):
        e = self.engine
        return {"pomodoro": self.settings["pomodoro"], "timer": self.settings["timer"],
                "wifi_ssid": self.settings.get("wifi_ssid") or "",
                "status": e.status, "cable": e.over_cable, "new_eyes": e.link is not None and e.version >= 4}

    def remember(self, changes):
        """Keep what was sent (not the password), to show next time."""
        for name in ("pomodoro", "timer"):
            if name in changes:
                self.settings[name] = dict(self.settings.get(name) or {}, **changes[name])
        if "wifi" in changes:
            self.settings["wifi_ssid"] = changes["wifi"]["ssid"]
        save_settings(self.settings)

    def pick_link(self, mode):
        self.settings["link"] = mode
        save_settings(self.settings)
        self.engine.settings(link=mode, unit=self.settings["unit"])

    def search(self):
        async def scan():
            self.searching = True
            self.refresh()
            try:
                self.units = [name for name, _ in await core.BleLink.scan()]
            except Exception as error:
                print("Bluetooth search:", error)
            self.searching = False
            self.refresh()

        asyncio.run_coroutine_threadsafe(scan(), self.loop)

    def test(self):
        self.engine.test_asked = True

    def toggle_login(self):
        try:
            set_start_at_login(not starts_at_login())
        except Exception as error:
            print("Start at login:", error)
        self.refresh()

    def quit(self):
        self.engine.stopping = True
        if self.window is not None and self.window.poll() is None:
            self.window.terminate()
        self.icon.stop()

    def run(self):
        thread = threading.Thread(target=self._work, daemon=True)
        thread.start()
        self.icon.run()  # (the icon must run on the main thread, macOS insists)

    def _work(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.engine.run())


# --- the Settings window (its own process: see the top of this file) ---
DONE_LABEL = "Done"  # sends the settings to the eyes (the only thing that does)
CANCEL_LABEL = "Cancel"  # closes the window, sends nothing


def window_changes(get):
    """The window's boxes (name -> text) -> the settings Done sends. The
    Wi-Fi only if a name is filled in (empty: the eyes keep theirs)."""
    get = {name: str(value) for name, value in get.items()}
    changes = {"pomodoro": {k: get[k].strip() for k in ("work", "break", "long_break", "rounds")},
               "timer": {"minutes": get["minutes"].strip()}}
    if get.get("ssid", "").strip():
        changes["wifi"] = {"ssid": get["ssid"].strip(), "password": get.get("password", "")}
    return changes


def settings_window(port, key):
    import socket
    import tkinter as tk
    from tkinter import ttk

    conn = socket.create_connection(("127.0.0.1", int(port)), timeout=10)
    conn.settimeout(None)
    stream = conn.makefile("rw", encoding="utf-8", newline="\n")
    App._tell(stream, {"key": key})
    first = json.loads(stream.readline() or "{}").get("show") or {}

    root = tk.Tk()
    root.title("%s settings" % APP_NAME)
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=16)
    frame.grid(sticky="nsew")
    values = {}
    row = [0]

    def heading(text):
        ttk.Label(frame, text=text, font=("TkDefaultFont", 13, "bold")).grid(
            row=row[0], column=0, columnspan=2, sticky="w", pady=(10, 4))
        row[0] += 1

    def note(text):
        ttk.Label(frame, text=text, wraplength=380, foreground="#666").grid(
            row=row[0], column=0, columnspan=2, sticky="w")
        row[0] += 1

    def field(label, name, low=None, high=None, secret=False):
        ttk.Label(frame, text=label).grid(row=row[0], column=0, sticky="w", padx=(0, 12), pady=2)
        var = tk.StringVar()
        if low is not None:
            box = ttk.Spinbox(frame, from_=low, to=high, textvariable=var, width=8)
        else:
            box = ttk.Entry(frame, textvariable=var, width=26, show="•" if secret else "")
        box.grid(row=row[0], column=1, sticky="w", pady=2)
        values[name] = var
        row[0] += 1

    status = tk.StringVar()
    ttk.Label(frame, textvariable=status, wraplength=380).grid(row=row[0], column=0, columnspan=2, sticky="w")
    row[0] += 1
    heading("Pomodoro")
    field("Focus (minutes)", "work", 1, 180)
    field("Short break (minutes)", "break", 1, 60)
    field("Long break (minutes)", "long_break", 1, 120)
    field("Rounds before the long break", "rounds", 1, 12)
    heading("Timer")
    field("Minutes", "minutes", 1, 600)
    heading("Wi-Fi (to look for new faces)")
    field("Wi-Fi name", "ssid")
    field("Password", "password", secret=True)
    note("The Wi-Fi is only sent when the eyes are plugged into this computer with the USB "
         "cable (Bluetooth isn't private enough for a password). Leave the name empty to keep "
         "the Wi-Fi the eyes have. Office and home Wi-Fi with a simple password work; Wi-Fi that "
         "asks for a user name too doesn't.")
    result = tk.StringVar()
    ttk.Label(frame, textvariable=result, wraplength=380, font=("TkDefaultFont", 12, "bold")).grid(
        row=row[0], column=0, columnspan=2, sticky="w", pady=(12, 4))
    row[0] += 1
    buttons = ttk.Frame(frame)
    buttons.grid(row=row[0], column=0, columnspan=2, sticky="e", pady=(8, 0))
    # Nothing goes to the eyes until Done: it confirms these are the settings
    # you want. Cancel (or closing the window) sends nothing.
    send_button = ttk.Button(buttons, text=DONE_LABEL)
    send_button.pack(side="right")
    ttk.Button(buttons, text=CANCEL_LABEL, command=root.destroy).pack(side="right", padx=8)

    def show(info, fill=False):
        where = info.get("status") or ""
        if not info.get("new_eyes", True) and "Connected" in where:
            where += ". These eyes need the new software (v18) for settings."
        elif "Connected" in where and not info.get("cable"):
            where += ". Over Bluetooth: timers yes, Wi-Fi no (plug in the cable for Wi-Fi)."
        status.set(where)
        if fill:
            for name, value in dict(info.get("pomodoro") or {}, **(info.get("timer") or {})).items():
                if name in values:
                    values[name].set(str(value))
            values["ssid"].set(info.get("wifi_ssid") or "")

    def send():
        changes = window_changes({name: var.get() for name, var in values.items()})
        result.set("Sending...")
        send_button.state(["disabled"])

        def wait():
            try:
                App._tell(stream, changes)
                answer = json.loads(stream.readline() or "{}")
            except (OSError, ValueError):
                answer = {"ok": False, "why": "The app closed."}
            root.after(0, lambda: done(answer))

        threading.Thread(target=wait, daemon=True).start()

    def done(answer):
        send_button.state(["!disabled"])
        why = answer.get("why") or ""
        result.set((why or "Saved on the eyes.") if answer.get("ok") else "Not saved: " + why)
        if answer.get("show"):
            show(answer["show"])
        if answer.get("ok"):
            root.after(1500, root.destroy)  # (all set: the window goes; if not, it stays to fix things)

    send_button.configure(command=send)
    show(first, fill=True)
    root.lift()
    root.attributes("-topmost", True)  # (in front, once: a menu-bar app has no window of its own)
    root.after(500, lambda: root.attributes("-topmost", False))
    root.mainloop()
    conn.close()


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--ask-pairing":  # (the Bluetooth pairing question: see core.ask_pairing_dialog)
        core.pairing_window(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) == 4 and sys.argv[1] == "--settings-window":
        settings_window(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) > 1:  # (any options: behave like the command line)
        asyncio.run(core.main())
        return
    start_log()
    App().run()


if __name__ == "__main__":
    main()
