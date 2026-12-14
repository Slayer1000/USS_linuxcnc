#!/usr/bin/env bash
# USS_linuxcnc installieren: kopiert nach /opt/uss_linuxcnc und legt die Befehle
# uss_vfd (HAL-Komponente) und uss_tool (Konsolenwerkzeug) in /usr/local/bin an.
# Aufruf:  sudo ./install.sh          Entfernen:  sudo ./install.sh --remove
set -euo pipefail

DEST=/opt/uss_linuxcnc
BIN=/usr/local/bin
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
    echo "Bitte mit sudo aufrufen: sudo ./install.sh" >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    rm -f "$BIN/uss_vfd" "$BIN/uss_tool"
    rm -rf "$DEST"
    echo "USS_linuxcnc entfernt."
    exit 0
fi

if ! python3 -c "import serial" 2>/dev/null; then
    echo "pyserial fehlt – installiere python3-serial ..."
    if command -v apt-get >/dev/null; then
        apt-get install -y python3-serial
    else
        echo "Bitte pyserial selbst installieren (Paket python3-serial bzw. pip install pyserial)." >&2
        exit 1
    fi
fi

rm -rf "$DEST"
mkdir -p "$DEST"
cp -r "$HERE/uss_linuxcnc" "$HERE/bin" "$DEST/"
chmod 755 "$DEST/bin/uss_vfd" "$DEST/bin/uss_tool"
ln -sf "$DEST/bin/uss_vfd" "$BIN/uss_vfd"
ln -sf "$DEST/bin/uss_tool" "$BIN/uss_tool"

echo "Installiert: $BIN/uss_vfd und $BIN/uss_tool"
user="${SUDO_USER:-}"
if [ -n "$user" ] && ! id -nG "$user" | grep -qw dialout; then
    echo
    echo "Hinweis: $user ist nicht in der Gruppe dialout und darf die serielle Schnittstelle nicht öffnen."
    echo "         sudo usermod -aG dialout $user   – danach einmal ab- und wieder anmelden."
fi
