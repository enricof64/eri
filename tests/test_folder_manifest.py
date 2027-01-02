# SPDX-License-Identifier: MPL-2.0
"""apps/eri-finder/scripts/folder-manifest.py: manifest of a folder, comparison with a space listing, verdict. Invented folders only."""
import importlib.util
import json
import os
import stat
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "apps/eri-finder/scripts/folder-manifest.py"
spec = importlib.util.spec_from_file_location("folder_manifest", SCRIPT)
fm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fm)

# Reference vectors (official input pattern: byte i is i mod 251), the same as the Swift Blake3Tests.
VECTORS = {
    0: "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262",
    1: "2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213",
    64: "4eed7141ea4a5cd4b788606bd23f46e212af9cacebacdc7d1f4c6dc7f2511b98",
    65: "de1e5fa0be70df6d2be8fffd0e99ceaa8eb6e8c93a63f2d8d1c30ecb6b263dee",
    1024: "42214739f095a406f3fc83deb889744ac00df831c10daa55189b5d121c855af7",
    1025: "d00278ae47eb27b34faecf67b4fe263f82d5412916c1ffd97c8cb7fb814b8444",
    2049: "5f4d72f40d7a5f82b15ca2b2e44b1de3c2ef86c426c95c1af0b6879522563030",
    8193: "bab6c09cb8ce8cf459261398d2e7aef35700bf488116ceb94a36d0f5f1b7bc3b",
    102400: "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085",
}


def pattern(n):
    return bytes(i % 251 for i in range(n))


def test_pure_python_blake3_matches_the_official_vectors():
    for n, want in VECTORS.items():
        h = fm.Blake3Py()
        h.update(pattern(n))
        assert h.hexdigest() == want, n


def test_feeding_in_uneven_pieces_gives_the_same_digest():
    data = pattern(5000)
    h = fm.Blake3Py()
    for i in range(0, len(data), 333):
        h.update(data[i:i + 333])
    one = fm.Blake3Py()
    one.update(data)
    assert h.hexdigest() == one.hexdigest()


def make_tree(root):
    (root / "Notes").mkdir(parents=True)
    (root / "Notes" / "soup.txt").write_bytes(b"soup for Nova")
    (root / "Notes" / "empty.txt").write_bytes(b"")
    (root / "Photos").mkdir()
    (root / "Photos" / "luna.bin").write_bytes(pattern(3000))
    (root / "top.md").write_bytes(b"# hello")
    (root / ".DS_Store").write_bytes(b"junk")
    return root


def tree_of(manifest, **edit):
    """What a space would list for the same files (same schema as the manifest), with optional edits."""
    files = [dict(f) for f in manifest["files"]]
    return {"files": files}


def test_scan_counts_files_and_bytes_and_skips_junk(tmp_path):
    root = make_tree(tmp_path / "Docs")
    m = fm.scan(root, fm._hash_py)
    assert m["count"] == 4 and m["bytes"] == 13 + 0 + 3000 + 7
    assert m["skipped"] == 1 and m["placeholders"] == []
    by = {f["path"]: f for f in m["files"]}
    assert by["Notes/empty.txt"]["hash"] == VECTORS[0]


def test_an_identical_tree_passes(tmp_path):
    m = fm.scan(make_tree(tmp_path / "Docs"), fm._hash_py)
    r = fm.compare(m, tree_of(m))
    assert fm.verdict(r)
    assert not any(r[k] for k in ("missing", "differing", "extra", "placeholders"))


def test_a_missing_file_is_found(tmp_path):
    m = fm.scan(make_tree(tmp_path / "Docs"), fm._hash_py)
    t = tree_of(m)
    t["files"] = [f for f in t["files"] if f["path"] != "top.md"]
    r = fm.compare(m, t)
    assert r["missing"] == ["top.md"] and not fm.verdict(r)


