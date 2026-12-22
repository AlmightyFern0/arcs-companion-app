#!/usr/bin/env python3
"""Companion app for the eyes: shows the album cover of the song playing on
this computer on the eyes' screen, over the USB cable or Bluetooth. With the
v18 eyes (the menu) it also tells them what's playing (the gorilla listens
along), takes their music player's play/pause/next/previous buttons, sends
them the timer lengths and the Wi-Fi to use, and forgets a unit when it asks.

Works with Apple Music, Spotify, TIDAL and the system's own player:
- macOS: anything in the menu bar's Now Playing (Music, Spotify, TIDAL,
  browsers...), read with mediaremote-adapter (set up once with
  setup_mac.sh). Without it, only Music and Spotify (through AppleScript).
- Windows: anything in the Windows media controls (Apple Music, Spotify,
  TIDAL, Media Player, browsers...).
- Linux: any MPRIS player, read with playerctl (Spotify, TIDAL through
  tidal-hifi, Rhythmbox/Elisa/..., browsers playing Apple Music or TIDAL on
  the web).

    python3 eyes_companion.py                  # cable if plugged in, else Bluetooth
    python3 eyes_companion.py --usb            # cable only
    python3 eyes_companion.py --bluetooth      # Bluetooth only
    python3 eyes_companion.py --unit eyes-1A2B # a particular unit over Bluetooth
    python3 eyes_companion.py --list           # the units it can see, then stop
    python3 eyes_companion.py --test           # send a test picture, then stop
    python3 eyes_companion.py --now            # show what's playing, as the app sees it
    python3 eyes_companion.py --set-timer 10   # the menu's Timer: 10 minutes
    python3 eyes_companion.py --set-pomodoro 25,5,15,4   # focus, break, long break (minutes), rounds
    python3 eyes_companion.py --set-wifi "office wifi"   # asks for the password; USB cable only
    python3 eyes_companion.py --control next   # press the eyes' music buttons from here (toggle/next/previous)

Needs: pip install pillow pyserial bleak
  Windows also: pip install winrt-Windows.Media.Control winrt-Windows.Storage.Streams winrt-Windows.Foundation
  Linux also: playerctl (sudo apt install playerctl)
See README.md next to this file.
"""

import argparse
import asyncio
import binascii
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

APP_VERSION = "2.0.2"  # (2.0.1 and 2.0.2: hangs up after a failed Bluetooth pairing, answers "Look for devices nearby"; 2.0: v18 eyes: what's playing, music buttons, settings, forget)

# --- the messages (the same as companion.py on the board) ---
MAGIC = b"EYE1"
HELLO, COVER, HIDE, PART, GOT, LINE = 1, 3, 4, 5, 6, 7
NOW, CONTROL, SETTINGS, SAVED, FORGET = 8, 9, 10, 11, 12  # (boards from version 4)
PART_SIZE = 2048
HEADER = 13
SERVICE = "3b5e0001-6c1d-4e2a-9f3e-6b7a8c9d0e1f"
CHANNEL = "3b5e0002-6c1d-4e2a-9f3e-6b7a8c9d0e1f"
BOARD_NAMES = ("Waveshare", "CircuitPython", "ESP32-S3", "AMOLED")  # (how the board's USB port describes itself)
POLL = 2.0  # seconds between looks at what's playing
KEEP_ALIVE = 5.0  # seconds: NOW goes out at least this often (the eyes count the app gone after 10)


def pack(kind, payload=b""):
    return MAGIC + struct.pack("<BII", kind, len(payload), binascii.crc32(payload) & 0xFFFFFFFF) + payload


class Reader:
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            start = self.buf.find(MAGIC)
            if start < 0:
                del self.buf[:max(0, len(self.buf) - 3)]
                return out
            del self.buf[:start]
            if len(self.buf) < HEADER:
                return out
            kind, length, crc = struct.unpack("<BII", self.buf[4:HEADER])
            if length > 96 * 1024:
                del self.buf[:4]
                continue
            if len(self.buf) < HEADER + length:
                return out
            payload = bytes(self.buf[HEADER:HEADER + length])
            del self.buf[:HEADER + length]
            if binascii.crc32(payload) & 0xFFFFFFFF == crc:
                out.append((kind, payload))


class Lines:
    """Over the cable the messages travel as lines of text, "EYE1:<base64>",
    on the board's one serial port (the REPL's), so they never hold a
    Ctrl-C. Other lines (the board's own messages) are skipped."""

    PREFIX = b"EYE1:"

    def __init__(self):
        self.line = bytearray()

    def feed(self, data):
        out = bytearray()
        start = 0
        while True:
            end = data.find(b"\n", start)
            self.line += data[start:] if end < 0 else data[start:end]
            if end < 0:
                if len(self.line) > 200 * 1024:
                    self.line = bytearray()
                return bytes(out)
            line = bytes(self.line).strip()
            self.line = bytearray()
            if line.startswith(self.PREFIX):
                try:
                    out += binascii.a2b_base64(line[len(self.PREFIX):])
                except (binascii.Error, ValueError):
                    pass
            start = end + 1


# --- what's playing ---
class Song:
    def __init__(self, title, artist, playing, art=None, art_url=None, source=None):
        self.title = title or ""
        self.artist = artist or ""
        self.playing = playing
        self.art = art  # image bytes, or None
        self.art_url = art_url
        self.source = source  # which player it's in (to send its buttons to the same one)

    def key(self):
        return (self.title, self.artist, self.playing, self.art is not None or bool(self.art_url))

    @property
    def track(self):
        """A short id that changes with the song."""
        if not self.title:
            return ""
        return hashlib.sha1(("%s\0%s" % (self.title, self.artist)).encode("utf-8", "replace")).hexdigest()[:12]

    def now(self):
        """What goes in a NOW message."""
        return {"playing": bool(self.playing and self.title), "title": self.title[:120],
                "artist": self.artist[:120], "track": self.track}


def _fetch(url):
    if not url:
        return None
    try:
        if url.startswith("file://"):
            from urllib.parse import unquote, urlparse

            with open(unquote(urlparse(url).path), "rb") as f:
                return f.read()
        if url.startswith(("http://", "https://")):
            with urllib.request.urlopen(url, timeout=5) as r:
                return r.read()
    except Exception as error:
        print("Couldn't get the cover:", error)
    return None


_MAC_SCRIPT = '''
set out to ""
if application "Spotify" is running then
    tell application "Spotify"
        if player state is playing then
            set t to current track
            return "spotify" & linefeed & (name of t) & linefeed & (artist of t) & linefeed & (artwork url of t) & linefeed & "playing"
        end if
    end tell
end if
if application "Music" is running then
    tell application "Music"
        if player state is playing or player state is paused then
            set t to current track
            set out to "music" & linefeed & (name of t) & linefeed & (artist of t) & linefeed
            set st to (player state as text)
            try
                set d to raw data of artwork 1 of t
                set f to open for access (POSIX file "%s") with write permission
                set eof f to 0
                write d to f
                close access f
                set out to out & "%s"
            end try
            return out & linefeed & st
        end if
    end tell
end if
if application "Spotify" is running then
    tell application "Spotify"
        if player state is paused then
            set t to current track
            return "spotify" & linefeed & (name of t) & linefeed & (artist of t) & linefeed & (artwork url of t) & linefeed & "paused"
        end if
    end tell
end if
return "none"
'''


