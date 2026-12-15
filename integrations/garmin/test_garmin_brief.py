"""Offline tests for garmin_brief's message logic. Run: python3 -m unittest"""

import unittest
from datetime import date

from garmin_brief import nudge_message, readiness_message, weekly_message

HRV_OK = {"hrvSummaries": [
    {"calendarDate": "2026-12-14", "lastNightAvg": 58, "status": "BALANCED",
     "baseline": {"balancedLow": 50, "balancedUpper": 70}},
    {"calendarDate": "2026-12-15", "lastNightAvg": 61, "status": "BALANCED",
     "baseline": {"balancedLow": 50, "balancedUpper": 70}},
]}
HRV_LOW = {"hrvSummaries": [
    {"calendarDate": "2026-12-15", "lastNightAvg": 41, "status": "UNBALANCED",
     "baseline": {"balancedLow": 50}},
]}
HRV_NO_BASELINE = [
    {"calendarDate": f"2026-12-{d:02d}", "lastNightAvg": v}
    for d, v in [(10, 60), (11, 62), (12, 58), (13, 61), (14, 59), (15, 45)]
]
SLEEP_GOOD = {"dailySleepDTO": {"sleepTimeSeconds": 27000,
                                "sleepScores": {"overall": {"value": 82}}}}
SLEEP_BAD = {"dailySleepDTO": {"sleepTimeSeconds": 18000,
                               "sleepScores": {"overall": {"value": 48}}}}
BB_HIGH = [{"date": "2026-12-15", "charged": 72}]
BB_ARRAY = [{"bodyBatteryValuesArray": [[1765782000000, "MEASURED", 31, 2.0],
                                        [1765785600000, "MEASURED", 44, 2.0]]}]


def activity(day, type_key="strength_training", name="Strength"):
    return {"activityName": name, "startTimeLocal": f"{day} 07:30:00",
            "activityType": {"typeKey": type_key}}


class Readiness(unittest.TestCase):
    def test_recovered_says_push(self):
        msg = readiness_message(HRV_OK, SLEEP_GOOD, BB_HIGH)
        self.assertTrue(msg.startswith("PUSH"))
        self.assertIn("HRV 61ms", msg)
        self.assertIn("7.5h", msg)
        self.assertIn("peaked at 72", msg)

    def test_one_bad_signal_says_hold(self):
        self.assertTrue(readiness_message(HRV_OK, SLEEP_BAD, BB_HIGH).startswith("HOLD"))

    def test_low_hrv_says_easy(self):
        self.assertTrue(readiness_message(HRV_LOW, SLEEP_GOOD, BB_HIGH).startswith("EASY"))

    def test_hrv_falls_back_to_rolling_mean(self):
        msg = readiness_message(HRV_NO_BASELINE, SLEEP_GOOD, BB_HIGH)
        self.assertTrue(msg.startswith("EASY"))
        self.assertIn("below baseline", msg)

    def test_body_battery_from_value_array(self):
        msg = readiness_message(HRV_OK, SLEEP_GOOD, BB_ARRAY)
        self.assertIn("peaked at 44", msg)
        self.assertTrue(msg.startswith("HOLD"))

    def test_missing_data_does_not_crash(self):
        self.assertTrue(readiness_message({}, {}, []).startswith("NO DATA"))


class Nudge(unittest.TestCase):
    today = date(2026, 12, 15)

    def test_silent_when_recent(self):
        self.assertEqual(nudge_message([activity("2026-12-13")], self.today), "")

    def test_nudges_after_gap(self):
        msg = nudge_message([activity("2026-12-09"), activity("2026-12-14", "running", "Run")],
                            self.today)
        self.assertIn("6 days", msg)

    def test_nudges_when_none(self):
        self.assertIn("No strength session", nudge_message([], self.today))


class Weekly(unittest.TestCase):
    def test_recap(self):
        acts = [activity("2026-12-10"), activity("2026-12-12"),
                activity("2026-12-13", "running", "Run")]
        msg = weekly_message(acts, HRV_OK, [{"sleepTimeSeconds": 25200}])
        self.assertIn("2 strength session(s), 1 other activity", msg)
        self.assertIn("HRV avg 60ms", msg)
        self.assertIn("7.0h", msg)
        self.assertIn("target met", msg)


if __name__ == "__main__":
    unittest.main()
