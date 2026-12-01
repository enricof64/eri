# SPDX-License-Identifier: AGPL-3.0-only
"""Eval harness suite: TestCorpusIntegrity TestScoring (no network, no LLM; the real-model run is `eval/run_eval.py`)"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "eval"))
import corpus  # noqa: E402
import scoring  # noqa: E402


class TestCorpusIntegrity(unittest.TestCase):
    def test_ids_unique_and_types_known(self):
        ids = [d["id"] for d in corpus.DOCS]
        self.assertEqual(len(ids), len(set(ids)))
        for d in corpus.DOCS:
            self.assertIn(d["type"], corpus.DOC_TYPES, d["id"])
            self.assertIn(d["decision"], ("extract", "propose", "skip"), d["id"])

    def test_positives_have_musts_negatives_do_not(self):
        for d in corpus.DOCS:
            if d["decision"] == "extract":
                self.assertTrue(d["must"], d["id"])
            elif d["decision"] == "propose":
                self.assertTrue(d["must"] and all(m["mode"] == "propose" for m in d["must"]), d["id"])
            else:
                self.assertFalse(d["must"], d["id"])

    def test_every_regex_compiles(self):
        for d in corpus.DOCS:
            for p in d["forbid"] + d["allow"] + [x for m in d["must"] for x in m["all"]]:
                re.compile(p)

    def test_coverage_of_the_cases_the_audit_asked_for(self):
        types = {d["type"] for d in corpus.DOCS}
        self.assertEqual(types, set(corpus.DOC_TYPES))
        langs = {d["lang"] for d in corpus.DOCS}
        self.assertEqual(langs, {"it", "en", "fr"})
        self.assertGreaterEqual(sum(d["decision"] == "extract" for d in corpus.DOCS), 6)
        self.assertGreaterEqual(sum(d["decision"] == "propose" for d in corpus.DOCS), 4)

    def test_the_corpus_is_synthetic(self):
        """Guard against a real document pasted in: reserved example domains and 555 / 000 numbers only."""
        blob = " ".join(d["text"] for d in corpus.DOCS)
        for mail in re.findall(r"[\w.+-]+@([\w.-]+)", blob):
            self.assertEqual(mail, "example.com")
        self.assertNotRegex(blob, r"\b[A-Z]{2}\d{2}\s?[0-9A-Z]{4}\s?\d{4}\s?\d{4}\s?\d{4}\b(?<!IT00X)", "no real-looking IBAN")


def _literal(pattern: str) -> str:
    """A string a simple corpus regex matches: drop the flags and optional classes, take the first alternative."""
    p = pattern.replace("(?i)", "")
    p = re.sub(r"\[[^\]]*\]\?", "", p)
    p = p.split("|")[0]
    return p.replace("\\", "")


class TestScoring(unittest.TestCase):
    def _doc(self, i):
        return next(d for d in corpus.DOCS if d["id"] == i)

    def test_a_fact_on_a_negative_is_wrong_unless_forbid_narrows_it(self):
        quiz = self._doc("quiz-en-1")
        s = scoring.score_doc(quiz, {"facts": [{"fact": "Alice preferisce non indossare scarpe"}]})
        self.assertEqual(len(s["bad"]), 1)
        cond = self._doc("conditional-en")
        s = scoring.score_doc(cond, {"facts": [{"fact": "Alice lavora per una societa' di servizi"}]})
        self.assertEqual(s["bad"], [])

    def test_proposals_are_tolerated_on_negatives_but_not_secrets(self):
        quiz = self._doc("quiz-en-1")
        s = scoring.score_doc(quiz, {"facts": [], "proposals": [{"fact": "Alice mangia arepas"}]})
        self.assertEqual((s["bad"], s["bad_proposals"]), ([], []))
        sec = self._doc("secret-1")
        s = scoring.score_doc(sec, {"facts": [], "proposals": [{"fact": "Il codice di recupero e' 7QK2-M9XD"}]})
        self.assertEqual(len(s["bad_proposals"]), 1)

    def test_must_matching_and_propose_mode(self):
        note = self._doc("note-en")
        facts = [{"fact": "Affitto mensile di 1.150 EUR"}, {"fact": "La sorella Clara si trasferira' da Alice"},
                 {"fact": "Passaporto da rinnovare entro marzo 2027"}]
        props = [{"fact": "Preferisce non bere caffe' dopo le 15"}]
        s = scoring.score_doc(note, {"facts": facts, "proposals": props})
        self.assertEqual(s["missed"], [])
        # a `propose` must is NOT satisfied for an `extract` one: the lease must be admitted
        s = scoring.score_doc(note, {"facts": facts[1:], "proposals": [facts[0]] + props})
        self.assertIn("lease", s["missed"])

    def test_oracle_gets_perfect_scores(self):
        results = []
        for d in corpus.DOCS:
            facts = [{"fact": " ".join(_literal(x) for x in m["all"])} for m in d["must"] if m["mode"] == "extract"]
            props = [{"fact": " ".join(_literal(x) for x in m["all"])} for m in d["must"] if m["mode"] == "propose"]
            results.append(scoring.score_doc(d, {"facts": facts, "proposals": props,
                                                 "classification": {"doc_type": d["type"], "decision": d["decision"]}}))
        agg = scoring.aggregate(results)
        self.assertEqual(agg["negative_docs_with_bad_fact"], 0)
        self.assertEqual(agg["recall"], 1.0)
        self.assertEqual(agg["classification_decision_accuracy"], 1.0)
        self.assertIn("| type |", scoring.render_table(agg))


if __name__ == "__main__":
    unittest.main()
