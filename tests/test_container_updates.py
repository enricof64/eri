# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/container_updates.py — la logica di stato è pura: niente Docker, niente rete."""
import importlib.util
from pathlib import Path

import pytest

_P = Path(__file__).resolve().parent.parent / "scripts" / "container_updates.py"
_spec = importlib.util.spec_from_file_location("container_updates", _P)
cu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cu)

D_OLD, D_NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64


# ── riferimenti ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ref,exp", [
    ("postgres:16-alpine", ("docker.io", "library/postgres", "16-alpine")),
    ("adguard/adguardhome", ("docker.io", "adguard/adguardhome", "latest")),
    ("ghcr.io/demo-hub/libre-closet:0.6.0", ("ghcr.io", "demo-hub/libre-closet", "0.6.0")),
    ("localhost:5000/x/y:1", ("localhost:5000", "x/y", "1")),
    ("lscr.io/linuxserver/jellyfin:10.11.11", ("lscr.io", "linuxserver/jellyfin", "10.11.11")),
])
def test_parse_ref(ref, exp):
    p = cu.parse_ref(ref)
    assert (p["registry"], p["repo"], p["tag"]) == exp


def test_parse_ref_digest():
    p = cu.parse_ref("redis@" + D_OLD)
    assert p["digest"] == D_OLD and p["tag"] is None
    assert cu.tag_kind(p["tag"], p["digest"]) == "digest"


@pytest.mark.parametrize("tag,kind", [
    ("sha-18e0ddb", "sha"), ("0.6.0", "version"), ("v3.2.2-cuda", "version"),
    ("3.11-slim", "version"), ("latest", "floating"), ("16-alpine", "floating"),
    ("pg16", "floating"), ("nightly", "channel"), ("main-latest", "channel"),
    ("main", "channel"), ("latest-cuda", "floating"), ("v1", "floating"),
])
def test_tag_kind(tag, kind):
    assert cu.tag_kind(tag) == kind


# ── pre-release ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("tag", [
    "nightly", "1.2.0-rc1", "1.2.0-rc.1", "2.0.0-beta.2", "3.0.0-alpha", "dev", "edge",
    "canary", "1.0.0-preview", "4.1-snapshot", "unstable", "develop", "main", "master",
    "latest-dev", "2026.10.12-nightly", "nightly-20261012", "1.4.0-20261012", "test",
    "v2.1.0-pre1", "3.13.0b2", "3.13.0a1",
])
def test_prerelease_tags(tag):
    assert cu.is_prerelease(tag)


@pytest.mark.parametrize("tag", [
    "1.2.0", "v3.2.2-cuda", "3.14-slim", "16-alpine", "8.10-alpine", "latest",
    "2026.10.12", "v0.166.4", "bookworm", "17-3.5-alpine",
])
def test_stable_tags(tag):
    assert not cu.is_prerelease(tag)


def test_prerelease_patterns_are_configurable(monkeypatch):
    assert not cu.is_prerelease("1.2.0-experimental")
    monkeypatch.setenv("CONTAINER_UPDATES_PRERELEASE", r"experimental, \bwip\b")
    assert cu.is_prerelease("1.2.0-experimental") and cu.is_prerelease("wip")


# ── versioni ─────────────────────────────────────────────────────────────────
def test_newer_in_line_and_overall():
    tags = ["0.5.9", "0.6.0", "0.6.1", "0.6.2", "0.7.1", "0.8.0-rc1", "latest", "nightly"]
    v = cu.version_updates("0.6.0", tags)
    # 0.x: la linea è 0.6 (la minor rompe); la rc non conta
    assert v == {"line_latest": "0.6.2", "latest": "0.7.1", "major_only": False}


def test_only_new_major():
    v = cu.version_updates("7.4-alpine", ["7.4-alpine", "8.10-alpine", "8.2-alpine", "8.10", "7.2-alpine"])
    assert v == {"line_latest": None, "latest": "8.10-alpine", "major_only": True}


def test_suffix_and_prefix_must_match():
    tags = ["v3.2.2-cuda", "v3.2.3", "v3.3.0-cuda", "3.4.0-cuda", "v3.5.0-rocm", "v3.9.0-cuda-rc1"]
    v = cu.version_updates("v3.2.2-cuda", tags)
    assert v["line_latest"] == "v3.3.0-cuda" and v["latest"] == "v3.3.0-cuda"


def test_numeric_compare_not_lexical():
    v = cu.version_updates("1.4.1", ["1.4.10", "1.15.1", "1.9.0"])
    assert v["line_latest"] == "1.15.1"


