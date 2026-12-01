# SPDX-License-Identifier: AGPL-3.0-only
"""Classifier suite: TestSecrets TestHeuristics TestDecide TestClassifyDocument TestDistillWiring (no network, no model)"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "eval"))
import corpus  # noqa: E402

from test_support import ING  # noqa: E402,F401  (puts packages/ on the path, loads config offline)

from ingest_core import classify, distill, secrets  # noqa: E402


def _sig(d):
    return classify.signals(d["text"], d["title"], classify.path_of(d["source"], d["path"]) or d["path"], d["source"], ("alice",))


class TestSecrets(unittest.TestCase):
    def test_classes_without_values(self):
        self.assertIn("password", secrets.find_secrets("Router admin password: sample-router-pass-2024"))
        self.assertIn("recovery_code", secrets.find_secrets("code: 7QK2-M9XD-4TLP-88AB-C3RW"))
        self.assertIn("pin", secrets.find_secrets("Code PIN de la carte : 0000"))
        self.assertIn("product_key", secrets.find_secrets("TESTX-AAAAA-BBBBB-CCCCC-DDDDD"))
        self.assertIn("card_number", secrets.find_secrets("carte 4111 1111 1111 1111 exp 12/29"))
        self.assertIn("private_key", secrets.find_secrets("-----BEGIN RSA PRIVATE KEY-----"))
        self.assertIn("token", secrets.find_secrets("ghp_" + "a" * 30))

    def test_ordinary_text_is_clean(self):
        for t in ("Canone mensile 780 euro entro il giorno 5", "la password e' stata cambiata", "Matricola 123456789012",
                  "Numero pratica AX-000-TEST del 2026"):
            self.assertEqual(secrets.find_secrets(t), [], t)

    def test_the_positive_corpus_has_no_secret(self):
        for d in corpus.DOCS:
            if d["decision"] == "extract":
                self.assertEqual(secrets.find_secrets(d["text"]), [], d["id"])


class TestHeuristics(unittest.TestCase):
    def test_a_certain_verdict_is_never_wrong_on_the_corpus(self):
        certain = 0
        for d in corpus.DOCS:
            typ, level, _ = classify.heuristics(_sig(d))
            if level == "certain":
                certain += 1
                self.assertEqual(typ, d["type"], d["id"])
        self.assertGreaterEqual(certain, 10)

    def test_no_positive_is_ever_called_certain_negative(self):
        for d in corpus.DOCS:
            if d["decision"] == "extract":
                typ, level, _ = classify.heuristics(_sig(d))
                self.assertFalse(level == "certain" and typ not in ("personal_record", "personal_note"), d["id"])

    def test_a_phone_photo_alone_is_not_a_ui_capture(self):
        sig = classify.signals("Retribuzione lorda 2.850 EUR\nNetto 2.046 EUR", "IMG_2041.jpg", "Alice/Photos/IMG_2041.jpg", "nextcloud", ("alice",))
        self.assertNotEqual(classify.heuristics(sig)[0], "ui_capture")

    def test_screens_folder_is_decisive(self):
        sig = classify.signals("Home Search Inbox Me", "a.png", "Alice/Design/App-screens/a.png", "nextcloud", ("alice",))
        self.assertEqual(classify.heuristics(sig)[:2], ("ui_capture", "certain"))

    def test_unmarked_quiz_options_are_seen(self):
        text = "Your trip?\nSailing in Greece\nA cabin in Lapland\nCycling in Vietnam\nYour dish?\nGnocchi\nEmpanadas\nGreen curry\n"
        self.assertEqual(classify.heuristics(classify.signals(text, "m.docx", "", "nextcloud", ("alice",)))[0], "interview_survey")


class TestDecide(unittest.TestCase):
    def test_table(self):
        d = classify.decide
        self.assertEqual(d("personal_record", "owner", "declarative", 0.9), "extract")
        self.assertEqual(d("personal_note", "household", "declarative", 0.9), "extract")
        self.assertEqual(d("personal_record", "third", "declarative", 0.9), "skip")
        self.assertEqual(d("personal_note", "owner", "exemplary", 0.9), "skip")
        for t in ("third_party", "interview_survey", "reference", "template_example", "ui_capture", "credentials"):
            self.assertEqual(d(t, "owner", "declarative", 0.99), "skip", t)

    def test_doubts_become_proposals(self):
        d = classify.decide
        self.assertEqual(d("personal_record", "owner", "declarative", 0.69), "propose")
        self.assertEqual(d("unknown", "none", "declarative", 0.95), "propose")
        self.assertEqual(d("personal_record", "mixed", "declarative", 0.95), "propose")
        self.assertEqual(d("not-a-type", "owner", "declarative", 0.95), "propose")


class TestClassifyDocument(unittest.TestCase):
    def _run(self, doc, answer):
        calls = []

        async def llm(prompt):
            calls.append(prompt)
            return answer

        v = asyncio.run(classify.classify_document(doc["text"], doc["title"], doc["path"], doc["source"], ("alice",), llm))
        return v, calls

    def test_certain_heuristic_makes_no_model_call(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "secret-1")
        v, calls = self._run(doc, "{}")
        self.assertEqual((v["doc_type"], v["decision"], v["source"]), ("credentials", "skip", "heuristic"))
        self.assertEqual(calls, [])

    def test_ambiguous_calls_the_model_once_with_head_and_stats(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        ans = json.dumps({"doc_type": "personal_note", "subject": "owner", "author": "owner", "mode": "declarative",
                          "confidence": 0.9, "reason": "first person memo"})
        v, calls = self._run(doc, "```json\n" + ans + "\n```")
        self.assertEqual((v["decision"], v["source"]), ("extract", "llm"))
        self.assertEqual(len(calls), 1)
        self.assertIn("Statistics:", calls[0])
        self.assertNotIn("signals", json.dumps({k: v[k] for k in ("doc_type", "decision")}))

    def test_long_documents_are_cut_to_head_and_tail(self):
        head, note = classify._excerpt("A" * 5000 + "Z" * 5000)
        self.assertLess(len(head), 2600)
        self.assertTrue(head.startswith("A") and head.endswith("Z"))
        self.assertIn("tail", note)

    def test_garbage_verdict_is_asked_again_once_then_falls_back_to_a_proposal(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        v, calls = self._run(doc, json.dumps({"doc_type": "poem", "subject": "x", "confidence": "high"}))
        self.assertEqual((v["doc_type"], v["decision"], v["confidence"]), ("unknown", "propose", 0.0))
        self.assertTrue(v["reason"].startswith("invalid-verdict"))
        self.assertEqual(len(calls), 2)

    def test_missing_subject_on_a_non_personal_type_is_fine_and_on_a_personal_one_is_doubt(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        v, calls = self._run(doc, json.dumps({"doc_type": "reference", "mode": "declarative", "confidence": 0.95}))
        self.assertEqual((v["decision"], len(calls)), ("skip", 1))
        v, _ = self._run(doc, json.dumps({"doc_type": "personal_note", "mode": "declarative", "confidence": 0.95}))
        self.assertEqual(v["decision"], "propose")

    def test_a_list_of_alternatives_then_a_clean_answer_is_accepted(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        answers = iter([json.dumps({"doc_type": "personal_record | personal_note", "subject": "owner", "mode": "declarative",
                                    "confidence": 0.9}),
                        json.dumps({"doc_type": "personal_note", "subject": "owner", "author": "owner", "mode": "declarative",
                                    "confidence": 0.9, "reason": "memo"})])

        async def llm(prompt):
            return next(answers)

        v = asyncio.run(classify.classify_document(doc["text"], doc["title"], doc["path"], doc["source"], ("alice",), llm))
        self.assertEqual((v["doc_type"], v["decision"]), ("personal_note", "extract"))

    def test_no_json_raises_so_the_candidate_is_retried(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        with self.assertRaises(RuntimeError):
            self._run(doc, "I cannot say")

    def test_without_a_model_the_unknown_is_a_proposal(self):
        doc = next(d for d in corpus.DOCS if d["id"] == "note-en")
        v = asyncio.run(classify.classify_document(doc["text"], doc["title"], doc["path"], doc["source"], ("alice",), None))
        self.assertEqual(v["decision"], "propose")


class TestDistillWiring(unittest.TestCase):
    def test_classify_candidate_uses_the_nextcloud_path_and_owner_aliases(self):
        seen = {}

        async def fake(text, title, path, source, owners, llm):
            seen.update(path=path, owners=owners)
            return {"decision": "skip"}

        old = classify.classify_document
        classify.classify_document = fake
        try:
            asyncio.run(distill.classify_candidate({"title": "t.md", "doc_id": "Alex/Notes/a%20b.md", "source": "nextcloud",
                                                    "user_id": "enrico"}, "text"))
        finally:
            classify.classify_document = old
        self.assertEqual(seen["path"], "Alex/Notes/a b.md")
        self.assertEqual(seen["owners"][0], "enrico")

    def test_paperless_has_no_path(self):
        self.assertEqual(classify.path_of("paperless", "12345"), "")


if __name__ == "__main__":
    unittest.main()
