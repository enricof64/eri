# SPDX-License-Identifier: MPL-2.0
"""Administrative calls to eri-pim (erase, forget, export) are signed with ERI_PIM_ADMIN_SECRET when it is set; ordinary calls and the
assistant's task client never use it. The trash purge names its retention. Invented secrets and data."""
import importlib

import pytest

from brain_api import pim_client as P
from brain_api import person_forget as PF

ORD = "o" * 40
ADM = "a" * 40


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", ORD)
    monkeypatch.delenv("ERI_PIM_ADMIN_SECRET", raising=False)
    monkeypatch.delenv("ERI_PIM_ADMIN_SECRET_FILE", raising=False)
    monkeypatch.setattr(P, "_warned_admin", False)


@pytest.mark.parametrize("path,admin", [("/v1/pim/admin/forget-person", True), ("/v1/pim/admin/erase-scope", True),
                                        ("/v1/pim/export.zip", True), ("/v1/people/1", False), ("/v1/pim/exportXzip", False)])
def test_which_paths_are_administrative(path, admin):
    assert P.is_admin_path(path) is admin


def test_admin_calls_use_the_admin_secret_and_ordinary_calls_do_not(monkeypatch):
    monkeypatch.setenv("ERI_PIM_ADMIN_SECRET", ADM)
    assert P.signing_secret("/v1/pim/admin/person-refs") == ADM
    assert P.signing_secret("/v1/pim/export.zip") == ADM
    assert P.signing_secret("/v1/people/1/card") == ORD


def test_the_admin_secret_can_come_from_a_file(monkeypatch, tmp_path):
    f = tmp_path / "admin"
    f.write_text(ADM + "\n")
    monkeypatch.setenv("ERI_PIM_ADMIN_SECRET_FILE", str(f))
    assert P.signing_secret("/v1/pim/admin/erase-scope") == ADM


def test_without_it_the_ordinary_secret_signs_with_one_warning(caplog):
    with caplog.at_level("WARNING", logger="brain.pim"):
        assert P.signing_secret("/v1/pim/admin/erase-scope") == ORD
        assert P.signing_secret("/v1/pim/admin/erase-scope") == ORD
    assert len([r for r in caplog.records if "ERI_PIM_ADMIN_SECRET" in r.getMessage()]) == 1


def test_the_signature_really_is_made_with_the_admin_secret(monkeypatch):
    from brain_core.auth import actorsig
    monkeypatch.setenv("ERI_PIM_ADMIN_SECRET", ADM)
    seen = []
    real = actorsig.headers_for
    monkeypatch.setattr(actorsig, "headers_for", lambda secret, *a, **k: seen.append(secret) or real(secret, *a, **k))
    P._request(P.system_actor(), "POST", "/v1/pim/admin/forget-person", None, {"scope": "bob"})
    P._request(P.system_actor(), "GET", "/v1/crm/contacts", None, None)
    assert seen == [ADM, ORD]


def test_the_assistant_task_client_never_reads_the_admin_secret():
    import inspect
    from pathlib import Path
    src = Path(__file__).resolve().parents[2].joinpath("brain-assist/assist/tasks/pimstore.py").read_text()
    assert "ADMIN_SECRET" not in src
    assert "ADMIN_SECRET" not in inspect.getsource(importlib.import_module("brain_api.pim_routes"))
