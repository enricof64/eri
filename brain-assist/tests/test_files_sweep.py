# SPDX-License-Identifier: AGPL-3.0-only
"""The sweep of orphaned ticket attachment files (SPEC §64): only what mem0-api
answered it no longer knows, only our own file names, never young files, and
nothing at all on any error. Fictional ids only."""
import asyncio
import json
import os
import time

import httpx
import pytest

from assist.tickets import files_sweep as fs

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
KEEP = "ta_01JAAAAAAAAAAAAAAAAAAAAAAA"
GONE = "ta_01JBBBBBBBBBBBBBBBBBBBBBBB"
YOUNG = "ta_01JCCCCCCCCCCCCCCCCCCCCCCC"
CRASH = "ta_01JDDDDDDDDDDDDDDDDDDDDDDD"
OLD = time.time() - 7200


@pytest.fixture
def disk(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("TICKET_FILES_DIR", str(tmp_path / "files"))
    box = {"asked": [], "status": 200}

    def known(req):
        ids = json.loads(req.content)["ids"]
        box["asked"].append(ids)
        if box["status"] != 200:
            return httpx.Response(box["status"], json={"detail": "x"})
        return httpx.Response(200, json={"known": [i for i in ids if i == KEEP]})
    fake.routes["POST mem0/v1/internal/tickets/attachments/known"] = known
    root = tmp_path / "files"

    def put(space, name, age=OLD):
        d = root / space
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_bytes(b"x")
        os.utime(p, (age, age))
        return p
    for name in (KEEP, GONE, KEEP + ".part", CRASH + ".part", "notes.txt"):
        put(WS, name)
    put(WS, YOUNG, age=time.time())
    put(WS2, GONE.replace("B", "E"))
    (root / "other").mkdir()
    (root / "other" / GONE).write_bytes(b"x")
    box["root"] = root
    return box


def _names(root, space):
    d = root / space
    return sorted(os.listdir(d)) if d.exists() else None


def test_sweep_removes_only_unknown_old_files(disk):
    stats = asyncio.run(fs.sweep())
    root = disk["root"]
    assert _names(root, WS) == sorted([KEEP, YOUNG, "notes.txt"])
    assert _names(root, WS2) is None                                 # emptied → folder removed
    assert (root / "other" / GONE).exists()                          # not a space folder: untouched
    asked = sorted(disk["asked"][0])
    assert YOUNG not in asked and "notes.txt" not in asked and KEEP in asked
    assert stats["removed"] == 4 and stats["kept"] == 1


@pytest.mark.parametrize("status", [404, 500, 403])
def test_sweep_removes_nothing_without_an_answer(disk, status):
    disk["status"] = status
    stats = asyncio.run(fs.sweep())
    assert stats["removed"] == 0
    assert GONE in _names(disk["root"], WS) and _names(disk["root"], WS2)


def test_symlinks_are_never_followed(disk, tmp_path):
    outside = tmp_path / "precious"
    outside.write_bytes(b"keep me")
    os.symlink(outside, disk["root"] / WS / "ta_01JFFFFFFFFFFFFFFFFFFFFFFF")
    asyncio.run(fs.sweep())
    assert outside.read_bytes() == b"keep me"


def test_off_switch(disk, monkeypatch):
    monkeypatch.setenv("TICKET_FILES_SWEEP", "0")
    assert not fs.enabled()
    monkeypatch.setenv("TICKET_FILES_SWEEP", "1")
    monkeypatch.setenv("SPACES_ENABLED", "0")
    assert not fs.enabled()
