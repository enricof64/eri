# SPDX-License-Identifier: AGPL-3.0-only
"""The generated connector catalog is fresh and lists the known connectors."""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parent.parent / "scripts" / "connectors-catalog.py"
_spec = importlib.util.spec_from_file_location("connectors_catalog", _PATH)
catalog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(catalog)


def test_catalog_block_is_fresh():
    assert catalog.is_fresh(), "run: python3 scripts/connectors-catalog.py --write"


def test_catalog_lists_known_connectors():
    table = catalog.render()
    assert "[`nextcloud`]" in table
    assert "[`miniflux`]" in table
