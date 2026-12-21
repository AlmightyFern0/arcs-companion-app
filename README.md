**Colleagues:** download the app from the [Companion Eyes download page](https://github.com/AlmightyFern0/arcs-companion-app/releases/latest) and follow [INSTALL.md](INSTALL.md). The rest of this page is for whoever builds and maintains the app.

## Building the downloads
Put this folder in a GitHub repo (the workflow is in `.github/workflows/build.yml`). Push a tag such as `companion-v2.0`, and GitHub builds the Mac app, the Windows .exe and the Linux package and attaches them to a Release. You can also run it by hand from the Actions tab. The apps are not code-signed, so people see a one-time warning (see INSTALL.md). For a wide rollout, signing them (an Apple Developer ID, and a Windows code-signing certificate) removes those warnings.

The tray app is `eyes_companion_app.py`; `eyes_companion.py` is the engine and still works from a terminal with the options below. The app's version is `APP_VERSION` at the top of `eyes_companion.py` (shown at the bottom of the tray menu); raise it with each release and use the same number in the tag.

**Version 2.0** (goes with the v18 eyes, the ones with the swipe menu):
- tells the eyes what's playing, paused or not (their gorilla wears headphones and dances while music plays; their Music page shows the cover);
- the eyes' Music page buttons (tap = play/pause, swipe up/down = next/previous) play, pause and skip the song on this computer;
- **Settings (timers, Wi-Fi)...** in the tray menu: the Pomodoro and Timer lengths, and the Wi-Fi the eyes use to look for new faces (Wi-Fi only by USB cable);
- when someone uses **Forget device** on the eyes, the app forgets that unit and stops connecting until a unit is picked again.
- Bluetooth is paired and encrypted: the first time, both screens show the same 6-digit code (see "Bluetooth pairing" below);
- settings go to the eyes only when you click **Done** in the Settings window.
Older eyes (v17 and before) still get covers as before; the new parts need v18 eyes.

# Companion app: album covers on the eyes

When a new song starts on your computer, the eyes show its cover, with the
title and artist, for a few seconds (`COVER_SECONDS` in `code.py`), then
come back. A touch hides it sooner. Pausing or stopping the music hides it
too. While the eyes are asleep they don't show it; a song that started
meanwhile shows once they're woken.

It works over the **USB cable** (when the eyes are plugged into this
computer) or **Bluetooth** (no cable, no network setup). With both
available, the cable wins.

## Install (once)

You need Python 3.9 or later.

```
pip install -r requirements.txt
```

| | Apple Music | Spotify | TIDAL | The system's own player |
|---|---|---|---|---|
| **macOS** | yes | yes | yes, after `setup_mac.sh` | Music (yes); browsers, after `setup_mac.sh` |
| **Windows** | yes (the Apple Music app) | yes | yes | Media Player, browsers |
| **Linux** | in the browser (music.apple.com) | yes | tidal-hifi, or in the browser | Rhythmbox, Elisa, Lollypop... (any MPRIS player) |

- **macOS:** since macOS 15.4, apps can't read the menu bar's Now Playing
  directly, so the app uses
  [mediaremote-adapter](https://github.com/ungive/mediaremote-adapter)
  (BSD-3-Clause), which goes through the system's own perl. Set it up once:
  install the Xcode command line tools (`xcode-select --install`) and CMake
  (`brew install cmake`), then run `bash setup_mac.sh` in this folder.
  Without it, only Music and Spotify work (through AppleScript; the first
  time, macOS asks whether Terminal may control them: say OK). macOS also
  asks for Bluetooth access the first time Bluetooth is used.
- **Windows:** also `pip install winrt-Windows.Media.Control winrt-Windows.Storage.Streams winrt-Windows.Foundation`.
  Anything that shows in the Windows media controls works.
- **Linux:** also `sudo apt install playerctl` (or your distribution's
  package). Any MPRIS player works; there's no Apple Music app or official
  TIDAL app for Linux, but their web players in Chrome or Firefox show up
  as MPRIS players too.

Check with `python3 eyes_companion.py --now` while music plays: it prints
what the app sees.

## Run

```
python3 eyes_companion.py            # cable if plugged in, else Bluetooth
python3 eyes_companion.py --test     # send a test picture, to check the link
python3 eyes_companion.py --list     # the units in Bluetooth range
python3 eyes_companion.py --unit eyes-1A2B   # pick your unit (in an office full of them)
python3 eyes_companion.py --set-timer 10            # the eyes' Timer: 10 minutes
python3 eyes_companion.py --set-pomodoro 25,5,15,4  # Pomodoro: focus, break, long break (minutes), rounds
python3 eyes_companion.py --set-wifi "office wifi"  # asks for the password; by USB cable only
python3 eyes_companion.py --control next            # try the player buttons here (toggle, next, previous)
```

The `--set-...` options connect, send, print what the eyes answered
("Done. Saved on the eyes." or why not) and stop. The eyes keep the
settings in `/config.json` on their drive. If the drive is in dev mode
they use them until they restart but can't write them down (the answer
says so). The Wi-Fi from the app comes before the one in `settings.toml`.

Each unit's Bluetooth name (`eyes-XXXX`) is printed in its serial console at
start-up ("Companion app: listening over USB and Bluetooth (as eyes-1A2B)").
**In the office, always use `--unit`**, or the app takes the first unit it
finds, which may be your neighbour's.

To have it start with the computer: macOS, add it to Login Items via a small
Automator app or a launchd agent; Windows, a shortcut to
`pythonw eyes_companion.py --unit eyes-XXXX` in `shell:startup`; Linux, your
desktop's "Startup Applications".

## How it works

The app makes the picture itself (320 x 320, round, the cover with the
title and artist, turned the right way for the unit's `USB_SIDE`) and sends
it as a JPEG. The board only decodes and shows it. Messages are checked
(CRC-32), so a damaged one is dropped and the next song's comes through.
Over the cable it shares the board's one USB serial port with the REPL
(the ESP32-S3 has no USB room for a second one), sending each message as a
line of text ("EYE1:" and base64), so it never holds a Ctrl-C. Only one
program can use the port at a time: **close the serial console (miniterm)
while the app runs over the cable**, or use `--bluetooth`. The protocol is described at the top of
`companion.py` on the board.

## Play, pause, next, previous from the eyes

| | How |
|---|---|
| **macOS** | through the menu bar's Now Playing with the helper from `setup_mac.sh` (any player); without it, Spotify or Music through AppleScript |
| **Windows** | the Windows media controls (the same player the cover came from); if that fails, the keyboard's media keys |
| **Linux** | `playerctl` (the same player the cover came from) |

## Settings sent to the eyes

| Setting | Range |
|---|---|
| Pomodoro focus / short break / long break | 1-180 / 1-60 / 1-120 minutes |
| Pomodoro rounds before the long break | 1-12 |
| Timer | 1-600 minutes |
| Wi-Fi name / password | up to 32 characters / 8-63 characters, or none |

Nothing is sent until you click **Done** in the Settings window (it
confirms these are the settings you want); **Cancel** or closing the
window sends nothing, and the app never sends settings by itself when it
connects. The Wi-Fi password only travels over the USB cable: the eyes
refuse Wi-Fi sent over Bluetooth (the rest is still saved), even though
the link is now paired and encrypted. The app never writes the password
down (only the Wi-Fi name, to show it next time).

## Bluetooth pairing (v18 eyes)

With `BLUETOOTH_ENCRYPT = "code"` in the eyes' `code.py` (the default),
the eyes' Bluetooth channel can only be used over an encrypted link
from a computer that has paired with them, using LE Secure Connections
"numeric comparison": both screens show the same 6-digit code, and the
person says yes on both. That keeps out other computers and anyone
listening in or sitting in between. It happens once per computer; the
pairing is remembered on both sides (until **Forget device**).

On the eyes, the code shows full screen ("Pair with this computer?",
"123 456", "Tap to accept"): a tap accepts, a swipe or 30 seconds with
no answer turns it down. On the computer:

| | What you see | How the app does it |
|---|---|---|
| **macOS** | macOS's own Bluetooth pop-up with the code: click **Connect** | macOS has no "pair now" for apps; it pairs by itself when the app subscribes to the eyes' channel, and shows its own pop-up |
| **Windows** | a small Companion Eyes window with the code: click **Yes** | our own pairing (`pair_windows`): bleak's `pair()` only takes "confirm only" (Just Works) and would accept without showing a code, which the eyes refuse. We pair through WinRT's custom pairing with "confirm PIN match" and ask with a message box |
| **Linux** | a small Companion Eyes window with the code: click **Yes**. If that can't be set up, the desktop's own Bluetooth pop-up (GNOME, KDE) asks; with no desktop, `bluetoothctl` asks "Confirm passkey 123456 (yes/no)" | our own BlueZ agent (`DisplayYesNo`) on bleak's D-Bus connection, then `pair()`. BlueZ asks the agent of the program that started pairing first |

From a terminal, the code is asked in the terminal (`y` + Enter).
A turned-down pairing makes the app wait 2 minutes (`PAIR_HOLD`) before
trying again, so it doesn't pester. **Forget device** on the eyes erases
their pairings, and the app removes its side too (`unpair()` on Windows
and Linux; on a Mac, remove `eyes-XXXX` in System Settings > Bluetooth
if it's listed there). `BLUETOOTH_ENCRYPT = "simple"` pairs without a
code (encrypted, no check), `"off"` is the old open link; the app
handles all three.

## Limits for now

- Pairing has been checked against the CircuitPython 11.0.0 and bleak
  3.1 sources and with fakes only, not yet on a real board with each
  computer (see the eyes' report).
- It looks at what's playing every 2 seconds, so a cover can come up to 2
  seconds after the song starts.
