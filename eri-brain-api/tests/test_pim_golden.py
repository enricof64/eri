# SPDX-License-Identifier: MPL-2.0
"""shared/pim-golden: the committed expected.json is what the oracle (crm.py, calendar.py) produces TODAY.

The native PIM service must reproduce expected.json (docs/dev/eri-pim-contract.md). When someone changes /v1/crm or
/v1/calendar on purpose, this test fails until `python3 shared/pim-golden/gen.py` is re-run and the new file reviewed.
"""
import importlib.util
import json
from pathlib import Path

import conftest  # noqa: F401  (puts the service on sys.path)

GOLDEN = Path(__file__).resolve().parents[2] / "shared" / "pim-golden"


def _gen():
    spec = importlib.util.spec_from_file_location("pim_golden_gen", GOLDEN / "gen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_expected_is_up_to_date():
    assert _gen().render() == (GOLDEN / "expected.json").read_text(encoding="utf-8")


def test_the_oracle_leaves_the_modules_as_it_found_them():
    from brain_api import calendar, crm
    before = (calendar._caldav_sources, calendar.norm_user, crm._guard_scope, crm.httpx.AsyncClient)
    _gen().render()
    assert (calendar._caldav_sources, calendar.norm_user, crm._guard_scope, crm.httpx.AsyncClient) == before


def test_cases_cover_every_route_and_the_privacy_rules():
    cases = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))
    names = {s["name"] for s in cases["steps"]}
    for must in ("crm_get_default", "crm_get_sensitive_owner", "crm_get_sensitive_other_scope", "crm_get_sensitive_work_space",
                 "crm_get_notes_read_failure", "crm_patch_sensitive_note_work_space", "cal_create_uid_exists",
                 "cal_create_read_only", "cal_events_offset_bounds"):
        assert must in names
    routes = {(s["request"]["method"], s["request"]["path"].split("/")[2]) for s in cases["steps"]}
    assert {("GET", "crm"), ("POST", "crm"), ("PATCH", "crm"), ("DELETE", "crm"),
            ("GET", "calendar"), ("POST", "calendar"), ("PATCH", "calendar"), ("DELETE", "calendar")} <= routes
    # the sensitive note must be absent from the default answer and present for the owner
    exp = json.loads((GOLDEN / "expected.json").read_text(encoding="utf-8"))
    ans = {s["name"]: s["response"]["body"] for s in exp["steps"] if "body" in s["response"]}
    ids = lambda n: [x["id"] for x in ans[n]["notes"]]  # noqa: E731
    assert 12 not in ids("crm_get_default") and 12 in ids("crm_get_sensitive_owner")
    assert 12 not in ids("crm_get_sensitive_other_scope") and 12 not in ids("crm_get_sensitive_work_space")
    assert ans["crm_get_notes_read_failure"]["notes_error"] is True and ans["crm_get_notes_read_failure"]["notes"] == []
