"""SQLite storage. Garmin and Apple rows live side by side; reading picks the winner."""
import json
import sqlite3
import statistics
from datetime import date, timedelta
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "data" / "health.db"

BASELINE_DAYS = 28
BASELINE_MIN = 14
SIGNALS = ("hrv_rmssd", "resting_hr", "sleep_hours", "body_battery")
VERDICTS = ("hard", "steady", "easy")

# First match wins. Garmin names variants such as trail_running or surfing_v2.
SPORTS = (
    ("Running", ("running",)), ("Gym", ("strength_training",)),
    ("Climbing", ("bouldering", "climbing")), ("Cross-country skiing", ("cross_country", "skate_ski")),
    ("Surfing", ("surfing",)), ("Cycling", ("cycling", "biking")), ("Walking", ("walking", "hiking")),
    ("Football", ("soccer",)), ("Racket sports", ("tennis", "badminton", "squash", "padel", "pickleball")),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw (
  endpoint TEXT, key TEXT, body TEXT, PRIMARY KEY (endpoint, key));
CREATE TABLE IF NOT EXISTS daily (
  day TEXT, source TEXT, metric TEXT, value REAL, PRIMARY KEY (metric, day, source));
CREATE TABLE IF NOT EXISTS activity (
  id TEXT PRIMARY KEY, source TEXT, start TEXT, type TEXT, name TEXT,
  duration_s REAL, distance_m REAL, avg_hr REAL, calories REAL,
  z1 REAL, z2 REAL, z3 REAL, z4 REAL, z5 REAL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path=DEFAULT_PATH):
    if path == DEFAULT_PATH:
        path.parent.mkdir(mode=0o700, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.executescript(SCHEMA)
    return con


def put_raw(con, endpoint, key, item):
    con.execute("INSERT OR REPLACE INTO raw VALUES (?,?,?)", (endpoint, str(key), json.dumps(item)))


def put_daily(con, day, source, metric, value):
    if value is not None:
        con.execute("INSERT OR REPLACE INTO daily VALUES (?,?,?,?)", (day, source, metric, value))


def put_activity(con, row):
    con.execute(f"INSERT OR REPLACE INTO activity VALUES ({','.join('?' * 14)})", row)


def get_meta(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))


def signal(con, metric, today):
    """Latest Garmin value and the usual range (mean ± 1 SD) of the 28 days before it."""
    row = con.execute(
        "SELECT day, value FROM daily WHERE metric=? AND source='garmin' AND day<=? "
        "ORDER BY day DESC LIMIT 1", (metric, today.isoformat())).fetchone()
    if not row:
        return None
    day, value = row
    since = (date.fromisoformat(day) - timedelta(days=BASELINE_DAYS)).isoformat()
    past = [v for (v,) in con.execute(
        "SELECT value FROM daily WHERE metric=? AND source='garmin' AND day>=? AND day<?",
        (metric, since, day))]
    out = {"day": day, "value": value, "days": len(past), "days_needed": BASELINE_MIN}
    if len(past) >= BASELINE_MIN:
        mean, sd = statistics.mean(past), statistics.stdev(past)
        high = min(mean + sd, 100) if metric == "body_battery" else mean + sd  # its scale ends at 100
        out |= {"low": mean - sd, "high": high, "min": min(past), "max": max(past)}
    return out


def readiness(signals, today):
    """How hard to train: count today's signals on the bad side of their usual range.

    None off: hard. One off: steady. Two or more: easy. Needs three readings to judge.
    """
    off, fine = [], []
    for metric, s in signals.items():
        if s and s["day"] == today.isoformat() and "low" in s:
            bad = s["value"] > s["high"] if metric == "resting_hr" else s["value"] < s["low"]
            (off if bad else fine).append(metric)
    enough = len(off) + len(fine) >= 3
    return {"verdict": VERDICTS[min(len(off), 2)] if enough else None, "off": off, "fine": fine}


def last_sleep(con, today):
    row = con.execute("SELECT key, body FROM raw WHERE endpoint='sleep' AND key<=? ORDER BY key DESC LIMIT 1",
                      (today.isoformat(),)).fetchone()
    if not row:
        return None
    s = json.loads(row[1])
    scores = s.get("sleepScores") or {}

    def stage(name):
        target = scores.get(f"{name}Percentage") or {}
        return {"name": name, "seconds": s.get(f"{name}SleepSeconds") or 0,
                "target": [target.get("optimalStart"), target.get("optimalEnd")]}

    return {"day": row[0], "score": (scores.get("overall") or {}).get("value"),
            "start": s.get("sleepStartTimestampLocal"), "end": s.get("sleepEndTimestampLocal"),
            "stages": [stage(n) for n in ("deep", "light", "rem", "awake")]}


def sport(kind):
    return next((name for name, parts in SPORTS if any(p in kind for p in parts)), "Other")


def training(con, switch_day):
    # Once Garmin takes over, Apple Health only holds copies of the same sessions
    rows = con.execute(
        "SELECT substr(start,1,10), type, duration_s, distance_m, z1, z2, z3, z4, z5 FROM activity "
        "WHERE source='garmin' OR substr(start,1,10) < ? ORDER BY start", (switch_day or "9999",))
    return [{"day": day, "sport": sport(kind), "seconds": seconds or 0, "metres": metres,
             "zones": zones if any(zones) else None}
            for day, kind, seconds, metres, *zones in rows]


def dashboard(con, today=None):
    today = today or date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    series = {}
    # 'apple' sorts before 'garmin', so Garmin overwrites Apple on shared days
    for metric, day, source, value in con.execute(
            "SELECT metric, day, source, value FROM daily WHERE day<=? ORDER BY metric, day, source",
            (today.isoformat(),)):
        if metric == "steps" and day == today.isoformat():
            continue  # today's count is still growing and would read as a drop
        series.setdefault(metric, {})[day] = [day, value, source]
    activities = [dict(zip(("start", "type", "name", "duration_s", "distance_m", "avg_hr"), r))
                  for r in con.execute(
                      "SELECT start, type, name, duration_s, distance_m, avg_hr FROM activity "
                      "WHERE substr(start,1,10)=? ORDER BY start", (yesterday,))]
    signals = {m: signal(con, m, today) for m in SIGNALS}
    switch_day = con.execute(
        "SELECT min(day) FROM daily WHERE source='garmin' AND metric='resting_hr'").fetchone()[0]
    return {
        "today": today.isoformat(),
        "readiness": readiness(signals, today),
        "sleep": last_sleep(con, today),
        "training": training(con, switch_day),
        "yesterday": {"day": yesterday, "activities": activities,
                      "steps": series.get("steps", {}).get(yesterday, [None, None])[1]},
        "signals": signals,
        "series": {m: list(days.values()) for m, days in series.items()},
        "switch_day": switch_day,
        "last_sync": get_meta(con, "last_sync"),
    }
