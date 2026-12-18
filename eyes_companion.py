#!/usr/bin/env python3
"""Companion app for the eyes: shows the album cover of the song playing on
this computer on the eyes' screen, over the USB cable or Bluetooth.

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

Needs: pip install pillow pyserial bleak
  Windows also: pip install winrt-Windows.Media.Control winrt-Windows.Storage.Streams winrt-Windows.Foundation
  Linux also: playerctl (sudo apt install playerctl)
See README.md next to this file.
"""

import argparse
import asyncio
import binascii
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

# --- the messages (the same as companion.py on the board) ---
MAGIC = b"EYE1"
HELLO, COVER, HIDE, PART, GOT, LINE = 1, 3, 4, 5, 6, 7
PART_SIZE = 2048
HEADER = 13
SERVICE = "3b5e0001-6c1d-4e2a-9f3e-6b7a8c9d0e1f"
CHANNEL = "3b5e0002-6c1d-4e2a-9f3e-6b7a8c9d0e1f"
BOARD_NAMES = ("Waveshare", "CircuitPython", "ESP32-S3", "AMOLED")  # (how the board's USB port describes itself)
POLL = 2.0  # seconds between looks at what's playing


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
    def __init__(self, title, artist, playing, art=None, art_url=None):
        self.title = title or ""
        self.artist = artist or ""
        self.playing = playing
        self.art = art  # image bytes, or None
        self.art_url = art_url

    def key(self):
        return (self.title, self.artist, self.playing, self.art is not None or bool(self.art_url))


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
            return "spotify" & linefeed & (name of t) & linefeed & (artist of t) & linefeed & (artwork url of t)
        end if
    end tell
end if
if application "Music" is running then
    tell application "Music"
        if player state is playing then
            set t to current track
            set out to "music" & linefeed & (name of t) & linefeed & (artist of t) & linefeed
            try
                set d to raw data of artwork 1 of t
                set f to open for access (POSIX file "%s") with write permission
                set eof f to 0
                write d to f
                close access f
                set out to out & "%s"
            end try
            return out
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
    return Song(info.get("title"), info.get("artist"), bool(info.get("playing")), art=art)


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
    if source == "spotify":
        return Song(title, artist, True, art_url=where)
    art = None
    if where:
        try:
            with open(where, "rb") as f:
                art = f.read()
        except OSError:
            pass
    return Song(title, artist, True, art=art)


async def now_playing_windows():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
    )
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions

    manager = await Manager.request_async()
    # Every player that shows in the media controls (Apple Music, Spotify,
    # TIDAL, Media Player, browsers...): the one playing, else the current one.
    sessions = list(manager.get_sessions())
    session = next((x for x in sessions if x.get_playback_info().playback_status == Status.PLAYING), None) \
        or manager.get_current_session()
    if session is None:
        return Song("", "", False)
    props = await session.try_get_media_properties_async()
    playing = session.get_playback_info().playback_status == Status.PLAYING
    art = None
    if playing and props.thumbnail is not None:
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
    return Song(props.title, props.artist, playing, art=art)


def now_playing_linux():
    """Every MPRIS player (playerctl --all-players): the first one playing."""
    try:
        out = subprocess.run(
            ["playerctl", "--all-players", "metadata", "--format",
             "{{status}}\t{{title}}\t{{artist}}\t{{mpris:artUrl}}"],
            capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        print("playerctl isn't installed (sudo apt install playerctl)")
        return None
    songs = []
    for line in out.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4:
            status, title, artist, url = parts[:4]
            songs.append(Song(title, artist, status == "Playing", art_url=url))
    playing = [x for x in songs if x.playing]
    return playing[0] if playing else Song("", "", False)


async def now_playing():
    if sys.platform == "darwin":
        song = now_playing_mac()
    elif sys.platform.startswith("win"):
        song = await now_playing_windows()
    else:
        song = now_playing_linux()
    if song is not None and song.playing and song.art is None and song.art_url:
        song.art = _fetch(song.art_url)
    return song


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


class BleLink:
    name = "Bluetooth"

    def __init__(self, client, unit):
        self.client = client
        self.where = unit
        self.inbox = bytearray()

    @staticmethod
    async def scan(seconds=6.0):
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=seconds, service_uuids=[SERVICE], return_adv=True)
        units = []
        for device, adv in found.values():
            if SERVICE in [u.lower() for u in adv.service_uuids]:
                units.append((adv.local_name or device.name or device.address, device))
        return sorted(units, key=lambda u: u[0])

    @classmethod
    async def connect(cls, unit=None):
        from bleak import BleakClient

        units = await cls.scan()
        if unit:
            units = [u for u in units if u[0].lower() == unit.lower()]
        if not units:
            return None
        name, device = units[0]
        client = BleakClient(device)
        await client.connect()
        link = cls(client, name)
        await client.start_notify(CHANNEL, lambda _, data: link.inbox.extend(data))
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
    """Ask the board what it wants: {"size", "rotation", "name"}."""
    reader = Reader()
    await link.send(pack(HELLO))
    end = time.monotonic() + 3
    while time.monotonic() < end:
        for kind, payload in reader.feed(await link.receive()):
            if kind == HELLO:
                return json.loads(payload)
        await asyncio.sleep(0.05)
    return None


