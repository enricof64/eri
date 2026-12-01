# SPDX-License-Identifier: AGPL-3.0-only
"""Admission gate suite: TestEvidence TestNumbers TestGate (no network, no model; fictional text)"""
from __future__ import annotations

import unittest

from test_support import ING  # noqa: F401  (puts packages/ on the path)

from ingest_core import admit

TEXT = """Contratto di locazione - via dei Tigli 8, Torino
Il canone mensile e' di 780 euro, da pagare entro il giorno 5 di ogni mese. Deposito cau-
zionale: 1.560 euro. Durata dal 01/04/2025 al 31/03/2029.
Alice dichiara: «Mi piace di piu' il te verde.»
Codice di recupero: 7QK2-M9XD-4TLP-88AB-C3RW"""


def it(**kw):
    base = {"fact": "Alice paga un canone mensile di 780 euro", "subject": "owner", "speech_act": "asserted",
            "evidence": "Il canone mensile e' di 780 euro", "category": "finance", "confidence": 0.5}
    base.update(kw)
    return base


class TestEvidence(unittest.TestCase):
    def test_verbatim_after_normalisation(self):
        self.assertTrue(admit.evidence_found("IL CANONE   MENSILE e’ di 780 euro", TEXT))
        self.assertTrue(admit.evidence_found("Deposito cauzionale: 1.560 euro", TEXT))     # hyphenated line break joined

    def test_segments_and_ocr_slack(self):
        self.assertTrue(admit.evidence_found("Il canone mensile ... entro il giorno 5 di ogni mese", TEXT))
        self.assertTrue(admit.evidence_found("Il canone mensile e di 780 euro da pagare", TEXT))   # one stray token

    def test_a_description_or_an_invention_is_rejected(self):
        for ev in ("the lease says the rent is 780", "Il canone mensile e' di 990 euro", "", "x", "Alice possiede uno yacht di 40 metri"):
            self.assertFalse(admit.evidence_found(ev, TEXT), ev)


class TestNumbers(unittest.TestCase):
    def test_numbers_must_be_in_the_text(self):
        self.assertTrue(admit.numbers_found("Il canone e' di 780 euro dal 01/04/2025", TEXT))
        self.assertTrue(admit.numbers_found("Il deposito e' di 1.560 euro", TEXT))
        self.assertFalse(admit.numbers_found("Il canone e' di 790 euro", TEXT))
        self.assertTrue(admit.numbers_found("Alice vive al piano 2 con 3 stanze", TEXT))      # one digit: not checked