def test_a_different_file_is_found_by_hash_even_with_the_same_size(tmp_path):
    m = fm.scan(make_tree(tmp_path / "Docs"), fm._hash_py)
    t = tree_of(m)
    for f in t["files"]:
        if f["path"] == "top.md":
            f["hash"] = VECTORS[1]
    r = fm.compare(m, t)
    assert r["differing"] == ["top.md"] and not fm.verdict(r)


def test_an_extra_file_is_reported_but_passes_unless_strict(tmp_path):
    m = fm.scan(make_tree(tmp_path / "Docs"), fm._hash_py)
    t = tree_of(m)
    t["files"].append({"path": "from-another-device.txt", "size": 1, "hash": VECTORS[1]})
    r = fm.compare(m, t)
    assert r["extra"] == ["from-another-device.txt"]
    assert fm.verdict(r) and not fm.verdict(r, strict_extra=True)


def test_a_space_file_without_a_hash_cannot_be_trusted(tmp_path):
    m = fm.scan(make_tree(tmp_path / "Docs"), fm._hash_py)
    t = tree_of(m)
    t["files"][0]["hash"] = ""
    r = fm.compare(m, t)
    assert len(r["unverified"]) == 1 and not fm.verdict(r)


def test_names_compare_equal_across_unicode_forms(tmp_path):
    m = {"files": [{"path": "Café.txt", "size": 1, "hash": VECTORS[1]}]}   # decomposed, as a Mac disk stores it
    t = {"files": [{"path": "Café.txt", "size": 1, "hash": VECTORS[1]}]}
    assert fm.verdict(fm.compare(m, t))


def test_a_placeholder_is_listed_not_hashed_and_blocks_the_verdict(tmp_path, monkeypatch):
    root = make_tree(tmp_path / "Docs")
    (root / "Notes" / "later.pdf").write_bytes(b"x" * 10)
    real = fm.is_placeholder
    monkeypatch.setattr(fm, "is_placeholder", lambda p, st, s=(): p.endswith("later.pdf") or real(p, st, s))
    hashed = []
    m = fm.scan(root, lambda p: hashed.append(p) or fm._hash_py(p))
    assert m["placeholders"] == ["Notes/later.pdf"]
    assert not any(p.endswith("later.pdf") for p in hashed)
    r = fm.compare(m, tree_of(m))
    assert r["placeholders"] and not fm.verdict(r)


def test_the_dataless_flag_and_a_stub_suffix_mark_placeholders(tmp_path):
    class St:
        st_flags = fm.SF_DATALESS
    assert fm.is_placeholder("a.txt", St())
    class Plain:
        st_flags = 0
    assert not fm.is_placeholder("a.txt", Plain())
    assert fm.is_placeholder(".a.txt.stub", Plain(), (".stub",))


def test_symlinks_are_not_followed(tmp_path):
    root = make_tree(tmp_path / "Docs")
    os.symlink(tmp_path, root / "loop")
    m = fm.scan(root, fm._hash_py)
    assert m["count"] == 4 and m["skipped"] == 2


def run(args, capsys):
    code = fm.main(args)
    cap = capsys.readouterr()
    return code, cap.out + cap.err


def test_command_line_pass_and_fail_and_no_names_in_the_log(tmp_path, capsys):
    root = make_tree(tmp_path / "Docs")
    man, tree = tmp_path / "m.json", tmp_path / "t.json"
    code, out = run(["scan", str(root), "--out", str(man)], capsys)
    assert code == 0 and "files: 4" in out
    assert stat.S_IMODE(man.stat().st_mode) == 0o600
    m = json.loads(man.read_text())
    tree.write_text(json.dumps(tree_of(m)))
    code, out = run(["compare", str(man), "--tree-file", str(tree)], capsys)
    assert code == 0 and "VERDICT: PASS" in out
    # a difference put there on purpose
    t = tree_of(m)
    t["files"] = [f for f in t["files"] if f["path"] != "Photos/luna.bin"]
    tree.write_text(json.dumps(t))
    rep = tmp_path / "rep.json"
    code, out = run(["compare", str(man), "--tree-file", str(tree), "--report", str(rep)], capsys)
    assert code == 1 and "VERDICT: NOT PASS" in out and "missing: 1" in out
    assert "luna" not in out and "soup" not in out and "Photos" not in out     # counts only in the log
    assert json.loads(rep.read_text())["missing"] == ["Photos/luna.bin"]
    assert stat.S_IMODE(rep.stat().st_mode) == 0o600


