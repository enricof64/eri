# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §905: the Kotlin demo data of `:core:finance` is the contract's examples, byte for byte."""
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("finance_contract_kt", REPO / "scripts/finance-contract-kt.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_the_generated_kotlin_file_is_current():
    assert mod.TARGET.read_text(encoding="utf-8") == mod.render(), "run: python3 scripts/finance-contract-kt.py"


def test_every_example_is_embedded_and_valid_json():
    stems = {p.stem for p in mod.EXAMPLES.glob("*.json")}
    assert len(stems) == 15
    for stem in stems:
        json.loads((mod.EXAMPLES / f"{stem}.json").read_text(encoding="utf-8"))
        assert f'"{stem}" to """' in mod.TARGET.read_text(encoding="utf-8")


def test_the_raw_strings_have_nothing_kotlin_would_interpret():
    text = mod.TARGET.read_text(encoding="utf-8")
    body = text.split("mapOf(", 1)[1]
    assert "$" not in body
    assert body.count('"""') % 2 == 0
