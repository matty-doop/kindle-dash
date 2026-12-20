#!/bin/sh
# Runs once after each boot (from /etc/upstart/dashboard-autostart.conf).
# Waits for the Kindle to finish booting, then counts down 60 seconds on
# screen. Tapping the screen during the countdown cancels it and leaves the
# normal Kindle running (e.g. to plug it into a computer).
DIR=/mnt/us/dashboard
LOG="$DIR/dashboard.log"
FB=/mnt/us/libkh/bin/fbink
mkdir /tmp/dashboard.autostart 2>/dev/null || exit 0
trap '' HUP TERM INT
log() { echo "$(date) autostart: $*" >> "$LOG"; }
[ -f "$DIR/NOAUTOSTART" ] && { log "NOAUTOSTART present - skipping"; exit 0; }
[ -f "$DIR/DISABLE" ] && { log "DISABLE present - skipping"; exit 0; }

sleep 40                                 # let the home screen come up
log "boot detected - starting in 60s unless the screen is tapped"

# Touchscreen (same rule as loop.sh)
TOUCH=""
for e in /sys/class/input/event*; do
  n=$(cat "$e/device/name" 2>/dev/null)
  case "$n" in *[Tt]ouch*|*_mt*|*-ts|*zforce*|*cyttsp*|*pt_mt*|*[Ee]lan*|*[Cc]ypress*|*goodix*)
    TOUCH=/dev/input/${e##*/}; break ;; esac
done

say() { [ -x "$FB" ] && "$FB" -q -m -h -y -4 -S 3 "$1" >/dev/null 2>&1; }

left=60
while [ "$left" -gt 0 ]; do
  say "  Dashboard starts in ${left}s - tap to cancel  "
  if [ -n "$TOUCH" ]; then
    rm -f /tmp/dashboard.tapped
    ( dd if="$TOUCH" of=/tmp/dashboard.tapped bs=16 count=1 2>/dev/null ) &
    rd=$!
    sleep 5
    kill "$rd" 2>/dev/null
    if [ -s /tmp/dashboard.tapped ]; then
      say "     Dashboard cancelled - normal Kindle     "
      log "cancelled by a tap"
      sleep 3; say "                                              "
      exit 0
    fi
  else
    sleep 5
  fi
  left=$((left - 5))
done

log "starting dashboard"
if command -v setsid >/dev/null 2>&1; then
  setsid /bin/sh "$DIR/start.sh" </dev/null >/dev/null 2>&1 &
else
  /bin/sh "$DIR/start.sh" </dev/null >/dev/null 2>&1 &
fi
