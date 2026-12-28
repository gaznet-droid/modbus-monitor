#!/bin/sh
# Put the Pi back on the Wi-Fi when NetworkManager has given up. Run as root every two
# minutes by modpi-wifi-recover.timer.
#
# On 27 December 2026 the Pi restarted, never joined the house Wi-Fi and stayed offline until
# someone restarted it by hand. A refused first join (router still starting) can make
# NetworkManager block the profile for good; asking for it by name clears that block.
#
# Healthy means: Wi-Fi connected and the router answers. A dead internet line is not our
# fault and is left alone. Steps, by how long it has been down:
#   straight away   ask for each saved Wi-Fi, best priority first
#   10 minutes      restart NetworkManager, then again every 10 minutes
#   30 minutes      restart the Pi, then not again until 6 hours after that start
# Uses time since boot, never the clock: the Pi has no clock battery and is wrong offline.
set -eu

IFACE=${WIFI_IFACE:-wlan0}
RUN=${WIFI_RUN:-/run/modpi-wifi}          # cleared by a restart
KEEP=${WIFI_KEEP:-/var/lib/modpi-wifi}    # survives a restart
UPTIME=${WIFI_UPTIME:-/proc/uptime}
RESTART_NM_AFTER=600
REBOOT_AFTER=1800
REBOOT_GAP=21600

log() { echo "modpi-wifi: $*"; }
up() { cut -d. -f1 "$UPTIME"; }
state() { nmcli -g GENERAL.STATE device show "$IFACE" 2>/dev/null | cut -d' ' -f1; }
healthy() {
    [ "$(state)" = 100 ] || return 1
    gw=$(nmcli -g IP4.GATEWAY device show "$IFACE" 2>/dev/null)
    [ -n "$gw" ] || return 1
    ping -q -c 3 -W 2 -I "$IFACE" "$gw" >/dev/null 2>&1
}

mkdir -p "$RUN" "$KEEP"
now=$(up)

if healthy; then
    if [ -e "$RUN/since" ]; then
        log "back online after $((now - $(cat "$RUN/since"))) seconds"
    fi
    rm -f "$RUN/since" "$RUN/nm" "$KEEP/restarted"
    exit 0
fi

[ -e "$RUN/since" ] || echo "$now" > "$RUN/since"
down=$((now - $(cat "$RUN/since")))
log "Wi-Fi is not working (state $(state || true), down $down seconds)"

if [ "$down" -ge "$REBOOT_AFTER" ] && { [ ! -e "$KEEP/restarted" ] || [ "$now" -ge "$REBOOT_GAP" ]; }; then
    log "restarting the Pi"
    : > "$KEEP/restarted"
    sync
    systemctl reboot
    exit 0
fi

if [ "$down" -ge "$RESTART_NM_AFTER" ]; then
    last=$(cat "$RUN/nm" 2>/dev/null || echo 0)
    if [ $((now - last)) -ge "$RESTART_NM_AFTER" ]; then
        log "restarting NetworkManager"
        echo "$now" > "$RUN/nm"
        systemctl restart NetworkManager
        exit 0
    fi
fi

# Best priority first, by UUID so a name with spaces or colons is safe.
nmcli -t -f AUTOCONNECT,TYPE,AUTOCONNECT-PRIORITY,UUID connection show |
    sed -n 's/^yes:802-11-wireless://p' | sort -t: -k1,1nr | cut -d: -f2 > "$RUN/profiles"
while read -r uuid; do
    if nmcli -w 30 connection up uuid "$uuid" ifname "$IFACE" </dev/null >/dev/null 2>&1; then
        log "rejoined with profile $uuid"
        break
    fi
    log "could not join with profile $uuid"
done < "$RUN/profiles"
