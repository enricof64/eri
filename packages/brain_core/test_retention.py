# SPDX-License-Identifier: MPL-2.0
"""SPEC §822: the retention policy and engine. Synthetic items only; nothing here has a name or a text."""
from __future__ import annotations

import logging

import pytest

from brain_core import retention as R

NOW = 1_800_000_000.0
D = R.DAY


class FakeAdapter(R.ClassAdapter):
    """In-memory class: items are dicts {id, user, created, distilled, keep, layers: {name: present}}."""
    cls = "calls"

    def __init__(self, items, fail_layer=None, can_retry=()):
        self.items = {i["id"]: i for i in items}
        self.fail_layer = fail_layer
        self.can_retry = set(can_retry)
        self.order = []

    def users(self):
        return sorted({i["user"] for i in self.items.values()})

    def candidates(self, user, before, limit):
        rows = [i for i in self.items.values() if i["user"] == user and i["created"] < before and i["raw"]]
        rows.sort(key=lambda i: i["created"])
        return [R.Candidate(i["id"], i["created"], i["distilled"], i.get("keep", False)) for i in rows[:limit]]

    def layers(self, user):
        def mk(name):
            def fn(ref):
                if name == self.fail_layer:
                    raise RuntimeError("boom")
                self.order.append(name)
                it = self.items[ref]
                n = 1 if it["layers"].get(name) else 0
                it["layers"][name] = False
                if name == "transcript":
                    it["raw"] = False
                return n
            return fn
        return [(n, mk(n)) for n in ("audio_file", "index", "transcript")]

    def retry_distill(self, user, cand):
        if cand.ref in self.can_retry:
            self.items[cand.ref]["distilled"] = True
            return True
        return False


def item(i, age_days, distilled=True, keep=False, user="alice"):
    return {"id": i, "user": user, "created": NOW - age_days * D, "distilled": distilled, "keep": keep,
            "raw": True, "layers": {"audio_file": True, "index": True, "transcript": True}}


# ── policy ───────────────────────────────────────────────────────────────────

def test_clamp_days():
    assert R.clamp_days(None) == 90
    assert R.clamp_days("abc") == 90
    assert R.clamp_days(-5) == 90
    assert R.clamp_days(True) == 90
    assert R.clamp_days(0) == 0
    assert R.clamp_days("30") == 30
    assert R.clamp_days(10 ** 9) == R.MAX_DAYS


def test_mode_defaults_to_dry_run_and_never_destructive_by_accident():
    assert R.mode({}) == "dry_run"
    assert R.mode({"RETENTION_MODE": "LIVE"}) == "live"
    assert R.mode({"RETENTION_MODE": "yes please"}) == "dry_run"
    assert R.mode({"RETENTION_MODE": "off"}) == "off"
    # live needs every party to agree
    assert R.effective_mode("live", "dry_run") == "dry_run"
    assert R.effective_mode("live", "live") == "live"
    assert R.effective_mode("live", "off") == "off"


def test_days_for_priority_and_sms_default_is_forever():
    assert R.days_for({"calls": 30}, "calls") == 30
    assert R.days_for({}, "calls") == 7                      # call recordings: 7 days (owner decision 2026-12-27)
    assert R.days_for({}, "capture") == 90
    assert R.days_for({"calls": 0}, "calls") == 0
    assert R.days_for(None, "sms") == 0                      # nothing to distil: never expires by default
    assert R.days_for({}, "sms", legacy=14) == 14            # PHONE_SMS_RETENTION_DAYS still honoured
    assert R.days_for({"sms": 7}, "sms", legacy=14) == 7     # the person's choice wins
    assert R.days_for({"sms": 0}, "sms", legacy=14) == 0     # an explicit «forever» wins over the env


def test_cutoff_and_buckets():
    assert R.cutoff(NOW, 0) is None
    assert R.cutoff(NOW, 90) == NOW - 90 * D
    assert [R.age_bucket(NOW - d * D, NOW) for d in (1, 31, 100, 200, 400)] == ["<30d", "30-90d", "90-180d", "180-365d", ">365d"]


def test_audit_line_has_no_content():
    line = R.audit_line("calls", "90-180d", {"audio_file": 1, "transcript": 1}, "live")
    assert line == "retention-audit class=calls age=90-180d mode=live layers=audio_file=1,transcript=1"


# ── engine ───────────────────────────────────────────────────────────────────

def test_never_purges_younger_than_retention():
    a = FakeAdapter([item("young", 6), item("old", 8)])
    rep = R.run_class(a, {}, "live", now=NOW)
    assert rep.purged == 1
    assert a.items["young"]["raw"] and not a.items["old"]["raw"]


def test_gate_undistilled_is_reported_not_purged_and_retried():
    a = FakeAdapter([item("u1", 200, distilled=False), item("u2", 200, distilled=False), item("ok", 200)],
                    can_retry={"u2"})
    rep = R.run_class(a, {}, "live", now=NOW)
    assert rep.undistilled == 1 and rep.retried == 1 and rep.purged == 2
    assert a.items["u1"]["raw"] is True                      # model timed out: raw data untouched
    assert a.items["u2"]["raw"] is False                     # distilled on retry, then purged


