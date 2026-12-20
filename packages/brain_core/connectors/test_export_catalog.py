# SPDX-License-Identifier: MPL-2.0
"""`shared/ingest-golden/connectors.catalog.json` is the connector catalogue another ingest engine reads: it must
be exactly what the Python catalogue says now."""
import json

from brain_core.connectors import export_catalog


def test_committed_export_is_current():
    assert export_catalog.main(["--check"]) == 0, (
        "connectors.catalog.json is stale: cd packages && python -m brain_core.connectors.export_catalog --write")


def test_export_carries_what_an_ingest_engine_needs():
    data = json.loads(export_catalog.render())
    nc = data["connectors"]["nextcloud"]
    assert nc["source"] == "nextcloud"
    assert any(f["secret"] for f in nc["fields"]), "secret flags must travel with the fields"
    cycle = [s["source"] for s in data["ingest_cycle"]]
    assert cycle.index("paperless") < cycle.index("nextcloud"), "cycle order is part of the contract"
    assert data["connectors"]["caldav"]["source"] == "calendar"
