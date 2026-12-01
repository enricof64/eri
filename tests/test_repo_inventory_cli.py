# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/repo-inventory.py: the report and the row-by-row confirmation (SPEC §52).
Offline: the HTTP call is replaced; the token comes from the environment and
is never printed."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("repo_inventory_cli", ROOT / "scripts" / "repo-inventory.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

TOKEN = "sbmcp_cli_secret_token"
REPORT = {"space_id": "personal:alice",
          "connections": [{"provider": "github", "login": "octo", "repos": 3}], "errors": [],
          "rows": [{"id": "abcd1234abcd1234", "status": "proposal", "project_slug": "care",
                    "primary": {"provider": "github", "url": "https://github.test/octo/care"},
                    "mirrors": [{"provider": "forgejo", "url": "https://git.example.org/srv/care"}],
                    "evidence": "forgejo_pull_mirror", "confidence": "certain", "notes": [],
                    "actions": [{"op": "add_link", "ref": "https://github.test/octo/care",
                                 "role": "primary", "mirror_of": None}]},
                   {"id": None, "status": "unknown", "project_slug": "gone", "ref": "https://x/y",
                    "notes": ["not visible"], "actions": []}],
          "unattached": [], "counts": {"proposal": 1, "ok": 0, "unknown": 1}}


def test_report_and_confirm(monkeypatch, capsys):
    sent = []

    def fake_call(base, token, method, path, body=None):
        assert token == TOKEN
        sent.append((method, path, body))
        if method == "GET":
            return REPORT
        return {"dry_run": body["dry_run"], "applied": [{"id": "abcd1234abcd1234",
                                                         "project_slug": "care", "actions": [1]}],
                "stale": [r for r in body["rows"] if r != "abcd1234abcd1234"]}
    monkeypatch.setattr(cli, "call", fake_call)
    monkeypatch.setenv("BRAIN_TOKEN", TOKEN)
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "--confirm abcd1234abcd1234" in out and "Nothing written" in out and TOKEN not in out
    assert sent == [("GET", "/v1/code/repo-inventory", None)]
    assert cli.main(["--confirm", "abcd1234abcd1234", "--check"]) == 0
    assert sent[-1][2] == {"space_id": "", "rows": ["abcd1234abcd1234"], "dry_run": True}
    assert "would apply" in capsys.readouterr().out
    assert cli.main(["--confirm", "abcd1234abcd1234,feedfeedfeedfeed"]) == 1
    assert "stale" in capsys.readouterr().out


def test_needs_a_token(monkeypatch):
    monkeypatch.delenv("BRAIN_TOKEN", raising=False)
    assert cli.main([]) == 2
