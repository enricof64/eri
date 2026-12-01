# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/hierarchy.py (B4): what a summary says it was built from, replace-not-copy, the counts-only plan. Fictional data only."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "scripts", ROOT / "packages"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _mod(monkeypatch):
    monkeypatch.setenv("BRAIN_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("LITELLM_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.example.test/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    spec = importlib.util.spec_from_file_location("hierarchy_s", ROOT / "scripts" / "hierarchy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ITEMS = [{"id": f"m{i}", "memory": f"fatto {i}", "category": "finance", "kind": k, "confirmed": c}
         for i, (k, c) in enumerate([("document", False), ("document", True), ("stated", True), ("document", False)])]


def test_provenance_counts_kinds_confirmations_and_the_weakest(monkeypatch):
    pv = _mod(monkeypatch).provenance_of(ITEMS)
    assert pv["total"] == 4 and pv["by_kind"] == {"document": 3, "stated": 1} and pv["confirmed"] == 2
    assert pv["weakest"] == "document" and pv["source_ids"] == ["m0", "m1", "m2", "m3"]
    assert _mod(monkeypatch).provenance_of([])["weakest"] == "unknown"
    many = [{"id": f"x{i}", "kind": "stated"} for i in range(80)]
    assert len(_mod(monkeypatch).provenance_of(many)["source_ids"]) == 50


def test_upsert_sends_one_replace_call_with_provenance_and_never_the_old_list_read(monkeypatch):
    mod = _mod(monkeypatch)
    sent = []
    monkeypatch.setattr(mod, "api", lambda path, payload=None, **k: sent.append((path, payload)) or {"action": "update", "copies": 3, "retire": 0})
    monkeypatch.setattr(mod, "DRY_RUN", False)
    mod.upsert("alice", "l2", "[Scenario: finance] testo", "finance", mod.provenance_of(ITEMS))
    assert [p for p, _ in sent] == ["/v1/memories/hierarchy"]
    body = sent[0][1]
    assert body["level"] == "l2" and body["derived_from"]["weakest"] == "document" and body["cleanup"] is False and body["dry_run"] is False
    monkeypatch.setenv("HIERARCHY_CLEANUP", "1")
    mod.upsert("alice", "l2", "[Scenario: finance] testo", "finance", {})
    assert sent[1][1]["cleanup"] is True


def test_dry_run_only_plans(monkeypatch, capsys):
    mod = _mod(monkeypatch)
    monkeypatch.setattr(mod, "DRY_RUN", True)
    monkeypatch.setattr(mod, "api", lambda path, payload=None, **k: {"action": "update", "copies": 11, "retire": 10})
    mod.upsert("alice", "l2", "[Scenario: finance] testo", "finance", {})
    assert "11 copies, retire 10" in capsys.readouterr().out


def test_plan_prints_counts_only_and_calls_no_model(monkeypatch, capsys):
    mod = _mod(monkeypatch)

    def api(path, payload=None, **k):
        if "summary-input" in path:
            return {"results": ITEMS, "left_out": {"unconfirmed_document_sensitive": 7, "conflict": 0, "empty": 0}}
        return {"results": [{"id": f"s{i}", "level": "l2-scenario", "category": "finance"} for i in range(3)]}

    monkeypatch.setattr(mod, "api", api)
    monkeypatch.setattr(mod, "llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("the plan must not call the model")))
    mod.plan({"user_id": "alice"})
    out = capsys.readouterr().out
    assert "unconfirmed_document_sensitive': 7" in out and "existing copies 3, would retire 2" in out
    assert "fatto 0" not in out                                  # no memory text in a plan