HERE = os.path.dirname(os.path.abspath(__file__))
_adapter = None  # (perl script, framework) once found, or False


def _find_adapter():
    """mediaremote-adapter, built by setup_mac.sh into ./mediaremote-adapter."""
    global _adapter
    if _adapter is None:
        _adapter = False
        script = framework = None
        roots = [os.path.join(HERE, "mediaremote-adapter")]
        if getattr(sys, "frozen", False):  # (inside the packaged app: Contents/Resources on a Mac)
            roots.insert(0, os.path.join(os.path.dirname(sys.executable), "..", "Resources", "mediaremote-adapter"))
            roots.insert(0, os.path.join(getattr(sys, "_MEIPASS", HERE), "mediaremote-adapter"))
        elif sys.platform == "darwin":  # (run from its folder: the installed app's copy will do)
            roots.append("/Applications/Companion Eyes.app/Contents/Resources/mediaremote-adapter")
        roots = [os.path.realpath(root) for root in roots]  # (the helper wants absolute, plain paths)
        if sys.platform == "darwin":
            for root in roots:  # (downloaded: macOS may refuse to load the helper until this mark is gone)
                if os.path.isdir(root):
                    subprocess.run(["xattr", "-dr", "com.apple.quarantine", root], capture_output=True)
        walk = [w for root in roots for w in os.walk(root)]
        for folder, dirs, files in walk:
            if "mediaremote-adapter.pl" in files and script is None:
                script = os.path.join(folder, "mediaremote-adapter.pl")
            for d in dirs:
                if d == "MediaRemoteAdapter.framework" and framework is None:
                    framework = os.path.join(folder, d)
        if script and framework:
            _adapter = (script, framework)
            print("Reading Now Playing with mediaremote-adapter (all players).")
        else:
            print("mediaremote-adapter isn't set up (run setup_mac.sh): only Music and Spotify will work.")
    return _adapter


def music_source():
    """For the menu: where the song comes from on this computer."""
    if sys.platform == "darwin":
        return "any player (helper ok)" if _find_adapter() else "Music and Spotify only (no helper)"
    if sys.platform.startswith("win"):
        return "Windows media controls"
    return "players via playerctl"


def now_playing_mac_adapter(adapter):
    """Whatever is in macOS's Now Playing (Music, Spotify, TIDAL, browsers...)."""
    import base64

    script, framework = adapter
    try:
        done = subprocess.run(["/usr/bin/perl", script, framework, "get"], capture_output=True, text=True,
                              timeout=10)
        out = done.stdout.strip()
        if done.returncode and done.stderr.strip():
            print("mediaremote-adapter: %s" % done.stderr.strip()[:300])
        info = json.loads(out) if out else None
    except Exception as error:
        print("mediaremote-adapter:", error)
        return None
    if not info:
        return Song("", "", False)
    art = info.get("artworkData")
    if isinstance(art, str):
        try:
            art = base64.b64decode(art)
        except ValueError:
            art = None
    elif not isinstance(art, (bytes, bytearray)):
        art = None
    return Song(info.get("title"), info.get("artist"), bool(info.get("playing")), art=art,
                source=info.get("bundleIdentifier") or "nowplaying")


def now_playing_mac():
    adapter = _find_adapter()
    if adapter:
        song = now_playing_mac_adapter(adapter)
        if song is not None:
            return song
    art_file = os.path.join(tempfile.gettempdir(), "eyes_cover_art")
    script = _MAC_SCRIPT % (art_file, art_file)
    try:
        text = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10).stdout
    except Exception as error:
        print("osascript:", error)
        return None
    lines = text.rstrip("\n").split("\n")
    if len(lines) < 3:
        return Song("", "", False)
    source, title, artist = lines[0], lines[1], lines[2]
    where = lines[3] if len(lines) > 3 else ""
    playing = (lines[4] if len(lines) > 4 else "playing") == "playing"
    if source == "spotify":
        return Song(title, artist, playing, art_url=where, source="spotify")
    art = None
    if where:
        try:
            with open(where, "rb") as f:
                art = f.read()
        except OSError:
            pass
    return Song(title, artist, playing, art=art, source="music")


async def now_playing_windows():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
    )
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions

    manager = await Manager.request_async()
    session = _windows_session(manager, Status)
    if session is None:
        return Song("", "", False)
    props = await session.try_get_media_properties_async()
    playing = session.get_playback_info().playback_status == Status.PLAYING
    art = None
    if props.thumbnail is not None:  # (paused too: the eyes' music player shows it)
        try:
            stream = await props.thumbnail.open_read_async()
            buffer = Buffer(stream.size)
            await stream.read_async(buffer, buffer.capacity, InputStreamOptions.READ_AHEAD)
            reader = DataReader.from_buffer(buffer)
            data = bytearray(buffer.length)
            reader.read_bytes(data)
            art = bytes(data)
        except Exception as error:
            print("Couldn't read the cover:", error)
    return Song(props.title, props.artist, playing, art=art, source=session.source_app_user_model_id)


def _windows_session(manager, Status, source=None):
    """Every player that shows in the media controls (Apple Music, Spotify,
    TIDAL, Media Player, browsers...): the one named `source`, else the one
    playing, else the current one."""
    sessions = list(manager.get_sessions())
    if source:
        for x in sessions:
            if x.source_app_user_model_id == source:
                return x
    return next((x for x in sessions if x.get_playback_info().playback_status == Status.PLAYING), None) \
        or manager.get_current_session()