def test_date_stamped_tags_are_not_newer_semver():
    v = cu.version_updates("1.4.1", ["20261012.1.0", "2026.10.12"])
    assert v["latest"] is None


def test_up_to_date_version():
    assert cu.version_updates("3.3.0", ["3.2.1", "3.3.0", "3.4.0-beta.1"]) == \
        {"line_latest": None, "latest": None, "major_only": False}


# ── stati ────────────────────────────────────────────────────────────────────
def base(**k):
    c = {"tag_kind": "floating", "diun_enabled": True, "running_digests": [D_OLD],
         "local_only": False, "tag_digest": D_OLD, "versions": None, "build": None}
    c.update(k)
    return c


def test_floating_up_to_date_and_behind():
    assert cu.assess(base())["status"] == cu.UPDATED
    assert cu.assess(base(tag_digest=D_NEW))["status"] == cu.UPDATE


def test_unknown_when_no_digest():
    assert cu.assess(base(tag_digest=None))["status"] == cu.UNKNOWN


def test_local_build():
    assert cu.assess(base(local_only=True, running_digests=[]))["status"] == cu.LOCAL


def test_diun_disabled_floating_is_pinned_and_compares_digest():
    a = cu.assess(base(diun_enabled=False, tag_digest=D_NEW))
    assert a == {**a, "status": cu.PINNED_UPDATE, "pinned": True, "pin_reason": "diun_disabled"}
    assert cu.assess(base(diun_enabled=False))["status"] == cu.PINNED_OK


def test_pinned_version_with_newer_release():
    a = cu.assess(base(tag_kind="version",
                       versions={"line_latest": "0.6.2", "latest": "0.7.1", "major_only": False}))
    assert a["status"] == cu.PINNED_UPDATE and a["reason"] == "nuova_versione" and a["pin_reason"] == "version"


def test_pinned_version_only_new_major():
    a = cu.assess(base(tag_kind="version", versions={"line_latest": None, "latest": "8.10", "major_only": True}))
    assert a["status"] == cu.PINNED_UPDATE and a["reason"] == "nuova_major"


def test_pinned_version_rebuilt_same_tag():
    a = cu.assess(base(tag_kind="version", tag_digest=D_NEW,
                       versions={"line_latest": None, "latest": None, "major_only": False}))
    assert a["status"] == cu.PINNED_UPDATE and a["reason"] == "nuova_build_stesso_tag"


def test_pinned_version_current():
    a = cu.assess(base(tag_kind="version", versions={"line_latest": None, "latest": None, "major_only": False}))
    assert a["status"] == cu.PINNED_OK


def test_pinned_version_registry_unreachable():
    assert cu.assess(base(tag_kind="version", tag_digest=None, versions=None))["status"] == cu.UNKNOWN


def test_own_sha_builds():
    ok = cu.assess(base(tag_kind="sha", build={"latest_digest": D_OLD}))
    assert ok["status"] == cu.PINNED_OK
    new = cu.assess(base(tag_kind="sha", build={"latest_digest": D_NEW,
                                                 "running_revision": "a" * 40, "latest_revision": "b" * 40}))
    assert new["status"] == cu.PINNED_UPDATE and new["reason"] == "nuova_build"
    # `latest` ritaggato (promozione) sulla stessa build: stesso commit, nessun aggiornamento
    same = cu.assess(base(tag_kind="sha", build={"latest_digest": D_NEW,
                                                  "running_revision": "a" * 40, "latest_revision": "a" * 40}))
    assert same["status"] == cu.PINNED_OK
    assert cu.assess(base(tag_kind="sha", build={}))["status"] == cu.UNKNOWN


def test_nightly_never_counts_as_update():
    a = cu.assess(base(tag_kind="channel", tag_digest=D_NEW))
    assert a["status"] == cu.NIGHTLY and a["pinned"] is False


def test_summary_counts():
    rows = [{"status": s} for s in (cu.UPDATE, cu.PINNED_UPDATE, cu.UPDATED, cu.PINNED_OK,
                                    cu.NIGHTLY, cu.LOCAL, cu.UNKNOWN, cu.UPDATED)]
    s = cu.summarize(rows)
    assert (s["total"], s["da_aggiornare"], s["aggiornati"], s["fissati"], s["nightly"],
            s["locali"], s["sconosciuti"]) == (8, 2, 2, 2, 1, 1, 1)


def test_json_stream_parses_concatenated_objects():
    assert cu._json_stream('{"a":1}\n\n{"b":2}\n') == [{"a": 1}, {"b": 2}]
