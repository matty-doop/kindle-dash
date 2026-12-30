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

# Freeze recovery, part 1: reset timers. This PW4 has two (the i.MX chip's own
# and a kernel software one); which number is which isn't fixed, so arm both.
# A feeder per timer pets it every 5 s, but only while this script's main loop
# is moving (BEAT, in uptime seconds so a clock fix can't trip it).
# HW_WATCHDOG=0 in config.sh turns this off.
# One-time test: put a file named RESETTEST in the dashboard folder. Three
# minutes after the next start the petting stops, as in a real freeze; the
# Kindle should reboot itself about a minute later.
modprobe imx2_wdt 2>/dev/null; modprobe softdog 2>/dev/null
HOLD=/tmp/dashboard-wd.hold; rm -f "$HOLD"
BEAT=/tmp/dashboard-wd.beat
beat() { cut -d. -f1 /proc/uptime > "$BEAT"; }
beat
feed() {
  trap '' HUP TERM INT
  exec 3>"$1" || exit 1
  while :; do
    b=$(cat "$BEAT" 2>/dev/null); u=$(cut -d. -f1 /proc/uptime)
    # On battery the Kindle sleeps most of the time, so BEAT goes stale without
    # anything being wrong: keep petting until the expected quiet time is over.
    q=$(cat /tmp/dashboard.quiet 2>/dev/null)
    if [ ! -f "$HOLD" ]; then
      if [ $(( u - ${b:-0} )) -lt 300 ] || [ "$(date +%s)" -lt "${q:-0}" ]; then printf . >&3; fi
    fi
    sleep 5
  done
}
fed=""
if [ "${HW_WATCHDOG:-1}" = 1 ]; then
  devs=$(ls /dev/watchdog[0-9]* 2>/dev/null); [ -n "$devs" ] || devs=/dev/watchdog
  for w in $devs; do
    [ -c "$w" ] || continue
    feed "$w" 2>/dev/null &
    fp=$!; sleep 2
    if kill -0 "$fp" 2>/dev/null; then fed="$fed ${w##*/}"
    else log "reset timer ${w##*/} unavailable (busy?)"; fi
  done
fi
log "reset timers armed:${fed:- none}"
# Delete the marker first: if that fails, skip the test so it can't repeat.
if [ -n "$fed" ] && [ -f "$DIR/RESETTEST" ] && rm -f "$DIR/RESETTEST" && sync && [ ! -f "$DIR/RESETTEST" ]; then
  log "reset test: petting stops in 3 min; expect a reboot about 1 min later"
  ( trap '' HUP TERM INT; sleep 170; log "reset test: petting stopped"
    sh "$RUN/flush.sh"; : > "$HOLD"; sleep 240; rm -f "$HOLD"
    log "reset test FAILED: no reboot after 4 min" ) </dev/null >/dev/null 2>&1 &
fi

# Part 2: ask the kernel to reboot itself (after 20 s) when it detects its own
# lockup, instead of sitting there frozen. Knobs this kernel lacks are skipped.
armed=""
knob() { [ -w "/proc/sys/kernel/$1" ] && echo "$2" 2>/dev/null > "/proc/sys/kernel/$1" && armed="$armed $1=$(cat "/proc/sys/kernel/$1")"; }
if [ "${PANIC_REBOOT:-1}" = 1 ]; then
  knob panic 20; knob panic_on_oops 1
  knob softlockup_panic 1; knob hardlockup_panic 1; knob panic_on_rcu_stall 1
  knob hung_task_timeout_secs 300; knob hung_task_panic 1
fi
log "kernel self-reboot:${armed:- none available}"

# Part 3: keep a wake-up alarm 15 min ahead. If the "freeze" is really the
# Kindle asleep, the alarm wakes it and the gap shows up in the log.
alarm() {
  for r in /sys/class/rtc/rtc1 /sys/class/rtc/rtc0; do
    [ -w "$r/wakealarm" ] || continue
    echo 0 2>/dev/null > "$r/wakealarm"
    echo +900 2>/dev/null > "$r/wakealarm" && return 0
  done
}