def now_playing_linux():
    """Every MPRIS player (playerctl --all-players): the first one playing,
    else the first one paused."""
    try:
        out = subprocess.run(
            ["playerctl", "--all-players", "metadata", "--format",
             "{{status}}\t{{title}}\t{{artist}}\t{{mpris:artUrl}}\t{{playerName}}"],
            capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        print("playerctl isn't installed (sudo apt install playerctl)")
        return None
    songs = []
    for line in out.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4:
            status, title, artist, url = parts[:4]
            song = Song(title, artist, status == "Playing", art_url=url, source=parts[4] if len(parts) > 4 else None)
            song.paused = status == "Paused"
            songs.append(song)
    playing = [x for x in songs if x.playing] or [x for x in songs if getattr(x, "paused", False)]
    return playing[0] if playing else Song("", "", False)


async def now_playing():
    """The song in the computer's player (playing, else paused), or None if
    it can't be read. (The slow looks run in a thread, so the eyes' button
    presses are still heard meanwhile.)"""
    loop = asyncio.get_running_loop()
    if sys.platform == "darwin":
        song = await loop.run_in_executor(None, now_playing_mac)
    elif sys.platform.startswith("win"):
        song = await now_playing_windows()
    else:
        song = await loop.run_in_executor(None, now_playing_linux)
    if song is not None and song.title and song.art is None and song.art_url:
        if _art_cache[0] != song.art_url:  # (fetched once per song, not at every look)
            _art_cache[:] = [song.art_url, await loop.run_in_executor(None, _fetch, song.art_url)]
        song.art = _art_cache[1]
    return song


_art_cache = [None, None]  # [url, picture]


# --- the eyes' music buttons: play/pause, next, previous ---
_MAC_COMMANDS = {"toggle": 2, "next": 4, "previous": 5}  # (MediaRemote's kMRTogglePlayPause, kMRNextTrack, kMRPreviousTrack)
_APPLESCRIPT = {"toggle": "playpause", "next": "next track", "previous": "previous track"}
_PLAYERCTL = {"toggle": "play-pause", "next": "next", "previous": "previous"}
_WIN_KEYS = {"toggle": 0xB3, "next": 0xB0, "previous": 0xB1}  # (VK_MEDIA_PLAY_PAUSE, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK)


def _run(command, timeout=5):
    """Runs a command; True if it worked. (Tests swap this out.)"""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        print("%s: %s" % (command[0], error))
        return False
    if done.returncode and done.stderr.strip():
        print("%s: %s" % (command[0], done.stderr.strip()[:200]))
    return done.returncode == 0


def control_mac(do, source=None):
    """Through Now Playing (any player) with the helper, else Spotify or Music
    by AppleScript."""
    adapter = _find_adapter()
    if adapter and _run(["/usr/bin/perl", adapter[0], adapter[1], "send", str(_MAC_COMMANDS[do])]):
        return True
    apps = ["Spotify", "Music"] if source == "spotify" else ["Music", "Spotify"]
    for app in apps:
        script = 'if application "%s" is running then\ntell application "%s" to %s\nreturn "ok"\nend if\nreturn "no"' % (
            app, app, _APPLESCRIPT[do])
        try:
            out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError) as error:
            print("osascript:", error)
            return False
        if out.strip() == "ok":
            return True
    return False


def control_linux(do, source=None):
    """playerctl, to the player the song is in (else the one it picks)."""
    if source and _run(["playerctl", "--player=%s" % source, _PLAYERCTL[do]]):
        return True
    return _run(["playerctl", _PLAYERCTL[do]])


def _media_key(do):
    """Windows: press the keyboard's media key (the last resort)."""
    import ctypes

    key = _WIN_KEYS[do]
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.keybd_event(key, 0, 1, 0)  # (KEYEVENTF_EXTENDEDKEY, down)
    user32.keybd_event(key, 0, 1 | 2, 0)  # (and up)
    return True


async def control_windows(do, source=None):
    """The Windows media controls (the same player the song was read from),
    else the keyboard's media keys."""
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
        )

        manager = await Manager.request_async()
        session = _windows_session(manager, Status, source)
        if session is not None:
            if do == "toggle":
                done = await session.try_toggle_play_pause_async()
            elif do == "next":
                done = await session.try_skip_next_async()
            else:
                done = await session.try_skip_previous_async()
            if done:
                return True
    except Exception as error:
        print("Windows media controls:", error)
    return _media_key(do)


async def control(do, song=None):
    """The eyes' music player asked for `do` ("toggle", "next", "previous")."""
    if do not in _PLAYERCTL:
        return False
    source = song.source if song is not None else None
    if sys.platform.startswith("win"):
        return await control_windows(do, source)
    work = control_mac if sys.platform == "darwin" else control_linux
    return await asyncio.get_running_loop().run_in_executor(None, work, do, source)


