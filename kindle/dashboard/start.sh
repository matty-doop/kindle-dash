#!/bin/sh
# Takes over the screen and runs the dashboard loop.
# Launched (detached) by the "Start Dashboard" scriptlet in /mnt/us/documents.
#
# Adapted from dalager/kindle-todo boot-image.sh (MIT License, (c) 2026 Christian Dalager).
#
# TO EXIT: hold the power button ~40 seconds until the Kindle restarts, then
# tap the screen during the 60-second "Dashboard starts in..." countdown.
# Autostart: installs /etc/upstart/dashboard-autostart.conf (see autostart.sh).
# Put a file named NOAUTOSTART in this folder to remove it on the next start.

DIR=/mnt/us/dashboard
LOG="$DIR/dashboard.log"

# Survive the display stack (which launched us) being stopped below.
trap '' HUP TERM INT

# One dashboard at a time. A second tap while one is starting is ignored; a
# tap while one is running replaces it (it ignores TERM, hence -9).
if ! mkdir /tmp/dashboard.starting 2>/dev/null; then
  echo "$(date) start ignored: already starting" >> "$LOG"; exit 0
fi
PIDF=/tmp/dashboard.pid
old=$(cat "$PIDF" 2>/dev/null)
if [ -n "$old" ] && [ "$old" != "$$" ] && kill -0 "$old" 2>/dev/null; then
  kill -9 "$old" 2>/dev/null
  echo "$(date) stopped previous dashboard (pid $old)" >> "$LOG"
fi
echo $$ > "$PIDF"

# Escape hatch: if a file named DISABLE exists in the dashboard folder, do nothing.
if [ -f "$DIR/DISABLE" ]; then
  echo "$(date) DISABLE present - not starting" >> "$LOG"
  rmdir /tmp/dashboard.starting 2>/dev/null
  exit 0
fi

# Autostart after boot: install (or remove) the small upstart job. This is the
# only change outside /mnt/us; the root filesystem is made writable just for it.
CONF=/etc/upstart/dashboard-autostart.conf
if [ -f "$DIR/NOAUTOSTART" ]; then
  if [ -f "$CONF" ]; then
    mntroot rw >/dev/null 2>&1; rm -f "$CONF"; mntroot ro >/dev/null 2>&1
    echo "$(date) autostart removed (NOAUTOSTART)" >> "$LOG"
  fi
elif [ -f "$DIR/autostart.conf" ] && ! tr -d '\r' < "$DIR/autostart.conf" | cmp -s - "$CONF" 2>/dev/null; then
  mntroot rw >/dev/null 2>&1
  tr -d '\r' < "$DIR/autostart.conf" > "$CONF" 2>/dev/null; rc=$?
  mntroot ro >/dev/null 2>&1
  echo "$(date) autostart installed at $CONF (rc=$rc)" >> "$LOG"
fi

# Strip Windows line endings (Notepad) so values like DASH_URL don't end in \r.
set -a
if [ -f "$DIR/config.sh" ]; then
  tr -d '\r' < "$DIR/config.sh" > /tmp/dashboard-config.sh
  . /tmp/dashboard-config.sh
fi
set +a
echo "$(date) start: url=$DASH_URL ssid=${WIFI_SSID:-none}" >> "$LOG"

if [ -z "$DASH_URL" ]; then
  /usr/sbin/eips 2 30 "Set DASH_URL in dashboard/config.sh" >/dev/null 2>&1
  rmdir /tmp/dashboard.starting 2>/dev/null
  exit 1
fi

export FLINTENSITY="${FLINTENSITY:-0}"
export TZ="${TZ:-EST5EDT,M3.2.0,M11.1.0}"

# Make sure we're not in airplane mode (that flag persists across reboots).
lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null

# Let the scriptlet return and Wi-Fi settle.
sleep 10

# A dead battery resets the clock, which breaks HTTPS. Fix it from a plain-HTTP
# Date header if the year is obviously wrong.
fix_clock() {
  [ "$(date +%Y)" -ge 2024 ] && return 0
  d=$(curl -sI --max-time 5 http://cloudflare.com 2>/dev/null | tr -d '\r' | sed -n 's/^[Dd]ate: //p')
  set -- $d
  [ $# -ge 5 ] || return 1
  case "$3" in
    Jan) m=01;; Feb) m=02;; Mar) m=03;; Apr) m=04;; May) m=05;; Jun) m=06;;
    Jul) m=07;; Aug) m=08;; Sep) m=09;; Oct) m=10;; Nov) m=11;; Dec) m=12;;
    *) return 1;;
  esac
  date -u -s "$4.$m.$2-$5" >/dev/null 2>&1 || return 1
  hwclock -w 2>/dev/null
  echo "$(date) clock synced from HTTP Date header" >> "$LOG"
}
fix_clock

# Force the display out of the Kindle's dark (inverted) mode while the window
# manager is still running; once X is stopped the inversion can't be changed.
# Set DARK_MODE=1 in config.sh to keep it inverted on purpose.
if [ "${DARK_MODE:-0}" = 1 ]; then
  lipc-set-prop com.lab126.winmgr epdcMode Y8INV 2>/dev/null
else
  lipc-set-prop com.lab126.winmgr epdcMode Y8 2>/dev/null
fi
sleep 1

# Take over the panel: stop the whole display stack (framework, pillow,
# screensaver) so nothing repaints over the dashboard.
stop x 2>/dev/null
i=0
while [ $i -lt 20 ]; do
  ps -ef 2>/dev/null | grep -qE "[p]illow|[b]lanket|[a]wesome|[l]xinit" || break
  i=$((i + 1))
  sleep 1
done
sleep 3

lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
lipc-set-prop com.lab126.powerd flIntensity "$FLINTENSITY" 2>/dev/null

# 'ondemand' idles at low clock but avoids a Wi-Fi stall seen with 'powersave'.
echo "${GOVERNOR:-ondemand}" > /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null

# Run from RAM: copy scripts, fonts, images and fbink to /tmp/dash so the
# minute-by-minute work never touches the Kindle's storage.
RUN=/tmp/dash
mkdir -p "$RUN"
cp -f "$DIR"/*.sh "$DIR"/*.awk "$RUN"/ 2>/dev/null
cp -rf "$DIR/fonts" "$DIR/assets" "$RUN"/ 2>/dev/null
[ -x "$RUN/fbink" ] || cp -f /mnt/us/libkh/bin/fbink "$RUN/fbink" 2>/dev/null
chmod +x "$RUN/fbink" 2>/dev/null
[ -f "$RUN/loop.sh" ] || RUN=$DIR      # copy failed (no space?): run from storage
export RUN_DIR=$RUN
echo "$(date) running from $RUN ($(du -sk "$RUN" 2>/dev/null | cut -f1)K)" >> "$LOG"

# Watchdog: restarts the loop if it ever stops ticking (one copy only).
: > /tmp/dashboard.alive
[ "${WATCHDOG:-1}" = 1 ] && [ -f "$RUN/watchdog.sh" ] && \
  ( sh "$RUN/watchdog.sh" </dev/null >/dev/null 2>&1 & )

rmdir /tmp/dashboard.starting 2>/dev/null
exec /bin/sh "$RUN/loop.sh" "$DASH_URL" "${INTERVAL:-300}"   # same pid as in $PIDF
