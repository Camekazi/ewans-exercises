#!/usr/bin/env python3
"""Turn Garmin Personal API data into short training messages.

Built to run as Hermes no-agent cron scripts: each command prints a message
when there is something worth saying and prints nothing otherwise, so an
empty run sends nothing.

    garmin_brief.py readiness   # morning: push, hold or go easy today
    garmin_brief.py nudge       # say something only if strength work has lapsed
    garmin_brief.py weekly      # Sunday recap of training and recovery
    garmin_brief.py dump        # raw JSON, for checking response shapes

Auth uses Garmin's own client (pip install garmin-connect-personal-api-python):
the key comes from GARMIN_PERSONAL_API_KEY or
~/.config/garmin/connect-personal-api-key.

The response shapes Garmin returns are not documented in the client, so the
parsers below search for the fields they need rather than assuming one exact
layout. Run `dump` once against your account and adjust if a field comes back
empty.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from statistics import mean
from typing import Any, Iterable

# Mirrors the PWA's progression rule: hit 12 reps -> add 2.5kg next session.
PROGRESSION_KG = 2.5
NUDGE_AFTER_DAYS = 4
STRENGTH_TYPE_HINTS = ("strength", "fitness_equipment", "indoor_cardio")


# ---------- generic JSON helpers ----------

def find_values(obj: Any, key: str) -> Iterable[Any]:
    """Yield every value stored under `key` anywhere in a nested JSON value."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                yield v
            yield from find_values(v, key)
    elif isinstance(obj, list):
        for item in obj:
            yield from find_values(item, key)


def first_number(obj: Any, *keys: str) -> float | None:
    for key in keys:
        for value in find_values(obj, key):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
            if isinstance(value, dict) and isinstance(value.get("value"), (int, float)):
                return float(value["value"])
    return None


def records(obj: Any, list_key: str | None = None) -> list[dict]:
    """Return the list of per-day/per-activity dicts in a response."""
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    if isinstance(obj, dict):
        if list_key and isinstance(obj.get(list_key), list):
            return records(obj[list_key])
        for value in obj.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return records(value)
    return []


# ---------- readiness ----------

def hrv_signal(hrv_summaries: Any) -> tuple[int, str]:
    """Score last night's HRV against the baseline Garmin reports, else a 7-day mean."""
    days = sorted(records(hrv_summaries, "hrvSummaries"),
                  key=lambda r: str(r.get("calendarDate", "")))
    if not days:
        return 0, "HRV: no data"
    latest = days[-1]
    last = first_number(latest, "lastNightAvg")
    status = latest.get("status")
    low = first_number(latest, "balancedLow")
    if last is None:
        return 0, "HRV: no reading last night"
    if low is None:
        prior = [v for v in (first_number(d, "lastNightAvg") for d in days[:-1]) if v]
        low = mean(prior[-7:]) * 0.9 if prior else None
    label = f"HRV {last:.0f}ms" + (f" ({str(status).lower()})" if status else "")
    if low is not None and last < low:
        return -2, label + f", below baseline ({low:.0f})"
    if status and str(status).upper() in ("LOW", "POOR", "UNBALANCED"):
        return -1, label
    return 0, label


def sleep_signal(sleep: Any) -> tuple[int, str]:
    score = first_number(sleep, "overall", "sleepScore", "overallSleepScore")
    seconds = first_number(sleep, "sleepTimeSeconds")
    hours = f"{seconds / 3600:.1f}h" if seconds else None
    parts = [p for p in (hours, f"score {score:.0f}" if score is not None else None) if p]
    label = "Sleep " + ", ".join(parts) if parts else "Sleep: no data"
    if (score is not None and score < 60) or (seconds is not None and seconds < 6 * 3600):
        return -1, label
    return 0, label


def body_battery_signal(body_battery: Any) -> tuple[int, str]:
    peak = first_number(body_battery, "charged", "bodyBatteryHighestValue", "highest")
    if peak is None:
        # Rows are [timestamp, ..., level, ...]; the level is the only number in 0-100.
        levels = [v for series in find_values(body_battery, "bodyBatteryValuesArray")
                  for row in series if isinstance(row, list)
                  for v in row[1:] if isinstance(v, (int, float)) and 0 <= v <= 100]
        peak = float(max(levels)) if levels else None
    if peak is None:
        return 0, "Body Battery: no data"
    label = f"Body Battery peaked at {peak:.0f}"
    return (-1, label) if peak < 50 else (0, label)


