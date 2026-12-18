#!/bin/sh
# Installs Companion Eyes for this user: the app in ~/.local/bin and an entry
# in the applications menu. Double-click it in the file manager, or run it.
set -e
cd "$(dirname "$0")"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons"
cp companion-eyes "$HOME/.local/bin/"
chmod +x "$HOME/.local/bin/companion-eyes"
cp icon.png "$HOME/.local/share/icons/companion-eyes.png"
cat > "$HOME/.local/share/applications/companion-eyes.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Companion Eyes
Comment=Album covers on your desk eyes
Exec=$HOME/.local/bin/companion-eyes
Icon=$HOME/.local/share/icons/companion-eyes.png
Categories=AudioVideo;Utility;
DESK
command -v playerctl >/dev/null || echo "Also install playerctl (for example: sudo apt install playerctl)."
echo "Installed: find Companion Eyes in your applications menu."
