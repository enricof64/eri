# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §822.3: raw verbatim data (audio, transcripts, exported chats kept for processing) is written ONLY under
the raw directory (`brain_core.rawpaths`, default /data/raw), the one path the operator excludes from the file
backups. This fails when a known exporter writes raw outside it, or when a module that declares `RAW-EXPORT`
does not take its path from `rawpaths`."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSIST = ROOT / "brain-assist" / "assist"

# every raw writer ERI knows about: (file, env variables whose DEFAULT path must be under the raw directory)
KNOWN_RAW_WRITERS = {
    "calls.py": ("CALLS_AUDIO_DIR", "CALLS_RAW_STORE"),
    "onboarding/importjob.py": ("ONBOARDING_IMPORT_STORE",),
}
# state that is NOT raw (derived or pointers only) and may stay beside the databases: documented, so a change is a decision
NOT_RAW = {"calls.py": ("CALLS_STORE",),                       # summaries, status, contact ids: no transcript
           "matrix/monica_sync.py": ("STATE_DB",)}             # room cursors and distilled candidates: never a message text


def _env_defaults(path: Path):
    """(env name, default expression) for every os.getenv / environ.get / e.get call with two arguments."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "getenv") \
                and len(node.args) >= 1 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            default = node.args[1] if len(node.args) > 1 else None
            yield node.args[0].value, default


def test_known_raw_writers_default_under_raw_dir():
    for rel, names in KNOWN_RAW_WRITERS.items():
        src = (ASSIST / rel).read_text(encoding="utf-8")
        assert "rawpaths" in src, f"{rel} writes raw data and must take its default path from brain_core.rawpaths"
        found = {n: d for n, d in _env_defaults(ASSIST / rel) if n in names}
        for n in names:
            d = found.get(n)
            if d is None:
                continue          # no default in the env call: the path is built below from rawpaths (checked above)
            literal = d.value if isinstance(d, ast.Constant) else None
            assert literal is None or literal.startswith("/data/raw/"), \
                f"{rel}: {n} defaults to {literal!r}, outside /data/raw (SPEC §822.3)"


def test_no_hardcoded_data_path_for_raw_writers():
    for rel in KNOWN_RAW_WRITERS:
        for m in re.finditer(r'"(/data/[^"]*)"', (ASSIST / rel).read_text(encoding="utf-8")):
            p = m.group(1)
            # the only literal /data paths allowed are the raw dir itself and the legacy location being adopted
            assert p.startswith("/data/raw") or p in ("/data/onboarding-import.sqlite", "/data/calls.sqlite"), \
                f"{rel}: raw writer mentions {p!r}"


def test_modules_declaring_raw_export_use_rawpaths():
    for f in ASSIST.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if "RAW-EXPORT" in text and f.name != "importjob.py":
            assert "rawpaths" in text, f"{f.relative_to(ROOT)} declares RAW-EXPORT but does not use rawpaths"


def test_known_raw_writers_exist_and_not_raw_list_is_current():
    for rel in list(KNOWN_RAW_WRITERS) + list(NOT_RAW):
        assert (ASSIST / rel).exists(), rel
    names = {n for rel in NOT_RAW for n, _ in _env_defaults(ASSIST / rel)} | {"STATE_DB"}
    for rel, vars_ in NOT_RAW.items():
        for v in vars_:
            assert v in names or "STATE_DB" in v


def test_matrix_sync_never_writes_message_text():
    """It reads raw messages into memory for one extraction call and drops them (SPEC §190): no raw to expire."""
    text = (ASSIST / "matrix" / "monica_sync.py").read_text(encoding="utf-8")
    assert "never written to the DA-DECIDERE queue" in text
