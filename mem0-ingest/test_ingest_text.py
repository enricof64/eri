# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: TestScrub TestParseFacts TestDateNormalisation TestFactClassPrompt TestFileTypeDispatch"""
from __future__ import annotations

import re
import unittest

from test_support import ING, _has_nul

# ── 1. NUL bytes, and the other half of the incident ───────────────────────────

class TestScrub(unittest.TestCase):
    """1f8e279: ten PDFs with NUL in the extracted text made the INSERT into
    `ingest_jobs` fail BEFORE the job row existed — endless retry, no counter
    to see it, Healthchecks green."""

    def test_toglie_i_caratteri_che_jsonb_rifiuta(self):
        self.assertEqual(ING.scrub_text("fatt\x00ura"), "fattura")
        self.assertEqual(ING.scrub_text("a\ud800b"), "ab")
        self.assertEqual(ING.scrub_text("a\x01\x07\x1f\x7fb"), "ab")

    def test_non_impoverisce_il_corpus(self):
        """The temptation was to force everything to ASCII. Accents, ideograms,
        symbols and emoji are legitimate text and jsonb can represent them."""
        for keep in ("perché", "日本語", "∑ π", "🙂", "a\tb", "a\nb", "a\rb"):
            self.assertEqual(ING.scrub_text(keep), keep)

    def test_il_salto_pagina_diventa_a_capo_non_sparisce(self):
        """Deleting \\x0c would glue the end of one page to the start of the
        next, creating sentences that are not in the document."""
        self.assertEqual(ING.scrub_text("fine\x0cinizio"), "fine\ninizio")
        self.assertEqual(ING.scrub_text("a\x0bb"), "a\nb")

    def test_scrub_json_scende_in_profondita(self):
        dirty = {"ti\x00tolo": ["a\x00", {"k": "v\x00"}], "n": 3, "ok": None}
        clean = ING.scrub_json(dirty)
        self.assertFalse(_has_nul(clean))
        self.assertEqual(clean, {"titolo": ["a", {"k": "v"}], "n": 3, "ok": None})

    def test_valori_non_stringa_passano_intatti(self):
        for value in (None, 3, 3.5, True):
            self.assertIs(ING.scrub_text(value), value)


class TestParseFacts(unittest.TestCase):
    """The weekly distillation parser. A rigid parser on LLM output is data loss
    disguised as correctness: on 2026-07-28, after the prompt grew with the
    fact_key list, the model stopped emitting square brackets and perfectly
    valid facts were silently discarded — no error, zero memories."""

    UNO = '{"fact": "Affitto 900 euro", "fact_key": "rent_monthly"}'
    DUE = '{"fact": "Datore di lavoro IBM", "fact_key": "employer"}'

    def test_array_vero_anche_dentro_un_recinto_di_codice(self):
        out = f'```json\n[{self.UNO}, {self.DUE}]\n```'
        self.assertEqual([f["fact_key"] for f in ING._parse_facts(out)],
                         ["rent_monthly", "employer"])

    def test_oggetti_separati_da_virgola_senza_parentesi(self):
        """The real regression: valid output that the old parser threw away."""
        self.assertEqual(len(ING._parse_facts(f"{self.UNO},\n{self.DUE}")), 2)

    def test_oggetti_annegati_nella_prosa(self):
        out = f"Ecco i fatti che ho trovato:\n{self.UNO}\n{self.DUE}\nSpero sia utile."
        self.assertEqual(len(ING._parse_facts(out)), 2)

    def test_una_risposta_troncata_salva_i_fatti_completi(self):
        """The model ran out of tokens mid-object: discarding the completed ones
        too would turn a partial answer into no answer."""
        self.assertEqual(len(ING._parse_facts(f'{self.UNO},\n{{"fact": "a met')), 1)

    def test_nessun_fatto_e_una_risposta_legittima(self):
        """A technical document yields no memories: `[]` is not a failure and
        must not make the candidate be retried."""
        self.assertEqual(ING._parse_facts("[]"), [])
        self.assertEqual(ING._parse_facts("```json\n[]\n```"), [])

    def test_una_risposta_incomprensibile_solleva(self):
        """Loud on purpose: silence and an empty list are indistinguishable,
        and that is how distillation can stop working without anyone
        noticing."""
        for out in ("Non ho trovato nulla di rilevante.", "", "Nessun fatto [rilevante]"):
            with self.subTest(out=out):
                with self.assertRaises(RuntimeError):
                    ING._parse_facts(out)


