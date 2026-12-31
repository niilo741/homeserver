"""python3 -m unittest"""
import io
import json
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import apple_health
import db
import garmin

TODAY = date(2026, 12, 22)
Q = "HKQuantityTypeIdentifier"


def record(kind, value, start, end=None, source="Apple Watch", unit="count"):
    return (f'<Record type="{kind}" sourceName="{source}" unit="{unit}" value="{value}" '
            f'startDate="{start} +0200" endDate="{end or start} +0200"/>')


def workout(source, start, end, kind="Running"):
    return (f'<Workout workoutActivityType="HKWorkoutActivityType{kind}" duration="30" durationUnit="min" '
            f'sourceName="{source}" startDate="{start} +0200" endDate="{end} +0200">'
            f'<WorkoutStatistics type="{Q}DistanceWalkingRunning" sum="5" unit="km"/>'
            f'<WorkoutStatistics type="{Q}HeartRate" average="150" unit="count/min"/></Workout>')


def parse(*items):
    daily, workouts = apple_health.parse(io.BytesIO(f"<HealthData>{''.join(items)}</HealthData>".encode()))
    return {(d, m): v for d, m, v in daily}, workouts


class Apple(unittest.TestCase):
    def test_steps_are_not_double_counted(self):
        daily, _ = parse(
            record(Q + "StepCount", 3000, "2026-01-05 08:00:00"),
            record(Q + "StepCount", 4000, "2026-01-05 12:00:00"),
            record(Q + "StepCount", 5000, "2026-01-05 08:00:00", source="iPhone"),
            record(Q + "StepCount", 90000, "2026-01-05 08:00:00", source="Connect"))
        self.assertEqual(daily["2026-01-05", "steps"], 7000)

    def test_sleep_counts_overlap_once_on_the_wake_up_day(self):
        kind, v = "HKCategoryTypeIdentifierSleepAnalysis", "HKCategoryValueSleepAnalysis"
        daily, _ = parse(
            record(kind, v + "AsleepCore", "2026-01-05 23:00:00", "2026-01-06 03:00:00"),
            record(kind, v + "AsleepREM", "2026-01-06 02:00:00", "2026-01-06 06:00:00"),
            record(kind, v + "InBed", "2026-01-05 21:00:00", "2026-01-06 09:00:00"),
            record(kind, v + "Awake", "2026-01-06 06:00:00", "2026-01-06 07:00:00"),
            record(kind, v + "AsleepUnspecified", "2026-01-05 21:00:00", "2026-01-06 09:00:00", source="iPhone"),
            record(kind, v + "AsleepCore", "2026-01-06 14:00:00", "2026-01-06 15:00:00"))
        self.assertEqual(daily, {("2026-01-06", "sleep_hours"): 7})

    def test_weight_converts_and_keeps_last(self):
        daily, _ = parse(record(Q + "BodyMass", 200, "2026-01-05 20:00:00", unit="lb"),
                         record(Q + "BodyMass", 80, "2026-01-05 08:00:00", unit="kg"))
        self.assertAlmostEqual(daily["2026-01-05", "weight"], 90.718, 2)

    def test_copied_workout_is_dropped(self):
        _, rows = parse(workout("Strava", "2026-01-05 10:00:10", "2026-01-05 10:30:00"),
                        workout("Apple Watch", "2026-01-05 10:00:00", "2026-01-05 10:30:00"),
                        workout("Apple Watch", "2026-01-05 18:00:00", "2026-01-05 18:30:00", "Climbing"))
        self.assertEqual([(r[3], r[5], r[6], r[7]) for r in rows],
                         [("running", 1800, 5000, 150), ("bouldering", 1800, 5000, 150)])

    def test_import_finds_translated_file_and_replaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vienti.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("a/cda.xml", "<ClinicalDocument>" + " " * 9999 + "</ClinicalDocument>")
                z.writestr("a/tiedot.xml", '<?xml version="1.0"?><!DOCTYPE HealthData [<!ELEMENT HealthData ANY>]>'
                           f'<HealthData>{record(Q + "RestingHeartRate", 50, "2026-01-05 08:00:00")}</HealthData>')
            con = db.connect(":memory:")
            db.put_daily(con, "2020-01-01", "apple", "resting_hr", 99)
            con.commit()
            apple_health.import_export(con, path)
            self.assertEqual(con.execute("SELECT day, value FROM daily").fetchall(), [("2026-01-05", 50)])


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(":memory:")

    def fill(self, days, value=lambda i: 50 + i % 2):
        for i in range(1, days + 1):
            db.put_daily(self.con, (TODAY - timedelta(days=i)).isoformat(), "garmin", "resting_hr", value(i))

    def test_garmin_wins_shared_days(self):
        for source, v in (("garmin", 50), ("apple", 60)):
            db.put_daily(self.con, "2026-12-10", source, "resting_hr", v)
        db.put_daily(self.con, "2026-12-01", "apple", "resting_hr", 61)
        d = db.dashboard(self.con, TODAY)
        self.assertEqual(d["series"]["resting_hr"], [["2026-12-01", 61, "apple"], ["2026-12-10", 50, "garmin"]])
        self.assertEqual(d["switch_day"], "2026-12-10")

    def test_usual_range_needs_14_days_and_excludes_today(self):
        db.put_daily(self.con, TODAY.isoformat(), "garmin", "resting_hr", 90)
        self.fill(13)
        self.assertNotIn("low", db.signal(self.con, "resting_hr", TODAY))
        self.fill(14)
        s = db.signal(self.con, "resting_hr", TODAY)
        self.assertEqual((s["value"], s["max"]), (90, 51))
        self.assertTrue(49 < s["low"] < 50.5 < s["high"] < 52)

    def test_todays_unfinished_steps_are_left_out(self):
        db.put_daily(self.con, TODAY.isoformat(), "garmin", "steps", 10)
        self.assertEqual(db.dashboard(self.con, TODAY)["series"], {})


    def test_verdict_counts_signals_on_the_bad_side(self):
        def judge(day=TODAY.isoformat(), **values):
            values = {"hrv_rmssd": 5, "resting_hr": 5, "sleep_hours": 5, "body_battery": 5} | values
            return db.readiness({m: v and {"day": day, "value": v, "low": 4, "high": 6}
                                 for m, v in values.items()}, TODAY)["verdict"]
        self.assertEqual(judge(), "hard")
        self.assertEqual(judge(hrv_rmssd=9, sleep_hours=9, resting_hr=1), "hard")  # better than usual
        self.assertEqual(judge(resting_hr=9), "steady")
        self.assertEqual(judge(resting_hr=9, sleep_hours=1), "easy")
        self.assertEqual(judge(hrv_rmssd=None), "hard")
        self.assertIsNone(judge(hrv_rmssd=None, sleep_hours=None))
        self.assertIsNone(judge(day="2026-12-21"))

    def test_training_groups_sports_and_drops_apple_copies(self):
        def add(source, day, kind, z=None):
            db.put_activity(self.con, (f"{source}{day}{kind}", source, day + " 10:00:00", kind, None,
                                       600, None, None, None, z, None, None, None, None))
        add("apple", "2026-12-01", "running")
        add("apple", "2026-12-10", "surfing")
        add("garmin", "2026-12-10", "surfing_v2", 60)
        add("garmin", "2026-12-11", "horseback_riding")
        self.assertEqual([(t["day"], t["sport"], bool(t["zones"])) for t in db.training(self.con, "2026-12-08")],
                         [("2026-12-01", "Running", False), ("2026-12-10", "Surfing", True),
                          ("2026-12-11", "Other", False)])

    def test_sleep_stages(self):
        self.assertIsNone(db.last_sleep(self.con, TODAY))
        db.put_raw(self.con, "sleep", TODAY.isoformat(), {
            "deepSleepSeconds": 60, "lightSleepSeconds": 120, "sleepScores": {
                "overall": {"value": 56}, "deepPercentage": {"optimalStart": 16.0, "optimalEnd": 33.0}}})
        s = db.last_sleep(self.con, TODAY)
        self.assertEqual((s["score"], s["stages"][0]), (56, {"name": "deep", "seconds": 60, "target": [16.0, 33.0]}))
        self.assertEqual([x["seconds"] for x in s["stages"]], [60, 120, 0, 0])


