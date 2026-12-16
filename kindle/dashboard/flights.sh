# United flight board for the Kindle dashboard (sourced by loop.sh).
# Live ADS-B positions from adsb.fi (https://adsb.fi, personal use, credited on
# the board) and flight routes from adsbdb.com. Tracks United/United Express
# departures at the airport: at the gate -> OUT of the gate -> departed.

FLIGHTS="${FLIGHTS:-0}"                       # off by default (see config.sh)
FL_EVERY="${FL_EVERY:-30}"                     # seconds between ADS-B checks
APT_LAT="${APT_LAT:-40.8493}"; APT_LON="${APT_LON:--77.8487}"   # KUNV
APT_IATA="${APT_IATA:-SCE}"; APT_NAME="${APT_NAME:-State College}"
FL_OPS="${FL_OPS:-UAL SKW GJS RPA UCA ASH}"    # United + United Express operators
# Hubs our inbound flights come from (lat,lon,code). Their departure areas are
# scanned so SCE-bound flights can be followed from takeoff.
FL_ORIGINS="${FL_ORIGINS:-41.9786,-87.9048,ORD 38.9445,-77.4558,IAD}"
FL_ROUTES="${PDIR:-$DIR}/routes.txt"                    # route cache, kept across restarts
FL_WIDE_NM="${FL_WIDE_NM:-150}"                # wide scan radius for inbound flights
FL_OPS_RE=$(echo "$FL_OPS" | sed 's/  */|/g')

# Split adsb.fi JSON into one aircraft per line, keeping only our operators
# (a busy 150 nm scan is 500+ aircraft; awk then sees a few dozen at most).
fl_split() { tr '{' '\n' < "$1" | grep -E "\"flight\":\"($FL_OPS_RE)" > "$2"; }
FL_DIR=/tmp/flights
FL_ROWS="$FL_DIR/rows.txt"
FL_FONT_B="$DIR/fonts/Inter-Bold.otf"
FL_FONT_M="$DIR/fonts/Inter-Medium.otf"
last_fl=0; fl_checked=""; fl_sum=""; fl_turn=0; fl_pruned=""

FL_UA="kindle-dash (personal, non-commercial)"

# Once a day: forget routes older than 21 days (unknown ones after 3) so
# seasonal flight-number changes get picked up.
prune_routes() {
  today=$(( $(date +%s) / 86400 ))
  [ "$fl_pruned" = "$today" ] && return 0
  fl_pruned=$today
  [ -s "$FL_ROUTES" ] || return 0
  awk -F'|' -v t="$today" '($5 == "" ) { next } ($3 == "" && t - $5 > 3) { next } (t - $5 > 21) { next } { print }' \
    "$FL_ROUTES" > "$FL_ROUTES.new" && mv "$FL_ROUTES.new" "$FL_ROUTES"
}

utc_off() {
  z=$(date +%z 2>/dev/null)
  case "$z" in
    [-+][0-9][0-9][0-9][0-9])
      sg=1; [ "${z%"${z#?}"}" = "-" ] && sg=-1
      echo $(( sg * ( $(num "$(echo "$z" | cut -c2-3)") * 60 + $(num "$(echo "$z" | cut -c4-5)") ) )) ;;
    *) echo -300 ;;
  esac
}

# Look up up to 3 new callsigns per check (adsbdb.com); cache unknowns too.
# Cache lines: callsign|flight|origin|destination|day looked up.
lookup_routes() {
  [ -s "$FL_DIR/need.txt" ] || return 0
  day=$(( $(date +%s) / 86400 ))
  for cs in $(sort -u "$FL_DIR/need.txt" | head -3); do
    grep -q "^$cs|" "$FL_ROUTES" 2>/dev/null && continue
    sleep 1
    j=$(curl -s --max-time 8 "https://api.adsbdb.com/v0/callsign/$cs" 2>/dev/null)
    echo "$j" | awk -v cs="$cs" -v day="$day" '
      function grab(s, key,   re) { re = "\"" key "\":\"[^\"]*\""
        if (!match(s, re)) return ""; return substr(s, RSTART + length(key) + 4, RLENGTH - length(key) - 5) }
      function block(s, key,   i, rest) { i = index(s, "\"" key "\":{"); if (!i) return ""
        rest = substr(s, i); return substr(rest, 1, index(rest, "}")) }
      { s = s $0 }
      END { f = grab(s, "callsign_iata"); if (f != "") { d = f; sub(/^[A-Z0-9][A-Z0-9]/, "", d); f = substr(f, 1, 2) " " d }
            print cs "|" f "|" grab(block(s, "origin"), "iata_code") "|" grab(block(s, "destination"), "iata_code") "|" day }' \
      >> "$FL_ROUTES"
  done
}