def readiness_message(hrv: Any, sleep: Any, body_battery: Any) -> str:
    signals = [hrv_signal(hrv), sleep_signal(sleep), body_battery_signal(body_battery)]
    score = sum(s for s, _ in signals)
    if all("no " in label for _, label in signals):
        return "NO DATA: Garmin has nothing for last night yet. Sync the watch and judge by feel."
    if score >= 0:
        verdict = (f"PUSH: recovered. If you hit 12 reps last time, add {PROGRESSION_KG}kg today.")
    elif score == -1:
        verdict = "HOLD: train as planned, keep last session's weights."
    else:
        verdict = "EASY: 2 sets per exercise at ~90% weight, or swap for a walk."
    return "\n".join([verdict] + [f"- {label}" for _, label in signals])


# ---------- strength nudge ----------

def is_strength(activity: dict) -> bool:
    type_key = str(next(iter(find_values(activity, "typeKey")), "")).lower()
    name = str(activity.get("activityName", "")).lower()
    return any(h in type_key for h in STRENGTH_TYPE_HINTS) or "strength" in name


def activity_date(activity: dict) -> date | None:
    stamp = activity.get("startTimeLocal") or activity.get("startTimeGMT")
    try:
        return date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return None


def nudge_message(activities: Any, today: date) -> str:
    dates = [d for a in records(activities) if is_strength(a) for d in [activity_date(a)] if d]
    if not dates:
        return (f"No strength session logged on Garmin in the last {NUDGE_AFTER_DAYS * 2} days. "
                "Open the training app and do the 45-minute session today?")
    gap = (today - max(dates)).days
    if gap < NUDGE_AFTER_DAYS:
        return ""
    return (f"{gap} days since your last strength session. "
            "Deadlifts, lunges, step-ups, push-ups: 45 minutes today?")


# ---------- weekly recap ----------

def weekly_message(activities: Any, hrv: Any, sleep_summaries: Any) -> str:
    acts = records(activities)
    strength = sum(1 for a in acts if is_strength(a))
    other = len(acts) - strength
    hrv_vals = [v for v in (first_number(d, "lastNightAvg")
                            for d in records(hrv, "hrvSummaries")) if v]
    sleep_secs = [v for v in (first_number(d, "sleepTimeSeconds")
                              for d in records(sleep_summaries)) if v]
    lines = [f"Week: {strength} strength session(s), {other} other activit{'y' if other == 1 else 'ies'}."]
    if hrv_vals:
        lines.append(f"- HRV avg {mean(hrv_vals):.0f}ms (range {min(hrv_vals):.0f}-{max(hrv_vals):.0f})")
    if sleep_secs:
        lines.append(f"- Sleep avg {mean(sleep_secs) / 3600:.1f}h/night")
    lines.append("- Target: 2-3 strength sessions/week." if strength < 2
                 else "- Strength target met. Note any 12-rep sets so next week's weights go up.")
    return "\n".join(lines)


# ---------- Garmin access ----------

def client():
    from garmin_personal_api import (GarminPersonalApiClient, PersonalApiAuthenticator,
                                     resolve_api_key)
    with PersonalApiAuthenticator() as auth:
        token = auth.obtain_token(resolve_api_key())
    return GarminPersonalApiClient(token.access_token)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["readiness", "nudge", "weekly", "dump"])
    args = parser.parse_args(argv)
    today = date.today()

    with client() as api:
        if args.command == "readiness":
            out = readiness_message(
                api.get_daily_hrv_summaries(today - timedelta(days=8), today),
                api.get_daily_sleep(today),
                api.get_daily_body_battery(today, today),
            )
        elif args.command == "nudge":
            out = nudge_message(api.search_activities(
                start_date=today - timedelta(days=NUDGE_AFTER_DAYS * 2), end_date=today, limit=50),
                today)
        elif args.command == "weekly":
            start = today - timedelta(days=6)
            out = weekly_message(
                api.search_activities(start_date=start, end_date=today, limit=50),
                api.get_daily_hrv_summaries(start, today),
                api.get_daily_sleep_summaries(start, today),
            )
        else:
            out = json.dumps({
                "hrv_summaries": api.get_daily_hrv_summaries(today - timedelta(days=3), today),
                "sleep": api.get_daily_sleep(today),
                "body_battery": api.get_daily_body_battery(today, today),
                "activities": api.search_activities(limit=5),
            }, indent=2, default=str)

    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
