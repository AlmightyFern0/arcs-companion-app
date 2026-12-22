#!/bin/bash
# Runs this app straight from its folder on a Mac, to try it before it's
# published (nothing is installed over the normal app). In Terminal:
#   bash try-on-mac.sh
# The first time it takes a minute: it makes its own Python folder in
# ~/.venvs/companion-eyes. Stop it with Quit in its menu, or Ctrl-C.
set -e
cd "$(dirname "$0")"
if pgrep -x "Companion Eyes" >/dev/null; then
  echo "The normal Companion Eyes app is running: quit it first (its icon > Quit), then run this again."
  exit 1
fi
command -v python3 >/dev/null || { echo "Python is missing: get it from https://www.python.org/downloads/"; exit 1; }
VENV="$HOME/.venvs/companion-eyes"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --disable-pip-version-check -r requirements.txt
echo "Companion Eyes (test copy) is starting: look for its icon in the menu bar."
exec "$VENV/bin/python" eyes_companion_app.py
