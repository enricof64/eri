# SPDX-License-Identifier: AGPL-3.0-only
"""Merging sources and baselines."""
from datetime import date

from health_agent import metrics


def test_whoop_cloud_wins_over_noop_same_day_and_noop_fills_gaps():
    sleep = [{"date": "2026-10-10", "source": {"provider": "NOOP", "device": "WHOOP (NOOP)"}, "duration_minutes": 400},
             {"date": "2026-10-10", "source": {"provider": "whoop"}, "duration_minutes": 420}]
    noop = {"2026-10-10": {"sleep_min": 300.0, "recovery_noop": 50.0}}
    d = metrics.merge(sleep=sleep, noop=noop)["2026-10-10"]
    assert d["sleep_min"] == 420 and d["recovery_noop"] == 50 and "NOOP diretto" in d["_fonti"]


def test_strain_is_the_days_max_and_scales_never_mix():
    scores = [{"category": "strain", "value": 8.0, "recorded_at": "2026-10-10T08:00:00Z", "provider": "whoop"},
              {"category": "strain", "value": 14.2, "recorded_at": "2026-10-10T18:00:00Z", "provider": "whoop"}]
    d = metrics.merge(scores=scores, noop={"2026-10-10": {"strain_noop": 40.0}})["2026-10-10"]
    assert d["strain"] == 14.2 and d["strain_noop"] == 40.0


def test_report_flags_stale_data():
    days = metrics.merge(sleep=[{"date": "2026-10-01", "source": {"provider": "whoop"}, "duration_minutes": 400}])
    t = metrics.report(days, date(2026, 10, 13), 14, [])
    assert "Dati fermi da 12 giorni" in t


def test_empty():
    assert "Nessun dato" in metrics.report({}, date(2026, 10, 13), 7, [])
