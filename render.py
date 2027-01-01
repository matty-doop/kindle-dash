#!/usr/bin/env python3
"""Render a weather + calendar dashboard PNG for a Kindle Paperwhite 4 (1072x1448).

Config (environment variables):
  CAL_ICS_URLS   One or more calendar iCal (ICS) links, separated by commas or
                 newlines. Prefix a link with a short label and "|" to tag its
                 events on screen, e.g.  M|https://...ics, J|https://...ics
  HOLIDAYS       US holidays on the calendar: "all" (default), "public" (federal
                 holidays only, no observances like Valentine's Day) or "off".
  LAT, LON       Location for weather (default: Grays Woods, Patton Township, PA).
  TZ_NAME        Time zone (default: America/New_York).
  OUT            Output path (default: out/dashboard.png).

Countdowns: start a calendar event's title with "*" (e.g. "*Thanksgiving") and it
gets a countdown chip until the day arrives.

Besides OUT, each run also writes one frame per 15 minutes for the next 24
hours (<OUT stem>-YYYYMMDDHHMM.png), each drawn as the dashboard should look
then, plus a matching quote page (<OUT stem>-q-YYYYMMDDHHMM.png). The Kindle
shows the frame for the current quarter hour, so the hourly strip, "Today" and
finished events stay correct even when runs are hours apart. The Kindle draws
the live clock over the top-left of the dashboard itself.

Run with --mock to render sample data without network access.
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

W, H = 1072, 1448
M = 56                      # outer margin
BLACK, DARK, MID, LIGHT, WHITE = 0, 25, 70, 170, 255

TZ = ZoneInfo(os.environ.get("TZ_NAME") or "America/New_York")
LAT = float(os.environ.get("LAT") or "40.8072")
LON = float(os.environ.get("LON") or "-77.9486")
FONT_DIR = Path(__file__).parent / "fonts"
LAYOUT = (os.environ.get("LAYOUT") or "weather").lower()   # "weather" (large) or "calendar"


def font(weight, size):
    return ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), size)


# ---------------------------------------------------------------- weather

WMO = {  # code -> (label, icon)
    0: ("Clear", "sun"), 1: ("Mostly clear", "sun"), 2: ("Partly cloudy", "partly"),
    3: ("Overcast", "cloud"), 45: ("Fog", "fog"), 48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "rain"), 53: ("Drizzle", "rain"), 55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "sleet"), 57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"), 67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"), 80: ("Showers", "rain"), 81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"), 85: ("Snow showers", "snow"), 86: ("Snow showers", "snow"),
    95: ("Thunderstorms", "storm"), 96: ("Thunderstorms", "storm"), 99: ("Thunderstorms", "storm"),
}


def fetch_weather():
    """Open-Meteo first; if it's unreachable (it sometimes times out from GitHub's
    servers), fall back to the National Weather Service."""
    import time
    for attempt in range(2):
        try:
            wx = _fetch_weather_once()
            print("weather: open-meteo")
            return wx
        except Exception as e:
            print(f"open-meteo attempt {attempt + 1} failed: {e}", file=sys.stderr)
            time.sleep(3)
    wx = _fetch_weather_nws()
    print("weather: nws fallback")
    return wx


def _nws_code(text):
    """Map an NWS shortForecast phrase to the nearest WMO weather code."""
    t = text.lower()
    light = "light" in t or "chance" in t or "slight" in t
    if "thunder" in t:
        return 95
    if any(k in t for k in ("freezing", "sleet", "ice", "wintry")):
        return 66
    if "snow" in t or "flurr" in t:
        return 71 if light else 73
    if "drizzle" in t:
        return 51
    if "rain" in t or "shower" in t:
        return 61 if light else 63
    if "fog" in t or "haze" in t:
        return 45
    if "partly" in t:
        return 2
    if "mostly sunny" in t or "mostly clear" in t:
        return 1
    if "cloud" in t or "overcast" in t:
        return 3
    return 0


def _sun_times(day):
    """Sunrise/sunset (local ISO strings) from the NOAA approximation, or None."""
    import math
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    dec = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
           + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lat = math.radians(LAT)
    x = math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(dec)) - math.tan(lat) * math.tan(dec)
    if not -1 <= x <= 1:
        return None
    ha = math.degrees(math.acos(x))
    out = []
    for sign in (1, -1):
        minutes = 720 - 4 * (LON + sign * ha) - eqt        # minutes after 00:00 UTC
        t = dt.datetime.combine(day, dt.time(0), dt.timezone.utc) + dt.timedelta(minutes=minutes)
        out.append(t.astimezone(TZ).strftime("%Y-%m-%dT%H:%M"))
    return out


def _fetch_weather_nws():
    """Build the same structure Open-Meteo returns from the NWS hourly forecast."""
    import requests
    from collections import Counter
    hdr = {"User-Agent": "kindle-dash (github.com/matty-doop/kindle-dash)", "Accept": "application/geo+json"}
    pt = requests.get(f"https://api.weather.gov/points/{LAT:.4f},{LON:.4f}", timeout=20, headers=hdr)
    pt.raise_for_status()
    r = requests.get(pt.json()["properties"]["forecastHourly"], timeout=30, headers=hdr)
    r.raise_for_status()
    return _nws_to_wx(r.json()["properties"]["periods"])


def _nws_to_wx(periods):
    from collections import Counter
    rows = []
    for p in periods:
        t = dt.datetime.fromisoformat(p["startTime"]).astimezone(TZ)
        try:
            wind = float(str(p.get("windSpeed", "0")).split()[0])
        except ValueError:
            wind = 0.0
        rows.append({"t": t, "temp": float(p["temperature"]), "wind": wind,
                     "pop": int((p.get("probabilityOfPrecipitation") or {}).get("value") or 0),
                     "code": _nws_code(p.get("shortForecast", "")), "day": 1 if p.get("isDaytime") else 0})
    if not rows:
        raise RuntimeError("NWS returned no forecast periods")
    c = rows[0]
    feels = c["temp"]
    if c["temp"] <= 50 and c["wind"] > 3:     # wind chill
        v = c["wind"] ** 0.16
        feels = 35.74 + 0.6215 * c["temp"] - 35.75 * v + 0.4275 * c["temp"] * v
    by_day = {}
    for x in rows:
        by_day.setdefault(x["t"].date(), []).append(x)
    days = sorted(by_day)[:6]
    daily = {"time": [], "weather_code": [], "temperature_2m_max": [], "temperature_2m_min": [],
             "precipitation_probability_max": [], "sunrise": [], "sunset": []}
    for dday in days:
        xs = by_day[dday]
        lit = [x for x in xs if x["day"]] or xs
        wet = [x["code"] for x in lit if x["code"] >= 51 and x["pop"] >= 40]
        code = Counter(wet or [x["code"] for x in lit]).most_common(1)[0][0]
        daily["time"].append(dday.isoformat())
        daily["weather_code"].append(code)
        daily["temperature_2m_max"].append(max(x["temp"] for x in xs))
        daily["temperature_2m_min"].append(min(x["temp"] for x in xs))
        daily["precipitation_probability_max"].append(max(x["pop"] for x in xs))
        sun = _sun_times(dday)
        if sun:
            daily["sunrise"].append(sun[0])
            daily["sunset"].append(sun[1])
    if len(daily["sunrise"]) != len(days):
        daily.pop("sunrise"), daily.pop("sunset")
    return {
        "current": {"temperature_2m": c["temp"], "apparent_temperature": feels, "weather_code": c["code"],
                    "wind_speed_10m": c["wind"], "is_day": c["day"]},
        "hourly": {"time": [x["t"].strftime("%Y-%m-%dT%H:%M") for x in rows],
                   "temperature_2m": [x["temp"] for x in rows],
                   "precipitation_probability": [x["pop"] for x in rows],
                   "weather_code": [x["code"] for x in rows], "is_day": [x["day"] for x in rows]},
        "daily": daily,
    }


def _fetch_weather_once():
    import requests
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=12, params={
        "latitude": LAT, "longitude": LON, "timezone": str(TZ),
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
        "hourly": "temperature_2m,precipitation_probability,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        "forecast_days": 6,
    })
    r.raise_for_status()
    return r.json()


def fetch_alerts():
    """Active National Weather Service alerts for the dashboard's location."""
    import requests
    r = requests.get("https://api.weather.gov/alerts/active", timeout=20,
                     params={"point": f"{LAT:.4f},{LON:.4f}"},
                     headers={"User-Agent": "kindle-dash (github.com/matty-doop/kindle-dash)",
                              "Accept": "application/geo+json"})
    r.raise_for_status()
    rank = {"Extreme": 0, "Severe": 1, "Moderate": 2, "Minor": 3}
    out, seen = [], set()
    for f in r.json().get("features", []):
        p = f.get("properties", {})
        ev = p.get("event")
        if not ev or ev in seen or p.get("status", "Actual") != "Actual":
            continue
        seen.add(ev)
        until = p.get("ends") or p.get("expires")
        out.append({"event": ev, "severity": p.get("severity", ""),
                    "until": dt.datetime.fromisoformat(until).astimezone(TZ) if until else None})
    out.sort(key=lambda a: rank.get(a["severity"], 4))
    print(f"alerts: {len(out)}")
    return out


