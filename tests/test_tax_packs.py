# SPDX-License-Identifier: MPL-2.0
"""Every shipped tax pack (tax-packs/<COUNTRY>/<year>-v<version>.json) is valid against the JSON Schema
(rust/crates/eri-finance-engine/schemas/tax-pack-1.schema.json). The Rust loader is the authority and runs the
same files in `cargo test` (tests/tax_packs_shipped.rs); this check is the schema half, on the Python side,
so a contributor without a Rust toolchain still finds a mistake in CI."""
import json
import re
from pathlib import Path

import jsonschema
import pytest

REPO = Path(__file__).resolve().parent.parent
SCHEMA = REPO / "rust/crates/eri-finance-engine/schemas/tax-pack-1.schema.json"
PACKS = sorted((REPO / "tax-packs").glob("*/*.json"))


def test_there_are_packs():
    assert PACKS, "tax-packs/ has no pack"


@pytest.mark.parametrize("path", PACKS, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_pack_matches_the_schema(path):
    schema = json.loads(SCHEMA.read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    pack = json.loads(path.read_text())
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(pack), key=lambda e: list(e.path))
    assert not errors, "\n".join(f"{'/'.join(map(str, e.path))}: {e.message}" for e in errors)
    # identity and placement
    assert pack["country"] == path.parent.name
    assert path.name == f"{pack['tax_year']}-v{pack['version']}.json"
    assert pack["origin"] == "pack" and "owner" not in pack
    # every rule: a confidence, and a source when it claims to be verified or secondary
    ids = {s["id"] for s in pack["sources"]}
    for r in pack["rules"]:
        assert "confidence" in r, r["id"]
        if r["confidence"] in ("verified", "secondary"):
            assert r.get("source") in ids, f"{r['id']} claims {r['confidence']} without a listed source"
        if "source" in r:
            assert r["source"] in ids, r["id"]
    for g in pack.get("gaps", []):
        assert "source" not in g or g["source"] in ids, g["id"]
    # one directory per country, a README per country
    assert (path.parent / "README.md").is_file()
    assert re.fullmatch(r"[A-Z]{2}", path.parent.name)