def test_dry_run_never_retries_and_never_deletes():
    a = FakeAdapter([item("u1", 200, distilled=False), item("ok", 200)], can_retry={"u1"})
    rep = R.run_class(a, {}, "dry_run", now=NOW)
    assert (rep.eligible, rep.undistilled, rep.purged, rep.retried) == (1, 1, 0, 0)
    assert all(i["raw"] for i in a.items.values()) and a.order == []


def test_off_does_nothing():
    a = FakeAdapter([item("ok", 400)])
    rep = R.run_class(a, {}, "off", now=NOW)
    assert rep.as_dict()["eligible"] == 0 and a.items["ok"]["raw"]


def test_keep_flag_protects():
    a = FakeAdapter([item("pinned", 400, keep=True), item("plain", 400)])
    rep = R.run_class(a, {}, "live", now=NOW)
    assert rep.kept == 1 and rep.purged == 1 and a.items["pinned"]["raw"]


def test_zero_means_forever_and_per_person():
    a = FakeAdapter([item("a1", 400, user="alice"), item("b1", 400, user="bob")])
    rep = R.run_class(a, {"alice": {"calls": 0}, "bob": {"calls": 365}}, "live", now=NOW)
    assert a.items["a1"]["raw"] and not a.items["b1"]["raw"] and rep.purged == 1


def test_changing_n_applies_retroactively_both_ways():
    a = FakeAdapter([item("x", 5)])
    assert R.run_class(a, {}, "live", now=NOW).purged == 0                     # 7 days: too young
    assert R.run_class(a, {"alice": {"calls": 3}}, "live", now=NOW).purged == 1   # shortened: goes tonight


def test_lockstep_order_raw_row_last_and_partial_failure_is_finished_next_run():
    a = FakeAdapter([item("x", 200)], fail_layer="transcript")
    rep = R.run_class(a, {}, "live", now=NOW)
    assert rep.failed == 1 and rep.purged == 0
    assert a.order == ["audio_file", "index"]                # derived layers first; the raw row never reached
    assert a.items["x"]["raw"]
    a.fail_layer = None
    rep = R.run_class(a, {}, "live", now=NOW)                # idempotent: the second run completes it
    assert rep.purged == 1 and not a.items["x"]["raw"]
    assert a.order[-3:] == ["audio_file", "index", "transcript"]
    assert R.run_class(a, {}, "live", now=NOW).purged == 0   # and a third run finds nothing


def test_batch_limit():
    a = FakeAdapter([item(f"i{n}", 200 + n) for n in range(5)])
    rep = R.run_class(a, {}, "live", now=NOW, limit=2)
    assert rep.purged == 2


def test_audit_lines_logged_and_content_free(caplog):
    a = FakeAdapter([item("secret-id-123", 200, user="carol")])
    with caplog.at_level(logging.INFO, logger="brain.retention"):
        R.run_class(a, {}, "live", now=NOW)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "retention-audit class=calls age=180-365d mode=live" in text
    assert "secret-id-123" not in text and "carol" not in text


def test_preview_counts_only():
    a = FakeAdapter([item("a", 200), item("b", 200, distilled=False), item("c", 200, keep=True)])
    assert R.preview_class(a, {}, now=NOW) == {"eligible": 1, "undistilled": 1, "kept": 1}
    assert all(i["raw"] for i in a.items.values())


def test_purge_layers_shared_interface():
    seen = []
    out = R.purge_layers("ref", [("a", lambda r: seen.append(r) or 2), ("b", lambda r: None)])
    assert out == {"a": 2, "b": 0} and seen == ["ref"]


def test_retry_budget_per_run():
    items = [item(f"u{n}", 200, distilled=False) for n in range(4)]
    a = FakeAdapter(items, can_retry={i["id"] for i in items})
    rep = R.run_class(a, {}, "live", now=NOW, max_retry=2)
    assert rep.retried == 2 and rep.undistilled == 2 and rep.purged == 2


def test_raw_paths_convention(monkeypatch, tmp_path):
    from brain_core import rawpaths as P
    monkeypatch.delenv("ERI_RAW_DIR", raising=False)
    assert P.raw_path("calls-audio") == "/data/raw/calls-audio"
    assert P.is_raw_path("/data/raw/x/y") and not P.is_raw_path("/data/rawx") and not P.is_raw_path("/data/calls")
    with pytest.raises(ValueError):
        P.raw_path("..", "etc")
    monkeypatch.setenv("ERI_RAW_DIR", str(tmp_path / "r"))
    old, new = tmp_path / "old.db", P.raw_path("sub", "new.db")
    old.write_text("x")
    P.adopt_legacy(str(old), new)
    assert not old.exists() and open(new).read() == "x"


def test_call_recording_default_env_override(monkeypatch):
    monkeypatch.setenv("CALL_RECORDING_RETENTION_DAYS", "14")
    assert R._call_recording_default() == 14
    monkeypatch.setenv("CALL_RECORDING_RETENTION_DAYS", "0")
    assert R._call_recording_default() == 0
    for bad in ("abc", "-3", ""):
        monkeypatch.setenv("CALL_RECORDING_RETENTION_DAYS", bad)
        assert R._call_recording_default() == 7, bad