class TestFileTypeDispatch(unittest.TestCase):

    def test_le_estensioni_doppie_valgono_come_una(self):
        self.assertEqual(ING._file_ext("backup.tar.gz"), ".tar.gz")
        self.assertEqual(ING._file_ext("backup.TGZ"), ".tgz")
        self.assertEqual(ING._file_ext("Fattura.PDF"), ".pdf")
        self.assertEqual(ING._file_ext("LEGGIMI"), "")

    def test_supportato_e_media(self):
        for name in ("nota.md", "atto.PDF", "foto.jpeg", "clip.mp4"):
            self.assertTrue(ING._is_supported(name), name)
        for name in ("programma.exe", "libreria.so", "senza-estensione"):
            self.assertFalse(ING._is_supported(name), name)

    def test_gli_archivi_non_sono_documenti(self):
        """3e2ddfc removed archives from SUPPORTED_EXTS, the test was left behind.

        This is not a cosmetic detail: the red test kept `Publish images` on
        `skipped` for three builds in a row, so from that commit on the images
        in production were no longer updated — silently, because nobody looks
        at a test failing over something that seems marginal.

        The reason for the rule lives in SUPPORTED_EXTS, measured: an archive
        used to be opened and indexed file by file (VSCode-darwin-universal.zip
        = 54,922 chunks), diluting searches with licenses and sources.
        `_file_ext` still recognises .tar.gz as a single extension because it
        is needed elsewhere: it is `_is_supported` that rejects it, and that
        is what must be tested here.
        """
        for name in ("archivio.tar.gz", "backup.TGZ", "roba.zip", "dump.tar"):
            self.assertFalse(ING._is_supported(name), name)
        self.assertEqual(ING._file_ext("archivio.tar.gz"), ".tar.gz")
        self.assertTrue(ING._is_media("memo.m4a"))
        self.assertTrue(ING._is_media("clip.MOV"))
        self.assertFalse(ING._is_media("atto.pdf"))


class TestDateNormalisation(unittest.TestCase):
    """This is where `valid_from` comes from: a wrong date makes the wrong fact
    win in supersession (see brain_core/facts)."""

    def test_siyuan(self):
        self.assertEqual(ING._siyuan_date("20260728120000"), "2026-07-28")
        self.assertEqual(ING._siyuan_date("20260231"), "")     # 31 February
        self.assertEqual(ING._siyuan_date("2026"), "")
        self.assertEqual(ING._siyuan_date(None), "")

    def test_webdav_rfc1123(self):
        self.assertEqual(ING._http_date_to_iso("Mon, 26 Jul 2026 20:12:16 GMT"), "2026-07-26")
        self.assertEqual(ING._http_date_to_iso("ieri"), "")
        self.assertEqual(ING._http_date_to_iso(""), "")

    def test_doc_date_accetta_solo_una_data_reale(self):
        self.assertEqual(ING._doc_date("2026-07-26T10:00:00Z"), "2026-07-26")
        self.assertEqual(ING._doc_date("2026-13-01"), "")
        self.assertEqual(ING._doc_date("26/07/2026"), "")
        self.assertEqual(ING._doc_date(None), "")

    def test_iso_day_isola_la_sola_data_da_un_date_time(self):
        """Same convention as the server (SPEC §119, `normalize_doc_date`):
        the written part, no timezone conversion."""
        self.assertEqual(ING._iso_day("2026-01-31T23:30:00+01:00"), "2026-01-31")
        self.assertEqual(ING._iso_day("2026-07-26"), "2026-07-26")

    def test_iso_day_non_manda_mai_quello_che_il_server_rifiuterebbe(self):
        """Never invent, never let through anything outside the 1900-2100 window
        that the server would reject with a 422 — better no date at all."""
        self.assertEqual(ING._iso_day(""), "")
        self.assertEqual(ING._iso_day(None), "")
        self.assertEqual(ING._iso_day("non e' una data"), "")
        self.assertEqual(ING._iso_day("26/07/2026"), "")
        self.assertEqual(ING._iso_day("1899-12-31"), "")
        self.assertEqual(ING._iso_day("2101-01-01"), "")
        self.assertEqual(ING._iso_day("1900-01-01"), "1900-01-01")
        self.assertEqual(ING._iso_day("2100-12-31"), "2100-12-31")


