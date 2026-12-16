# SPDX-License-Identifier: MPL-2.0
"""extract_entities: the known technical terms are a generic list, extended
from ERI_TECH_TERMS (no personal names in the code). Invented values."""
from brain_api import models


def test_generic_terms_are_entities():
    got = models.extract_entities("backup of nextcloud and docker tonight")
    assert {"nextcloud", "docker"} <= set(got)


def test_extra_terms_come_from_configuration():
    pat = models._tech_terms_pattern("Acme Bank, Examplecorp")
    assert pat.findall("paid with acmebank, then Acme  Bank, synced examplecorp") == ["acmebank", "Acme  Bank",
                                                                                     "examplecorp"]
    assert models._tech_terms_pattern("").pattern == models._tech_terms_pattern(" , ").pattern


def test_extra_terms_are_literal():
    pat = models._tech_terms_pattern("a.b(c")
    assert pat.findall("x a.b(c y") == ["a.b(c"]
    assert pat.findall("axb(c") == []