def moon_phase(day):
    """Approximate moon phase name for a date (good to within about a day)."""
    age = ((dt.datetime.combine(day, dt.time(12)) - dt.datetime(2000, 1, 6, 18, 14)).total_seconds()
           / 86400) % 29.530588853
    names = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
             "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]
    return names[int((age / 29.530588853) * 8 + 0.5) % 8]


# --------------------------------------------------------------- calendar

HOLIDAY_ICS = ("https://calendar.google.com/calendar/ical/"
               "en.usa%23holiday%40group.v.calendar.google.com/public/basic.ics")


def fetch_events(now, days=180):
    import requests
    import icalendar
    import recurring_ical_events

    urls = [u.strip() for u in os.environ.get("CAL_ICS_URLS", "").replace("\n", ",").split(",") if u.strip()]
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=days)
    events = []
    feeds = [(u, False) for u in urls]
    hol = (os.environ.get("HOLIDAYS") or "all").strip().lower()
    if hol != "off":
        feeds.append((HOLIDAY_ICS, True))
    for entry, is_holiday in feeds:
        label, _, url = entry.rpartition("|") if "|" in entry else ("", "", entry)
        label = label.strip()
        url = url.strip().replace("webcal://", "https://", 1)
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
        except Exception as e:
            if is_holiday:            # holidays are a bonus; never fail the calendar for them
                print("holidays error:", e, file=sys.stderr)
                continue
            raise
        cal = icalendar.Calendar.from_ical(r.content)
        for ev in recurring_ical_events.of(cal).between(start, end):
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            if is_holiday and hol == "public" and "public holiday" not in str(ev.get("DESCRIPTION", "")).lower():
                continue
            s = ev["DTSTART"].dt
            if ev.get("DTEND"):
                e = ev["DTEND"].dt
            elif ev.get("DURATION"):
                e = s + ev["DURATION"].dt
            else:
                e = None
            all_day = not isinstance(s, dt.datetime)
            if all_day:
                e = e or s + dt.timedelta(days=1)
                # expand multi-day all-day events onto each day they cover
                d = s
                while d < e:
                    if start.date() <= d < end.date():
                        events.append({"date": d, "start": None, "end": None, "label": label,
                                       "title": str(ev.get("SUMMARY", "(no title)")), "first_day": d == s,
                                       "holiday": is_holiday})
                    d += dt.timedelta(days=1)
            else:
                s = s.astimezone(TZ) if s.tzinfo else s.replace(tzinfo=TZ)
                e = (e.astimezone(TZ) if e and e.tzinfo else e.replace(tzinfo=TZ)) if e else s
                if e <= now:          # already finished
                    continue
                events.append({"date": max(s.date(), start.date()), "start": s, "end": e, "label": label,
                               "title": str(ev.get("SUMMARY", "(no title)")), "first_day": True,
                               "holiday": is_holiday})
    # "*Title" marks a countdown event; strip the marker for display
    for ev in events:
        t = ev["title"].strip()
        ev["countdown"] = t.startswith("*")
        ev["title"] = t.lstrip("*").strip() if ev["countdown"] else t
    # de-duplicate (same event on two shared calendars)
    seen, out = {}, []
    for ev in sorted(events, key=lambda x: (x["date"], x["start"] is not None,
                                            x["start"] or dt.datetime.min.replace(tzinfo=TZ))):
        key = (ev["date"], ev["start"], ev["title"].strip().lower())
        if key in seen:   # same event on two calendars: show it once, with both labels
            first = seen[key]
            if ev.get("holiday") or first.get("holiday"):
                first["holiday"] = first.get("holiday") and ev.get("holiday")
                first["label"] = first["label"] if not first.get("holiday") else ev["label"]
                continue
            if ev["label"] and ev["label"] not in first["label"]:
                first["label"] = (first["label"] + ev["label"]) if first["label"] else ev["label"]
            continue
        seen[key] = ev
        out.append(ev)
    print(f"calendars: {len(urls)}, events: {len(out)}, holidays: {sum(1 for e in out if e.get('holiday'))}")
    return out, len(urls)