class TestFactClassPrompt(unittest.TestCase):
    """SPEC §287: the distillation prompt is GENERATED from the registry the server reads, so the vocabulary cannot drift
    from the rules, and no identifier ever stays in a key."""

    @staticmethod
    def _iban(bban="370400440532013000", cc="DE"):
        n = int("".join(str(int(ch, 36)) for ch in bban + cc + "00"))
        return f"{cc}{98 - n % 97:02d}{bban}"

    def _prompt(self, known="home_address, bank_account"):
        return ING.DISTILL_WEEKLY_PROMPT.format(
            user="Alice", source="paperless", title="t", known_keys=known, source_date="2026-01-01", text="body",
            key_policy_rules=ING.fact_classes.render_prompt_rules(), key_vocabulary=ING.fact_classes.render_prompt_vocabulary())

    def test_every_registry_class_is_in_the_prompt_and_every_key_shape_resolves(self):
        prompt = self._prompt()
        for c in ING.fact_classes.CLASSES:
            self.assertIn(c.name, prompt, c.name)
        for shape in set(re.findall(r"`([a-z_]+):<", prompt)):
            self.assertIsNotNone(ING.fact_classes.lookup(shape), shape)
        for p in ING.fact_classes.POLICIES:
            self.assertIn(p, prompt)

    def test_the_old_hardcoded_claim_is_gone(self):
        self.assertNotIn("IBAN are single-valued", ING.DISTILL_WEEKLY_PROMPT)
        self.assertNotIn("bank, contracted power, insurer", ING.DISTILL_WEEKLY_PROMPT)

    def test_known_keys_are_class_names_only(self):
        self.assertEqual(ING.fact_classes.class_names_only(["bank_account:h1234567890", "bank_account:habcdef0123", "payslip_net:2026-09"]),
                         ["bank_account", "payslip_net"])

    def test_the_key_never_carries_the_identifier(self):
        iban = self._iban()
        k = ING._distill_fact_key(f"bank_account:{iban}", f"Conto corrente {iban}", "2026-01-01", True)
        self.assertRegex(k, r"^bank_account:h[0-9a-f]{10}$")
        self.assertNotIn(iban.lower(), k)
        self.assertEqual(ING._distill_fact_key("bank_account", f"Conto corrente {iban}", "2026-01-01", True), k)   # bare key + proof in the text
        self.assertEqual(ING._distill_fact_key(f"bank_account:{iban}", "Conto presso Example Bank", "2026-01-01", True), "bank_account")

    def test_plain_keys_and_periods(self):
        self.assertEqual(ING._distill_fact_key("Home Address", "x", "", True), "home_address")
        self.assertEqual(ING._distill_fact_key("payslip_net:2026-09", "Netto 2000", "2026-09-28", True), "payslip_net:2026-09")
        self.assertEqual(ING._distill_fact_key("payslip_net:sept", "Netto 2000", "2026-09-28", True), "payslip_net")
        self.assertEqual(ING._distill_fact_key(None, "x", "", True), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
