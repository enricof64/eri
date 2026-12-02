# SPDX-License-Identifier: AGPL-3.0-only
"""Local folder connector. Offline: a temporary directory is the whole world."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from brain_core.connectors import local_folder as lf
from brain_core.connectors.base import Connection


def _run(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name, "mount")
        self.root.mkdir()
        self.outside = Path(self._tmp.name, "outside")
        self.outside.mkdir()
        (self.outside / "secret.md").write_text("top secret outside the root " * 5)
        self._old = {k: os.environ.get(k) for k in ("ERI_LOCAL_FOLDERS_ROOT", "ERI_LOCAL_FOLDERS_USERS")}
        os.environ["ERI_LOCAL_FOLDERS_ROOT"] = str(self.root)
        os.environ.pop("ERI_LOCAL_FOLDERS_USERS", None)
        self.addCleanup(self._restore)
        self.c = lf.LocalFolder()

    def _restore(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write(self, rel, text="x" * 60, mode="w"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if mode == "w":
            p.write_text(text)
        else:
            p.write_bytes(text)
        return p

    def conn(self, path=".", owner="alice", **cfg):
        return Connection(service="local_folder", owner=owner, config={"path": path, **cfg})

    def refs(self, conn):
        return {r.ref_id.removeprefix(lf._PREFIX): r for r in _run(self.c.list(conn))}


class TestMarkdown(unittest.TestCase):
    NOTE = ("---\ntitle: Trip plan\ntags: [travel, ideas]\ndate: 2026-03-04\n"
            "aliases:\n  - Holiday\n---\n"
            "# Heading\nSee [[Packing list|what to pack]] and [[Budget#2026]].\n"
            "![[map.png]]\nA #todo item, issue #12, color #fff000 and `#notatag`.\n"
            "```\n#include <x>\n[[not a link]]\n```\n%%private comment%%\nDone.\n")

    def test_frontmatter_wikilinks_tags(self):
        n = lf.clean_markdown(self.NOTE)
        self.assertEqual(n["title"], "Trip plan")
        self.assertIn("what to pack", n["text"])
        self.assertIn("Budget > 2026", n["text"])
        self.assertNotIn("[[", n["text"].replace("[[not a link]]", ""))
        self.assertNotIn("map.png", n["text"])
        self.assertNotIn("private comment", n["text"])
        self.assertEqual(n["links"], ["Packing list", "Budget"])
        self.assertEqual(n["tags"][:2], ["travel", "ideas"])
        self.assertIn("todo", n["tags"])
        self.assertIn("fff000", n["tags"])            # Obsidian reads it as a tag too
        self.assertNotIn("12", n["tags"])             # no letter, not a tag
        self.assertNotIn("notatag", n["tags"])        # inline code
        self.assertNotIn("include", n["tags"])        # fenced code
        self.assertIn("[[not a link]]", n["text"])    # code is left alone

    def test_title_falls_back_to_first_heading(self):
        self.assertEqual(lf.clean_markdown("# My page\n\ntext")["title"], "My page")
        self.assertEqual(lf.clean_markdown("no heading")["title"], "")

    def test_broken_frontmatter_never_blocks_the_note(self):
        n = lf.clean_markdown("---\n: : :\n[oops\n---\nbody text here")
        self.assertIn("body text here", n["text"])

    def test_logseq_tags_property(self):
        n = lf.clean_markdown("title:: Page\ntags:: alpha, [[beta]]\n- a block")
        self.assertEqual(n["tags"][:2], ["alpha", "beta"])

    def test_nobrain_frontmatter_and_tag(self):
        self.assertTrue(lf.clean_markdown("---\nnobrain: true\n---\nx")["excluded"])
        self.assertTrue(lf.clean_markdown("---\ntags: [Nobrain]\n---\nx")["excluded"])
        self.assertTrue(lf.clean_markdown("private #nobrain text")["excluded"])
        self.assertFalse(lf.clean_markdown("ordinary note")["excluded"])


class TestWalk(Base):
    def test_supported_files_only_and_hidden_ignored(self):
        self.write("a.md")
        self.write("sub/b.txt")
        self.write("sub/doc.PDF", b"%PDF-1.4", mode="wb")
        self.write("sub/word.docx", b"PK", mode="wb")
        self.write("image.png", b"png", mode="wb")
        self.write(".obsidian/workspace.md")
        self.write(".git/HEAD.md")
        self.write(".trash/old.md")
        self.write("node_modules/pkg/readme.md")
        self.write(".hidden.md")
        self.write("notes/.stfolder/x.md")
        self.write("#recycle/deleted.md")
        self.write("~$lock.docx", b"PK", mode="wb")
        self.assertEqual(sorted(self.refs(self.conn())),
                         ["a.md", "sub/b.txt", "sub/doc.PDF", "sub/word.docx"])

    def test_secret_looking_files_and_folders_are_never_listed(self):
        for name in (".env", "prod.env", "server.pem", "id_rsa", "credentials.md", "passwords.txt",
                     "my-passwords.md", "wallet.kdbx", "service-account-x.json", "secrets/a.md"):
            self.write(f"v/{name}")
        self.write("v/ok.md")
        self.assertEqual(sorted(self.refs(self.conn("v"))), ["v/ok.md"])

    def test_nobrain_marker_excludes_the_subtree(self):
        self.write("keep/a.md")
        self.write("private/.nobrain", "")
        self.write("private/deep/b.md")
        self.assertEqual(sorted(self.refs(self.conn())), ["keep/a.md"])

    def test_extra_ignore_and_format_switches(self):
        self.write("Templates/t.md")
        self.write("a.md")
        self.write("p.pdf", b"%PDF", mode="wb")
        got = self.refs(self.conn(ignore="templates", pdf="false", docx="no"))
        self.assertEqual(sorted(got), ["a.md"])

    def test_subfolder_keeps_root_relative_ids_and_version_tracks_changes(self):
        p = self.write("vault/a.md", "one" * 30)
        before = self.refs(self.conn("vault"))["vault/a.md"]
        self.assertEqual(before.ref_id, "local_folder:vault/a.md")
        self.assertEqual(self.refs(self.conn("vault"))["vault/a.md"].version, before.version)
        p.write_text("two" * 50)
        os.utime(p, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))
        self.assertNotEqual(self.refs(self.conn("vault"))["vault/a.md"].version, before.version)

    def test_size_cap_skips_big_files(self):
        self.write("small.md", "s" * 100)
        self.write("big.md", "b" * (1024 * 1024 + 10))
        self.assertEqual(sorted(self.refs(self.conn(max_mb="1"))), ["small.md"])

    def test_file_count_cap_aborts_instead_of_truncating(self):
        for i in range(5):
            self.write(f"n{i}.md")
        with self.assertRaises(lf.LocalFolderError):
            _run(self.c.list(self.conn(max_files="3")))

    def test_deleted_file_disappears_from_the_listing(self):
        p = self.write("a.md")
        self.write("b.md")
        self.assertEqual(sorted(self.refs(self.conn())), ["a.md", "b.md"])
        p.unlink()
        self.assertEqual(sorted(self.refs(self.conn())), ["b.md"])


class TestContainment(Base):
    def test_rejects_traversal_absolute_outside_and_missing(self):
        self.write("ok/a.md")
        for bad in ("../outside", "ok/../../outside", "..", str(self.outside), "/etc",
                    "ok\\..\\..\\outside", "nope", "ok/a.md", "bad\x00"):
            with self.assertRaises(lf.LocalFolderError, msg=repr(bad)):
                lf.resolve_folder(self.conn(bad))

    def test_absolute_path_inside_the_root_is_accepted(self):
        self.write("vault/a.md")
        _, folder = lf.resolve_folder(self.conn(str(self.root / "vault")))
        self.assertTrue(folder.endswith("vault"))

    def test_symlinked_folder_escaping_the_root_is_rejected(self):
        os.symlink(self.outside, self.root / "escape")
        with self.assertRaises(lf.LocalFolderError):
            lf.resolve_folder(self.conn("escape"))

    def test_symlinks_inside_the_tree_that_escape_are_not_listed_or_read(self):
        self.write("vault/a.md")
        os.symlink(self.outside / "secret.md", self.root / "vault" / "leak.md")
        os.symlink(self.outside, self.root / "vault" / "dirleak")
        got = self.refs(self.conn("vault"))
        self.assertEqual(sorted(got), ["vault/a.md"])
        # a ref forged by hand is refused at read time too
        forged = lf.DocRef(ref_id="local_folder:vault/leak.md", extra={"kind": "text"})
        with self.assertRaises(lf.LocalFolderError):
            self.c.read_bytes(self.conn("vault"), forged)

    def test_symlink_to_a_file_still_inside_the_root_is_followed(self):
        self.write("real/a.md")
        os.symlink(self.root / "real" / "a.md", self.root / "alias.md")
        self.assertIn("alias.md", self.refs(self.conn(".")))

    def test_forged_ref_with_dotdot_cannot_read_outside(self):
        self.write("vault/a.md")
        forged = lf.DocRef(ref_id="local_folder:../outside/secret.md", extra={"kind": "text"})
        with self.assertRaises(lf.LocalFolderError):
            self.c.read_bytes(self.conn("vault"), forged)

    def test_no_mount_is_a_clear_error(self):
        os.environ["ERI_LOCAL_FOLDERS_ROOT"] = str(self.root / "missing")
        with self.assertRaises(lf.LocalFolderError):
            lf.resolve_folder(self.conn("."))

    def test_user_allowlist(self):
        self.write("a.md")
        os.environ["ERI_LOCAL_FOLDERS_USERS"] = "alice, Carol"
        lf.resolve_folder(self.conn(".", owner="alice"))
        with self.assertRaises(lf.LocalFolderError):
            lf.resolve_folder(self.conn(".", owner="bob"))

    def test_star_opens_it_to_everybody(self):
        self.write("a.md")
        os.environ["ERI_LOCAL_FOLDERS_USERS"] = "*"
        lf.resolve_folder(self.conn(".", owner="bob"))

    def test_problems_flags_dotdot_at_typing_time(self):
        self.assertTrue(self.c.problems({"path": "../x"}))
        self.assertEqual(self.c.problems({"path": "vault/sub"}), [])


class TestFetch(Base):
    def test_markdown_document(self):
        self.write("vault/trip.md", TestMarkdown.NOTE)
        conn = self.conn("vault")
        ref = self.refs(conn)["vault/trip.md"]
        doc = _run(self.c.fetch(conn, ref))
        self.assertEqual(doc.title, "Trip plan")
        self.assertEqual(doc.source_date, "2026-03-04")
        self.assertTrue(doc.text.startswith("Trip plan"))
        self.assertIn("Tags: travel, ideas", doc.text)
        self.assertEqual(doc.metadata["links"], ["Packing list", "Budget"])
        self.assertEqual(len(doc.content_hash), 32)
        self.assertFalse(doc.metadata["excluded"])

    def test_plain_text_and_title_from_filename(self):
        self.write("vault/shopping.txt", "milk\r\neggs and flour for the cake")
        conn = self.conn("vault")
        doc = _run(self.c.fetch(conn, self.refs(conn)["vault/shopping.txt"]))
        self.assertEqual(doc.title, "shopping")
        self.assertIn("milk\neggs", doc.text)

    def test_nobrain_note_comes_back_empty_and_flagged(self):
        self.write("a.md", "---\nnobrain: true\n---\nsecret diary entry, long enough")
        conn = self.conn(".")
        doc = _run(self.c.fetch(conn, self.refs(conn)["a.md"]))
        self.assertEqual(doc.text, "")
        self.assertTrue(doc.metadata["excluded"])

    def test_pdf_and_docx_are_handed_to_the_ingest(self):
        self.write("p.pdf", b"%PDF-1.4", mode="wb")
        conn = self.conn(".")
        doc = _run(self.c.fetch(conn, self.refs(conn)["p.pdf"]))
        self.assertTrue(doc.metadata["needs_extraction"])
        self.assertEqual(doc.file_type, "pdf")
        ref = self.refs(conn)["p.pdf"]
        self.assertEqual(self.c.read_bytes(conn, ref), b"%PDF-1.4")

    def test_read_is_capped(self):
        self.write("a.md", "z" * 2000)
        conn = self.conn(".", max_mb="1")
        ref = self.refs(conn)["a.md"]
        (self.root / "a.md").write_text("z" * (1024 * 1024 + 5))     # grew after list()
        with self.assertRaises(lf.LocalFolderError):
            self.c.read_bytes(conn, ref)


# Import tardivo: serve solo per riusare la stessa nota in due classi.
TestFetch.NOTE = TestMarkdown.NOTE


if __name__ == "__main__":
    unittest.main(verbosity=2)