class Sync(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(":memory:")
        self.calls = []

    def run_sync(self, replies=None, fail=None):
        def send(path, auth, method="GET"):
            self.calls.append((path, auth))
            if path.endswith("/token"):
                return "abc\n"
            for part, error in (fail or {}).items():
                if part in path:
                    raise error
            return next((json.dumps(r) for part, r in (replies or {}).items() if part in path), "")
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "key"
            key.write_text("secret\n")
            with mock.patch.object(garmin, "send", send), mock.patch.object(garmin, "KEY_FILE", key):
                return garmin.sync(self.con, TODAY)

    def test_stores_all_metrics(self):
        day = TODAY.isoformat()
        problems = self.run_sync({
            "dailysummaries": {"data": [
                {"calendarDate": day, "includesWellnessData": True, "movement": {"steps": {"value": 900}},
                 "heartRate": {"restingValue": 48}, "bodyBattery": {"maxValue": 91}},
                {"calendarDate": "2026-10-01", "includesWellnessData": False, "movement": {"steps": {"value": 0}}}]},
            "dailySleep": [{"calendarDate": day, "sleepTimeSeconds": 27000}, {"calendarDate": "2026-10-01"}],
            "hrv": {"hrvSummaries": [{"calendarDate": day, "lastNightAvg": 62}]},
            "maxmet": [{"generic": {"calendarDate": day, "vo2MaxPreciseValue": 51.3}, "cycling": None}],
            "weight": [{"calendarDate": day, "weight": 78500.0, "timestampGMT": 1}],
            "activities": [{"activityId": 7, "startTimeLocal": "2026-12-21 10:00:00", "duration": 3600,
                            "activityType": {"typeKey": "surfing_v2"}, "averageHR": 120}]})
        self.assertEqual(problems, [])
        got = dict(self.con.execute("SELECT metric, value FROM daily"))
        self.assertEqual(got, {"steps": 900, "resting_hr": 48, "body_battery": 91, "sleep_hours": 7.5,
                               "hrv_rmssd": 62, "vo2max": 51.3, "weight": 78.5})
        self.assertEqual(db.dashboard(self.con, TODAY)["yesterday"]["activities"][0]["type"], "surfing_v2")
        self.assertEqual(self.calls[0][1], "ApiKey secret")
        self.assertEqual(self.calls[1][1], "Bearer abc")

    def test_failure_keeps_the_rest_and_retries_next_time(self):
        problems = self.run_sync({"hrv": {"hrvSummaries": [{"calendarDate": "2026-12-20", "lastNightAvg": 62}]}},
                                 {"dailySleep": garmin.GarminError("boom")})
        self.assertEqual(problems, ["sleep: boom"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM daily").fetchone()[0], 1)
        self.assertIsNone(db.get_meta(self.con, "last_sync"))

    def test_rate_limit_stops_at_once(self):
        self.run_sync(fail={"dailysummaries": garmin.RateLimited("slow")})
        self.assertEqual(len(self.calls), 2)

    def test_chunks_cover_every_day_once(self):
        days = [a + timedelta(days=i) for a, b in garmin.chunks(TODAY - timedelta(days=90), TODAY)
                for i in range((b - a).days + 1)]
        self.assertEqual(days, [TODAY - timedelta(days=90 - i) for i in range(91)])
        self.assertTrue(all((b - a).days < 28 for a, b in garmin.chunks(date(2026, 1, 1), TODAY)))


if __name__ == "__main__":
    unittest.main()
