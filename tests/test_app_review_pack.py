# SPDX-License-Identifier: MPL-2.0
"""docs/release/app-review/: every app has the same sections, the placeholders are placeholders, nothing real is named."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "docs" / "release" / "app-review"
APPS = ["brain", "chat", "note", "task", "files", "finance", "mail", "phone", "message"]
SECTIONS = ["Where to type the server address and the credentials", "The five-minute path", "Special hardware and permissions",
            "What leaves the device", "Sign out and delete", "Text for the store form"]


@pytest.mark.parametrize("app", APPS)
def test_each_app_page_has_every_section(app):
    text = (PACK / f"{app}.md").read_text(encoding="utf-8")
    for s in SECTIONS:
        assert f"## {s}" in text, (app, s)
    assert "<DEMO_ADDRESS>" in text and "<REVIEW_TOKEN>" in text
    assert len(re.findall(r"^\d+\. ", text, re.M)) >= 3, "a path of at least three steps"


def test_index_lists_every_page_and_the_credentials_block():
    index = (PACK / "README.md").read_text(encoding="utf-8")
    for app in APPS + ["hardware-and-permissions", "privacy-statements"]:
        assert f"]({app}.md)" in index, app
    assert "<DEMO_ADDRESS>" in index and "<REVIEW_TOKEN>" in index and "demo-reviewer" in index


def test_no_real_address_or_secret_in_the_pack():
    for f in PACK.glob("*.md"):
        text = f.read_text(encoding="utf-8")
        for url in re.findall(r"https?://[^\s)>`'\"]+", text):
            assert re.search(r"(\bexample(\.(org|com|test))?\b|github\.com/enricof64/eri)", url), (f.name, url)
        assert not re.search(r"sbmcp_[0-9a-f]{8,}", text), f.name
        assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text), f.name


def test_the_hardware_page_covers_the_apps_with_sensitive_permissions():
    text = (PACK / "hardware-and-permissions.md").read_text(encoding="utf-8")
    for app in ("ERI Telefono", "ERI Message", "ERI Finance", "ERI Mail", "ERI Files"):
        assert app in text, app
    assert "demo mode" in text.lower() and "recording" in text.lower()


def test_the_android_only_apps_are_not_claimed_for_ios():
    text = (PACK / "README.md").read_text(encoding="utf-8")
    row = next(l for l in text.splitlines() if "ERI Telefono" in l)
    assert "no (Android only)" in row
    for app in ("phone", "message"):
        assert "Android only" in (PACK / f"{app}.md").read_text(encoding="utf-8")
