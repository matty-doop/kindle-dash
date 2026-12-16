#!/bin/sh
# Copies the in-RAM log (/tmp/dashboard.log) to the Kindle's storage.
# Always run in the background: if the storage ever stalls, only this
# job waits, never the dashboard or the watchdog.
T=/tmp/dashboard.log
P=/mnt/us/dashboard/dashboard.log
mkdir /tmp/dashboard.flushing 2>/dev/null || exit 0
[ -f "$T.out" ] || mv -f "$T" "$T.out" 2>/dev/null   # writers start a fresh file
if [ -f "$T.out" ]; then
  if [ "$(wc -c < "$P" 2>/dev/null || echo 0)" -gt 262144 ]; then mv -f "$P" "$P.1"; fi
  cat "$T.out" >> "$P" && rm -f "$T.out"
  sync
fi
rmdir /tmp/dashboard.flushing