async def send_whole(link, kind, data):
    """Send a message in small pieces, each one answered (GOT) before the
    next, and sent again if the answer doesn't come: nothing is lost over a
    busy cable or radio. (Boards from version 2.)"""
    pieces = [data[i:i + PART_SIZE] for i in range(0, len(data), PART_SIZE)] or [b""]
    reader = Reader()
    for index, piece in enumerate(pieces):
        for attempt in range(6):
            await link.send(pack(PART, struct.pack("<HHB", index, len(pieces), kind) + piece))
            end = time.monotonic() + 3
            got = False
            while not got and time.monotonic() < end:
                for k, payload in reader.feed(await link.receive()):
                    if k == GOT and len(payload) >= 2 and struct.unpack("<H", payload[:2])[0] == index:
                        got = True
                if not got:
                    await asyncio.sleep(0.01)
            if got:
                break
            print("Piece %d of %d not answered, sending it again" % (index + 1, len(pieces)))
        else:
            raise OSError("the eyes stopped answering (piece %d of %d)" % (index + 1, len(pieces)))


async def send_cover(link, info, song):
    """Make the cover for this board and send it (with any rolling lines
    first). Returns its size in bytes."""
    version = info.get("version", 1)
    jpeg, lines = make_picture(song, info["size"], info["rotation"], rolling=version >= 3)
    if version < 2:
        await link.send(pack(COVER, jpeg))
        return len(jpeg)
    for line in lines:
        await send_whole(link, LINE, line)
    await send_whole(link, COVER, jpeg)
    return len(jpeg) + sum(len(line) for line in lines)


class Engine:
    """Keeps the eyes up to date with what's playing: finds the board (cable
    first, then Bluetooth), sends a new cover when the song changes, and
    reconnects when the link drops. Used by the command line (main below)
    and by the menu-bar/tray app (eyes_companion_app.py).

    link: "auto", "usb" or "bluetooth"; unit: a unit's Bluetooth name, or
    None for the first one found."""

    def __init__(self, link="auto", unit=None, port=None, on_change=None):
        self.link_mode = link
        self.unit = unit
        self.port = port
        self.on_change = on_change or (lambda: None)  # called when status or song changes
        self.status = "Starting..."
        self.song = None  # the Song playing now, or None
        self.link = self.info = None
        self.test_asked = False
        self.reconnect_asked = False
        self.stopping = False
        self.sent = None  # the last song whose cover was sent

    def say(self, status):
        if status != self.status:
            self.status = status
            print(status)
            self.on_change()

    def settings(self, link=None, unit=None):
        """New choices from the app: reconnect with them."""
        if link is not None:
            self.link_mode = link
        self.unit = unit
        self.reconnect_asked = True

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
            try:
                link = await BleLink.connect(self.unit)
            except Exception as error:
                print("Bluetooth:", error)
                link = None
            if link is not None:
                info = await hello(link)
                if info:
                    return link, info
                await link.close()
        return None, None

    async def drop(self):
        if self.link is not None:
            try:
                await self.link.close()
            except Exception:
                pass
        self.link = self.info = None

    async def run(self, once_test=False):
        last = None
        while not self.stopping:
            if self.reconnect_asked:
                self.reconnect_asked = False
                await self.drop()
            if self.link is None:
                self.say("Looking for the eyes...")
                self.link, self.info = await self.open_link()
                if self.link is None:
                    self.say("Eyes not found (trying again)")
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
                    await send_cover(self.link, self.info, song)
                    print("Sent a test picture.")
                    if once_test:
                        await self.drop()
                        return
                song = await now_playing()
                if song is not None and song.key() != last:
                    last = song.key()
                    self.song = song if song.playing and song.title else None
                    self.on_change()
                    if self.song is not None:
                        print("Now playing: %s - %s (%s; sending over %s)" % (
                            song.title, song.artist, "with cover art" if song.art or song.art_url else "no cover art",
                            self.link.name))
                        sent = await send_cover(self.link, self.info, song)
                        self.sent = "%s - %s" % (song.title, song.artist)
                        print("Sent (%d KB)." % (sent // 1024))
                    else:
                        await self.link.send(pack(HIDE))
                await self.link.receive()  # (nothing to read, but keeps the buffer empty)
            except Exception as error:
                self.say("Lost the eyes (%s)" % error)
                await self.drop()
                continue
            for _ in range(int(POLL / 0.25)):
                if self.stopping or self.test_asked or self.reconnect_asked:
                    break
                await asyncio.sleep(0.25)
        await self.drop()


async def main():
    parser = argparse.ArgumentParser(description="Album covers on the eyes")
    parser.add_argument("--usb", action="store_true", help="cable only")
    parser.add_argument("--bluetooth", action="store_true", help="Bluetooth only")
    parser.add_argument("--port", help="the board's serial port, if it isn't found by itself")
    parser.add_argument("--unit", help="which unit over Bluetooth, e.g. eyes-1A2B (shown in its serial console)")
    parser.add_argument("--list", action="store_true", help="list the units in Bluetooth range and stop")
    parser.add_argument("--test", action="store_true", help="send a test picture and stop")
    parser.add_argument("--now", action="store_true", help="show what's playing (as the app sees it) and stop")
    args = parser.parse_args()

    if args.now:
        song = await now_playing()
        if song is None or not song.playing:
            print("Nothing playing (that the app can see).")
        else:
            print("Playing: %s - %s (cover: %s)" % (song.title, song.artist,
                                                    "%d bytes" % len(song.art) if song.art else "none"))
        return
    if args.list:
        units = await BleLink.scan()
        print("\n".join(name for name, _ in units) or "No units found over Bluetooth.")
        return
    engine = Engine("usb" if args.usb else "bluetooth" if args.bluetooth else "auto", args.unit, args.port)
    await engine.run(once_test=args.test)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
