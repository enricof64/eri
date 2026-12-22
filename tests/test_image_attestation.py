# SPDX-License-Identifier: MPL-2.0
"""Image attestations: image-attested.sh (fake curl) + structure of the workflows.

The promoted image must carry GitHub build-provenance and an SBOM attestation,
without BuildKit attestations (which would turn every image into an index and
break the GHCR package page) and without rebuilding on promotion.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/image-attested.sh"
IMAGES = (ROOT / ".github/workflows/images.yml").read_text()
ARM = (ROOT / ".github/workflows/images-arm64.yml").read_text()
BUILD = (ROOT / ".github/scripts/images-build.sh").read_text()
DIGEST = "sha256:" + "a" * 64


def code(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


def att(predicate_type: str) -> dict:
    payload = base64.b64encode(json.dumps({"predicateType": predicate_type}).encode()).decode()
    return {"bundle": {"dsseEnvelope": {"payload": payload}}}


def run(tmp_path: Path, response: str, exit_code: int = 0):
    fake = tmp_path / "curl"
    fake.write_text(f"#!/bin/sh\ncat <<'EOF'\n{response}\nEOF\nexit {exit_code}\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r", "RETRIES": "1", "RETRY_SLEEP": "0"}
    return subprocess.run(["bash", str(SCRIPT), DIGEST], env=env, capture_output=True, text=True)


def test_both_attestations_pass(tmp_path):
    r = run(tmp_path, json.dumps({"attestations": [att("https://slsa.dev/provenance/v1"), att("https://spdx.dev/Document/v2.3")]}))
    assert r.returncode == 0, r.stderr


def test_missing_sbom_fails(tmp_path):
    r = run(tmp_path, json.dumps({"attestations": [att("https://slsa.dev/provenance/v1")]}))
    assert r.returncode == 1 and "SPDX SBOM" in r.stderr


def test_no_attestations_fails(tmp_path):
    r = run(tmp_path, json.dumps({"attestations": []}))
    assert r.returncode == 1 and "SLSA provenance" in r.stderr


def test_api_error_is_distinct(tmp_path):
    assert run(tmp_path, "", exit_code=22).returncode == 2


def test_bad_digest_rejected():
    r = subprocess.run(["bash", str(SCRIPT), "latest"], capture_output=True, text=True)
    assert r.returncode == 2


def test_buildkit_attestations_stay_off_so_images_stay_single_manifests():
    assert "--provenance=false" in BUILD
    assert "--provenance=false" in (ROOT / ".github/scripts/images-arm64.sh").read_text()


def test_images_workflow_attests_and_gates_promotion():
    c = code(IMAGES)
    assert "actions/attest-build-provenance@" in c and "actions/attest@" in c
    assert re.search(r"id-token:\s*write", c) and re.search(r"attestations:\s*write", c)
    # no registry artifacts: the package page must stay readable
    assert "push-to-registry: true" not in c
    # promotion is conditioned on the source digest being attested, and keeps the digest
    assert "image-attested.sh" in c
    promo = c[c.index("imagetools create"):][:200]
    assert "sha-${MAIN_BREVE}" in promo
    # carbon copy: without this a single-manifest source is wrapped in a manifest
    # list, the digest changes and the attestation no longer matches
    assert "--prefer-index=false" in promo


def test_arm64_workflow_attests():
    c = code(ARM)
    assert "actions/attest-build-provenance@" in c and "attestations: write" in c


def test_actions_are_pinned_by_sha():
    for text in (IMAGES, ARM):
        for m in re.finditer(r"uses:\s*(actions/attest[\w-]*)@(\S+)", code(text)):
            assert re.fullmatch(r"[0-9a-f]{40}", m.group(2)), m.group(0)
