"""One-time import of an iPhone Health export: python3 apple_health.py path/to/export.zip"""
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta

import db

Q = "HKQuantityTypeIdentifier"
MEAN = {Q + "RestingHeartRate": "resting_hr", Q + "HeartRateVariabilitySDNN": "hrv_sdnn"}
LAST = {Q + "BodyMass": "weight", Q + "VO2Max": "vo2max"}
KG = {"kg": 1, "g": 0.001, "lb": 0.45359237, "st": 6.35029318}
METRES = {"km": 1000, "m": 1, "mi": 1609.344}
SECONDS = {"min": 60, "s": 1, "hr": 3600}
TYPES = {"Running": "running", "Walking": "walking", "Hiking": "hiking", "Cycling": "cycling",
         "TraditionalStrengthTraining": "strength_training",
         "FunctionalStrengthTraining": "strength_training", "Climbing": "bouldering",
         "CrossCountrySkiing": "cross_country_skiing", "SurfingSports": "surfing"}


def when(text):
    return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")


def from_garmin(source):
    # Garmin Connect writes into Apple Health too, and is called just "Connect" there
    return source.strip().lower() == "connect" or "garmin" in source.lower()


def is_watch(el):
    return "watch" in (el.get("sourceName", "") + el.get("device", "")).lower()


def merged_seconds(spans):
    total, end = 0, datetime.min
    for a, b in sorted(spans):
        if b > end:
            total += (b - max(a, end)).total_seconds()
            end = b
    return total


def open_export(path):
    archive = zipfile.ZipFile(path)
    # The file name inside the zip depends on the phone's language
    for info in sorted(archive.infolist(), key=lambda i: -i.file_size):
        if info.filename.endswith(".xml"):
            with archive.open(info) as f:
                if b"<HealthData" in f.read(200_000):
                    return archive.open(info)
    raise SystemExit("No Apple Health data found in that zip.")


def parse(stream):
    steps = defaultdict(lambda: defaultdict(float))
    means = defaultdict(list)
    lasts = {}
    sleep = defaultdict(lambda: defaultdict(list))
    workouts = []
    events = ET.iterparse(stream, events=("start", "end"))
    _, root = next(events)
    for event, el in events:
        if event == "start" or el.tag not in ("Record", "Workout"):
            continue
        if not from_garmin(el.get("sourceName", "")):
            kind = el.get("type")
            if el.tag == "Workout":
                workouts.append(workout(el))
            elif kind == Q + "StepCount":
                steps[el.get("startDate")[:10]][el.get("sourceName")] += float(el.get("value"))
            elif kind in MEAN:
                means[MEAN[kind], el.get("startDate")[:10]].append(float(el.get("value")))
            elif kind in LAST:
                value = float(el.get("value"))
                if kind == Q + "BodyMass":
                    value *= KG[el.get("unit")]
                key, start = (LAST[kind], el.get("startDate")[:10]), el.get("startDate")
                lasts[key] = max(lasts.get(key, ("", 0)), (start, value))
            elif kind == "HKCategoryTypeIdentifierSleepAnalysis" and "Asleep" in el.get("value", ""):
                a, b = when(el.get("startDate")), when(el.get("endDate"))
                if not 12 <= a.hour < 18:  # naps: Garmin leaves them out of sleep time too
                    night = (a + timedelta(hours=6)).date().isoformat()
                    sleep[night][is_watch(el), el.get("sourceName")].append((a, b))
        root.clear()  # exports can be gigabytes; keep memory flat

    daily = []
    # shortcut: phone and watch both count steps, so take the busier one per day.
    # Undercounts days split between them; merge minute by minute if that matters.
    daily += [(day, "steps", max(by.values())) for day, by in steps.items()]
    daily += [(day, metric, sum(v) / len(v)) for (metric, day), v in means.items()]
    daily += [(day, metric, v) for (metric, day), (_, v) in lasts.items()]
    for day, by in sleep.items():
        watch = [s for (w, _), s in by.items() if w]
        daily.append((day, "sleep_hours", max(map(merged_seconds, watch or by.values())) / 3600))
    return daily, dedupe(workouts)


def workout(el):
    stats = {s.get("type", "").removeprefix(Q): s for s in el.iter("WorkoutStatistics")}
    distance = next((float(s.get("sum")) * METRES.get(s.get("unit"), 0)
                     for t, s in stats.items() if t.startswith("Distance") and s.get("sum")), None)
    if distance is None and el.get("totalDistance"):
        distance = float(el.get("totalDistance")) * METRES.get(el.get("totalDistanceUnit"), 0)
    heart, energy = stats.get("HeartRate"), stats.get("ActiveEnergyBurned")
    start, end = when(el.get("startDate")), when(el.get("endDate"))
    name = el.get("workoutActivityType", "").removeprefix("HKWorkoutActivityType")
    seconds = (float(el.get("duration")) * SECONDS.get(el.get("durationUnit"), 60)
               if el.get("duration") else (end - start).total_seconds())
    return {"watch": is_watch(el), "start": start, "end": end, "row": (
        f"apple:{el.get('startDate')}:{name}", "apple", start.isoformat(" "),
        TYPES.get(name, name.lower() or "other"), None, seconds, distance or None,
        float(heart.get("average")) if heart is not None and heart.get("average") else None,
        float(energy.get("sum")) if energy is not None and energy.get("sum") else None,
        None, None, None, None, None)}


def dedupe(workouts):
    """Apps such as Strava save a second copy of a watch workout; keep the watch's."""
    kept = defaultdict(list)
    for w in sorted(workouts, key=lambda w: not w["watch"]):
        same_day = kept[w["start"].date()]
        shorter = lambda k: min(w["end"] - w["start"], k["end"] - k["start"])
        if not any(min(w["end"], k["end"]) - max(w["start"], k["start"]) > shorter(k) / 2 for k in same_day):
            same_day.append(w)
    return [w["row"] for day in kept.values() for w in day]


def import_export(con, path):
    with open_export(path) as stream:
        daily, workouts = parse(stream)
    with con:  # replaces any earlier import, all or nothing
        con.execute("DELETE FROM daily WHERE source='apple'")
        con.execute("DELETE FROM activity WHERE source='apple'")
        for day, metric, value in daily:
            db.put_daily(con, day, "apple", metric, value)
        for row in workouts:
            db.put_activity(con, row)
    return daily, workouts


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print("Reading the export. A large one can take several minutes.")
    try:
        days, sessions = import_export(db.connect(), sys.argv[1])
    except (OSError, zipfile.BadZipFile, ET.ParseError) as e:
        raise SystemExit(f"Could not read the export: {e}")
    counts = defaultdict(int)
    for _, metric, _ in days:
        counts[metric] += 1
    for metric, n in sorted(counts.items()):
        print(f"  {metric}: {n} days")
    print(f"  workouts: {len(sessions)}")
