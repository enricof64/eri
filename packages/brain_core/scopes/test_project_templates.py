# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for brain_core.scopes.project_templates — no network, no database.

    cd packages && python -m pytest brain_core/scopes/test_project_templates.py -q
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.scopes import project_templates as pt  # noqa: E402
from brain_core.scopes.spaces import project_capabilities  # noqa: E402

ANCHOR = date(2030, 1, 1)


def test_every_face_has_a_template_and_the_reverse():
    assert set(pt.FACES) == set(pt.TEMPLATES)
    assert all(t.face == f for f, t in pt.TEMPLATES.items())


def test_normalize_orders_dedupes_and_rejects():
    assert pt.normalize_faces(None) == () and pt.normalize_faces([]) == ()
    assert pt.normalize_faces(["Launch", "code", "launch", " business_plan "]) == (
        "code", "business_plan", "launch")
    with pytest.raises(pt.FaceError) as e:
        pt.normalize_faces(["code", "kind-of-code"])
    assert e.value.code == "project.bad_face"


def test_general_project_gets_base_sections_only():
    p = pt.compose([])
    assert p.sections == pt.BASE_SECTIONS
    assert not (p.docs or p.goals or p.milestones or p.routines or p.capabilities)


def test_faces_compose_into_one_plan():
    # a code base that is also a business plan and a launch: the case that ruled out a single `kind`
    p = pt.compose(["launch", "code", "business_plan"], ANCHOR)
    assert p.faces == ("code", "business_plan", "launch")
    assert p.sections[: len(pt.BASE_SECTIONS)] == pt.BASE_SECTIONS
    assert len(set(p.sections)) == len(p.sections)
    assert {"tickets", "kpi", "launch_checklist"} <= set(p.sections)
    keys = [d.key for d in p.docs]
    assert len(set(keys)) == len(keys) and {"plan", "gtm"} <= set(keys)


def test_shared_seed_keys_are_not_duplicated_across_faces():
    p = pt.compose(["product", "client"], ANCHOR)
    assert [d.key for d in p.docs].count("brief") == 1
    assert p.docs[[d.key for d in p.docs].index("brief")].title == "Product brief"  # first face wins


def test_goals_are_capped_like_the_goals_table():
    assert len(pt.compose(pt.FACES).goals) <= pt.MAX_GOALS


def test_milestone_dates_follow_the_anchor():
    p = pt.compose(["launch"], ANCHOR)
    by = {m.key: d for m, d in p.milestones}
    assert by["kickoff"] == ANCHOR and by["launch"] == date(2030, 3, 2)
    assert all(d is None for _, d in pt.compose(["launch"]).milestones)


def test_compose_is_deterministic_and_input_order_free():
    assert pt.compose(["event", "code"], ANCHOR) == pt.compose(["code", "event"], ANCHOR)


def test_applying_is_once_per_face():
    assert pt.unapplied(["code", "launch"], []) == ("code", "launch")
    assert pt.unapplied(["code", "launch"], ["code"]) == ("launch",)
    assert pt.unapplied(["code", "launch"], ["code", "launch"]) == ()


def test_face_capabilities_are_flags_for_every_known_capability():
    caps = pt.face_capabilities(["comms"])
    assert set(caps) == set(pt.ALL_CAPABILITIES)
    assert caps["social_stats"] and not caps["kpi"]
    assert not any(pt.face_capabilities(None).values())


def test_project_capabilities_unchanged_without_faces_and_additive_with():
    base = {"code": False, "architecture": False, "maps": False, "tickets": False, "board": False}
    assert project_capabilities([]) == base and project_capabilities([], None) == base
    assert project_capabilities([], []) == base
    withf = project_capabilities([{"kind": "tracker", "ref": "x"}], ["launch"])
    assert withf["tickets"] and withf["launch_checklist"]          # link grant kept, face added
    assert project_capabilities([], ["code"])["code"] is True       # code face grants code caps
    assert project_capabilities([{"kind": "repo", "ref": "https://git.example/a/b"}], ["launch"])["code"]


def test_legacy_projects_with_a_repo_read_as_code_without_a_backfill():
    assert pt.face_of_legacy([{"kind": "repo", "ref": "https://git.example/a/b"}]) == ("code",)
    assert pt.face_of_legacy([{"kind": "note_folder", "ref": "x"}]) == ()
    assert pt.face_of_legacy(None) == ()


def test_seeds_carry_no_personal_data_or_urls():
    blob = repr(pt.TEMPLATES).lower()
    for bad in ("http", "@", "://"):
        assert bad not in blob
