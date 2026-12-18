#!/bin/bash
# Sets up mediaremote-adapter (https://github.com/ungive/mediaremote-adapter,
# BSD-3-Clause) next to the companion app, so it can read macOS's Now
# Playing: Apple Music, Spotify, TIDAL, browsers... (since macOS 15.4, apps
# can't read Now Playing directly; this adapter does it through the
# system's own perl, which still may).
# Needs the Xcode command line tools (xcode-select --install) and CMake
# (brew install cmake). Run it once:  bash setup_mac.sh
set -e
cd "$(dirname "$0")"
command -v cmake >/dev/null || { echo "CMake is missing: brew install cmake (or https://cmake.org/download/)"; exit 1; }
xcode-select -p >/dev/null 2>&1 || { echo "The Xcode command line tools are missing: xcode-select --install"; exit 1; }
if [ ! -d mediaremote-adapter ]; then
  git clone --depth 1 https://github.com/ungive/mediaremote-adapter.git
fi
cd mediaremote-adapter
mkdir -p build && cd build
cmake .. >/dev/null
cmake --build . >/dev/null
echo "Built. Test: play a song, then run: python3 eyes_companion.py --now"