# One snapshot per start of what this Kindle offers, plus any crash record
# the kernel kept from before the reboot.
{
  echo "--- $(date)"; uname -a; cat /proc/cmdline
  echo "--- watchdog"; ls -l /dev/*dog* /sys/class/watchdog 2>&1; grep -i dog /proc/misc
  find /lib/modules -name '*wdt*' -o -name '*softdog*' 2>/dev/null
  zcat /proc/config.gz 2>/dev/null | grep -E 'WATCHDOG|WDT|HUNG_TASK|LOCKUP|PSTORE|RAMOOPS|WAKELOCK'
  dmesg | grep -iE 'wdog|wdt|watchdog|softdog'
  echo "--- knobs"; grep . /proc/sys/kernel/*panic* /proc/sys/kernel/hung* 2>/dev/null
  echo "--- power"; cat /sys/power/state /sys/power/wake_lock 2>&1; ls /sys/class/rtc
  echo "--- last crash"; ls -l /sys/fs/pstore /proc/last_kmsg 2>&1; tail -c 20000 /proc/last_kmsg 2>/dev/null
  for f in /sys/fs/pstore/*; do [ -f "$f" ] && { echo "== $f"; tail -c 20000 "$f"; }; done
  echo "--- dmesg"; dmesg | tail -60
} > /tmp/dashboard-system.txt 2>&1
( mkdir -p "$DIR/logs"; [ -f "$DIR/logs/system.txt" ] && mv -f "$DIR/logs/system.txt" "$DIR/logs/system-prev.txt"
  cp /tmp/dashboard-system.txt "$DIR/logs/system.txt"; sync ) </dev/null >/dev/null 2>&1 &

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
  beat
  now=$(date +%s)
  gap=$((now - last)); last=$now
  # We were suspended or the clock jumped: give the loop a fresh start.
  if [ "$gap" -gt $((EVERY * 3)) ] || [ "$gap" -lt 0 ]; then
    log "time jumped ${gap}s (was asleep, or the clock was set)"
    touch "$ALIVE"; continue
  fi
  [ -d /tmp/dashboard.starting ] && continue
  q=$(cat /tmp/dashboard.quiet 2>/dev/null); [ -n "$q" ] && [ "$now" -lt "$q" ] && continue
  [ $((now - ${armed_at:-0})) -ge 300 ] && { alarm; armed_at=$now; }
  # Part 4: planned nightly reboot in the 3 am hour (NIGHTLY_REBOOT=0 turns it
  # off). Only when autostart is installed, so the dashboard comes back.
  if [ "${NIGHTLY_REBOOT:-1}" = 1 ] && [ "$(date +%H)" = 03 ] \
     && [ "$(cut -d. -f1 /proc/uptime)" -gt 21600 ] \
     && [ -f /etc/upstart/dashboard-autostart.conf ]; then
    log "nightly reboot"
    sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 &
    sleep 15; reboot; sleep 90; reboot -f; sleep 60
  fi
  seen=$(date -r "$ALIVE" +%s 2>/dev/null || echo "$now")
  age=$((now - seen))
  if [ "$age" -lt "$STALE" ]; then
    restarts=0
    # Hourly pulse: if these keep coming after the loop's lines stop, the loop
    # hung; if both stop, the whole Kindle froze.
    [ $((now - pulse)) -ge 3600 ] && { sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 & log "ok (last tick ${age}s ago, load $(cut -d' ' -f1 /proc/loadavg))"; pulse=$now; }
    continue
  fi

  # Say so on screen too: if a frozen screen does NOT show this line, the whole
  # Kindle stopped, not just the dashboard.
  ( "$RUN/fbink" -q -m -h -y -2 -S 3 " Stuck - restarting ($(date +%H:%M)) " ) </dev/null >/dev/null 2>&1 &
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
    sleep 20; beat; reboot; sleep 60
  fi
  touch "$ALIVE"
  sh "$RUN/flush.sh" </dev/null >/dev/null 2>&1 &
  sh "$DIR/start.sh" </dev/null >/dev/null 2>&1 &
  # Back off if it keeps getting stuck: 3, 6, 12... min, capped at 30.
  b=$((STALE * (1 << (restarts > 4 ? 4 : restarts - 1))))
  [ "$b" -gt 1800 ] && b=1800
  while [ "$b" -gt 0 ]; do sleep 30; beat; b=$((b - 30)); done
  last=$(date +%s)
done