# ------------------------------------------------------------------ icons

def icon(d, kind, cx, cy, r):
    """Simple line-art weather icons sized to radius r."""
    lw = max(3, r // 9)

    def sun(x, y, rad):
        d.ellipse([x - rad, y - rad, x + rad, y + rad], outline=BLACK, width=lw)
        import math
        for i in range(8):
            a = i * math.pi / 4
            d.line([x + math.cos(a) * rad * 1.45, y + math.sin(a) * rad * 1.45,
                    x + math.cos(a) * rad * 1.9, y + math.sin(a) * rad * 1.9], fill=BLACK, width=lw)

    def cloud(x, y, s):
        # Build the cloud silhouette as a mask, then outline it by eroding.
        from PIL import ImageFilter
        pad = int(s * 1.2)
        ox, oy = int(x) - pad, int(y) - pad
        mask = Image.new("L", (pad * 2, pad * 2), 0)
        md = ImageDraw.Draw(mask)
        for px, py, pr in [(x - s * 0.55, y + s * 0.05, s * 0.42), (x + s * 0.05, y - s * 0.2, s * 0.55),
                           (x + s * 0.6, y + s * 0.1, s * 0.38)]:
            md.ellipse([px - pr - ox, py - pr - oy, px + pr - ox, py + pr - oy], fill=255)
        md.rounded_rectangle([x - s * 0.97 - ox, y + s * 0.05 - oy, x + s * 0.98 - ox, y + s * 0.48 - oy],
                             radius=s * 0.22, fill=255)
        inner = mask.filter(ImageFilter.MinFilter(lw * 2 + 1))
        d._image.paste(BLACK, (ox, oy), mask)
        d._image.paste(WHITE, (ox, oy), inner)

    def moon(x, y, rad):
        from PIL import ImageFilter
        pad = int(rad * 1.3)
        ox, oy = int(x) - pad, int(y) - pad
        mask = Image.new("L", (pad * 2, pad * 2), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse([pad - rad, pad - rad, pad + rad, pad + rad], fill=255)
        md.ellipse([pad - rad * 0.45, pad - rad * 1.15, pad + rad * 1.45, pad + rad * 0.55], fill=0)
        inner = mask.filter(ImageFilter.MinFilter(lw * 2 + 1))
        d._image.paste(BLACK, (ox, oy), mask)
        d._image.paste(WHITE, (ox, oy), inner)

    if kind == "moon":
        moon(cx, cy, r * 0.62)
    elif kind == "partly-night":
        moon(cx - r * 0.3, cy - r * 0.3, r * 0.42)
        cloud(cx + r * 0.12, cy + r * 0.15, r * 0.72)
    elif kind == "sun":
        sun(cx, cy, r * 0.5)
    elif kind == "partly":
        sun(cx - r * 0.3, cy - r * 0.3, r * 0.36)
        cloud(cx + r * 0.12, cy + r * 0.15, r * 0.72)
    elif kind in ("cloud", "fog"):
        cloud(cx, cy - r * 0.1, r * 0.85)
        if kind == "fog":
            for i in range(2):
                y = cy + r * 0.6 + i * lw * 2.6
                d.line([cx - r * 0.8, y, cx + r * 0.8, y], fill=BLACK, width=lw)
    else:
        cloud(cx, cy - r * 0.3, r * 0.85)
        y0 = cy + r * 0.38
        for i, dx in enumerate((-0.5, 0, 0.5)):
            x = cx + dx * r
            if kind == "snow":
                d.text((x, y0 + r * 0.22), "*", font=font("Bold", int(r * 0.6)), fill=BLACK, anchor="mm")
            elif kind == "storm" and i == 1:
                d.line([x + r * 0.12, y0, x - r * 0.1, y0 + r * 0.3, x + r * 0.1, y0 + r * 0.3,
                        x - r * 0.12, y0 + r * 0.6], fill=BLACK, width=lw)
            else:
                d.line([x + r * 0.1, y0, x - r * 0.1, y0 + r * 0.45], fill=BLACK, width=lw)


# ------------------------------------------------------------------ helpers

def icon_kind(code, is_day=1):
    kind = WMO.get(code, ("", "cloud"))[1]
    if not is_day:
        kind = {"sun": "moon", "partly": "partly-night"}.get(kind, kind)
    return kind


def fmt_time(t):
    s = t.strftime("%I:%M").lstrip("0")
    return s.replace(":00", "") + ("a" if t.hour < 12 else "p")


def fit(d, text, f, maxw):
    if d.textlength(text, font=f) <= maxw:
        return text
    while text and d.textlength(text + "…", font=f) > maxw:
        text = text[:-1]
    return text.rstrip() + "…"


def day_label(day, today):
    """(heading, gray suffix) for an agenda day."""
    n = (day - today).days
    md = day.strftime("%b ") + str(day.day)
    if n == 0:
        return "Today", ""
    if n == 1:
        return "Tomorrow", md
    if n < 7:
        return day.strftime("%A"), md
    return day.strftime("%a, ") + md, f"in {n} days"


# ------------------------------------------------------------------- render

def draw_alerts(d, alerts, y):
    """Black banner for active weather alerts. Returns the new y."""
    if not alerts:
        return y
    top = y + 16
    d.rounded_rectangle([M, top, W - M, top + 64], radius=10, fill=BLACK)
    # warning triangle
    tx, ty = M + 34, top + 32
    d.polygon([(tx, ty - 17), (tx + 19, ty + 15), (tx - 19, ty + 15)], fill=WHITE)
    d.text((tx, ty + 3), "!", font=font("Bold", 24), fill=BLACK, anchor="mm")
    a = alerts[0]
    text = a["event"]
    if a["until"]:
        text += f"  ·  until {a['until'].strftime('%a')} {fmt_time(a['until'])}"
    if len(alerts) > 1:
        text += f"  ·  +{len(alerts) - 1} more"
    f = font("Bold", 32)
    d.text((M + 70, top + 32), fit(d, text, f, W - 2 * M - 90), font=f, fill=WHITE, anchor="lm")
    return top + 64


def wx_at(wx, now, fetched):
    """Weather as it should read at a later time `now`, from data fetched earlier:
    "current" comes from the hourly forecast and the daily rows shift to now's date."""
    if not wx or now - fetched < dt.timedelta(minutes=50):
        return wx
    hourly, daily = wx["hourly"], wx["daily"]
    key = now.strftime("%Y-%m-%dT%H:00")
    if key not in hourly["time"]:
        return None
    i = hourly["time"].index(key)
    k = daily["time"].index(now.date().isoformat()) if now.date().isoformat() in daily["time"] else None
    if k is None:
        return None
    temp = hourly["temperature_2m"][i]
    feels = temp
    wind = wx["current"].get("wind_speed_10m", 0)
    if temp <= 50 and wind > 3:      # keep the current wind; wind chill from forecast temp
        v = wind ** 0.16
        feels = 35.74 + 0.6215 * temp - 35.75 * v + 0.4275 * temp * v
    cur = {"temperature_2m": temp, "apparent_temperature": feels, "weather_code": hourly["weather_code"][i],
           "wind_speed_10m": wind, "is_day": (hourly.get("is_day") or [1] * len(hourly["time"]))[i]}
    return {"current": cur, "hourly": hourly,
            "daily": {name: vals[k:] for name, vals in daily.items()}}


def render(now, wx, events, errors, note="", alerts=(), updated=None):
    img = Image.new("L", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    today = now.date()
    updated = updated or now
    events = [ev for ev in events if ev["start"] is None or ev["end"] > now]
    alerts = [a for a in alerts if not a.get("until") or a["until"] > now]

    # Header -------------------------------------------------------------
    d.text((M, 40), now.strftime("%A"), font=font("Bold", 84), fill=BLACK)
    d.text((M, 148), now.strftime("%A, %b ") + str(now.day), font=font("Medium", 40), fill=DARK)
    sunline = moon_phase(today)
    if wx and wx["daily"].get("sunrise"):
        rise = dt.datetime.fromisoformat(wx["daily"]["sunrise"][0])
        sset = dt.datetime.fromisoformat(wx["daily"]["sunset"][0])
        sunline = f"Rise {fmt_time(rise)}  ·  Set {fmt_time(sset)}  ·  {sunline}"
    d.text((M, 198), fit(d, sunline, font("Medium", 26), 600), font=font("Medium", 26), fill=MID)

    # Current weather (top right) ---------------------------------------
    y = 236
    if wx:
        cur, daily = wx["current"], wx["daily"]
        label = WMO.get(cur["weather_code"], ("—", "cloud"))[0]
        kind = icon_kind(cur["weather_code"], cur.get("is_day", 1))
        temp = f"{round(cur['temperature_2m'])}°"
        tw = d.textlength(temp, font=font("Bold", 120))
        icon(d, kind, W - M - tw - 95, 125, 66)
        d.text((W - M, 60), temp, font=font("Bold", 120), fill=BLACK, anchor="ra")
        d.text((W - M, 192), label, font=font("SemiBold", 34), fill=DARK, anchor="ra")

        hi, lo = round(daily["temperature_2m_max"][0]), round(daily["temperature_2m_min"][0])
        pop = daily["precipitation_probability_max"][0]
        summary = (f"High {hi}°  ·  Low {lo}°  ·  Feels {round(cur['apparent_temperature'])}°"
                   f"  ·  Wind {round(cur['wind_speed_10m'])} mph")
        if pop:
            summary += f"  ·  {pop}% rain"
        d.line([M, y, W - M, y], fill=BLACK, width=3)
        y = draw_alerts(d, alerts, y)
        d.text((M, y + 20), fit(d, summary, font("SemiBold", 33), W - 2 * M), font=font("SemiBold", 33), fill=DARK)
        y += 80

        # Hourly strip: next 6 slots, every 2 hours
        times = [dt.datetime.fromisoformat(t).replace(tzinfo=TZ) for t in wx["hourly"]["time"]]
        idx = next((i for i, t in enumerate(times) if t >= now.replace(minute=0, second=0, microsecond=0)), 0)
        slots = [idx + 1 + 2 * k for k in range(5) if idx + 1 + 2 * k < len(times)]
        colw = (W - 2 * M) / max(len(slots), 1)
        for k, i in enumerate(slots):
            cx = M + colw * k + colw / 2
            d.text((cx, y + 6), fmt_time(times[i]), font=font("SemiBold", 32), fill=MID, anchor="ma")
            icon(d, icon_kind(wx["hourly"]["weather_code"][i], wx["hourly"].get("is_day", [1] * len(times))[i]),
                 cx, y + 86, 37)
            d.text((cx, y + 132), f"{round(wx['hourly']['temperature_2m'][i])}°", font=font("Bold", 44),
                   fill=BLACK, anchor="ma")
            p = wx["hourly"]["precipitation_probability"][i]
            if p and p >= 20:
                d.text((cx, y + 184), f"{p}%", font=font("SemiBold", 28), fill=MID, anchor="ma")
        y += 226

        # Next 4 days
        d.line([M, y, W - M, y], fill=LIGHT, width=2)
        y += 20
        colw = (W - 2 * M) / 4
        for k in range(1, min(5, len(daily["time"]))):
            cx = M + colw * (k - 1) + colw / 2
            day = dt.date.fromisoformat(daily["time"][k])
            d.text((cx, y), day.strftime("%a"), font=font("Bold", 34), fill=DARK, anchor="ma")
            icon(d, icon_kind(daily["weather_code"][k]), cx, y + 82, 37)
            d.text((cx, y + 128), f"{round(daily['temperature_2m_max'][k])}° / "
                                  f"{round(daily['temperature_2m_min'][k])}°",
                   font=font("SemiBold", 34), fill=BLACK, anchor="ma")
        y += 186
    else:
        d.line([M, y, W - M, y], fill=BLACK, width=3)
        y = draw_alerts(d, alerts, y)
        d.text((M, y + 20), "Weather unavailable", font=font("SemiBold", 34), fill=MID)
        y += 80

    # Countdowns -----------------------------------------------------------
    counts, seen_c = [], set()
    for ev in events:
        if ev.get("countdown") and ev.get("first_day", True) and ev["date"] >= today \
                and ev["title"].lower() not in seen_c:
            seen_c.add(ev["title"].lower())
            counts.append(ev)
    if counts:
        d.line([M, y, W - M, y], fill=LIGHT, width=2)
        x, cy = M, y + 18
        nf, tf = font("Bold", 34), font("SemiBold", 32)
        for ev in counts[:4]:
            n = (ev["date"] - today).days
            num = "Today" if n == 0 else "Tomorrow" if n == 1 else f"{n} days"
            title = fit(d, ev["title"], tf, 360)
            wdt = d.textlength(num, font=nf) + 14 + d.textlength(title, font=tf) + 40
            if x + wdt > W - M:
                break
            d.rounded_rectangle([x, cy, x + wdt, cy + 58], radius=29, outline=BLACK, width=3)
            d.text((x + 20, cy + 29), num, font=nf, fill=BLACK, anchor="lm")
            d.text((x + 20 + d.textlength(num, font=nf) + 14, cy + 29), title, font=tf, fill=DARK, anchor="lm")
            x += wdt + 16
        y += 94

    # Calendar -------------------------------------------------------------
    d.line([M, y, W - M, y], fill=BLACK, width=3)
    y += 26
    footer_top = H - 74
    title_f, time_f, head_f = font("SemiBold", 42), font("Bold", 38), font("Bold", 44)
    time_col = 215
    row = 60

    by_day = {}
    for ev in events:
        by_day.setdefault(ev["date"], []).append(ev)
    days = [today, today + dt.timedelta(days=1)] + sorted(k for k in by_day if k > today + dt.timedelta(days=1))

    # Today and tomorrow always show; after that, the next days that have
    # anything on them, however far out, until the screen is full.
    week_end = today + dt.timedelta(days=7)
    hidden, full = 0, False
    for day in days:
        evs = by_day.get(day, [])
        if day > today + dt.timedelta(days=1) and not evs:
            continue
        if full or y + 64 + row > footer_top:
            full = True
            hidden += len(evs) if day < week_end else 0
            continue
        label, suffix = day_label(day, today)
        d.text((M, y), label, font=head_f, fill=BLACK)
        if not evs:   # empty today/tomorrow: one compact line
            sx = M + d.textlength(label, font=head_f) + 22
            d.text((sx, y + 8), "Nothing scheduled", font=font("Medium", 36), fill=MID)
            y += 64 + 6
            continue
        if suffix:
            d.text((M + d.textlength(label, font=head_f) + 18, y + 10), suffix,
                   font=font("SemiBold", 32), fill=MID)
        y += 64
        for ev in evs:
            if y + row > footer_top:
                full = True
                hidden += 1 if day < week_end else 0
                continue
            if ev["start"] is None:
                d.rounded_rectangle([M, y + 4, M + time_col - 30, y + 48], radius=8, fill=BLACK)
                d.text((M + (time_col - 30) / 2, y + 26), "ALL DAY", font=font("Bold", 25), fill=WHITE, anchor="mm")
            else:
                happening = ev["start"] <= now < ev["end"]
                t = "Now" if happening else fmt_time(ev["start"])
                d.text((M, y), t, font=time_f, fill=BLACK)
            tx = M + time_col
            if ev.get("holiday") and not ev.get("label"):
                ev["label"] = "US"
            if ev.get("label"):
                bf = font("Bold", 26)
                bw = max(44, d.textlength(ev["label"], font=bf) + 22)
                d.rounded_rectangle([tx, y + 5, tx + bw, y + 49], radius=22, outline=BLACK, width=3)
                d.text((tx + bw / 2, y + 27), ev["label"], font=bf, fill=BLACK, anchor="mm")
                tx += bw + 14
            d.text((tx, y), fit(d, ev["title"], title_f, W - M - tx), font=title_f, fill=BLACK)
            y += row
        y += 14

    if hidden:
        d.text((W - M, footer_top - 46), f"+{hidden} more", font=font("SemiBold", 32), fill=MID, anchor="ra")

    # Footer ---------------------------------------------------------------
    d.line([M, footer_top, W - M, footer_top], fill=LIGHT, width=2)
    stamp = f"Updated {updated.strftime('%a')} {fmt_time(updated)}" + (f"  ·  {note}" if note else "")
    if errors:
        stamp += "  ·  " + " / ".join(errors)
    d.text((M, footer_top + 18), fit(d, stamp, font("Medium", 28), W - 2 * M - 250), font=font("Medium", 28), fill=MID)
    return img


# ------------------------------------------------------------------- quotes

QUOTES = json.loads((Path(__file__).parent / "quotes.json").read_text())


# ------------------------------------------------------------ weather page

def render_weather(now, wx, errors, alerts=(), updated=None):
    """Weather only, in large type. The Kindle draws the live clock top-left."""
    img = Image.new("L", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    today = now.date()
    updated = updated or now
    alerts = [a for a in alerts if not a.get("until") or a["until"] > now]

    draw_header(d, now, wx)
    y = 250
    y = draw_alerts(d, alerts, y)

    footer_top = H - 74
    if not wx:
        d.text((W / 2, 640), "Weather unavailable", font=font("Bold", 72), fill=BLACK, anchor="mm")
        d.text((W / 2, 740), "Will keep trying", font=font("Medium", 44), fill=MID, anchor="mm")
    else:
        cur, daily, hourly = wx["current"], wx["daily"], wx["hourly"]
        squeeze = 60 if alerts else 0

        # Now: big icon, huge temperature, condition
        label = WMO.get(cur["weather_code"], ("—", "cloud"))[0]
        top = y + 24
        icon(d, icon_kind(cur["weather_code"], cur.get("is_day", 1)), M + 150, top + 165 - squeeze // 2, 125 - squeeze // 4)
        tf = font("Bold", 250 - squeeze)
        d.text((W - M, top - 10), f"{round(cur['temperature_2m'])}°", font=tf, fill=BLACK, anchor="ra")
        pop = daily["precipitation_probability_max"][0] or 0
        if pop >= 20:
            label += f"  ·  {pop}% rain"
        d.text((W - M, top + 270 - squeeze), fit(d, label, font("SemiBold", 54), W - 2 * M - 300),
               font=font("SemiBold", 54), fill=DARK, anchor="ra")
        y = top + 350 - squeeze

        # Today's numbers: one row of four
        tiles = [("High", f"{round(daily['temperature_2m_max'][0])}°"),
                 ("Low", f"{round(daily['temperature_2m_min'][0])}°"),
                 ("Feels", f"{round(cur['apparent_temperature'])}°"),
                 ("Wind", f"{round(cur['wind_speed_10m'])} mph")]
        # White on black band
        d.rounded_rectangle([M, y, W - M, y + 128], radius=18, fill=BLACK)
        colw = (W - 2 * M) / 4
        for i, (lab, val) in enumerate(tiles):
            cx = M + colw * i + colw / 2
            if i:
                d.line([M + colw * i, y + 22, M + colw * i, y + 106], fill=MID, width=2)
            d.text((cx, y + 14), lab, font=font("SemiBold", 32), fill=WHITE, anchor="ma")
            d.text((cx, y + 52), fit(d, val, font("Bold", 60), colw - 16), font=font("Bold", 60), fill=WHITE, anchor="ma")
        y += 150

        # Next hours: 5 slots, 2 hours apart
        y += 6
        times = [dt.datetime.fromisoformat(t).replace(tzinfo=TZ) for t in hourly["time"]]
        idx = next((i for i, t in enumerate(times) if t >= now.replace(minute=0, second=0, microsecond=0)), 0)
        slots = [idx + 1 + 2 * k for k in range(5) if idx + 1 + 2 * k < len(times)]
        colw = (W - 2 * M) / max(len(slots), 1)
        isday = hourly.get("is_day") or [1] * len(times)
        for k, i in enumerate(slots):
            cx = M + colw * k + colw / 2
            d.text((cx, y + 16), fmt_time(times[i]), font=font("SemiBold", 40), fill=MID, anchor="ma")
            icon(d, icon_kind(hourly["weather_code"][i], isday[i]), cx, y + 112, 44)
            d.text((cx, y + 168), f"{round(hourly['temperature_2m'][i])}°", font=font("Bold", 64), fill=BLACK, anchor="ma")
            p = hourly["precipitation_probability"][i]
            if p and p >= 20:
                d.text((cx, y + 240), f"{p}%", font=font("SemiBold", 34), fill=MID, anchor="ma")
        y += 300

        # Next days
        d.rounded_rectangle([M, y + 4, W - M, y + 76], radius=16, fill=BLACK)
        ndays = min(4, len(daily["time"]) - 1)
        colw = (W - 2 * M) / max(ndays, 1)
        for k in range(1, ndays + 1):
            cx = M + colw * (k - 1) + colw / 2
            day = dt.date.fromisoformat(daily["time"][k])
            d.text((cx, y + 40), day.strftime("%a"), font=font("Bold", 46), fill=WHITE, anchor="mm")
            icon(d, icon_kind(daily["weather_code"][k]), cx, y + 132, 44)
            hi = f"{round(daily['temperature_2m_max'][k])}°"; lo = f"  {round(daily['temperature_2m_min'][k])}°"
            hf, lf = font("Bold", 56), font("SemiBold", 42)
            x0 = cx - (d.textlength(hi, font=hf) + d.textlength(lo, font=lf)) / 2
            d.text((x0, y + 246), hi, font=hf, fill=BLACK, anchor="ls")
            d.text((x0 + d.textlength(hi, font=hf), y + 246), lo, font=lf, fill=MID, anchor="ls")

    # Footer (the Kindle draws its battery level bottom-right)
    d.line([M, footer_top, W - M, footer_top], fill=LIGHT, width=2)
    stamp = f"Updated {updated.strftime('%a')} {fmt_time(updated)}"
    if errors:
        stamp += "  ·  " + " / ".join(errors)
    d.text((M, footer_top + 18), fit(d, stamp, font("Medium", 28), W - 2 * M - 250), font=font("Medium", 28), fill=MID)
    return img


def thanksgiving_week(day):
    """Sunday before through Sunday after US Thanksgiving (4th Thursday of November)."""
    first = dt.date(day.year, 11, 1)
    tg = first + dt.timedelta(days=(3 - first.weekday()) % 7 + 21)
    return tg - dt.timedelta(days=4) <= day <= tg + dt.timedelta(days=3)


def christmas_season(day):
    """The weeks around Christmas and New Year: Dec 20 through Jan 3."""
    return (day.month, day.day) >= (12, 20) or (day.month, day.day) <= (1, 3)


def pick_quote(t):
    """(theme, [text, source]) for this 15-minute slot.

    Thanksgiving week: gratitude quotes. Dec 20 - Jan 3: Christmas quotes, with
    New Year ones mixed in from Dec 29. Otherwise uplifting quotes. Each list is
    shown once, in random order, before anything in it comes around again."""
    import random
    day, quarter = t.date(), t.minute // 15
    slot = day.toordinal() * 96 + t.hour * 4 + quarter
    if thanksgiving_week(day):
        theme = "gratitude"
        pool = list(QUOTES[theme])
    elif christmas_season(day):
        theme = "christmas"
        pool = list(QUOTES[theme])
        if day.month == 1 or day.day >= 29:
            pool += QUOTES["newyear"]
    else:
        theme = "uplifting"
        pool = list(QUOTES[theme])
    cycle, i = divmod(slot, len(pool))
    random.Random(cycle).shuffle(pool)
    return theme, pool[i]


def verse_of_day(day):
    """("scripture", [text, reference]), or None in the holiday weeks. The
    Kindle alternates this page with the quote page."""
    import random
    if thanksgiving_week(day) or christmas_season(day):
        return None
    pool = list(QUOTES["scripture"])
    cycle, i = divmod(day.toordinal(), len(pool))
    random.Random(cycle).shuffle(pool)
    return "scripture", pool[i]


def draw_header(d, now, wx=None):
    """Top band, the same on both pages. The Kindle draws its big live clock
    over x 56-736, y 4-248 (loop.sh draw_clock); the weekday printed there only
    shows when there is no clock (on battery)."""
    d.text((M, 40), now.strftime("%A"), font=font("Bold", 84), fill=BLACK)
    x = W - M
    d.text((x, 22), now.strftime("%A"), font=font("Bold", 46), fill=BLACK, anchor="ra")
    d.text((x, 78), now.strftime("%b ") + str(now.day), font=font("Bold", 46), fill=BLACK, anchor="ra")
    if wx and wx["daily"].get("sunrise"):
        for yy, lab, key in ((148, "Rise", "sunrise"), (194, "Set", "sunset")):
            tm = fmt_time(dt.datetime.fromisoformat(wx["daily"][key][0]))
            d.text((x, yy), f"{lab} {tm}", font=font("SemiBold", 34), fill=DARK, anchor="ra")
    d.line([M, 250, W - M, 250], fill=BLACK, width=4)


def wrap(d, text, f, maxw):
    lines, line = [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if d.textlength(trial, font=f) <= maxw or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


LABELS = {"gratitude": "Thanksgiving week", "christmas": "Merry Christmas & Happy New Year",
          "scripture": "Verse of the day", "uplifting": "Something to think about"}


def render_quote(t, item=None):
    img = Image.new("L", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    theme, (text, source) = item or pick_quote(t)
    draw_header(d, t)
    d.text((M, 276), LABELS[theme].upper(), font=font("Bold", 30), fill=MID)

    # Largest size that fits under the label.
    maxw, top, bottom = W - 2 * M - 20, 400, H - 60
    for size in range(84, 39, -4):
        f = ImageFont.truetype(str(FONT_DIR / "Inter-MediumItalic.otf"), size)
        lines = wrap(d, text, f, maxw)
        lh = int(size * 1.32)
        if len(lines) * lh + 130 <= bottom - top:
            break
    block = len(lines) * lh + 130
    y = top + (bottom - top - block) // 2
    d.text((M - 6, y - 120), "\u201c", font=font("Bold", 180), fill=LIGHT)
    for ln in lines:
        d.text((M + 10, y), ln, font=f, fill=BLACK)
        y += lh
    d.text((W - M, y + 50), "\u2014 " + source, font=font("SemiBold", 44), fill=DARK, anchor="ra")
    return img


# --------------------------------------------------------------------- mock

def mock(now):
    base = now.replace(minute=0, second=0, microsecond=0)
    hours = [base + dt.timedelta(hours=h) for h in range(48)]
    codes = [3, 3, 2, 2, 61, 61, 63, 3, 2, 1, 0, 0] * 4
    days = [now.date() + dt.timedelta(days=k) for k in range(6)]
    wx = {
        "current": {"temperature_2m": 47.3, "apparent_temperature": 42.1, "weather_code": 2, "wind_speed_10m": 9},
        "hourly": {"time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
                   "temperature_2m": [47 - (i % 12) * 0.8 for i in range(48)],
                   "precipitation_probability": [10, 10, 20, 40, 70, 80, 60, 30, 10, 0, 0, 0] * 4,
                   "weather_code": codes[:48],
                   "is_day": [1 if 7 <= h.hour < 17 else 0 for h in hours]},
        "daily": {"time": [x.isoformat() for x in days], "weather_code": [2, 63, 3, 71, 0, 1],
                  "temperature_2m_max": [51, 46, 41, 34, 38, 44], "temperature_2m_min": [36, 38, 29, 22, 21, 30],
                  "precipitation_probability_max": [40, 85, 20, 60, 0, 5],
                  "sunrise": [f"{x.isoformat()}T07:01" for x in days],
                  "sunset": [f"{x.isoformat()}T16:58" for x in days]},
    }
    t = lambda dd, h, m=0: dt.datetime.combine(now.date() + dt.timedelta(days=dd), dt.time(h, m), TZ)
    events = [
        {"date": now.date(), "start": None, "end": None, "title": "Trash & recycling", "label": "MJ"},
        {"date": now.date(), "start": t(0, 16), "end": t(0, 17), "title": "Piano lesson", "label": "J"},
        {"date": now.date(), "start": t(0, 18, 30), "end": t(0, 20), "title": "Dinner with the Hendersons", "label": "MJ"},
        {"date": now.date() + dt.timedelta(days=1), "start": t(1, 8), "end": t(1, 9), "title": "Dentist – Dr. Patel", "label": "M"},
        {"date": now.date() + dt.timedelta(days=1), "start": t(1, 15, 15), "end": t(1, 16), "title": "Early dismissal", "label": "J"},
        {"date": now.date() + dt.timedelta(days=2), "start": t(2, 19), "end": t(2, 21), "title": "School board meeting", "label": "M"},
        {"date": now.date() + dt.timedelta(days=4), "start": None, "end": None, "title": "Thanksgiving break begins"},
        {"date": now.date() + dt.timedelta(days=4), "start": t(4, 10), "end": t(4, 11), "title": "Flight to Atlanta"},
        {"date": now.date() + dt.timedelta(days=10), "start": None, "end": None, "title": "Thanksgiving",
         "countdown": True},
        {"date": now.date() + dt.timedelta(days=10), "start": None, "end": None, "title": "Thanksgiving Day",
         "holiday": True},
        {"date": now.date() + dt.timedelta(days=17), "start": t(17, 9, 30), "end": t(17, 10, 30),
         "title": "Eye doctor", "label": "M"},
        {"date": now.date() + dt.timedelta(days=39), "start": None, "end": None, "title": "Christmas",
         "countdown": True},
    ]
    alerts = [{"event": "Winter Weather Advisory", "severity": "Moderate",
               "until": dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(19), TZ)}]
    return wx, events, alerts


def main():
    now = dt.datetime.now(TZ)
    out = Path(os.environ.get("OUT", "out/dashboard.png"))
    errors, note, alerts = [], "", []
    wx_time = now
    if "--mock" in sys.argv:
        wx, events, alerts = mock(now)
        note = "2 calendars"
    else:
        import json
        cache = Path(os.environ.get("WX_CACHE", "wx-cache.json"))
        try:
            wx = fetch_weather()
            cache.write_text(json.dumps({"fetched": now.isoformat(), "wx": wx}))
        except Exception as e:  # fall back to the last good forecast, if recent
            print("weather error:", e, file=sys.stderr)
            wx = None
            try:
                c = json.loads(cache.read_text())
                got = dt.datetime.fromisoformat(c["fetched"])
                if now - got < dt.timedelta(hours=36):
                    wx, wx_time = c["wx"], got
                    print(f"weather: cached from {got}")
            except Exception as ce:
                print("no weather cache:", ce, file=sys.stderr)
            if not wx:
                errors = errors + ["weather failed"]
        try:
            alerts = fetch_alerts()
        except Exception as e:  # alerts are a bonus; never block the render
            print("alerts error:", e, file=sys.stderr)
        events = []
        if LAYOUT == "calendar":
            try:
                events, ncal = fetch_events(now)
                note = "no calendars set" if ncal == 0 else f"{ncal} calendar{'s' if ncal > 1 else ''}"
            except Exception as e:
                print("calendar error:", e, file=sys.stderr)
                errors = errors + ["calendar failed"]
    out.parent.mkdir(parents=True, exist_ok=True)
    page = (lambda t, w, err, upd=None: render(t, w, events, err, note, alerts, updated=upd)) if LAYOUT == "calendar" \
        else (lambda t, w, err, upd=None: render_weather(t, w, err, alerts, updated=upd))
    page(now, wx_at(wx, now, wx_time), errors).save(out, optimize=True)
    print("wrote", out)

    # One dashboard frame and one quote page per 15 minutes for the next 24 hours.
    top = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    for k in range(97):
        t = now if k == 0 else top + dt.timedelta(minutes=15 * k + 1)
        stamp = t.strftime("%Y%m%d%H") + f"{t.minute // 15 * 15:02d}"
        fwx = wx_at(wx, t, wx_time)
        ferr = errors + (["weather failed"] if wx and not fwx and "weather failed" not in errors else [])
        page(t, fwx, ferr, now).save(out.with_name(f"{out.stem}-{stamp}.png"), optimize=True)
        render_quote(t).save(out.with_name(f"{out.stem}-q-{stamp}.png"), optimize=True)
    for k in range(2):
        t = now + dt.timedelta(days=k)
        verse = verse_of_day(t.date())
        if verse:
            render_quote(t, verse).save(out.with_name(f"{out.stem}-v-{t:%Y%m%d}.png"), optimize=True)
    print("wrote 97 dashboard frames + 97 quote pages")


if __name__ == "__main__":
    main()
