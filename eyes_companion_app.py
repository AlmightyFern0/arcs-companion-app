"""Companion Eyes: the album-cover app, as a menu-bar (macOS) or tray
(Windows, Linux) icon. No terminal needed: click the icon to pick your
unit, send a test picture, or have it start when you log in.

The work is done by eyes_companion.Engine, in a background thread; this
file is only the icon, its menu and the settings.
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
DEFAULTS = {"link": "auto", "unit": None}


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
        self.engine = core.Engine(self.settings["link"], self.settings["unit"], on_change=self.refresh)
        self.loop = asyncio.new_event_loop()
        self.connected = False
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

        return Menu(
            Item(lambda _: e.status, None, enabled=False),
            Item(lambda _: ("Playing: %s - %s" % (e.song.title, e.song.artist))[:60] if e.song else "Nothing playing",
                 None, enabled=False),
            Menu.SEPARATOR,
            Item("My eyes", Menu(units)),
            Item("Connect by", Menu(link_item("Cable or Bluetooth", "auto"), link_item("Cable only", "usb"),
                                    link_item("Bluetooth only", "bluetooth"))),
            Item(lambda _: ("Last cover sent: %s" % e.sent)[:60] if e.sent else "No cover sent yet", None,
                 enabled=False),
            Item(lambda _: "Music: " + core.music_source(), None, enabled=False),
            Menu.SEPARATOR,
            Item("Send a test picture", self.test, enabled=lambda _: e.link is not None),
            Item("Start when I log in", self.toggle_login, checked=lambda _: starts_at_login()),
            Menu.SEPARATOR,
            Item("Open the log", lambda: open_file(LOG)),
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
        save_settings(self.settings)
        self.engine.settings(unit=name)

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
        self.icon.stop()

    def run(self):
        thread = threading.Thread(target=self._work, daemon=True)
        thread.start()
        self.icon.run()  # (the icon must run on the main thread, macOS insists)

    def _work(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.engine.run())


def main():
    if len(sys.argv) > 1:  # (any options: behave like the command line)
        asyncio.run(core.main())
        return
    start_log()
    App().run()


if __name__ == "__main__":
    main()
