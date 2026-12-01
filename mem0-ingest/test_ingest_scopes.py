# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: TestOwnerRouting"""
from __future__ import annotations

import unittest

from test_support import load_ingest

# ── 5. Owner routing ──────────────────────────────────────

class TestOwnerRouting(unittest.TestCase):
    """Getting this wrong does not lose documents: it puts them in the wrong
    person's brain, which is worse."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_ingest(
            NC_USER_RULES="bob=Bob;family=Family,Famiglia,Shared",
            PAPERLESS_TAG_USERS="bob=bob;family=family,famiglia",
            AFFINE_WS_OWNERS="bob=41951d14;family=e452a95d",
            INGEST_USER="alice")

    def test_le_tre_regole_hanno_lo_stesso_formato(self):
        """`user=value1,value2`, for all three, as .env.example says.

        This is not pedantry: `AFFINE_OWNERS` inverts the pair that `_parse_rules`
        returns, so the map is {workspace: user} only if the variable is written
        {user: workspace}. Configured the other way round it raises nothing —
        it simply never matches, and every AFFiNE document ends up with the
        default user. The comment next to the variable in ingest.py showed
        precisely the inverted example.
        """
        mod = load_ingest(AFFINE_WS_OWNERS="bob=WS1,WS2")
        self.assertEqual(mod.AFFINE_OWNERS, {"ws1": "bob", "ws2": "bob"})
        self.assertEqual(mod.user_for_affine("ws1"), "bob")
        # `_parse_rules` lowercases the keys, the comparison in
        # `user_for_affine` does not: an uppercase workspace id never matches.
        # AFFiNE ids are lowercase UUIDs, so in practice this does not bite,
        # but it is worth knowing before writing the configuration.
        self.assertEqual(mod.user_for_affine("WS1"), "alice")
        # and the inverted form routes nothing, as it should be evident
        rovescio = load_ingest(AFFINE_WS_OWNERS="WS1=bob")
        self.assertEqual(rovescio.user_for_affine("WS1"), "alice")

    def test_parse_rules_normalizza_e_scarta_il_malformato(self):
        self.assertEqual(self.mod._parse_rules("Bob=A, B ;X"), [("bob", ["a", "b"])])
        self.assertEqual(self.mod._parse_rules(""), [])
        self.assertEqual(self.mod._parse_rules("=vuoto;utente="), [])

    def test_nextcloud_instrada_sulla_cartella_di_primo_livello(self):
        base = "/remote.php/dav/files/alice"
        cases = [(f"{base}/Bob/scheda.md", "bob"),
                 (f"{base}/bob/scheda.md", "bob"),
                 (f"{base}/Famiglia/2026/mutuo.pdf", "family"),
                 (f"{base}/Shared/x.pdf", "family"),
                 (f"{base}/Lavoro/cv.pdf", "alice"),
                 (f"{base}/nota.md", "alice")]
        for href, expected in cases:
            with self.subTest(href=href):
                self.assertEqual(self.mod.user_for_nc(href), expected)

    def test_il_default_e_il_titolare_dell_account(self):
        """With one account per person the owner is whoever holds the account;
        the per-folder rules are for the shared family account."""
        href = "/remote.php/dav/files/bob/Lavoro/cv.pdf"
        self.assertEqual(self.mod.user_for_nc(href, "bob"), "bob")
        self.assertEqual(self.mod.user_for_nc(href), "alice")
        # A matching rule still wins over the account holder.
        self.assertEqual(self.mod.user_for_nc(
            "/remote.php/dav/files/alice/Famiglia/x.pdf", "bob"), "family")

    def test_paperless_instrada_sui_tag(self):
        self.assertEqual(self.mod.user_for_paperless(["Bob", "bolletta"]), "bob")
        self.assertEqual(self.mod.user_for_paperless(["FAMIGLIA"]), "family")
        self.assertEqual(self.mod.user_for_paperless(["bolletta"]), "alice")
        self.assertEqual(self.mod.user_for_paperless([]), "alice")

    def test_paperless_e_deterministico_con_due_tag_in_conflitto(self):
        """A document tagged both `bob` and `family` must always end up in the
        same place, regardless of tag order."""
        self.assertEqual(self.mod.user_for_paperless(["family", "bob"]), "bob")
        self.assertEqual(self.mod.user_for_paperless(["bob", "family"]), "bob")

    def test_affine_instrada_sul_workspace(self):
        self.assertEqual(self.mod.user_for_affine("41951d14"), "bob")
        self.assertEqual(self.mod.user_for_affine("e452a95d"), "family")
        self.assertEqual(self.mod.user_for_affine("sconosciuto"), "alice")

    def test_senza_regole_tutto_va_all_utente_primario(self):
        mod = load_ingest(NC_USER_RULES="", PAPERLESS_TAG_USERS="",
                          AFFINE_WS_OWNERS="", INGEST_USER="alice")
        self.assertEqual(mod.user_for_nc("/remote.php/dav/files/alice/Bob/x.md"), "alice")
        self.assertEqual(mod.user_for_paperless(["bob"]), "alice")
        self.assertEqual(mod.user_for_affine("41951d14"), "alice")


if __name__ == "__main__":
    unittest.main(verbosity=2)
