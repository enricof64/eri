# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: TestHeartbeat TestSyncWindow TestStaleInWindow TestMarkdownMirror"""
from __future__ import annotations

import importlib.util
import json
import os
import unittest

from test_support import ING, _IngestCase, load_ingest

# ── 2. The heartbeat and the cycle bookkeeping ──────────────────────────────

class TestHeartbeat(unittest.TestCase):
    """88bfea9: the heartbeat lived in /tmp, which vanishes whenever the
    container is recreated, while the state survives on a bind mount and
    postpones the next cycle by six hours. Together: up to 5h15m of guaranteed
    `unhealthy` after every redeploy."""

    def test_vive_accanto_allo_stato_non_in_tmp(self):
        mod = load_ingest(MARKDOWN_DIR="/data/markdown")
        self.assertEqual(mod.HEARTBEAT_FILE, "/data/markdown/.ingest-heartbeat")
        self.assertEqual(mod.STATE_FILE, "/data/markdown/.ingest-state.json")
        self.assertFalse(mod.HEARTBEAT_FILE.startswith("/tmp"))

    def test_segue_il_volume_configurato(self):
        mod = load_ingest(MARKDOWN_DIR="/mnt/altro")
        self.assertTrue(mod.HEARTBEAT_FILE.startswith("/mnt/altro"))


# ── 3. Incremental window and change detection ────────────────────────────

class TestSyncWindow(_IngestCase):

    def test_senza_watermark_la_prima_passata_e_completa(self):
        self.assertEqual(ING.rolling_sync_window("immich", 45), (45, True))

    def test_subito_dopo_una_completa_si_resta_sulla_finestra_mobile(self):
        ING.mark_full_scan("immich")
        self.assertEqual(ING.rolling_sync_window("immich", 45), (7, False))

    def test_dopo_la_scadenza_si_torna_completi(self):
        ING.save_state({"_sync": {"immich": {"full_scan_at": "2020-01-01T00:00:00"}}})
        self.assertEqual(ING.rolling_sync_window("immich", 45), (45, True))

    def test_la_finestra_mobile_non_allunga_mai_quella_richiesta(self):
        ING.mark_full_scan("calendar")
        self.assertEqual(ING.rolling_sync_window("calendar", 3), (3, False))

    def test_il_connettore_per_utente_eredita_il_watermark_della_sorgente(self):
        """The connectors went from `immich` to `immich:<user>`. Without
        inheritance, the first run after the upgrade looks like an absolute
        first run and does an unscheduled full scan, which prunes everything
        beyond the rolling window."""
        ING.mark_full_scan("immich")
        self.assertEqual(ING.rolling_sync_window("immich:bob", 45), (7, False))

    def test_watermark_illeggibile_non_fa_saltare_il_ciclo(self):
        for junk in ("ieri", "", None, 12345):
            with self.subTest(junk=junk):
                ING.save_state({"_sync": {"s": {"full_scan_at": junk}}})
                self.assertEqual(ING.rolling_sync_window("s", 45), (45, True))

    def test_watermark_con_fuso_orario_non_esplode(self):
        """Old state files may carry an explicit offset: comparing an aware
        datetime with a naive one raises TypeError."""
        ING.save_state({"_sync": {"s": {"full_scan_at": "2020-01-01T00:00:00+02:00"}}})
        self.assertEqual(ING.rolling_sync_window("s", 30), (30, True))

    def test_lo_stato_si_salva_atomicamente(self):
        ING.save_state({"a": 1})
        self.assertEqual(ING.load_state(), {"a": 1})
        self.assertFalse(os.path.exists(ING.STATE_FILE + ".tmp"))

    def test_stato_illeggibile_equivale_a_stato_vuoto(self):
        with open(ING.STATE_FILE, "w") as fh:
            fh.write("{ non json")
        self.assertEqual(ING.load_state(), {})


class TestStaleInWindow(unittest.TestCase):
    """`stale_in_window` decides what to delete. A bug here does not produce an
    error: it produces documents that disappear."""

    KNOWN = {"immich-2026-01-05": {}, "immich-2026-08-01": {},
             "immich-2026-08-10": {}, "altro-2026-08-10": {}}

    def test_passata_completa_pota_tutto_il_non_visto(self):
        stale = ING.stale_in_window(self.KNOWN, {"immich-2026-08-10"},
                                    "immich-", "2026-08-01", full=True)
        self.assertEqual(stale, {"immich-2026-01-05", "immich-2026-08-01",
                                 "altro-2026-08-10"})

    def test_passata_incrementale_non_tocca_cio_che_non_ha_guardato(self):
        """The incremental pass only sees the window: outside it, «not seen»
        means «not asked for», not «deleted at the source»."""
        stale = ING.stale_in_window(self.KNOWN, set(), "immich-", "2026-08-01", full=False)
        self.assertEqual(stale, {"immich-2026-08-01", "immich-2026-08-10"})
        self.assertNotIn("immich-2026-01-05", stale)

    def test_il_prefisso_protegge_le_altre_sorgenti(self):
        stale = ING.stale_in_window(self.KNOWN, set(), "immich-", "2020-01-01", full=False)
        self.assertNotIn("altro-2026-08-10", stale)

    def test_quello_che_e_vivo_non_e_mai_obsoleto(self):
        self.assertEqual(ING.stale_in_window(self.KNOWN, set(self.KNOWN),
                                             "immich-", "2020-01-01", full=True), set())


# ── 4. The Markdown mirror ────────────────────────────────────────────────