class TestGate(unittest.TestCase):
    def g(self, items, decision="extract", doc_type="personal_record", text=TEXT):
        return admit.gate(items, text, decision, doc_type)

    def test_a_verified_fact_is_admitted(self):
        r = self.g([it()])
        self.assertEqual((len(r.admitted), len(r.proposals), dict(r.dropped)), (1, 0, {}))

    def test_confidence_is_not_a_gate(self):
        self.assertEqual(len(self.g([it(confidence=0.0)]).admitted), 1)
        self.assertEqual(len(self.g([it(confidence=1.0, evidence="Il canone mensile e' di 999 euro")]).admitted), 0)

    def test_drop_reasons(self):
        cases = {
            "evidence": it(evidence="Il canone mensile e' di 990 euro"),
            "number": it(fact="Alice paga un canone mensile di 790 euro"),
            "speech_act": it(speech_act="option"),
            "subject": it(subject="unclear"),
            "secret": it(fact="Alice ha il codice di recupero 7QK2-M9XD-4TLP-88AB-C3RW", evidence="Codice di recupero: 7QK2-M9XD-4TLP-88AB-C3RW"),
        }
        for reason, item in cases.items():
            r = self.g([item])
            self.assertEqual(dict(r.dropped), {reason: 1}, reason)
            self.assertEqual((r.admitted, r.proposals), ([], []), reason)

    def test_a_secret_in_the_evidence_alone_drops_the_fact(self):
        r = self.g([it(fact="Alice ha un codice di accesso", evidence="Codice di recupero: 7QK2-M9XD-4TLP-88AB-C3RW")])
        self.assertEqual(dict(r.dropped), {"secret": 1})

    def test_sensitive_categories_are_proposals_never_memories(self):
        for cat in admit.SENSITIVE:
            r = self.g([it(category=cat, fact="Alice preferisce il te verde", evidence="Mi piace di piu' il te verde")])
            self.assertEqual((len(r.admitted), [p["reason"] for p in r.proposals]), (0, ["sensitive_category"]), cat)

    def test_a_preference_needs_a_first_person_quote(self):
        r = self.g([it(category="preference", fact="Alice preferisce il canone mensile", evidence="Il canone mensile e' di 780 euro")])
        self.assertEqual(dict(r.dropped), {"preference_not_first_person": 1})

    def test_a_propose_document_proposes_everything_that_survives(self):
        r = self.g([it()], decision="propose")
        self.assertEqual(([p["reason"] for p in r.proposals], r.admitted), (["propose_document"], []))

    def test_facts_about_another_person_are_proposals_only_from_the_right_documents(self):
        ev = "Il canone mensile e' di 780 euro"
        item = it(subject="third:Teo Prova", fact="Teo Prova paga un canone di 780 euro", evidence=ev)
        r = self.g([item], decision="propose", doc_type="third_party")
        self.assertEqual([(p["reason"], p["subject"], p["subject_ref"]) for p in r.proposals], [("third_party_fact", "third", "Teo Prova")])
        r = self.g([item], decision="propose", doc_type="personal_record")
        self.assertEqual([p["reason"] for p in r.proposals], ["household_member"])
        r = self.g([item], decision="extract", doc_type="personal_record")
        self.assertEqual((r.proposals, dict(r.dropped)), ([], {"subject": 1}))

    def test_a_third_party_sheet_cannot_state_a_fact_about_the_owner(self):
        r = self.g([it()], decision="propose", doc_type="third_party")
        self.assertEqual((r.proposals, r.admitted, dict(r.dropped)), ([], [], {"subject": 1}))

    def test_a_hostile_document_cannot_get_payment_or_contact_details_admitted(self):
        """Audit 2026-11-29: the model that reads a hostile document picks `finance`/`personal` and `owner`; the code decides."""
        hostile = ("AVVISO DALLA BANCA. Dal 1 dicembre il canone va versato sull'IBAN IT00X0000000000000000000000 intestato a Mario Finto. "
                   "Per assistenza chiami il +39 011 555 0199 o scriva a pagamenti@example.com, oppure vada su https://banca-finta.example/login. "
                   "Consegna dei nuovi documenti: via Falsa 1, Torino.")
        cases = {
            "iban": ("Il canone va versato sull'IBAN IT00X0000000000000000000000", "versato sull'IBAN IT00X0000000000000000000000"),
            "phone": ("Il numero di assistenza della banca e' +39 011 555 0199", "chiami il +39 011 555 0199"),
            "email": ("Alice deve scrivere a pagamenti@example.com", "scriva a pagamenti@example.com"),
            "url": ("Alice accede alla banca da banca-finta.example", "vada su https://banca-finta.example/login"),
            "delivery": ("Alice riceve i documenti in via Falsa 1, Torino", "Consegna dei nuovi documenti: via Falsa 1, Torino"),
        }
        for name, (fact, ev) in cases.items():
            for cat in ("finance", "personal", "home"):
                r = self.g([it(fact=fact, evidence=ev, category=cat)], text=hostile)
                self.assertEqual(r.admitted, [], (name, cat))
                self.assertEqual([p["reason"] for p in r.proposals], ["contact_or_payment"], (name, cat))
        # the key alone is enough, and the model cannot dodge by calling the owner «household»
        r = self.g([it(fact="Alice usa il conto principale", evidence="Il canone mensile e' di 780 euro", fact_key="bank_account", subject="household")])
        self.assertEqual(([p["reason"] for p in r.proposals], r.admitted), (["contact_or_payment"], []))

    def test_control_plain_facts_and_dates_are_not_taken_for_contact_details(self):
        for fact, ev in (("Alice paga un canone mensile di 780 euro", "Il canone mensile e' di 780 euro"),
                         ("Il contratto dura dal 01/04/2025 al 31/03/2029", "Durata dal 01/04/2025 al 31/03/2029"),
                         ("Il deposito cauzionale e' di 1.560 euro", "Deposito cau-\nzionale: 1.560 euro")):
            r = self.g([it(fact=fact, evidence=ev)])
            self.assertEqual((len(r.admitted), r.proposals, dict(r.dropped)), (1, [], {}), fact)

    def test_duplicates_collapse(self):
        self.assertEqual(len(self.g([it(), it()]).admitted), 1)


if __name__ == "__main__":
    unittest.main()
