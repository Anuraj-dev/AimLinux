#!/usr/bin/env bash
# Install the Omarchy shell plugin, pointing it at this checkout's receiver.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dest="$HOME/.config/omarchy/plugins/raja.aimlinux"
mkdir -p "$(dirname "$dest")"
rm -rf "$dest"
cp -r "$here/plugin/raja.aimlinux" "$dest"
sed -i "s#/home/raja/Projects/AimLinux/receiver/aimlinux.py#$here/receiver/aimlinux.py#g" "$dest/manifest.json" "$dest/Service.qml"
omarchy plugin enable raja.aimlinux
omarchy bar put raja.aimlinux --after omarchy.audio || true
omarchy restart shell
echo "Done. Click the pointer icon on the bar to start the receiver."