def test_dry_run_writes_nothing(tmp_path, capsys):
    root = make_tree(tmp_path / "Docs")
    man = tmp_path / "m.json"
    code, out = run(["scan", str(root), "--out", str(man), "--dry-run"], capsys)
    assert code == 0 and not man.exists() and "dry run" in out


def test_a_broken_input_is_an_error_not_a_pass(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("[]")
    code, out = run(["compare", str(bad), "--tree-file", str(bad)], capsys)
    assert code == 2 and "PASS" not in out.replace("NOT PASS", "")


# ---- the server side (GET only, stubbed answers)

class Reply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_server(pages):
    seen = []

    def opener(req, timeout=0):
        seen.append((req.get_method(), req.full_url, req.get_header("Authorization")))
        q = dict(p.split("=", 1) for p in req.full_url.split("?", 1)[1].split("&"))
        return Reply(pages[(q.get("parent", ""), q.get("after", ""))])
    return opener, seen


def test_fetch_tree_walks_folders_and_pages_with_get_only():
    pages = {
        ("", ""): {"items": [{"id": "d1", "name": "Notes", "is_dir": True}, {"id": "f0", "name": "top.md", "is_dir": False, "size": 7, "hash": "aa"}], "next": None},
        ("d1", ""): {"items": [{"id": "f1", "name": "a.txt", "is_dir": False, "size": 1, "hash": "bb"}], "next": "a.txt"},
        ("d1", "a.txt"): {"items": [{"id": "f2", "name": "b.txt", "is_dir": False, "size": 2, "hash": "cc"}], "next": None},
    }
    opener, seen = fake_server(pages)
    t = fm.fetch_tree("https://files.example.org", "nova-docs", "secret-token", opener=opener)
    assert sorted(f["path"] for f in t["files"]) == ["Notes/a.txt", "Notes/b.txt", "top.md"]
    assert all(m == "GET" for m, _, _ in seen) and len(seen) == 3
    assert all(a == "Bearer secret-token" for _, _, a in seen)


def test_plain_http_to_a_remote_host_is_refused():
    try:
        fm.fetch_tree("http://files.example.org", "s", "t", opener=lambda *a, **k: None)
    except fm.ServerError as e:
        assert "https" in str(e)
    else:
        raise AssertionError("must refuse")


def test_token_from_a_private_file_or_the_environment(tmp_path):
    f = tmp_path / "tok"
    f.write_text("erif_invented\n")
    os.chmod(f, 0o644)
    try:
        fm.read_token(str(f), {})
    except fm.ServerError:
        pass
    else:
        raise AssertionError("a readable-by-others token file must be refused")
    os.chmod(f, 0o600)
    assert fm.read_token(str(f), {}) == "erif_invented"
    assert fm.read_token(None, {"ERI_FILES_TOKEN": "erif_env"}) == "erif_env"


def test_a_server_failure_never_echoes_the_token(tmp_path, capsys):
    man = tmp_path / "m.json"
    man.write_text(json.dumps({"files": []}))
    tok = tmp_path / "tok"
    tok.write_text("erif_invented_secret")
    os.chmod(tok, 0o600)
    code, out = run(["compare", str(man), "--server", "http://files.example.org", "--space", "s", "--token-file", str(tok)], capsys)
    assert code == 2 and "erif_invented_secret" not in out
