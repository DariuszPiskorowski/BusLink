#!/bin/sh
set -eu

if [ "$(id -un)" != pi ] || [ "$HOME" != /home/pi ]; then
    echo "Run as pi with HOME=/home/pi." >&2
    exit 1
fi
if [ ! -x "$HOME/.venvs/buslink/bin/buslink-gui" ]; then
    echo "BusLink GUI is missing from $HOME/.venvs/buslink/bin." >&2
    exit 1
fi

launcher_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
data_dir=${XDG_DATA_HOME:-"$HOME/.local/share"}
applications="$data_dir/applications"
icons="$data_dir/icons/hicolor/scalable/apps"

install -D -m 755 "$launcher_dir/buslink-launch" "$HOME/.local/bin/buslink-launch"
install -D -m 644 "$launcher_dir/../../host/buslink/gui/buslink.svg" "$icons/buslink.svg"
install -D -m 644 "$launcher_dir/buslink.desktop" "$applications/buslink.desktop"
if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$applications/buslink.desktop"
fi