# --- the picture ---
def _font(size, bold=False):
    from PIL import ImageFont

    for name in (("Arial Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold
                 else ("Arial.ttf", "arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # (an old Pillow)
        return ImageFont.load_default()


def _fit(draw, text, font, width):
    """The text, cut short with ... to fit the width."""
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text + "…"


def _screen_rect(rotation, size, x, y, w, h):
    """The board's Painter.rect: a box in the face's directions to the screen's."""
    if rotation == 90:
        return size - y - h, x, h, w
    if rotation == 180:
        return size - x - w, size - y - h, w, h
    if rotation == 270:
        return y, size - x - w, h, w
    return x, y, w, h


_LEFT = {0: (-1, 0), 90: (0, -1), 180: (1, 0), 270: (0, 1)}  # the face's "left", on the screen


def _jpeg(picture, limit=96 * 1024):
    out = io.BytesIO()
    for quality in (85, 75, 65, 55, 45):  # (baseline: what the board decodes; kept under the limit)
        out.seek(0)
        out.truncate()
        picture.save(out, "JPEG", quality=quality)
        if out.tell() <= limit:
            break
    return out.getvalue()


def make_picture(song, size=320, rotation=0, rolling=False):
    """The cover for the board: (a round size x size JPEG, [line strips]).
    The cover fills the screen; the title and artist go on its dark bottom.
    With rolling (boards from version 3), a line too long to fit comes back
    as a strip (see the board's Marquee) that rolls from right to left;
    without, it's cut short with "...". All turned clockwise by `rotation`
    degrees for the board's screen."""
    import struct

    from PIL import Image, ImageDraw, ImageOps

    picture = None
    if song.art:
        try:
            picture = ImageOps.fit(Image.open(io.BytesIO(song.art)).convert("RGB"), (size, size), Image.LANCZOS)
        except Exception as error:
            print("Couldn't read the cover picture:", error)
    if picture is None:  # no cover: a dark disc with a note on it
        picture = Image.new("RGB", (size, size), (25, 25, 35))
        d = ImageDraw.Draw(picture)
        c = size // 2
        k = size / 320
        d.ellipse((c - 50 * k, c + 10 * k, c - 10 * k, c + 45 * k), fill=(200, 200, 220))
        d.rectangle((c - 16 * k, c - 70 * k, c - 10 * k, c + 28 * k), fill=(200, 200, 220))
        d.polygon([(c - 10 * k, c - 70 * k), (c + 40 * k, c - 50 * k), (c + 40 * k, c - 30 * k),
                   (c - 10 * k, c - 50 * k)], fill=(200, 200, 220))
    # The bottom fades to black, then is black, for the words.
    shade = Image.new("L", (size, size), 0)
    sd = ImageDraw.Draw(shade)
    top, black = int(size * 0.56), int(size * 0.71)
    for y in range(top, size):
        sd.line((0, y, size, y), fill=min(255, int(255 * (y - top) / (black - top))))
    picture = Image.composite(Image.new("RGB", (size, size), (0, 0, 0)), picture, shade)
    d = ImageDraw.Draw(picture)
    big, small = _font(int(size * 0.075), bold=True), _font(int(size * 0.06))
    lines = []
    for text, font, y in ((song.title, big, 0.77), (song.artist, small, 0.86)):
        if not text:
            continue
        w = size * (0.66 if y > 0.8 else 0.76)  # (the circle is narrower lower down)
        if not rolling or d.textlength(text, font=font) <= w:
            d.text((size / 2, size * y), _fit(d, text, font, w), font=font, fill=(255, 255, 255), anchor="mm")
            continue
        # Too long: a strip of its own, text + gap + text, on black.
        ascent, descent = font.getmetrics()
        h = (ascent + descent + 8 + 1) & ~1
        text_w = int(d.textlength(text, font=font)) + 1
        period = (text_w + int(size * 0.15) + 1) & ~1
        strip_w = (period + int(w) + 2) & ~1
        strip = Image.new("RGB", (strip_w, h), (0, 0, 0))
        sd = ImageDraw.Draw(strip)
        for at in (0, period):
            sd.text((at, h / 2), text, font=font, fill=(255, 255, 255), anchor="lm")
        fx = int((size - w) / 2) & ~1
        fy = int(size * y - h / 2) & ~1
        x, yy, _, _ = _screen_rect(rotation, size, fx, fy, strip_w, h)
        dx, dy = _LEFT.get(rotation, (-1, 0))
        if rotation:
            strip = strip.rotate(-rotation, expand=True)
        lines.append(struct.pack("<hhhhH", x, yy, dx, dy, period) + _jpeg(strip, 48 * 1024))
    # Round, on black (the screen is round too).
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    picture = Image.composite(picture, Image.new("RGB", (size, size), (0, 0, 0)), mask)
    if rotation:
        picture = picture.rotate(-rotation)  # (PIL turns anticlockwise)
    return _jpeg(picture), lines


# --- the links ---
class UsbLink:
    name = "USB cable"

    def __init__(self, port):
        import serial

        self.port = serial.Serial(port, 115200, timeout=0, write_timeout=60)  # (a cover can take a few seconds)
        self.where = port
        self.lines = Lines()

    @staticmethod
    def find(wanted=None):
        """The board's serial port: the one that says it's the board (or
        --port). (Only one program can use it at a time: close the serial
        console first.)"""
        from serial.tools import list_ports

        if wanted:
            return wanted
        for p in list_ports.comports():
            names = " ".join(str(v) for v in (p.interface, p.description, p.product, p.manufacturer) if v)
            if any(n.lower() in names.lower() for n in BOARD_NAMES):
                return p.device
        return None

    async def send(self, data):
        line = b"\n" + Lines.PREFIX + binascii.b2a_base64(data)
        await asyncio.get_running_loop().run_in_executor(None, self.port.write, line)

    async def receive(self):
        return self.lines.feed(self.port.read(65536) or b"")

    async def close(self):
        self.port.close()


# --- Bluetooth pairing with a code (v18 eyes, BLUETOOTH_ENCRYPT = "code") ---
class PairingFailed(Exception):
    """Pairing was turned down (here or on the eyes) or didn't finish."""


PAIR_HOLD = 120.0  # seconds Bluetooth waits after a turned-down pairing, before asking again
PAIR_TIME = 75.0  # seconds the pairing may take (a Mac pairs while we subscribe), before we hang up
PAIR_QUESTION = ("Pair with %s?\n\nCheck that the eyes show the same code:\n\n%s\n\n"
                 "Then tap the eyes to accept there too.")


def code_text(code):
    """123456 (or "123456") -> "123 456", the way both screens show it."""
    digits = "%06d" % int(code)
    return digits[:3] + " " + digits[3:]


def ask_pairing_console(code, unit):
    """In a terminal: show the code, ask y/n."""
    print("\nBluetooth pairing with %s: the code is %s (the eyes show it too)." % (unit, code))
    if not (getattr(sys.stdin, "isatty", None) and sys.stdin.isatty()):
        return False
    try:
        return input("Same code on the eyes? Type y and Enter, then tap the eyes: ").strip().lower() in ("y", "yes")
    except (EOFError, OSError):
        return False


LAUNCH = None  # how to start this program again (the tray app sets it; None: Python with this file)


def ask_pairing_dialog(code, unit):
    """A Yes/No window with the code. Windows: the system's message box.
    Elsewhere: a small window of our own (a second copy of this program,
    --ask-pairing), or zenity/kdialog if that can't open. Blocks until answered."""
    text = PAIR_QUESTION % (unit, code)
    if sys.platform == "win32":
        import ctypes

        flags = 0x4 | 0x20 | 0x1000 | 0x10000 | 0x40000  # Yes/No, question, system modal, foreground, topmost
        return ctypes.windll.user32.MessageBoxW(0, text, "Companion Eyes: Bluetooth pairing", flags) == 6
    command = list(LAUNCH or ([sys.executable] if getattr(sys, "frozen", False)
                              else [sys.executable, os.path.abspath(__file__)]))
    tries = [command + ["--ask-pairing", code, unit],
             ["zenity", "--question", "--title=Companion Eyes", "--text=" + text],
             ["kdialog", "--title", "Companion Eyes", "--yesno", text]]
    for args in tries:
        try:
            done = subprocess.run(args, timeout=60)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode in (0, 1):
            return done.returncode == 0
    return ask_pairing_console(code, unit)


def pairing_window(code, unit):
    """(--ask-pairing CODE UNIT) The Yes/No window; exit code 0 = yes, 1 = no."""
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    yes = messagebox.askyesno("Companion Eyes: Bluetooth pairing", PAIR_QUESTION % (unit, code), parent=root)
    root.destroy()
    sys.exit(0 if yes else 1)


def ask_pairing(code, unit):
    """The default question: a terminal asks there, everything else in a window."""
    if sys.platform != "win32" and getattr(sys.stdin, "isatty", None) and sys.stdin.isatty():
        return ask_pairing_console(code, unit)
    return ask_pairing_dialog(code, unit)


async def _ask(ask, code, unit):
    """ask() blocks (a window): run it on a worker thread."""
    return bool(await asyncio.get_running_loop().run_in_executor(None, ask, code_text(code), unit))


async def pair_windows(client, unit, ask):
    """Windows: pair the way bleak does, but also take "confirm the code"
    (numeric comparison, which bleak doesn't offer), showing the code with
    ask(). True when paired (or already paired)."""
    import threading

    from winrt.windows.devices.enumeration import (DeviceInformation, DevicePairingKinds,
                                                   DevicePairingProtectionLevel, DevicePairingResultStatus)

    requester = client._backend._requester  # (bleak's WinRT BluetoothLEDevice; no public way to it)
    info = await DeviceInformation.create_from_id_async(requester.device_information.id)
    if info.pairing.is_paired:
        return True
    custom = info.pairing.custom
    loop = asyncio.get_running_loop()

    def requested(sender, args):  # (on a Windows thread)
        kind = args.pairing_kind
        if kind == DevicePairingKinds.CONFIRM_ONLY:  # (eyes set to "simple": nothing to compare)
            args.accept()
            return
        if kind != DevicePairingKinds.CONFIRM_PIN_MATCH:
            return  # (not something the eyes do: left unanswered, it fails)
        deferral = args.get_deferral()
        pin = args.pin

        def answer():
            try:
                if asyncio.run_coroutine_threadsafe(_ask(ask, pin, unit), loop).result(timeout=90):
                    args.accept()
            except Exception as error:
                print("Bluetooth: pairing question:", error)
            finally:
                deferral.complete()

        threading.Thread(target=answer, daemon=True).start()

    token = custom.add_pairing_requested(requested)
    try:
        result = await custom.pair_with_protection_level_async(
            DevicePairingKinds.CONFIRM_ONLY | DevicePairingKinds.CONFIRM_PIN_MATCH,
            DevicePairingProtectionLevel.ENCRYPTION_AND_AUTHENTICATION)
    finally:
        custom.remove_pairing_requested(token)
    ok = result.status in (DevicePairingResultStatus.PAIRED, DevicePairingResultStatus.ALREADY_PAIRED)
    if not ok:
        print("Bluetooth: pairing with %s: %s" % (unit, getattr(result.status, "name", result.status)))
    return ok


class PairingAgent:
    """Linux: what our BlueZ agent answers (the D-Bus part is in pair_linux).
    BlueZ asks the program that started the pairing first, so this is who
    shows the code; without it the desktop's own Bluetooth pop-up does."""

    PATH = "/companion_eyes/agent"

    def __init__(self, ask, unit_of):
        self.ask = ask
        self.unit_of = unit_of  # D-Bus device path -> the unit's name

    async def confirm(self, device, passkey):
        return await _ask(self.ask, passkey, self.unit_of(device))


def _agent_interface(agent):
    """agent as an org.bluez.Agent1 D-Bus object (dbus-fast, which bleak uses on Linux)."""
    from dbus_fast import DBusError
    from dbus_fast.service import ServiceInterface, method

    rejected = "org.bluez.Error.Rejected"

    class Agent1(ServiceInterface):
        def __init__(self):
            super().__init__("org.bluez.Agent1")

        @method()
        async def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: F821  (D-Bus types)
            if not await agent.confirm(device, passkey):
                raise DBusError(rejected, "Turned down")

        @method()
        def RequestAuthorization(self, device: "o"):  # noqa: F821  ("simple" eyes: no code)
            return

        @method()
        def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: F821
            return

        @method()
        def RequestPasskey(self, device: "o") -> "u":  # noqa: F821  (the eyes never ask for these)
            raise DBusError(rejected, "Not supported")

        @method()
        def RequestPinCode(self, device: "o") -> "s":  # noqa: F821
            raise DBusError(rejected, "Not supported")

        @method()
        def DisplayPasskey(self, device: "o", passkey: "u", entered: "q"):  # noqa: F821
            return

        @method()
        def DisplayPinCode(self, device: "o", pincode: "s"):  # noqa: F821
            return

        @method()
        def Cancel(self):
            return

        @method()
        def Release(self):
            return

    return Agent1()


async def pair_linux(client, unit, ask):
    """Linux: pair through BlueZ with our agent showing the code (if it can
    be set up on bleak's D-Bus connection; else the desktop's agent asks).
    True when paired."""
    bus = None
    agent = PairingAgent(ask, lambda path: unit)
    try:
        from bleak.backends.bluezdbus.manager import get_global_bluez_manager
        from dbus_fast import Message

        bus = (await get_global_bluez_manager())._bus  # (bleak's own connection: BlueZ asks its agent)
        bus.export(PairingAgent.PATH, _agent_interface(agent))
        reply = await bus.call(Message(destination="org.bluez", path="/org/bluez",
                                       interface="org.bluez.AgentManager1", member="RegisterAgent",
                                       signature="os", body=[PairingAgent.PATH, "DisplayYesNo"]))
        if reply.message_type.name == "ERROR":
            raise RuntimeError(reply.body)
    except Exception as error:
        print("Bluetooth: the code will show in the system's Bluetooth pop-up (%s)" % (error,))
        if bus is not None:
            try:
                bus.unexport(PairingAgent.PATH)
            except Exception:
                pass
        bus = None
    try:
        await client.pair()
        return True
    except Exception as error:
        print("Bluetooth: pairing with %s: %s" % (unit, error))
        return False
    finally:
        if bus is not None:
            try:
                from dbus_fast import Message

                await bus.call(Message(destination="org.bluez", path="/org/bluez",
                                       interface="org.bluez.AgentManager1", member="UnregisterAgent",
                                       signature="o", body=[PairingAgent.PATH]))
                bus.unexport(PairingAgent.PATH)
            except Exception:
                pass


class BleLink:
    name = "Bluetooth"
    looking = set()  # the units the last scan() found with "Look for devices nearby" on

    def __init__(self, client, unit):
        self.client = client
        self.where = unit
        self.inbox = bytearray()

    @staticmethod
    async def scan(seconds=6.0):
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=seconds, service_uuids=[SERVICE], return_adv=True)
        units = []
        BleLink.looking = set()
        for device, adv in found.values():
            if SERVICE in [u.lower() for u in adv.service_uuids]:
                name = adv.local_name or device.name or device.address
                units.append((name, device))
                if (getattr(adv, "manufacturer_data", None) or {}).get(0xFFFF) == b"L":
                    BleLink.looking.add(name)
        return sorted(units, key=lambda u: u[0])

    @classmethod
    async def connect(cls, unit=None, ask=None, say=None, only_looking=False):
        """Connect (and pair, if this computer hasn't yet) to the unit, or the
        first one found (one that's looking for devices comes first).
        ask(code, unit) -> bool: shows a pairing code to the person (code
        like "123 456"); None: ask_pairing. say(text): how it's going.
        only_looking: leave alone units that aren't looking for devices.
        Whatever goes wrong, it hangs up: the eyes can't be found by anyone
        while a computer is connected to them."""
        from bleak import BleakClient

        units = await cls.scan()
        if unit:
            units = [u for u in units if u[0].lower() == unit.lower()]
        if only_looking:
            units = [u for u in units if u[0] in cls.looking]
        if not units:
            return None
        name, device = min(units, key=lambda u: u[0] not in cls.looking)
        if say is not None:
            say("Found %s: if a code shows, accept it on both screens" % name)
        client = BleakClient(device)
        try:
            return await cls._pair_and_listen(client, name, ask)
        except BaseException as error:
            try:
                await asyncio.wait_for(client.disconnect(), 5)
            except Exception:
                pass
            if isinstance(error, Exception) and "removed pairing" in str(error).lower():
                # (the eyes forgot this computer, or were wiped; it still has the old keys)
                raise PairingFailed("%s no longer knows this computer. In the computer's Bluetooth settings, "
                                    "forget %s, then try again" % (name, name)) from error
            raise

    @classmethod
    async def _pair_and_listen(cls, client, name, ask):
        await client.connect()
        # The eyes' Bluetooth link is private (v18): this computer pairs with
        # them once. With BLUETOOTH_ENCRYPT = "code" on the eyes, both screens
        # show the same 6-digit code: say yes here (or in the system's own
        # pop-up) and tap the eyes. See "Pairing" in README.md.
        # - macOS can't be asked to pair: it does it by itself when we
        #   subscribe below, with its own pop-up showing the code.
        # - Windows: our own pairing, so the code shows in a dialog (bleak's
        #   pair() would accept without showing it, and the eyes refuse that).
        # - Linux: our own BlueZ agent shows the code in a dialog; if it can't
        #   be set up, the desktop's Bluetooth pop-up asks instead.
        # Older eyes (an open link) don't need any of it.
        try:
            if sys.platform == "win32":
                paired = await pair_windows(client, name, ask or ask_pairing)
            elif sys.platform != "darwin":
                paired = await pair_linux(client, name, ask or ask_pairing)
            else:
                paired = True
        except Exception as error:
            print("Bluetooth: pairing with %s didn't work (%s); trying anyway" % (name, error))
            paired = True  # (open-link eyes need none: the subscribe below tells)
        failed = "Pairing with %s was turned down or didn't finish" % name
        if not paired:
            raise PairingFailed(failed)
        link = cls(client, name)
        try:
            await asyncio.wait_for(
                client.start_notify(CHANNEL, lambda _, data: link.inbox.extend(data)), PAIR_TIME)
        except asyncio.TimeoutError as error:
            raise PairingFailed(failed) from error
        except Exception as error:
            print("Bluetooth: %s: %s" % (name, error))
            if sys.platform == "darwin" and "removed pairing" not in str(error).lower():
                raise PairingFailed(failed) from error  # (on a Mac this is where it pairs)
            raise
        return link

    async def send(self, data):
        step = max(20, min(500, (self.client.mtu_size or 23) - 3))
        for i in range(0, len(data), step):
            await self.client.write_gatt_char(CHANNEL, data[i:i + step], response=False)
            if i // step % 16 == 15:
                await asyncio.sleep(0.01)  # (let the radio keep up)

    async def receive(self):
        data, self.inbox = bytes(self.inbox), bytearray()
        return data

    async def close(self):
        try:
            await self.client.disconnect()
        except Exception:
            pass


async def hello(link):
    """Ask the board what it wants: {"size", "rotation", "name", "version"}."""
    reader = Reader()
    await link.send(pack(HELLO))
    end = time.monotonic() + 3
    while time.monotonic() < end:
        for kind, payload in reader.feed(await link.receive()):
            if kind == HELLO:
                return json.loads(payload)
        await asyncio.sleep(0.05)
    return None


class _Inbox:
    """Waits for the board's GOTs on a link nothing else reads (send_whole
    on its own; the Engine has its own, that also hears the other messages)."""

    def __init__(self, link):
        self.link = link
        self.reader = Reader()

    async def wait_got(self, index, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for k, payload in self.reader.feed(await self.link.receive()):
                if k == GOT and len(payload) >= 2 and struct.unpack("<H", payload[:2])[0] == index:
                    return True
            await asyncio.sleep(0.01)
        return False


async def send_whole(link, kind, data, inbox=None):
    """Send a message in small pieces, each one answered (GOT) before the
    next, and sent again if the answer doesn't come: nothing is lost over a
    busy cable or radio. (Boards from version 2.)"""
    inbox = inbox or _Inbox(link)
    pieces = [data[i:i + PART_SIZE] for i in range(0, len(data), PART_SIZE)] or [b""]
    for index, piece in enumerate(pieces):
        for attempt in range(6):
            forget = getattr(inbox, "got", None)
            if forget is not None:
                forget.discard(index)  # (an answer to an earlier send of this piece doesn't count)
            await link.send(pack(PART, struct.pack("<HHB", index, len(pieces), kind) + piece))
            if await inbox.wait_got(index, 3):
                break
            print("Piece %d of %d not answered, sending it again" % (index + 1, len(pieces)))
        else:
            raise OSError("the eyes stopped answering (piece %d of %d)" % (index + 1, len(pieces)))


async def send_cover(link, info, song, inbox=None):
    """Make the cover for this board and send it (with any rolling lines
    first). Returns its size in bytes."""
    version = info.get("version", 1)
    jpeg, lines = make_picture(song, info["size"], info["rotation"], rolling=version >= 3)
    if version < 2:
        await link.send(pack(COVER, jpeg))
        return len(jpeg)
    for line in lines:
        await send_whole(link, LINE, line, inbox)
    await send_whole(link, COVER, jpeg, inbox)
    return len(jpeg) + sum(len(line) for line in lines)


def check_settings(changes):
    """The settings as the eyes take them (see companion.py), or raises
    ValueError saying what's wrong, in plain words."""
    out = {}
    limits = {("pomodoro", "work"): (1, 180, "Focus"), ("pomodoro", "break"): (1, 60, "Short break"),
              ("pomodoro", "long_break"): (1, 120, "Long break"), ("pomodoro", "rounds"): (1, 12, "Rounds"),
              ("timer", "minutes"): (1, 600, "Timer")}
    for name in ("pomodoro", "timer"):
        part = changes.get(name)
        if not part:
            continue
        good = {}
        for entry, value in part.items():
            low, high, label = limits[(name, entry)]
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise ValueError("%s: type a number" % label)
            if not low <= number <= high:
                raise ValueError("%s: must be %d to %d" % (label, low, high))
            good[entry] = int(number) if number == int(number) or entry == "rounds" else number
        out[name] = good
    wifi = changes.get("wifi")
    if wifi:
        ssid, password = wifi.get("ssid") or "", wifi.get("password") or ""
        if not 0 < len(ssid) <= 32:
            raise ValueError("Wi-Fi name: 1 to 32 characters")
        if password and not 8 <= len(password) <= 63:
            raise ValueError("Wi-Fi password: 8 to 63 characters (or none, for an open network)")
        out["wifi"] = {"ssid": ssid, "password": password}
    return out


class Engine:
    """Keeps the eyes up to date with what's playing: finds the board (cable
    first, then Bluetooth), sends what's playing and a new cover when the
    song changes, presses the player's buttons when the eyes ask, sends
    settings, and reconnects when the link drops. Used by the command line
    (main below) and by the menu-bar/tray app (eyes_companion_app.py).

    link: "auto", "usb" or "bluetooth"; unit: a unit's Bluetooth name, or
    None for the first one found. paused: don't connect (the unit asked to be
    forgotten) until settings() picks a unit again. on_forget: called when
    a unit asks to be forgotten (None: the engine stops, as on the command line)."""

    def __init__(self, link="auto", unit=None, port=None, on_change=None, paused=False, on_forget=None,
                 ask_pairing=None):
        self.ask_pairing = ask_pairing  # ask(code, unit) -> bool for a Bluetooth pairing code (None: the default)
        self.pair_trouble = None  # what went wrong with the last pairing, until one works
        self.ble_wait_until = 0.0  # (after a turned-down pairing: Bluetooth waits a while before asking again)
        self.link_mode = link
        self.unit = unit
        self.port = port
        self.on_change = on_change or (lambda: None)  # called when status or song changes
        self.on_forget = on_forget
        self.paused = paused
        self.status = "Starting..."
        self.song = None  # the Song in the player now (playing or paused), or None
        self.link = self.info = None
        self.test_asked = False
        self.reconnect_asked = False
        self.stopping = False
        self.sent = None  # the last song whose cover was sent
        self.requests = []  # [(settings, concurrent Future)] from other threads
        self.reader = Reader()
        self.got = set()  # piece numbers the board said it has (GOT)
        self.saved = None  # the board's answer to the last SETTINGS
        self.forgotten = False  # the board said FORGET
        self.poll_at = 0.0  # when to look at the player next
        self.now_sent = None  # the last NOW sent...
        self.now_at = 0.0  # ...and when
        self.cover_sent = None  # (track, had a picture) of the last cover sent (boards from version 4)

    def say(self, status):
        if status != self.status:
            self.status = status
            print(status)
            self.on_change()

    def settings(self, link=None, unit=None):
        """New choices from the app: reconnect with them (picking a unit
        also undoes a forget, and a turned-down pairing's wait)."""
        self.ble_wait_until = 0.0
        self.pair_trouble = None
        if link is not None:
            self.link_mode = link
        self.unit = unit
        self.paused = False
        self.reconnect_asked = True

    @property
    def version(self):
        return (self.info or {}).get("version", 1)

    @property
    def over_cable(self):
        return isinstance(self.link, UsbLink)

    # --- settings, from another thread (the tray app) ---
    def request_settings(self, changes):
        """Thread-safe: queue settings for the eyes. Returns a
        concurrent.futures.Future that ends with (ok, why)."""
        import concurrent.futures

        future = concurrent.futures.Future()
        self.requests.append((changes, future))
        return future

    async def send_settings(self, changes):
        """Send settings to the connected eyes and wait for their answer.
        Returns (ok, why), why in plain words."""
        if self.link is None:
            return False, "The eyes aren't connected."
        if self.version < 4:
            return False, "These eyes need the new software (v18) for settings."
        changes = dict(changes)
        notes = []
        if "wifi" in changes and not self.over_cable:
            changes.pop("wifi")
            notes.append("Wi-Fi not sent: plug the eyes into this computer with the USB cable for that.")
        if not changes:
            return False, " ".join(notes)
        self.saved = None
        await self.link.send(pack(SETTINGS, json.dumps(changes).encode()))
        end = time.monotonic() + 5
        while self.saved is None and time.monotonic() < end:
            await self.pump()
            if self.saved is None:
                await asyncio.sleep(0.05)
        if self.saved is None:
            return False, "No answer from the eyes."
        ok, why = bool(self.saved.get("ok")), str(self.saved.get("why") or "")
        if why == "the drive is in dev mode":
            why = "The eyes use them now, but forget them when restarted: their drive is in dev mode."
        if ok:
            why = "Saved on the eyes."
        if notes:
            ok = False
            why = " ".join(notes + [why])
        return ok, why

    async def serve_requests(self):
        while self.requests:
            changes, future = self.requests.pop(0)
            try:
                result = await self.send_settings(changes)
            except Exception as error:
                result = (False, "Couldn't send: %s" % error)
                if not future.done():
                    future.set_result(result)
                raise
            if not future.done():
                future.set_result(result)

    def refuse_requests(self, why):
        while self.requests:
            _, future = self.requests.pop(0)
            if not future.done():
                future.set_result((False, why))

    # --- what the eyes say ---
    async def pump(self):
        """Read what the board sent, and act on it."""
        if self.link is None:
            return
        data = await self.link.receive()
        if not data:
            return
        for kind, payload in self.reader.feed(data):
            if kind == GOT and len(payload) >= 2:
                self.got.add(struct.unpack("<H", payload[:2])[0])
            elif kind == CONTROL:
                try:
                    do = json.loads(payload).get("do")
                except (ValueError, AttributeError):
                    continue
                asyncio.get_running_loop().create_task(self.press(do))
            elif kind == SAVED:
                try:
                    self.saved = json.loads(payload)
                except ValueError:
                    self.saved = {"ok": False, "why": "an answer that couldn't be read"}
            elif kind == FORGET:
                self.forgotten = True

    async def wait_got(self, index, seconds):
        """(For send_whole.) Hears everything else meanwhile, e.g. a button press."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            await self.pump()
            if index in self.got:
                self.got.discard(index)
                return True
            await asyncio.sleep(0.01)
        return False

    async def press(self, do):
        """The eyes' music player: play/pause, next, previous."""
        print("The eyes asked the player: %s" % do)
        try:
            done = await control(do, self.song)
        except Exception as error:
            print("Couldn't control the player: %r" % error)
            done = False
        if not done:
            print("No player to control.")
        self.poll_at = time.monotonic() + 0.4  # (and tell the eyes what changed, soon)

    # --- what's playing, to the eyes ---
    async def send_now(self, song):
        now = song.now() if song is not None else (self.now_sent or Song("", "", False).now())
        await self.link.send(pack(NOW, json.dumps(now).encode()))
        self.now_sent = now
        self.now_at = time.monotonic()

    async def show(self, song, last):
        """Tell the eyes about the song (returns the new `last`)."""
        if self.version < 4:  # (as before: a cover when a song plays, hidden when it stops or pauses)
            if song.key() == last:
                return last
            self.song = song if song.playing and song.title else None
            self.on_change()
            if self.song is not None:
                await self._send_cover(song)
            else:
                await self.link.send(pack(HIDE))
            return song.key()
        # Version 4: NOW on every change; the cover once per song (kept while paused).
        self.song = song if song.title else None
        if song.now() != self.now_sent:
            await self.send_now(song)
            self.on_change()
        if song.title:
            cover = (song.track, song.art is not None)
            if cover != self.cover_sent and not (self.cover_sent and self.cover_sent[0] == song.track
                                                and not cover[1]):
                await self._send_cover(song)
                self.cover_sent = cover
        elif self.cover_sent is not None:
            await self.link.send(pack(HIDE))
            self.cover_sent = None
        return last

    async def _send_cover(self, song):
        print("Now playing: %s - %s (%s; sending over %s)" % (
            song.title, song.artist, "with cover art" if song.art or song.art_url else "no cover art",
            self.link.name))
        sent = await send_cover(self.link, self.info, song, self)
        self.sent = "%s - %s" % (song.title, song.artist)
        print("Sent (%d KB)." % (sent // 1024))
        self.on_change()

    # --- the link ---
    async def open_link(self):
        if self.link_mode != "bluetooth":
            port = UsbLink.find(self.port)
            if port:
                try:
                    link = UsbLink(port)
                    info = await hello(link)
                    if info:
                        return link, info
                    await link.close()
                    print("No answer on %s (is the serial console open?)" % port)
                except Exception as error:
                    print("USB:", error)
        if self.link_mode != "usb":
            # (after a failed pairing it waits a while, unless the eyes are asked to look for devices)
            waiting = time.monotonic() < self.ble_wait_until
            try:
                link = await BleLink.connect(self.unit, ask=self.ask_pairing, say=self.say, only_looking=waiting)
                if link is not None:
                    self.pair_trouble = None
            except PairingFailed as error:
                print("Bluetooth: %s; asking again in %d s" % (error, PAIR_HOLD))
                self.pair_trouble = str(error)
                self.ble_wait_until = time.monotonic() + PAIR_HOLD
                link = None
            except Exception as error:
                print("Bluetooth:", str(error) or "no answer (%s)" % type(error).__name__)
                link = None
            if link is not None:
                info = await hello(link)
                if info:
                    return link, info
                print("Bluetooth: connected, but the eyes didn't answer")
                await link.close()
        return None, None

    async def connect(self):
        """Find the eyes; True if connected."""
        self.link, self.info = await self.open_link()
        if self.link is None:
            return False
        self.reader = Reader()
        self.got = set()
        self.now_sent = self.cover_sent = None
        self.poll_at = 0.0
        self.forgotten = False
        return True

    async def drop(self):
        if self.link is not None:
            try:
                await self.link.close()
            except Exception:
                pass
        self.link = self.info = None
        self.on_change()

    def _forgotten(self):
        """The eyes said FORGET: stop connecting until a unit is picked again."""
        self.forgotten = False
        self.paused = True
        self.unit = None
        self.song = None
        print("The eyes asked to be forgotten (Forget device in their menu).")
        if self.on_forget is None:
            self.stopping = True
        else:
            self.on_forget()

    async def run(self, once_test=False):
        last = None
        while not self.stopping:
            if self.reconnect_asked:
                self.reconnect_asked = False
                await self.drop()
            if self.forgotten:
                # Drop this computer's side of the Bluetooth pairing too (Windows
                # and Linux; on a Mac, remove it in System Settings > Bluetooth
                # if it's listed there), so the next pairing starts clean.
                client = getattr(self.link, "client", None)
                if client is not None and sys.platform != "darwin":
                    try:
                        await client.unpair()
                    except Exception as error:
                        print("Bluetooth: couldn't remove the pairing here (%s)" % error)
                await self.drop()
                self._forgotten()
                continue
            if self.paused:
                self.say("Forgotten by the eyes: pick your unit in My eyes to connect again")
                self.refuse_requests("Not connected: pick your unit in My eyes first.")
                await asyncio.sleep(0.5)
                continue
            if self.link is None:
                if self.pair_trouble is None:
                    self.say("Looking for the eyes...")
                if not await self.connect():
                    self.say(self.pair_trouble or "Eyes not found (trying again)")
                    self.refuse_requests("The eyes aren't connected.")
                    for _ in range(20):  # 10 s, but notice new settings sooner
                        if self.stopping or self.reconnect_asked:
                            break
                        await asyncio.sleep(0.5)
                    continue
                self.say("Connected to %s (%s)" % (self.info.get("name"), self.link.name))
                last = None  # (send the current song again)
            try:
                if self.test_asked or once_test:
                    self.test_asked = False
                    song = Song("Test picture", "Companion Eyes", True)
                    await send_cover(self.link, self.info, song, self)
                    print("Sent a test picture.")
                    self.cover_sent = None  # (the real one again, next)
                    if once_test:
                        await self.drop()
                        return
                await self.serve_requests()
                if time.monotonic() >= self.poll_at:
                    self.poll_at = time.monotonic() + POLL
                    song = await now_playing()
                    if song is not None:
                        last = await self.show(song, last)
                if self.version >= 4 and time.monotonic() - self.now_at >= KEEP_ALIVE:
                    await self.send_now(None)  # (keep-alive: the eyes count the app gone after 10 s)
                await self.pump()
            except Exception as error:
                self.say("Lost the eyes (%s)" % error)
                self.refuse_requests("Lost the eyes.")
                await self.drop()
                continue
            # Until the next look: listen for the eyes (button presses) and for new requests.
            while not (self.stopping or self.test_asked or self.reconnect_asked or self.requests
                       or self.forgotten or time.monotonic() >= self.poll_at):
                try:
                    await self.pump()
                except Exception as error:
                    self.say("Lost the eyes (%s)" % error)
                    await self.drop()
                    break
                if self.version >= 4 and time.monotonic() - self.now_at >= KEEP_ALIVE:
                    break
                await asyncio.sleep(0.1)
        await self.drop()

    async def configure(self, changes):
        """(Command line.) Connect, send settings, say what happened."""
        self.say("Looking for the eyes...")
        if not await self.connect():
            print("Eyes not found.")
            return False
        print("Connected to %s (%s)" % (self.info.get("name"), self.link.name))
        try:
            ok, why = await self.send_settings(changes)
        finally:
            await self.drop()
        print(("Done. " if ok else "Not done: ") + why)
        return ok

    async def control_once(self, do):
        """(Command line, for trying it out.) Press the player's button as if the eyes asked."""
        song = await now_playing()
        self.song = song
        return await control(do, song)


async def main():
    parser = argparse.ArgumentParser(description="Album covers on the eyes (Companion Eyes %s)" % APP_VERSION)
    parser.add_argument("--usb", action="store_true", help="cable only")
    parser.add_argument("--bluetooth", action="store_true", help="Bluetooth only")
    parser.add_argument("--port", help="the board's serial port, if it isn't found by itself")
    parser.add_argument("--unit", help="which unit over Bluetooth, e.g. eyes-1A2B (shown in its serial console)")
    parser.add_argument("--list", action="store_true", help="list the units in Bluetooth range and stop")
    parser.add_argument("--test", action="store_true", help="send a test picture and stop")
    parser.add_argument("--now", action="store_true", help="show what's playing (as the app sees it) and stop")
    parser.add_argument("--set-timer", type=float, metavar="MINUTES", help="the eyes' Timer length, then stop")
    parser.add_argument("--set-pomodoro", metavar="WORK,BREAK,LONG,ROUNDS",
                        help="the eyes' Pomodoro: minutes of focus, break, long break, and rounds, e.g. 25,5,15,4")
    parser.add_argument("--set-wifi", metavar="NAME", help="the Wi-Fi the eyes use for new faces (asks for the "
                                                           "password; USB cable only)")
    parser.add_argument("--control", choices=("toggle", "next", "previous"),
                        help="press this player button here, as the eyes would, and stop")
    parser.add_argument("--version", action="version", version="Companion Eyes %s" % APP_VERSION)
    args = parser.parse_args()

    if args.now:
        song = await now_playing()
        if song is None or not song.title:
            print("Nothing playing (that the app can see).")
        else:
            print("%s: %s - %s (cover: %s)" % ("Playing" if song.playing else "Paused", song.title, song.artist,
                                               "%d bytes" % len(song.art) if song.art else "none"))
        return
    if args.list:
        units = await BleLink.scan()
        print("\n".join(name for name, _ in units) or "No units found over Bluetooth.")
        return
    if args.control:
        print("Done." if await Engine().control_once(args.control) else "No player to control.")
        return
    changes = {}
    try:
        if args.set_timer is not None:
            changes["timer"] = {"minutes": args.set_timer}
        if args.set_pomodoro:
            parts = [p.strip() for p in args.set_pomodoro.split(",")]
            if len(parts) != 4:
                parser.error("--set-pomodoro wants four numbers, e.g. 25,5,15,4")
            changes["pomodoro"] = dict(zip(("work", "break", "long_break", "rounds"), parts))
        if args.set_wifi is not None:
            import getpass

            changes["wifi"] = {"ssid": args.set_wifi,
                               "password": getpass.getpass("Password for %s (Enter for none): " % args.set_wifi)}
        changes = check_settings(changes)
    except ValueError as error:
        parser.error(str(error))
    mode = "usb" if args.usb else "bluetooth" if args.bluetooth else "auto"
    if changes:
        if "wifi" in changes and mode == "auto":
            mode = "usb"  # (Wi-Fi goes by cable only)
        ok = await Engine(mode, args.unit, args.port).configure(changes)
        sys.exit(0 if ok else 1)
    engine = Engine(mode, args.unit, args.port)
    await engine.run(once_test=args.test)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--ask-pairing":  # (the pairing question's own window)
        pairing_window(sys.argv[2], sys.argv[3])
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
