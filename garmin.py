"""Pull data from the Garmin Connect Personal API into SQLite.

API docs: https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
"""
import json
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import db

BASE = "https://personal.connectapi.garmin.com"
KEY_FILE = Path(__file__).parent / "data" / "garmin_key.txt"
FIRST_SYNC_DAYS = 90
OVERLAP_DAYS = 7  # the watch can upload late and Garmin revises recent days
CHUNK_DAYS = 28   # smallest documented range limit among Garmin's daily endpoints
PAGE = 99


class GarminError(Exception):
    pass


class RateLimited(GarminError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib would forward the Authorization header to the redirect target
    def redirect_request(self, *args):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def send(path, auth, method="GET"):
    req = urllib.request.Request(BASE + path, method=method, headers={
        "Authorization": auth, "Accept": "*/*", "User-Agent": "health-dashboard/1.0"})
    try:
        with _opener.open(req, timeout=30) as res:
            return res.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited("Garmin's rate limit was reached. Try again later.") from e
        raise GarminError(f"Garmin answered {e.code} for {path.split('?')[0]}") from e
    except OSError as e:
        raise GarminError(f"Could not reach Garmin: {getattr(e, 'reason', e)}") from e


def get_json(path, auth):
    body = send(path, auth)
    try:
        return json.loads(body) if body else None
    except ValueError as e:
        raise GarminError(f"Garmin sent something other than JSON for {path.split('?')[0]}") from e


def get_token():
    try:
        key = KEY_FILE.read_text().strip()
    except FileNotFoundError:
        key = ""
    if not key:
        raise GarminError("No Garmin key found. Save it in data/garmin_key.txt.")
    try:
        token = send("/personalapitoken-service/personal-api/personal-api-key/token",
                     f"ApiKey {key}", "POST").strip()  # the reply is the bare token, not JSON
    except RateLimited:
        raise
    except GarminError as e:
        raise GarminError(f"Could not get an access token. Is the key valid and not expired? {e}") from e
    if not token:
        raise GarminError("Garmin sent an empty access token.")
    return token


def dig(item, *keys):
    for k in keys:
        item = (item or {}).get(k)
    return item


def save_summaries(con, res):
    for s in (res or {}).get("data") or []:
        if not s.get("includesWellnessData"):
            continue
        day = s["calendarDate"]
        db.put_raw(con, "dailysummaries", day, s)
        db.put_daily(con, day, "garmin", "steps", dig(s, "movement", "steps", "value"))
        db.put_daily(con, day, "garmin", "resting_hr", dig(s, "heartRate", "restingValue"))
        db.put_daily(con, day, "garmin", "body_battery", dig(s, "bodyBattery", "maxValue"))


def save_sleep(con, res):
    for s in res or []:
        if s.get("sleepTimeSeconds"):
            db.put_raw(con, "sleep", s["calendarDate"], s)
            db.put_daily(con, s["calendarDate"], "garmin", "sleep_hours", s["sleepTimeSeconds"] / 3600)


def save_hrv(con, res):
    for s in (res or {}).get("hrvSummaries") or []:
        db.put_raw(con, "hrv", s["calendarDate"], s)
        db.put_daily(con, s["calendarDate"], "garmin", "hrv_rmssd", s.get("lastNightAvg"))


def save_vo2(con, res):
    for s in res or []:
        v = s.get("generic") or {}
        if v.get("calendarDate"):
            db.put_raw(con, "maxmet", v["calendarDate"], s)
            db.put_daily(con, v["calendarDate"], "garmin", "vo2max",
                         v.get("vo2MaxPreciseValue") or v.get("vo2MaxValue"))


def save_weight(con, res):
    for s in sorted(res or [], key=lambda s: s.get("timestampGMT") or 0):
        kg = s.get("weight")
        if kg:
            if kg > 1000:  # documented as kilograms, but Garmin's other APIs use grams
                kg /= 1000
            db.put_raw(con, "weight", f"{s['calendarDate']}/{s.get('timestampGMT')}", s)
            db.put_daily(con, s["calendarDate"], "garmin", "weight", kg)


def save_activities(con, res):
    for a in res or []:
        db.put_raw(con, "activities", a["activityId"], a)
        db.put_activity(con, (
            f"garmin:{a['activityId']}", "garmin", a["startTimeLocal"].replace("T", " ")[:19],
            dig(a, "activityType", "typeKey") or "other", a.get("activityName"),
            a.get("duration"), a.get("distance"), a.get("averageHR"), a.get("calories"),
            *(a.get(f"hrTimeInZone_{z}") for z in range(1, 6))))


RANGES = (
    ("daily summaries", "/usersummary-service/v2/dailysummaries?startDate={0}&endDate={1}", save_summaries),
    ("sleep", "/sleep-service/sleep/dailySleepSummariesByDate?startDate={0}&endDate={1}", save_sleep),
    ("HRV", "/hrv-service/hrv/daily/{0}/{1}", save_hrv),
    ("VO2 max", "/metrics-service/metrics/maxmet/daily/{0}/{1}", save_vo2),
    ("weight", "/weight-service/weight/all/{0}/{1}", save_weight),
)


def chunks(start, end):
    while start <= end:
        stop = min(start + timedelta(days=CHUNK_DAYS - 1), end)
        yield start, stop
        start = stop + timedelta(days=1)


def fetch_activities(con, auth, start, end):
    offset = 0
    while True:
        page = get_json("/activitylist-service/activities/search/activities"
                       f"?start={offset}&limit={PAGE}&startDate={start}&endDate={end}", auth)
        save_activities(con, page)
        if not page or len(page) < PAGE:
            return
        offset += PAGE


def sync(con, today=None):
    """Fetch everything since the last complete sync. Returns a list of problems."""
    today = today or date.today()
    last = db.get_meta(con, "last_sync")
    start = (date.fromisoformat(last[:10]) - timedelta(days=OVERLAP_DAYS) if last
             else today - timedelta(days=FIRST_SYNC_DAYS))
    auth = f"Bearer {get_token()}"

    def ranged(path, save):
        for a, b in chunks(start, today):
            save(con, get_json(path.format(a, b), auth))

    jobs = [(name, lambda p=path, s=save: ranged(p, s)) for name, path, save in RANGES]
    jobs.append(("activities", lambda: fetch_activities(con, auth, start, today)))
    problems = []
    for name, job in jobs:
        try:
            job()
        except RateLimited as e:
            problems.append(f"{name}: {e}")
            break
        except GarminError as e:
            problems.append(f"{name}: {e}")
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            problems.append(f"{name}: Garmin's reply had an unexpected shape ({type(e).__name__}: {e})")
        finally:
            con.commit()
    # Only a complete sync moves the marker, so the next run refetches whatever failed
    if not problems:
        db.set_meta(con, "last_sync", datetime.now().isoformat(timespec="seconds"))
        con.commit()
    return problems
