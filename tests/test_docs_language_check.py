# SPDX-License-Identifier: MPL-2.0
"""scripts/docs-language-check.py: no Italian .md outside the allow-list, no .it.md twins; the baseline only shrinks."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("docs_language_check", ROOT / "scripts" / "docs-language-check.py")
chk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chk)

IT_TEXT = ("Questo documento spiega come si collega il servizio e quando non si deve fare, "
           "perché il token non viene mai mostrato e che cosa succede se è scaduto. " * 4)
EN_TEXT = ("This document explains how the service is connected and when it must not be done, "
           "because the token is never shown and what happens if it has expired. " * 4)


def test_detects_italian_and_english():
    assert chk.italian_share(IT_TEXT)[0] > 0.8
    assert chk.italian_share(EN_TEXT)[0] < 0.1


def test_code_blocks_and_links_do_not_count():
    text = EN_TEXT + "\n```\nIl gatto non è sul tavolo e la casa è di un amico per sempre\n```\n"
    assert chk.italian_share(text)[0] < 0.1


def test_allowlist():
    assert not chk.md_allowed("docs/guide/using-eri.it.md")
    assert chk.md_allowed("docs/store/android-listing.md")
    assert chk.md_allowed("integrations/mealie/server/chef_agent/data/manuale/uova.md")
    assert chk.md_allowed("docs/brain-assist/spec/0003-fasi-e-criteri.md")
    assert chk.md_allowed("docs/brain-assist/spec/0010b-posizione.md")
    assert not chk.md_allowed("docs/brain-assist/spec/0017-custom-agents.md")
    assert not chk.md_allowed("docs/guide/new.md")


def test_twins_fail(tmp_path, monkeypatch, capsys):
    base = tmp_path / "baseline.txt"
    base.write_text("")
    monkeypatch.setattr(chk, "BASELINE", base)
    monkeypatch.setattr(chk, "md_offenders", lambda: set())
    monkeypatch.setattr(chk, "string_offenders", lambda: set())
    monkeypatch.setattr(chk, "config_offenders", lambda: set())
    monkeypatch.setattr(chk, "twin_files", lambda: ["docs/x.it.md"])
    assert chk.main([]) == 1
    assert "docs/x.it.md" in capsys.readouterr().out


def test_ratchet_fails_on_new_and_on_stale(tmp_path, monkeypatch, capsys):
    base = tmp_path / "baseline.txt"
    monkeypatch.setattr(chk, "BASELINE", base)
    monkeypatch.setattr(chk, "md_offenders", lambda: {"md a.md"})
    monkeypatch.setattr(chk, "string_offenders", lambda: set())
    monkeypatch.setattr(chk, "config_offenders", lambda: set())
    monkeypatch.setattr(chk, "twin_files", lambda: [])
    base.write_text("md a.md\n")
    assert chk.main([]) == 0
    monkeypatch.setattr(chk, "md_offenders", lambda: {"md a.md", "md b.md"})       # a new offender
    assert chk.main([]) == 1
    assert "md b.md" in capsys.readouterr().out
    monkeypatch.setattr(chk, "md_offenders", lambda: set())                         # fixed: baseline must shrink
    assert chk.main([]) == 1
    assert "md a.md" in capsys.readouterr().out


def test_flatten_and_string_check(tmp_path, monkeypatch):
    (tmp_path / "eri-brain-dashboard" / "locales").mkdir(parents=True)
    (tmp_path / "eri-brain-dashboard" / "locales" / "en.json").write_text(json.dumps(
        {"a": {"ok": "Save the note", "bad": "Salva la nota e non chiudere la pagina fino a che non è finito"}}))
    monkeypatch.setattr(chk, "ROOT", tmp_path)
    monkeypatch.setattr(chk, "tracked", lambda *p: [])
    assert chk.string_offenders() == {"string eri-brain-dashboard/locales/en.json::a.bad"}


def test_repo_is_clean_against_its_baseline():
    assert chk.main([]) == 0


def test_config_lines_italian_vs_english():
    assert chk.italian_line("Solo lettura, e vuoti finché non ci scrivi tu")
    assert chk.italian_line("imposta POSTGRES_PASSWORD nel .env", strict=True)
    assert not chk.italian_line("Read-only, and empty until you write to them")
    assert not chk.italian_line("set POSTGRES_PASSWORD in .env")


def test_config_offenders_reads_comments_and_blocking_messages(tmp_path, monkeypatch):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  a:\n    environment:\n      X: ${X:?imposta X nel .env}\n")
    (tmp_path / "compose.example.yml").write_text(
        "services:\n  a:\n    # Solo lettura, e vuoti finché non ci scrivi tu\n    image: x\n")
    (tmp_path / "docker-compose.dev.yml").write_text(
        "services:\n  a:\n    # Read-only, and empty until you write to them\n    image: x  # the image\n")
    monkeypatch.setattr(chk, "ROOT", tmp_path)
    monkeypatch.setattr(chk, "tracked", lambda *pats: ["docker-compose.yml", "compose.example.yml", "docker-compose.dev.yml"])
    assert chk.config_offenders() == {"config docker-compose.yml", "config compose.example.yml"}
