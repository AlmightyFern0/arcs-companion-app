# Installing Companion Eyes (no terminal needed)

Companion Eyes shows the album cover of the song you're playing on your desk eyes, lets the
eyes play, pause and skip your music, and sends them your timer lengths and Wi-Fi.
It sits quietly in the menu bar (Mac) or system tray (Windows, Linux).

Already have an older version? Quit it (tray icon > **Quit**) and install this one the same way,
over the old one. Your choices are kept.

## 1. Download
Get the file for your computer (these links always give the newest version), or open the [Companion Eyes download page](https://github.com/AlmightyFern0/arcs-companion-app/releases/latest):
- **Mac:** [`Companion-Eyes-macOS.zip`](https://github.com/AlmightyFern0/arcs-companion-app/releases/latest/download/Companion-Eyes-macOS.zip)
- **Windows:** [`Companion-Eyes-Windows.zip`](https://github.com/AlmightyFern0/arcs-companion-app/releases/latest/download/Companion-Eyes-Windows.zip)
- **Linux:** [`Companion-Eyes-Linux.tar.gz`](https://github.com/AlmightyFern0/arcs-companion-app/releases/latest/download/Companion-Eyes-Linux.tar.gz)

## 2. Install
**Mac**
1. Double-click the zip. Drag **Companion Eyes** into your **Applications** folder.
2. Open it. The first time, macOS may say it can't check the app. Click **Done**, open
   **System Settings > Privacy & Security**, scroll down and click **Open Anyway**.
3. Allow **Bluetooth** when asked, and allow it to control **Music** / **Spotify** if asked.

**Windows**
1. Right-click the zip, choose **Extract All**, and move **Companion Eyes.exe** somewhere
   handy (for example Documents).
2. Double-click it. If Windows shows "Windows protected your PC", click **More info**,
   then **Run anyway**.

**Linux**
1. Extract the file, then double-click **install-linux.sh** (or choose "Run as program").
2. Open **Companion Eyes** from your applications menu.

## 3. Use it
Click the little eyes icon in the menu bar / tray:
- **My eyes:** click *Look for units nearby*, then pick your unit (its name looks like `eyes-D28A`).
  In the office, always pick your own, so you don't send covers to a colleague's desk.
- **Connect by:** *Cable or Bluetooth* uses the USB cable when plugged in, otherwise Bluetooth.
- **Send a test picture:** checks everything works.
- **Settings (timers, Wi-Fi)...:** opens a small window (see below).
- **Start when I log in:** tick it once, and you never need to open it again.

Play a song in Apple Music, Spotify, TIDAL or your computer's player: the gorilla puts on its
headphones and dances along. Double-tap the eyes (or pick **Music** in their menu) to see the
cover: tap it to play or pause, swipe up or down for the next or previous song. Swipe right to go
back; the music keeps playing. (Older eyes, before v18, show the cover for 10 seconds instead.)

## 4. Timers and Wi-Fi (Settings)
Click the icon, then **Settings (timers, Wi-Fi)...**:
- **Pomodoro:** how long you focus, the short and long breaks, and how many rounds before the
  long break (normally 25, 5, 15 and 4).
- **Timer:** how many minutes the plain timer counts down.
- **Wi-Fi:** the network name and password the eyes use to look for new faces.
  **Plug the eyes into your computer with the USB cable for this one:** over Bluetooth the
  password isn't private enough, so it's only sent over the cable. Leave the name empty to keep
  the Wi-Fi the eyes already have. Wi-Fi that asks for a user name as well as a password (some
  company networks) doesn't work.

Nothing is sent while you type. Click **Done** to confirm: only then are the settings sent to the
eyes, and the window says **Saved on the eyes.** (and closes), or what went wrong (it stays
open so you can fix it). **Cancel**, or closing the window, sends nothing.
On the eyes, start a timer from their menu (hold a finger on the face for 1.5 seconds).

## 5. Pairing over Bluetooth (once)
The first time the app connects to your eyes over Bluetooth, the computer and the eyes pair, so
that only your computer can talk to them and nobody can listen in. **Both screens show the same
6-digit code** (for example 123 456):
- **On the eyes:** "Pair with this computer?" and the code. If it's the same code as on the
  computer, **tap the eyes** to accept. Swipe to say no. If you do nothing for 30 seconds, it's a no.
- **Mac:** macOS shows its own Bluetooth pop-up with the code. Click **Connect** (or **Pair**).
- **Windows:** the app shows a small window with the code. Click **Yes**.
- **Linux:** the app shows a small window with the code (click **Yes**). On some desktops your
  system's own Bluetooth pop-up asks instead: click **Confirm**. Without a desktop, run
  `bluetoothctl`, and type `yes` when it asks "Confirm passkey 123456".

Say yes on both: the computer and the eyes. You only do this once; after that they find each other
by themselves. If you said no by mistake, tap **Look for devices nearby** in the eyes' menu and the
app asks again (or pick your unit again in **My eyes**). The USB cable never needs pairing.

## 6. Forget device
**Forget device** in the eyes' menu makes the eyes and the app forget each other (handy before
giving the eyes to someone else). The app then stops connecting: to connect again, click the
icon > **My eyes** and pick your unit; you'll pair again (with a new code). On a Mac, if it won't
pair again, open **System Settings > Bluetooth**, and if your unit (`eyes-XXXX`) is listed there,
choose **Forget This Device**, then try again.

## If something doesn't work
- **"Eyes not found":** make sure the eyes are on and nearby, or plugged in by cable.
  Only one program can use the cable at a time, so close any serial console.
- **No covers on a Mac with TIDAL or a browser:** the Mac download includes a helper for
  that; if it still doesn't show, tell the person who set up your unit.
- **Play/pause on the eyes does nothing (Mac):** the first time, macOS asks whether Companion
  Eyes may control Music or Spotify: say OK (or allow it in **System Settings > Privacy &
  Security > Automation**).
- **"Wi-Fi not sent":** plug the eyes into this computer with the USB cable and send again.
- **"These eyes need the new software":** the eyes are an older version; the timers and Wi-Fi
  settings need the v18 eyes. Covers still work.
- **"Forgotten by the eyes":** someone used Forget device: pick your unit again in **My eyes**.
- **"Pairing with eyes-XXXX was turned down or didn't finish":** the code was turned down (or not
  answered in 30 seconds) on the eyes or on the computer. To try again at once, open the eyes' menu
  and tap **Look for devices nearby**; check the codes match and say yes on both. (By itself the app
  asks again after 2 minutes.)
- **"eyes-XXXX no longer knows this computer":** the eyes forgot this computer, but it still has the
  old pairing. In the computer's Bluetooth settings, forget `eyes-XXXX`, then try again.
- **The eyes aren't in the Mac's Bluetooth settings:** that's normal before pairing. They're found from
  this app, not from there.
- **The code never shows:** make sure only one program is connecting to the eyes, and that your
  computer's Bluetooth is on. Plugging in the USB cable always works, without pairing.
