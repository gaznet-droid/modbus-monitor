#!/bin/sh
# Wi-Fi recovery, logs kept across restarts, Wi-Fi power saving off. Run on the Pi with sudo.
# Does not drop the Wi-Fi: power saving changes at the next join.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo on the Pi"; exit 1; }
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
sh -n "$HERE/modpi-wifi-recover.sh"
install -m 0755 "$HERE/modpi-wifi-recover.sh" /usr/local/sbin/modpi-wifi-recover
install -m 0644 "$HERE/modpi-wifi-recover.service" "$HERE/modpi-wifi-recover.timer" /etc/systemd/system/
install -d -m 0755 /etc/systemd/journald.conf.d /etc/NetworkManager/conf.d
install -m 0644 "$HERE/conf/60-modpi-journal.conf" /etc/systemd/journald.conf.d/
install -m 0644 "$HERE/conf/60-modpi-wifi.conf" /etc/NetworkManager/conf.d/
systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/modpi-wifi-recover.service /etc/systemd/system/modpi-wifi-recover.timer
systemctl restart systemd-journald
journalctl --flush
nmcli general reload conf
systemctl enable --now modpi-wifi-recover.timer
echo "Installed: Wi-Fi recovery, saved logs, Wi-Fi power saving off."
