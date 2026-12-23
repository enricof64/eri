# SPDX-License-Identifier: MPL-2.0
"""Roadmap C3, the selection of proposals: the golden cases of `shared/people-proactive-golden/cases.json` against the pure rules."""
import json
from datetime import datetime
from pathlib import Path

import pytest

from assist.people_proactive import rules

GOLDEN = json.loads((Path(__file__).resolve().parents[2] / "shared" / "people-proactive-golden" / "cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=[c["name"] for c in GOLDEN["cases"]])
def test_golden_case(case):
    got = rules.plan(datetime.fromisoformat(case["now"]), case["config"], case["people"], case["suppressed"], case["sent_today"])
    assert {"held": got["held"], "reason": got["reason"], "picks": [[p.kind, p.person_id, p.key] for p in got["picks"]]} == case["expect"]


@pytest.mark.parametrize("row", GOLDEN["cooldowns"])
def test_cooldowns(row):
    assert rules.cooldown_days(row["kind"], row["action"], row["cadence"]) == row["days"]


def test_the_plan_is_deterministic_whatever_the_input_order():
    people = [{"id": i, "cadence_days": 30, "kinds": list(rules.KINDS), "days_since": 100 - i} for i in range(1, 8)]
    cfg = {"enabled": True, "quiet_start": "21:00", "quiet_end": "08:00", "max_per_day": 2, "birthday_lead_days": 3}
    now = datetime(2026, 12, 23, 10, 0)
    a = rules.plan(now, cfg, people, {}, 0)["picks"]
    b = rules.plan(now, cfg, list(reversed(people)), {}, 0)["picks"]
    assert a == b


def test_rules_do_no_io():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(rules))
    names = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
            {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not names & {"httpx", "requests", "sqlite3", "asyncio", "os", "time"}
