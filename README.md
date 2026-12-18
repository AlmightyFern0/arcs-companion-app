**Colleagues:** download the app from the [Companion Eyes download page](https://github.com/AlmightyFern0/arcs-companion-app/releases/tag/companion-v1.0) and follow [INSTALL.md](INSTALL.md). The rest of this page is for whoever builds and maintains the app.

## Building the downloads
Put this folder in a GitHub repo (the workflow is in `.github/workflows/build.yml`). Push a tag such as `companion-v1.0`, and GitHub builds the Mac app, the Windows .exe and the Linux package and attaches them to a Release. You can also run it by hand from the Actions tab. The apps are not code-signed, so people see a one-time warning (see INSTALL.md). For a wide rollout, signing them (an Apple Developer ID, and a Windows code-signing certificate) removes those warnings.

The tray app is `eyes_companion_app.py`; `eyes_companion.py` is the engine and still works from a terminal with the options below.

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
```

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

## Limits for now

- Bluetooth isn't paired or protected: anyone running the app nearby with
  `--unit` set to your unit could send a picture to it.
- It looks at what's playing every 2 seconds, so a cover can come up to 2
  seconds after the song starts.