class TestMarkdownMirror(_IngestCase):

    LONG = "Contratto di locazione firmato il 12 marzo 2026, canone 900 euro."

    def test_l_identita_del_file_e_il_doc_id_non_il_titolo(self):
        """A changing title must not change the file name: otherwise the mirror
        looks missing and triggers pointless RAG rewrites."""
        a = ING.md_path("nextcloud", "Fattura marzo", "/files/alice/x.pdf")
        b = ING.md_path("nextcloud", "Fattura di marzo (rev. 2)", "/files/alice/x.pdf")
        self.assertEqual(a, b)
        self.assertNotEqual(a, ING.md_path("nextcloud", "Fattura marzo", "/files/alice/y.pdf"))

    def test_ogni_utente_ha_il_proprio_sottoalbero(self):
        self.assertEqual(os.path.dirname(ING.md_path("nextcloud", "t", "d", "alice")),
                         os.path.join(self.dir, "nextcloud"))
        self.assertEqual(os.path.dirname(ING.md_path("nextcloud", "t", "d", "bob")),
                         os.path.join(self.dir, "bob", "nextcloud"))
        self.assertEqual(ING.md_path("nextcloud", "t", "d"),
                         ING.md_path("nextcloud", "t", "d", "alice"))

    def test_frontmatter_completo_e_corpo_intatto(self):
        ING.write_markdown(self.LONG, "nextcloud", "affitto.pdf",
                           "/files/alice/affitto.pdf", "hash123", "pdf", user="bob")
        path = ING.md_find_path("nextcloud", "/files/alice/affitto.pdf", "bob")
        self.assertTrue(path)
        with open(path, encoding="utf-8") as fh:
            content = fh.read()
        _, header, body = content.split("---\n", 2)
        fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
        self.assertEqual(json.loads(fields["title"]), "affitto.pdf")
        self.assertEqual(json.loads(fields["doc_id"]), "/files/alice/affitto.pdf")
        self.assertEqual(fields["source"], "nextcloud")
        self.assertEqual(fields["file_type"], "pdf")
        self.assertEqual(fields["user"], "bob")
        self.assertEqual(fields["content_hash"], "hash123")
        self.assertEqual(body.strip(), self.LONG)

    def test_un_titolo_ostile_non_rompe_il_frontmatter(self):
        """The title comes from a remote file name: colons, quotes and newlines
        really do end up in it, and a broken frontmatter makes the mirror
        unreadable for anyone opening it with a YAML parser."""
        hostile = 'Fattura: "Zeplug"\nriga 2 — 100%'
        ING.write_markdown(self.LONG, "nextcloud", hostile, "doc-ostile", "h", "pdf")
        with open(ING.md_find_path("nextcloud", "doc-ostile"), encoding="utf-8") as fh:
            content = fh.read()
        _, header, body = content.split("---\n", 2)
        lines = header.strip().splitlines()
        self.assertEqual(len(lines), 7, "un a capo è passato dentro il frontmatter")
        self.assertTrue(lines[0].startswith("title: "))
        self.assertEqual(json.loads(lines[0][len("title: "):]), hostile)
        self.assertEqual(body.strip(), self.LONG)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML non installato")
    def test_il_frontmatter_e_yaml_vero(self):
        import yaml
        hostile = 'Fattura: "Zeplug"\nriga 2'
        ING.write_markdown(self.LONG, "nextcloud", hostile, "doc-yaml", "h", "pdf",
                           user="bob")
        with open(ING.md_find_path("nextcloud", "doc-yaml", "bob"), encoding="utf-8") as fh:
            header = fh.read().split("---\n", 2)[1]
        parsed = yaml.safe_load(header)
        self.assertEqual(parsed["title"], hostile)
        self.assertEqual(parsed["doc_id"], "doc-yaml")
        self.assertEqual(parsed["user"], "bob")

    def test_un_testo_troppo_corto_non_diventa_un_file(self):
        ING.write_markdown("troppo corto", "nextcloud", "t", "d-corto", "h")
        self.assertEqual(ING.md_find_path("nextcloud", "d-corto"), "")
        self.assertFalse(ING.md_exists("nextcloud", "t", "d-corto"))

    def test_il_vecchio_nome_basato_sul_titolo_viene_migrato(self):
        legacy_dir = os.path.join(self.dir, "nextcloud")
        os.makedirs(legacy_dir, exist_ok=True)
        legacy = os.path.join(legacy_dir, f"Vecchio titolo--{ING._md5('doc-mig')[:8]}.md")
        with open(legacy, "w") as fh:
            fh.write("vecchio")
        self.assertEqual(ING.md_find_path("nextcloud", "doc-mig"), legacy)
        ING.write_markdown(self.LONG, "nextcloud", "Nuovo titolo", "doc-mig", "h")
        self.assertFalse(os.path.exists(legacy))
        self.assertTrue(ING.md_find_path("nextcloud", "doc-mig").endswith(
            f"{ING._md5('doc-mig')[:16]}.md"))

    def test_delete_markdown_copre_entrambi_i_formati_e_entrambi_gli_alberi(self):
        ING.write_markdown(self.LONG, "nextcloud", "a", "doc-a", "h", user="alice")
        ING.write_markdown(self.LONG, "nextcloud", "b", "doc-b", "h", user="bob")
        legacy = os.path.join(self.dir, "bob", "nextcloud",
                              f"vecchio--{ING._md5('doc-c')[:8]}.md")
        with open(legacy, "w") as fh:
            fh.write("x")
        superstite = ING.md_find_path("nextcloud", "doc-b", "bob")
        for doc_id in ("doc-a", "doc-c"):
            ING.delete_markdown("nextcloud", doc_id)
        self.assertEqual(ING.md_find_path("nextcloud", "doc-a"), "")
        self.assertFalse(os.path.exists(legacy))
        self.assertTrue(os.path.exists(superstite),
                        "cancellato lo specchio di un documento che non c'entrava")


if __name__ == "__main__":
    unittest.main(verbosity=2)
