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


def test_the_fact_vectors_are_up_to_date():
    assert _gen().render_facts() == (GOLDEN / "facts-vectors.json").read_text(encoding="utf-8")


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


def test_the_plain_file_mirror_opens_with_an_independent_parser():
    """requirement: the exported files open without ERI. `mirror-sample/` is the committed export of the corpus (a Rust test
    keeps it equal to a fresh export); here an iCalendar library that is not ours reads every calendar file of it."""
    import pytest
    icalendar = pytest.importorskip("icalendar")
    sample = GOLDEN / "mirror-sample"
    combined = icalendar.Calendar.from_ical((sample / "calendars" / "alice" / "home" / "_all.ics").read_bytes())
    events = [c for c in combined.walk("VEVENT")]
    zones = [c for c in combined.walk("VTIMEZONE")]
    assert len(zones) == 1 and len(events) == 11
    uids = {str(e["UID"]) for e in events}
    assert "ev-0004@example.test" in uids and any("RECURRENCE-ID" in e for e in events)
    singles = [p for p in (sample / "calendars" / "alice" / "home").glob("*.ics") if not p.name.startswith("_")]
    assert len(singles) >= 9
    for p in singles:
        cal = icalendar.Calendar.from_ical(p.read_bytes())
        assert str(cal["VERSION"]) == "2.0" and list(cal.walk("VEVENT")), p.name
    todo = icalendar.Calendar.from_ical(next((sample / "calendars" / "alice" / "tasks").glob("todo*.ics")).read_bytes())
    assert list(todo.walk("VTODO"))
    # every contact file is a 4.0 card that closes what it opens; the combined file holds one per card
    book = sample / "addressbooks" / "alice" / "family"
    cards = [p for p in book.glob("*.vcf") if not p.name.startswith("_")]
    allv = (book / "_all.vcf").read_text(encoding="utf-8")
    assert allv.count("BEGIN:VCARD") == allv.count("END:VCARD") == allv.count("VERSION:4.0") == len(cards)
    for p in cards:
        t = p.read_text(encoding="utf-8")
        assert t.startswith("BEGIN:VCARD") and "VERSION:4.0" in t and t.rstrip().endswith("END:VCARD"), p.name
    # the manifests say the same thing as the folders
    man = json.loads((book / "manifest.json").read_text(encoding="utf-8"))
    assert len(man["items"]) == len(cards) and all(len(i["etag"]) == 66 for i in man["items"])
