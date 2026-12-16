#!/bin/sh
# Restarts the dashboard if its loop stops ticking.
# The loop touches /tmp/dashboard.alive every few seconds while it waits.
# If that file goes stale (the loop is stuck in some call that never
# returns), this kills the loop and everything it started, then runs
# start.sh again. Started once by start.sh; only one copy runs.

DIR=/mnt/us/dashboard
LOG=/tmp/dashboard.log                 # in RAM; flush.sh copies it to storage
RUN=/tmp/dash
ALIVE=/tmp/dashboard.alive
PIDF=/tmp/dashboard.pid
WDPID=/tmp/dashboard-wd.pid
STALE=${WD_STALE:-180}     # seconds without a tick before acting
EVERY=30

trap '' HUP TERM INT

old=$(cat "$WDPID" 2>/dev/null)
if [ -n "$old" ] && [ "$old" != "$$" ] && kill -0 "$old" 2>/dev/null; then exit 0; fi
echo $$ > "$WDPID"

log() { echo "$(date) watchdog: $*" >> "$LOG"; }

# All descendants of a pid (busybox has no pgrep -P everywhere).
kids() {
  for s in /proc/[0-9]*/stat; do
    read -r p _ _ pp _ < "$s" 2>/dev/null && [ "$pp" = "$1" ] && { echo "$p"; kids "$p"; }
  done
}

last=$(date +%s)
restarts=0
pulse=0
log "started (stale after ${STALE}s)"
while :; do
  sleep "$EVERY"
  now=$(date +%s)
  gap=$((now - last)); last=$now
  # We were suspended or the clock jumped: give the loop a fresh start.
  if [ "$gap" -gt $((EVERY * 3)) ] || [ "$gap" -lt 0 ]; then touch "$ALIVE"; continue; fi
  [ -d /tmp/dashboard.starting ] && continue
  q=$(cat /tmp/dashboard.quiet 2>/dev/null); [ -n "$q" ] && [ "$now" -lt "$q" ] && continue
  seen=$(date -r "$ALIVE" +%s 2>/dev/null || echo "$now")
  age=$((now - seen))
  if [ "$age" -lt "$STALE" ]; then
    restarts=0
    # Hourly pulse: if these keep coming after the loop's lines stop, the loop
    # hung; if both stop, the whole Kindle froze.
    [ $((now - pulse)) -ge 3600 ] && { sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 & log "ok (last tick ${age}s ago, load $(cut -d' ' -f1 /proc/loadavg))"; pulse=$now; }
    continue
  fi

  pid=$(cat "$PIDF" 2>/dev/null)
  stuck=$(ps -ef 2>/dev/null | awk -v p="$pid" '$3 == p { printf "%s ", $0 }' | tr -s ' ' | cut -c1-300)
  log "no tick for ${age}s - restarting dashboard (pid $pid; children: ${stuck:-none})"
  log "health: $(awk '/^MemFree|^MemAvailable/ { printf "%s%dM ", $1, $2/1024 }' /proc/meminfo) load=$(cut -d' ' -f1-3 /proc/loadavg)"
  dstate=$(grep -l "^State:.*D" /proc/[0-9]*/status 2>/dev/null | while read -r f; do
    p=${f#/proc/}; p=${p%/status}; printf "%s:%s " "$p" "$(tr '\0' ' ' < /proc/$p/cmdline | cut -c1-60)"; done)
  log "stuck in kernel wait (D state): ${dstate:-none}"
  { echo "--- ps"; ps -ef; echo "--- dmesg"; dmesg | tail -80; } 2>&1 | sed 's/^/  | /' >> "$LOG"
  if [ -n "$pid" ]; then
    for k in $(kids "$pid"); do kill -9 "$k" 2>/dev/null; done
    kill -9 "$pid" 2>/dev/null
  fi
  restarts=$((restarts + 1))
  if [ "$restarts" -gt 3 ]; then
    # Restarting hasn't helped; a reboot clears whatever is wedged. It comes
    # back to the normal Kindle home screen (tap Start Dashboard).
    log "still stuck after 3 restarts - rebooting"
    sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 &
    sleep 20; reboot; sleep 60
  fi
  touch "$ALIVE"
  sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 &
  sh "$DIR/start.sh" </dev/null >/dev/null 2>&1 &
  # Back off if it keeps getting stuck: 3, 6, 12... min, capped at 30.
  b=$((STALE * (1 << (restarts > 4 ? 4 : restarts - 1))))
  [ "$b" -gt 1800 ] && b=1800
  sleep "$b"; last=$(date +%s)
done
