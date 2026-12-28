# SPDX-License-Identifier: MPL-2.0
"""`contacts-backup`: atomic, 0600, 14 generations, never replaces a good copy with an empty or a collapsed one. Invented people."""
import os
import stat

import httpx
import pytest

from assist import contacts_backup as cb, internal

H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    internal.reset_state()
    yield


def export(n, day="2026-12-27"):
    cards = "".join(f"BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Person {i}\r\nEND:VCARD\r\n" for i in range(n))
    return {"user_id": "erin", "count": n, "skipped": 0, "generated_on": day, "vcf": cards, "csv": "name\r\n" + "".join(f"Person {i}\r\n" for i in range(n))}


def test_files_are_written_atomically_with_private_modes(tmp_path):
    r = cb.write_user(tmp_path / "bk", "erin", export(3), "2026-12-27", 14)
    assert r["status"] == "ok" and r["count"] == 3
    f = tmp_path / "bk" / "erin"
    names = sorted(p.name for p in f.iterdir())
    assert names == ["contacts-erin-2026-12-27.csv", "contacts-erin-2026-12-27.vcf", "contacts-erin-latest.csv", "contacts-erin-latest.vcf"]
    assert all(stat.S_IMODE((f / n).stat().st_mode) == 0o600 for n in names)
    assert stat.S_IMODE(f.stat().st_mode) == 0o700 and stat.S_IMODE((tmp_path / "bk").stat().st_mode) == 0o700
    assert not [p for p in f.iterdir() if p.name.startswith(".tmp-")]
    assert (f / "contacts-erin-latest.vcf").read_text(encoding="utf-8").count("BEGIN:VCARD") == 3


def test_only_the_last_n_generations_are_kept(tmp_path):
    for d in range(1, 21):
        cb.write_user(tmp_path, "erin", export(3), f"2026-12-{d:02d}", 14)
    vcf = sorted(p.name for p in (tmp_path / "erin").glob("contacts-erin-2026-*.vcf"))
    assert len(vcf) == 14 and vcf[0] == "contacts-erin-2026-12-07.vcf" and vcf[-1] == "contacts-erin-2026-12-20.vcf"
    assert (tmp_path / "erin" / "contacts-erin-latest.vcf").exists()


def test_an_empty_or_collapsed_export_never_replaces_a_good_copy(tmp_path):
    cb.write_user(tmp_path, "erin", export(10), "2026-12-26", 14)
    r = cb.write_user(tmp_path, "erin", export(0), "2026-12-27", 14)
    assert r["status"] == "error" and r["error"] == "empty_export"
    r = cb.write_user(tmp_path, "erin", export(3), "2026-12-27", 14)
    assert r["status"] == "error" and r["error"] == "export_shrank"
    assert (tmp_path / "erin" / "contacts-erin-latest.vcf").read_text(encoding="utf-8").count("BEGIN:VCARD") == 10
    assert not (tmp_path / "erin" / "contacts-erin-2026-12-27.vcf").exists()
    # a first run with nothing to save is not an error to refuse: there is no good copy to protect
    assert cb.write_user(tmp_path, "newbie", export(0), "2026-12-27", 14)["status"] == "ok"


def test_bad_names_never_reach_the_disk(tmp_path):
    assert cb.write_user(tmp_path, "../x", export(1), "2026-12-27", 14)["status"] == "error"
    assert cb.write_user(tmp_path, "erin", export(1), "../../x", 14)["status"] == "error"
    assert list(tmp_path.iterdir()) == []


def test_the_job_over_http(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CONTACTS_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("CONTACTS_BACKUP_USERS", "erin")
    fake.routes["GET mem0/v1/crm/export"] = lambda req: httpx.Response(200, json=export(2))
    r = client.post("/v1/internal/jobs/contacts-backup", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ok" and d["users"]["erin"]["count"] == 2
    assert (tmp_path / "bk" / "erin" / "contacts-erin-latest.vcf").exists()
    # dry run: counts, writes nothing
    (tmp_path / "bk" / "erin" / "contacts-erin-latest.vcf").unlink()
    d = client.post("/v1/internal/jobs/contacts-backup", headers=H, json={"dry_run": True}).json()
    assert d["users"]["erin"]["dry_run"] is True and not (tmp_path / "bk" / "erin" / "contacts-erin-latest.vcf").exists()


def test_a_failed_export_is_an_error_status(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CONTACTS_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("CONTACTS_BACKUP_USERS", "erin")
    fake.routes["GET mem0/v1/crm/export"] = lambda req: httpx.Response(503, json={"detail": "x"})
    r = client.post("/v1/internal/jobs/contacts-backup", headers=H)
    assert r.json()["status"] == "error"
