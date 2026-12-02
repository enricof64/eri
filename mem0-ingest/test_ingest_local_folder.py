# SPDX-License-Identifier: AGPL-3.0-only
"""`ingest_local_folder` (SPEC §784): a mounted folder as a RAG source.

Offline: a temporary directory is the folder, the RAG and the extractors are
doubles. What matters is what a mistake does silently: re-reading every file on
every cycle, keeping a deleted or `nobrain` note in the index, deleting the whole
index because the folder was momentarily unreadable, or leaking another folder.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import test_support  # noqa: F401  (puts packages/ on sys.path)
from test_support import _run

from ingest_core import rag as rag_mod
from ingest_core.sources import local_folder as src

NOTE = "# Garden plan\n\nPlant [[Tomatoes|tomatoes]] in May. #garden\n" + "More text. " * 8


class TestLocalFolderSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name, "mount")
        (self.root / "vault").mkdir(parents=True)
        self._env = os.environ.get("ERI_LOCAL_FOLDERS_ROOT")
        os.environ["ERI_LOCAL_FOLDERS_ROOT"] = str(self.root)
        self.addCleanup(self._restore)
        self.ingested, self.deleted, self.distilled, self.extracted = [], [], [], []
        self.known: dict = {}
        self.state: dict = {}
        self.cfgs = [("alice", {"path": "vault"})]
        self._patch = {}

        async def rag_fetch_known(source, only_user=""):
            assert source == "local_folder" and only_user
            return self.known

        async def rag_ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="", **kw):
            self.ingested.append((doc_id, user, title, text, file_type))
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0{rag_mod.RAG_PIPELINE_VERSION}"
            return True

        async def rag_delete(doc_id, source, known):
            self.deleted.append(doc_id)
            self.known.pop(doc_id, None)
            return 1

        async def distill(*a, **k):
            self.distilled.append(a)

        async def extract_text(data, fname):
            self.extracted.append(fname)
            return ("Extracted text of " + fname + ". ") * 5

        self.patch("rag_fetch_known", rag_fetch_known)
        self.patch("rag_ingest", rag_ingest)
        self.patch("rag_delete_known_owners", rag_delete)
        self.patch("enqueue_weekly_distill", distill)
        self.patch("extract_text", extract_text)
        self.patch("connections", lambda service: self.cfgs)
        self.patch("md_exists", lambda *a, **k: True)
        self.patch("write_markdown", lambda *a, **k: None)
        self.patch("delete_markdown", lambda *a, **k: None)
        self.patch("load_state", lambda: self.state)
        self.patch("save_state", lambda s: None)

    def patch(self, name, value):
        self._patch.setdefault(name, getattr(src, name))
        setattr(src, name, value)
        self.addCleanup(setattr, src, name, self._patch[name])

    def _restore(self):
        if self._env is None:
            os.environ.pop("ERI_LOCAL_FOLDERS_ROOT", None)
        else:
            os.environ["ERI_LOCAL_FOLDERS_ROOT"] = self._env

    def write(self, rel, text=NOTE, mode="w"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text) if mode == "w" else p.write_bytes(text)
        return p

    def run_it(self):
        _run(src.ingest_local_folder())

    def test_markdown_is_indexed_under_the_owner_with_clean_text(self):
        self.write("vault/garden.md")
        self.run_it()
        (doc_id, user, title, text, ftype), = self.ingested
        self.assertEqual((doc_id, user, title, ftype), ("local_folder:vault/garden.md", "alice", "Garden plan", "text"))
        self.assertIn("tomatoes", text)
        self.assertNotIn("[[", text)
        self.assertIn("Tags: garden", text)
        self.assertEqual(len(self.distilled), 1)

    def test_second_cycle_without_changes_does_not_reread_or_reindex(self):
        self.write("vault/garden.md")
        self.write("vault/plan.pdf", b"%PDF-1.4", mode="wb")
        self.run_it()
        self.assertEqual(len(self.ingested), 2)
        self.assertEqual(self.extracted, ["plan.pdf"])
        self.run_it()
        self.assertEqual(len(self.ingested), 2)
        self.assertEqual(self.extracted, ["plan.pdf"])        # the PDF was not OCR'd again

    def test_a_pipeline_version_bump_reindexes_unchanged_files(self):
        self.write("vault/garden.md")
        self.run_it()
        old = rag_mod.RAG_PIPELINE_VERSION
        self.addCleanup(setattr, rag_mod, "RAG_PIPELINE_VERSION", old)
        rag_mod.RAG_PIPELINE_VERSION = str(old) + "-next"
        self.run_it()
        self.assertEqual(len(self.ingested), 2)

    def test_operator_excluded_paths_are_honoured(self):
        self.write("vault/node_modules/pkg/readme.md")      # also skipped by the connector
        self.write("vault/wp-content/page.md")              # only INGEST_EXCLUDED_PATHS knows it
        self.write("vault/ok.md")
        self.run_it()
        self.assertEqual([d for d, *_ in self.ingested], ["local_folder:vault/ok.md"])

    def test_changed_file_is_reindexed(self):
        p = self.write("vault/garden.md")
        self.run_it()
        p.write_text(NOTE + "\nA new paragraph about carrots, long enough to matter.")
        os.utime(p, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))
        self.run_it()
        self.assertEqual(len(self.ingested), 2)

    def test_touched_but_identical_file_is_not_reindexed(self):
        p = self.write("vault/garden.md")
        self.run_it()
        os.utime(p, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))
        self.run_it()
        self.assertEqual(len(self.ingested), 1)

    def test_deleted_file_removes_its_chunks(self):
        p = self.write("vault/garden.md")
        self.write("vault/keep.md", NOTE.replace("Garden", "Keep"))
        self.run_it()
        p.unlink()
        self.run_it()
        self.assertEqual(self.deleted, ["local_folder:vault/garden.md"])

    def test_note_that_becomes_nobrain_is_removed_and_not_reindexed(self):
        p = self.write("vault/garden.md")
        self.run_it()
        p.write_text("---\nnobrain: true\n---\n" + NOTE)
        os.utime(p, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))
        self.run_it()
        self.assertEqual(self.deleted, ["local_folder:vault/garden.md"])
        self.run_it()
        self.assertEqual(len(self.ingested), 1)

    def test_unusable_folder_never_deletes_the_index(self):
        self.write("vault/garden.md")
        self.run_it()
        self.cfgs = [("alice", {"path": "../outside"})]
        self.run_it()
        self.cfgs = [("alice", {"path": "gone"})]
        self.run_it()
        self.assertEqual(self.deleted, [])

    def test_hidden_folders_and_nobrain_marker_never_enter(self):
        self.write("vault/.obsidian/app.md")
        self.write("vault/.git/x.md")
        self.write("vault/private/.nobrain", "")
        self.write("vault/private/secret.md")
        self.write("vault/ok.md")
        self.run_it()
        self.assertEqual([d for d, *_ in self.ingested], ["local_folder:vault/ok.md"])

    def test_unconfigured_person_is_skipped(self):
        self.cfgs = [("alice", {"path": ""})]
        self.run_it()
        self.assertEqual(self.ingested, [])


if __name__ == "__main__":
    unittest.main()
