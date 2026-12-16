# SPDX-License-Identifier: MPL-2.0
"""The image pipeline's static guarantees, checked without docker.

2026-10-20: PR #346 added eri-brain-api/app_login.py and imported it from
server.py; the Dockerfile copied eri-brain-api's modules one by one and missed it.
Tests (run on the source tree) were green, the image crash-looped in
production with ModuleNotFoundError. Three things keep that class of bug out:

1. image-imports.py, run INSIDE each built image by image-smoke.sh before the
   push: test_missing_module_is_caught replays the app_login case on a fake
   /app and must keep failing it;
2. every COPY source of every Dockerfile is in its service's `percorsi` in
   .github/images.json, or a change to that file would not rebuild the image;
3. every service in the catalog has a smoke test (image-smoke.sh refuses
   unknown services at build time; this catches it before).
"""
from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / ".github/images.json").read_text())
IMPORTS = ROOT / ".github/scripts/image-imports.py"
SMOKE = ROOT / ".github/scripts/image-smoke.sh"


def run_imports(app: Path, *args: str) -> subprocess.CompletedProcess:
    # Exactly how image-smoke.sh runs it: `python - ARGS` from WORKDIR /app.
    return subprocess.run([sys.executable, "-", *args], cwd=app, input=IMPORTS.read_text(),
                          capture_output=True, text=True, timeout=60)


# ── 1. the app_login regression ──────────────────────────────────────────────

def make_app(tmp: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        p = tmp / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return tmp


SERVER = (
    "import os, json\n"
    "from fastapi_stub import nothing  # noqa (third-party: optional below)\n"
    "import app_pairing\n"
    "def routes():\n"
    "    import app_login  # a lazy import is still a crash at first request\n"
    "    return app_login\n"
)


def test_missing_module_is_caught(tmp_path):
    """The image as PR #346 built it: server.py imports app_login, not copied."""
    app = make_app(tmp_path, {"server.py": SERVER, "app_pairing.py": "import brain_core.scopes\n",
                              "packages/brain_core/__init__.py": "", "packages/brain_core/scopes.py": ""})
    r = run_imports(app, "--path", str(app / "packages"), "--optional", "fastapi_stub", "server")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "app_login" in r.stderr and "server.py:5" in r.stderr
    assert "app_pairing" not in r.stderr and "brain_core" not in r.stderr


def test_complete_image_passes(tmp_path):
    app = make_app(tmp_path, {"server.py": SERVER, "app_pairing.py": "import brain_core.scopes\n",
                              "app_login.py": "import json\n",
                              "packages/brain_core/__init__.py": "", "packages/brain_core/scopes.py": ""})
    r = run_imports(app, "--path", str(app / "packages"), "--optional", "fastapi_stub", "server")
    assert r.returncode == 0, r.stderr
    assert "imports ok" in r.stdout


def test_missing_package_module_and_relative_import(tmp_path):
    app = make_app(tmp_path, {
        "svc/__init__.py": "",
        "svc/app.py": "from . import routes\nfrom .store import db\n",
        "svc/routes.py": "",
        # svc/store.py deliberately missing
    })
    r = run_imports(app, "svc.app")
    assert r.returncode == 1
    assert "svc.store" in r.stderr
    assert "svc.routes" not in r.stderr


def test_guarded_and_type_checking_imports_are_optional(tmp_path):
    app = make_app(tmp_path, {"server.py": (
        "from typing import TYPE_CHECKING\n"
        "try:\n    import not_installed_extra\nexcept ImportError:\n    not_installed_extra = None\n"
        "if TYPE_CHECKING:\n    import only_for_types\n"
    )})
    r = run_imports(app, "server")
    assert r.returncode == 0, r.stderr


def test_nothing_is_executed(tmp_path):
    """eri-brain-api connects to Postgres at import: the check must never import."""
    app = make_app(tmp_path, {"server.py": "import side\n", "side.py": "raise SystemExit(42)\n"})
    r = run_imports(app, "server")
    assert r.returncode == 0, r.stderr


# ── 2. every COPY is in the catalog ──────────────────────────────────────────

def copy_sources(dockerfile: Path) -> list[str]:
    text = re.sub(r"\\\n", " ", dockerfile.read_text())
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not re.match(r"(?i)^(COPY|ADD)\s", s):
            continue
        toks = [t for t in s.split()[1:] if not t.startswith("--")]
        if re.search(r"--from[= ]", s) or not toks:
            continue
        out += [t for t in toks[:-1] if not re.match(r"https?://", t)]
    return out


def dockerfile_of(entry: dict) -> str:
    return entry.get("dockerfile", f'{entry["name"]}/Dockerfile')


def covered(src: str, percorsi: list[str]) -> bool:
    src = src.rstrip("/")
    for p in percorsi:
        p = p.rstrip("/")
        if src == p or src.startswith(p + "/") or fnmatch.fnmatch(src, p):
            return True
    return False


@pytest.mark.parametrize("svc", [s["name"] for s in CATALOG])
def test_every_copy_is_in_the_catalog(svc):
    entry = next(s for s in CATALOG if s["name"] == svc)
    df = ROOT / dockerfile_of(entry)
    assert df.is_file(), f"{svc}: no {df.relative_to(ROOT)}"
    missing = [src for src in copy_sources(df) if not covered(src, entry["percorsi"])]
    assert not missing, (
        f"{df.relative_to(ROOT)} copies {missing}, which are not in its `percorsi` in "
        ".github/images.json: a change there would NOT rebuild the image")


def test_every_dockerfile_is_in_the_catalog():
    names = {s["name"] for s in CATALOG}
    dirs = {p.parent.name for p in ROOT.glob("*/Dockerfile")}
    assert dirs <= names, f"Dockerfiles with no catalog entry (never built): {sorted(dirs - names)}"
    # Dockerfiles that live deeper (integrations/<service>/server/) must be named by `dockerfile`.
    declared = {s["dockerfile"] for s in CATALOG if "dockerfile" in s}
    deep = {p.relative_to(ROOT).as_posix() for p in ROOT.glob("integrations/*/server/Dockerfile")}
    assert deep <= declared, f"Dockerfiles with no catalog entry (never built): {sorted(deep - declared)}"


# ── 3. every image has a smoke test ──────────────────────────────────────────

def test_every_service_has_a_smoke_test():
    text = SMOKE.read_text()
    body = text[text.index('case "$SVC" in'):]
    cases = set()
    for m in re.finditer(r"^\s{2}([a-z0-9][a-z0-9 |-]*)\)\s*$", body, re.M):
        cases |= {c.strip() for c in m.group(1).split("|")}
    missing = {s["name"] for s in CATALOG} - cases
    assert not missing, f"no case in image-smoke.sh for {sorted(missing)}"