# Returns 0 if a flight just left the gate (event text in $FL_DIR/events.txt).
fetch_flights() {
  [ "$FLIGHTS" = 1 ] || return 1
  fl_t0=$(date +%s)
  mkdir -p "$FL_DIR"; touch "$FL_DIR/state.txt" "$FL_ROUTES" "$FL_DIR/watch.txt"
  prune_routes
  # 1) everything within 60 nm of the airport
  curl -s --max-time 15 -A "$FL_UA" -o "$FL_DIR/adsb.json" \
    "https://opendata.adsb.fi/api/v2/lat/$APT_LAT/lon/$APT_LON/dist/60" 2>/dev/null
  [ -s "$FL_DIR/adsb.json" ] || return 1
  fl_split "$FL_DIR/adsb.json" "$FL_DIR/local.txt"
  # 2) one more request (at most 1/s), rotating every 30 s check:
  #    every 4 min a wide scan; otherwise a followed flight or a hub scan
  : > "$FL_DIR/far.json"
  fl_turn=$((fl_turn + 1))
  nw=$(grep -c . "$FL_DIR/watch.txt")
  slot=$((fl_turn % 4))
  [ "$slot" = 0 ] && [ $((fl_turn % 8)) != 0 ] && slot=2      # wide only every other time
  [ "$nw" = 0 ] && [ "$slot" != 0 ] && slot=2
  sleep 1
  case "$slot" in
    0) kind=wide
       curl -s --max-time 25 -A "$FL_UA" -o "$FL_DIR/far.json" \
         "https://opendata.adsb.fi/api/v2/lat/$APT_LAT/lon/$APT_LON/dist/$FL_WIDE_NM" 2>/dev/null ;;
    2) kind=hub
       set -- $FL_ORIGINS; no=$#
       o=$(eval echo "\${$(( (fl_turn / 4) % no + 1 ))}")
       oy=${o%%,*}; ox=${o#*,}; ox=${ox%%,*}
       curl -s --max-time 15 -A "$FL_UA" -o "$FL_DIR/far.json" \
         "https://opendata.adsb.fi/api/v2/lat/$oy/lon/$ox/dist/8" 2>/dev/null ;;
    *) kind=cs
       cs=$(sed -n "$(( (fl_turn / 2) % nw + 1 ))p" "$FL_DIR/watch.txt")
       curl -s --max-time 15 -A "$FL_UA" -o "$FL_DIR/far.json" "https://opendata.adsb.fi/api/v2/callsign/$cs" 2>/dev/null ;;
  esac
  fl_split "$FL_DIR/far.json" "$FL_DIR/far.txt" 2>/dev/null
  rm -f "$FL_DIR/far.json" "$FL_DIR/adsb.json"
  : > "$FL_DIR/need.txt"; : > "$FL_DIR/events.txt"
  awk -f "$DIR/flights.awk" -v NOW="$(date +%s)" -v OFF="$(utc_off)" \
      -v APT_LAT="$APT_LAT" -v APT_LON="$APT_LON" -v IATA="$APT_IATA" -v OPS="$FL_OPS" \
      -v FARKIND="$kind" -v ROWS="$FL_ROWS" -v EVENTS="$FL_DIR/events.txt" -v NEED="$FL_DIR/need.txt" -v WATCHF="$FL_DIR/watch.txt" \
      "$FL_DIR/state.txt" "$FL_ROUTES" "$FL_DIR/local.txt" "$FL_DIR/far.txt" > "$FL_DIR/state.new" \
    && mv "$FL_DIR/state.new" "$FL_DIR/state.txt"
  lookup_routes
  fl_dt=$(( $(date +%s) - fl_t0 ))
  [ "$fl_dt" -ge 15 ] && log "flight check took ${fl_dt}s (kind=$kind, $(grep -c . "$FL_DIR/far.txt") far, $(grep -c . "$FL_DIR/local.txt") local)"
  h=$(num "$(date +%H)"); ap=a; [ "$h" -ge 12 ] && ap=p; h=$((h % 12)); [ "$h" = 0 ] && h=12
  fl_checked="$h:$(date +%M)$ap"
  [ -s "$FL_DIR/events.txt" ]
}

# fbink TrueType text in a box: x y w h px font [extra fbink flags...] -- text
fl_text() {
  fx=$1; fy=$2; fw=$3; fh=$4; fpx=$5; ffont=$6; shift 6
  extra=""; while [ "$1" != "--" ]; do extra="$extra $1"; shift; done; shift
  "$FBINK" -q -b $extra -t regular="$ffont",px="$fpx",top="$fy",bottom=$((1448 - fy - fh)),left="$fx",right=$((1072 - fx - fw)) \
    "$*" >/dev/null 2>&1
}

draw_flights() {
  page=flights
  [ -n "$FBINK" ] && [ -f "$FL_FONT_B" ] || return 0
  "$FBINK" -q -b -g file="$ASSETS/flights-bg.png" >/dev/null 2>&1
  if [ ! -s "$FL_ROWS" ]; then
    fl_text 56 560 960 70 48 "$FL_FONT_B" -- "No United flights at $APT_IATA right now"
    fl_text 56 650 960 120 32 "$FL_FONT_M" -C GRAY4 -- "Departures appear when they power up at the gate; arrivals when they leave ORD or IAD."
  fi
  y=206
  while IFS='|' read -r flt where st det hl; do
    [ $((y + 222)) -gt 1362 ] && break
    inv=""
    if [ "$hl" = 1 ]; then
      inv="-h"
      "$FBINK" -q -b -h -t regular="$FL_FONT_M",px=20,top=$((y - 10)),bottom=$((1448 - y - 222)),left=36,right=36,padding=BOTH " " >/dev/null 2>&1
    fi
    fl_text 56 "$y" 370 92 80 "$FL_FONT_B" $inv -- "$flt"
    fl_text 440 "$((y + 18))" 590 72 58 "$FL_FONT_B" $inv -- "$where"
    fl_text 56 "$((y + 100))" 976 74 60 "$FL_FONT_B" $inv -- "$st"
    [ -n "$det" ] && fl_text 56 "$((y + 176))" 976 46 38 "$FL_FONT_M" $inv -- "$det"
    y=$((y + 230))
  done < "$FL_ROWS"
  fl_text 56 1386 700 40 26 "$FL_FONT_M" -- "Checked ${fl_checked:-?}"
  "$FBINK" -q -f -s >/dev/null 2>&1
  fl_sum=$(cksum < "$FL_ROWS")
}
