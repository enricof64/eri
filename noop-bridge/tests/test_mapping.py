# SPDX-License-Identifier: AGPL-3.0-only
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from noop_bridge import mapping

ROME = ZoneInfo("Europe/Rome")


def _utc(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def test_daily_metric_anchors_and_units():
    data = {"restingHr": 52, "avgHrv": 61.5, "spo2Pct": 96.2, "respRateBpm": 14.1, "steps": 8123,
            "recovery": 77.0, "strain": 12.3, "skinTempDevC": 0.2, "activeKcalEst": 2400.0}
    recs = mapping.daily_metric_records("src", "dev", {"day": "2026-07-15"}, data, ROME)
    by_type = {r["type"]: r for r in recs}
    assert set(by_type) == {"RESTING_HEART_RATE", "HEART_RATE_VARIABILITY", "OXYGEN_SATURATION",
                            "RESPIRATORY_RATE", "STEP_COUNT"}
    # 04:00 a Roma in estate = 02:00 UTC; passi a mezzogiorno locale.
    assert _utc(by_type["HEART_RATE_VARIABILITY"]["startDate"]) == datetime(2026, 7, 15, 2, tzinfo=timezone.utc)
    assert by_type["HEART_RATE_VARIABILITY"]["zoneOffset"] == "+02:00"
    assert by_type["HEART_RATE_VARIABILITY"]["unit"] == "ms"
    assert _utc(by_type["STEP_COUNT"]["startDate"]) == datetime(2026, 7, 15, 10, tzinfo=timezone.utc)
    assert by_type["STEP_COUNT"]["value"] == 8123
    assert all(r["source"]["appId"] == "com.noop" for r in recs)


def test_daily_metric_winter_offset_and_garbage():
    recs = mapping.daily_metric_records("s", "d", {"day": "2026-01-10"},
                                        {"restingHr": 0, "avgHrv": None, "spo2Pct": float("nan"),
                                         "respRateBpm": True, "steps": -1}, ROME)
    assert recs == []
    recs = mapping.daily_metric_records("s", "d", {"day": "2026-01-10"}, {"restingHr": 50}, ROME)
    assert recs[0]["zoneOffset"] == "+01:00"
    assert mapping.daily_metric_records("s", "d", {"day": "not-a-day"}, {"restingHr": 50}, ROME) == []


def test_ids_are_stable_and_scoped():
    a = mapping.daily_metric_records("s", "d", {"day": "2026-01-10"}, {"restingHr": 50}, ROME)
    b = mapping.daily_metric_records("s", "d", {"day": "2026-01-10"}, {"restingHr": 55}, ROME)
    c = mapping.daily_metric_records("other", "d", {"day": "2026-01-10"}, {"restingHr": 50}, ROME)
    assert a[0]["id"] == b[0]["id"] != c[0]["id"]
    assert a[0]["id"].startswith("noop-") and len(a[0]["id"]) == 37


def test_sleep_stages_mapped_clipped_and_sorted():
    start, end = 1_760_000_000, 1_760_028_800
    stages = [{"start": start + 3600, "end": start + 7200, "stage": "deep"},
              {"start": start - 600, "end": start + 3600, "stage": "light"},   # tagliato all'inizio
              {"start": start + 7200, "end": start + 7500, "stage": "wake"},
              {"start": start + 7500, "end": end + 999, "stage": "rem"},        # tagliato alla fine
              {"start": start, "end": start + 10, "stage": "mystery"}]
    recs = mapping.sleep_records("s", "d", {"startTs": start},
                                 {"endTs": end, "stagesJSON": json.dumps(stages)}, ROME)
    assert [r["stage"] for r in recs] == ["in_bed", "light", "deep", "awake", "rem"]
    assert _utc(recs[1]["startDate"]).timestamp() == start
    assert _utc(recs[-1]["endDate"]).timestamp() == end
    assert len({r["id"] for r in recs}) == len(recs)
    assert len({r["parentId"] for r in recs}) == 1


def test_sleep_without_usable_stages_and_user_edit():
    start, end = 1_760_000_000, 1_760_020_000
    demo = json.dumps([{"stage": "deep", "min": 60}])
    recs = mapping.sleep_records("s", "d", {"startTs": start},
                                 {"endTs": end, "stagesJSON": demo, "startTsAdjusted": start + 900}, ROME)
    assert [r["stage"] for r in recs] == ["in_bed", "sleeping"]
    assert _utc(recs[0]["startDate"]).timestamp() == start + 900
    assert mapping.sleep_records("s", "d", {"startTs": end}, {"endTs": start}, ROME) == []
    assert mapping.parse_stages("{not json", 0, 10) == []


def test_workout_mapping():
    w = mapping.workout_item("s", "d", {"startTs": 1_760_000_000, "sport": "Functional Fitness"},
                             {"endTs": 1_760_003_600, "durationS": 3500, "energyKcal": 410.5, "avgHr": 131,
                              "maxHr": 171, "distanceM": None, "steps": 2100, "notes": "gambe"}, ROME)
    assert w["type"] == "functional_strength_training"
    assert w["title"] == "Functional Fitness"
    vals = {v["type"]: v for v in w["values"]}
    assert vals["duration"]["value"] == 3500 and vals["totalCalories"]["unit"] == "kcal"
    assert "distance" not in vals and vals["stepCount"]["value"] == 2100
    assert mapping.workout_type("Running") == "running"
    assert mapping.workout_type("Underwater basket weaving") == "other"
    assert mapping.workout_item("s", "d", {"startTs": 10, "sport": "x"}, {"endTs": 5}, ROME) is None


def test_heart_rate_records_filter_and_ids():
    recs = mapping.heart_rate_records("s", "d", [(100, 60.04), (160, 300), (220, 10)], 60, ROME)
    assert len(recs) == 1 and recs[0]["value"] == 60.0 and recs[0]["type"] == "HEART_RATE"
    again = mapping.heart_rate_records("s", "d", [(100, 75)], 60, ROME)
    assert again[0]["id"] == recs[0]["id"]


def test_sync_request_envelope():
    req = mapping.sync_request(records=[{"x": 1}], now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert req["provider"] == "google"
    assert req["syncTimestamp"] == "2026-01-01T00:00:00Z"
    assert req["data"] == {"records": [{"x": 1}], "sleep": [], "workouts": []}
