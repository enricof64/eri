# SPDX-License-Identifier: MPL-2.0
"""The module exporters in scripts/export-modules/ (files, contacts+calendar, finance, mail, brain), on invented data only.
Services are small fake HTTP servers on 127.0.0.1; nothing here talks to a real service."""
import base64
import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "scripts"
MODS = ROOT / "export-modules"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(MODS))
    spec.loader.exec_module(m)
    return m


ex = _load("eri_export_t2", ROOT / "eri-export.py")
H = _load("_exporthelp", MODS / "_exporthelp.py")
files_mod = _load("exp_files", MODS / "files.py")
pim_mod = _load("exp_pim", MODS / "pim.py")
fin_mod = _load("exp_finance", MODS / "finance.py")
mail_mod = _load("exp_mail", MODS / "mail.py")
brain_mod = _load("exp_brain", MODS / "brain.py")

AGE = os.environ.get("AGE_BIN") or shutil.which("age") or ""          # tests that need age are skipped without it
AGE_KEYGEN = (os.path.join(os.path.dirname(AGE), "age-keygen") if AGE else "")


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    import datetime as dt
    state = {"t": dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)}

    def now():
        state["t"] += dt.timedelta(seconds=2)
        return state["t"]
    monkeypatch.setattr(ex, "now_utc", now)


def run_export(tmp, modules, *extra):
    cfg = {"dest": str(tmp / "out"), "keep": 3, "modules": modules}
    p = tmp / "export.json"
    p.write_text(json.dumps(cfg))
    rc = ex.main(["run", "--config", str(p), *extra])
    gen = sorted(g for g in os.listdir(tmp / "out") if g[:1].isdigit())[-1]
    return rc, tmp / "out" / gen, p


def manifest(gen):
    return json.loads((gen / "MANIFEST.json").read_text())


def secret(tmp, name, text, mode=0o600):
    p = tmp / name
    p.write_text(text)
    p.chmod(mode)
    return str(p)


# ----------------------------------------------------------------------------- a fake service
class Svc:
    """routes: {(METHOD, path): callable(handler, body) -> (status, bytes, content_type)}; records every request."""

    def __init__(self, routes):
        self.routes, self.seen = routes, []
        svc = self

        class Hd(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                path = self.path.split("?")[0]
                svc.seen.append({"method": self.command, "path": self.path, "auth": self.headers.get("Authorization"),
                                 "headers": dict(self.headers), "body": body})
                fn = svc.routes.get((self.command, path))
                if fn is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                status, data, ctype = fn(self, body)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PUT = do_DELETE = _do

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def js(obj, status=200):
    return lambda h, b: (status, json.dumps(obj).encode(), "application/json")


# ----------------------------------------------------------------------------- framework additions
def test_a_plugin_error_marked_public_shows_its_text_and_others_only_their_type(tmp_path):
    plug = tmp_path / "p.py"
    plug.write_text("class E(Exception):\n    eri_export_public = True\n"
                    "def export(out, options):\n    raise E('the route is absent') if options.get('a') else ValueError('secret-ish')\n")
    mods = {"a": {"kind": "python", "path": str(plug), "options": {"a": 1}}, "b": {"kind": "python", "path": str(plug)}}
    rc, gen, _ = run_export(tmp_path, mods)
    m = manifest(gen)["modules"]
    assert rc == 1 and m["a"]["error"] == "the route is absent" and m["b"]["error"] == "ValueError"


def test_opaque_folders_are_hashed_but_never_parsed_or_scope_checked(tmp_path):
    plug = tmp_path / "p.py"
    plug.write_text("import os\ndef export(out, o):\n    os.makedirs(out + '/own')\n"
                    "    open(out + '/own/broken.json', 'w').write('{nope')\n"
                    "    open(out + '/own/x.jsonl', 'w').write('{\"owner\": \"someone-else\"}\\n')\n"
                    "    open(out + '/ok.txt', 'w').write('x')\n")
    plain = {"kind": "python", "path": str(plug), "scope": {"owner": "alice"}}
    rc, _gen, _ = run_export(tmp_path, {"m": plain})
    assert rc == 1                                                                     # parsed: broken.json fails the module
    rc, gen, _ = run_export(tmp_path, {"m": {**plain, "opaque": ["own"]}})
    assert rc == 0 and manifest(gen)["modules"]["m"]["opaque"] == ["own"]
    assert ex.verify_generation(str(gen)) == []
    assert ex.main(["run", "--config", str(tmp_path / "export.json"), "--module", "m"]) == 0
    bad = {"kind": "python", "path": str(plug), "opaque": ["../up"]}
    (tmp_path / "bad.json").write_text(json.dumps({"dest": str(tmp_path / "out2"), "modules": {"m": bad}}))
    assert ex.main(["run", "--config", str(tmp_path / "bad.json")]) == 2                  # a config error, nothing delivered
    assert not [g for g in os.listdir(tmp_path / "out2") if g[:1].isdigit()]


# ----------------------------------------------------------------------------- files
@pytest.fixture
def volume(tmp_path):
    v = tmp_path / "vol"
    (v / "spaces" / "alice" / "Docs").mkdir(parents=True)
    (v / "spaces" / "family").mkdir(parents=True)
    (v / "spaces" / "bob").mkdir(parents=True)
    (v / "spaces" / "alice" / "Docs" / "note.txt").write_text("hello")
    (v / "spaces" / "alice" / "Docs" / "weird.json").write_text("{ not json")
    (v / "spaces" / "alice" / "rows.jsonl").write_text('{"owner": "carol", "x": 1}\n')
    (v / "spaces" / "family" / "plan.md").write_text("# plan")
    (v / "spaces" / "bob" / "secret.txt").write_text("bob only")
    (v / "spaces" / "alice" / ".eri-sync").mkdir()
    (v / "spaces" / "alice" / ".eri-sync" / "status.json").write_text("{}")
    (v / "spaces" / "alice" / "half.bin.eri-part").write_text("partial")
    (v / ".eri" / "versions").mkdir(parents=True)
    (v / ".eri" / "meta.sqlite").write_text("index")
    os.symlink("/etc/hostname", v / "spaces" / "alice" / "link")
    return v


def files_cfg(volume, spaces=("alice", "family"), restore=None):
    d = {"kind": "python", "path": str(MODS / "files.py"), "opaque": ["spaces"], "scope": {"owner": "alice"},
         "options": {"volume": str(volume), "person": "alice", "spaces": list(spaces)}}
    if restore:
        d["restore"] = [sys.executable, "-I", str(MODS / "files.py"), "restore", "--target", restore]
    return d


def test_files_exports_only_the_readable_spaces_without_internals_or_links(tmp_path, volume):
    rc, gen, _ = run_export(tmp_path, {"files-alice": files_cfg(volume)})
    assert rc == 0 and ex.verify_generation(str(gen)) == []
    got = sorted(p.relative_to(gen / "files-alice").as_posix() for p in (gen / "files-alice").rglob("*") if p.is_file())
    assert got == ["export-notes.json", "files-index.jsonl", "spaces/alice/Docs/note.txt", "spaces/alice/Docs/weird.json",
                   "spaces/alice/rows.jsonl", "spaces/family/plan.md"]               # no .eri*, no bob, no symlink
    m = manifest(gen)["modules"]["files-alice"]
    assert m["counts"]["records"] == 4 and m["restore"] == "none" and m["opaque"] == ["spaces"]
    idx = [json.loads(line) for line in (gen / "files-alice" / "files-index.jsonl").read_text().splitlines()]
    assert {r["path"] for r in idx} == {"Docs/note.txt", "Docs/weird.json", "rows.jsonl", "plan.md"} and \
        hashlib.sha256(b"hello").hexdigest() in {r["sha256"] for r in idx}
    assert json.loads((gen / "files-alice" / "export-notes.json").read_text())["skipped_symlinks_or_specials"] == 1


def test_files_copy_is_never_a_hardlink_so_an_in_place_write_cannot_change_the_export(tmp_path, volume):
    rc, gen, _ = run_export(tmp_path, {"files-alice": files_cfg(volume)})
    src = volume / "spaces" / "alice" / "Docs" / "note.txt"
    dst = gen / "files-alice" / "spaces" / "alice" / "Docs" / "note.txt"
    assert os.stat(src).st_ino != os.stat(dst).st_ino and os.stat(dst).st_nlink == 1
    with open(src, "r+") as f:                                                    # an in-place write, like rsync --inplace
        f.write("HELLO")
    assert dst.read_text() == "hello" and ex.verify_generation(str(gen)) == []


def test_files_refuses_a_missing_space_a_bad_name_and_a_space_outside_the_volume(tmp_path, volume):
    for spaces, text in ((["nope"], "missing"), (["../bob"], "not allowed"), ([], "no spaces")):
        rc, gen, _ = run_export(tmp_path, {"f": files_cfg(volume, spaces)})
        assert rc == 1 and text in manifest(gen)["modules"]["f"]["error"]
    os.symlink(volume / "spaces" / "bob", volume / "spaces" / "evil")
    rc, gen, _ = run_export(tmp_path, {"f": files_cfg(volume, ["evil"])})
    assert rc == 1 and "outside the volume" in manifest(gen)["modules"]["f"]["error"]


def test_files_restore_is_a_dry_run_by_default_and_never_overwrites(tmp_path, volume, capfd):
    target = tmp_path / "restored"
    (target / "alice").mkdir(parents=True)
    (target / "alice" / "rows.jsonl").write_text("changed locally")               # exists and differs
    rc, gen, cfg = run_export(tmp_path, {"files-alice": files_cfg(volume, restore=str(target))})
    capfd.readouterr()
    assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "files-alice"]) == 1   # 1 differs: not complete
    out = capfd.readouterr().out
    assert "dry run" in out and "3 would be restored" in out and "1 differ" in out
    assert not (target / "alice" / "Docs").exists()                                # dry run wrote nothing
    assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "files-alice", "--apply"]) == 1
    assert (target / "alice" / "Docs" / "note.txt").read_text() == "hello"
    assert (target / "alice" / "rows.jsonl").read_text() == "changed locally"      # left untouched
    assert (target / "family" / "plan.md").read_text() == "# plan"
    os.remove(target / "alice" / "rows.jsonl")
    assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "files-alice", "--apply"]) == 0   # idempotent, complete


# ----------------------------------------------------------------------------- contacts + calendar
def make_mirror(tmp_path, cards=2):
    m = tmp_path / "mirror"
    for owner in ("alice", "bob"):
        ab = m / "addressbooks" / owner / "main"
        (ab / "original").mkdir(parents=True)
        body = ""
        for i in range(cards):
            card = f"BEGIN:VCARD\nVERSION:4.0\nFN:{owner} contact {i}\nEND:VCARD\n"
            (ab / f"c{i}.vcf").write_text(card)
            body += card
        (ab / "original" / "c0.vcf").write_text("BEGIN:VCARD\nVERSION:3.0\nFN:orig\nEND:VCARD\n")
        (ab / "_all.vcf").write_text(body)
        (ab / "manifest.json").write_text(json.dumps({"name": "main", "owner": owner, "items": []}))
        cal = m / "calendars" / owner / "home"
        cal.mkdir(parents=True)
        (cal / "e1.ics").write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nEND:VEVENT\nEND:VCALENDAR\n")
        (cal / "_all.ics").write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nEND:VEVENT\nEND:VCALENDAR\n")
        (cal / "manifest.json").write_text(json.dumps({"name": "home", "owner": owner, "items": []}))
    (m / "brain-data").mkdir()
    (m / "brain-data" / "alice.json").write_text(json.dumps({"scope": "alice", "notes": []}))
    (m / "brain-data" / "bob.json").write_text(json.dumps({"scope": "bob", "notes": []}))
    (m / "README.txt").write_text("readme")
    (m / "manifest.json").write_text(json.dumps({
        "format": 1, "generated_at": "2026-01-01T00:00:00Z",
        "collections": [f"{k}/{o}/{s}" for o in ("alice", "bob") for k, s in (("addressbooks", "main"), ("calendars", "home"))],
        "brain_data": [{"file": "brain-data/alice.json", "scope": "alice"}, {"file": "brain-data/bob.json", "scope": "bob"}]}))
    return m


def pim_cfg(mirror, owner="alice", restore=None, **opt):
    d = {"kind": "python", "path": str(MODS / "pim.py"), "options": {"mirror_dir": str(mirror), "owner": owner, **opt}}
    if restore:
        d["restore"] = [sys.executable, "-I", str(MODS / "pim.py"), "restore", "--pim-bin", restore]
    return d


def test_pim_exports_one_owner_with_a_filtered_manifest_and_a_deterministic_zip(tmp_path):
    mirror = make_mirror(tmp_path)
    rc, gen, _ = run_export(tmp_path, {"cc-alice": pim_cfg(mirror)})
    assert rc == 0 and ex.verify_generation(str(gen)) == []
    d = gen / "cc-alice"
    assert (d / "addressbooks/alice/main/c0.vcf").exists() and (d / "calendars/alice/home/e1.ics").exists()
    assert not (d / "addressbooks" / "bob").exists() and not (d / "brain-data" / "bob.json").exists()
    root = json.loads((d / "manifest.json").read_text())
    assert root["collections"] == ["addressbooks/alice/main", "calendars/alice/home"] and \
        root["brain_data"] == [{"file": "brain-data/alice.json", "scope": "alice"}]
    names = zipfile.ZipFile(d / "contacts-calendar.zip").namelist()
    assert "addressbooks/alice/main/_all.vcf" in names and not [n for n in names if "bob" in n]
    z1 = (d / "contacts-calendar.zip").read_bytes()
    rc, gen2, _ = run_export(tmp_path, {"cc-alice": pim_cfg(mirror)})
    assert (gen2 / "cc-alice" / "contacts-calendar.zip").read_bytes() == z1                  # deterministic
    assert manifest(gen)["modules"]["cc-alice"]["counts"]["records"] > 0                       # cards were counted


def test_pim_refuses_a_mirror_that_is_not_caught_up_and_an_unknown_owner(tmp_path):
    mirror = make_mirror(tmp_path)
    (mirror / "addressbooks/alice/main/c1.vcf").unlink()                                       # _all has 2, files 1
    rc, gen, _ = run_export(tmp_path, {"cc": pim_cfg(mirror)})
    assert rc == 1 and "not caught up" in manifest(gen)["modules"]["cc"]["error"]
    rc, gen, _ = run_export(tmp_path, {"cc": pim_cfg(mirror, owner="nobody")})
    assert rc == 1 and "nothing for this owner" in manifest(gen)["modules"]["cc"]["error"]


def test_pim_restore_calls_rebuild_dry_run_unless_applied_and_prints_only_the_count_line(tmp_path, capfd):
    mirror = make_mirror(tmp_path)
    fake = tmp_path / "eri-pim"
    log = tmp_path / "calls.txt"
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\necho 'contact FN:Leaky Name needs care'\n"
                    "echo '1 people, 2 collections, 3 items restored'\n")
    fake.chmod(0o755)
    rc, gen, cfg = run_export(tmp_path, {"cc-alice": pim_cfg(mirror, restore=str(fake))})
    capfd.readouterr()
    assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "cc-alice"]) == 0
    out = capfd.readouterr().out
    assert "1 people, 2 collections, 3 items" in out and "Leaky" not in out
    assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "cc-alice", "--apply"]) == 0
    calls = log.read_text().splitlines()
    assert calls[0].endswith("--dry-run") and calls[0].startswith("rebuild ") and not calls[1].endswith("--dry-run")
    assert calls[0].split()[1].endswith("/contacts-calendar.zip")      # the zip, not the folder: rebuild reports the zip as an orphan file


# ----------------------------------------------------------------------------- finance
def finance_package(rows=2, tamper=False):
    act = "".join(json.dumps({"id": f"a{i}", "qty": "1.5"}) + "\n" for i in range(rows)).encode()
    settings = b"[]"
    man = {"format": fin_mod.FORMAT, "exported_at": "2026-01-01T00:00:00Z", "files": {
        "activities.ndjson": {"sha256": hashlib.sha256(act).hexdigest(), "rows": rows},
        "settings.json": {"sha256": hashlib.sha256(settings).hexdigest(), "rows": 0}}}
    if tamper:
        act += b'{"id": "evil"}\n'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(man))
        z.writestr("activities.ndjson", act)
        z.writestr("settings.json", settings)
    return {"format": fin_mod.FORMAT, "zip_base64": base64.b64encode(buf.getvalue()).decode(), "files": {}}


def fin_cfg(tmp, svc, **opt):
    return {"kind": "python", "path": str(MODS / "finance.py"), "scope": {"owner": "alice"},
            "options": {"url": svc.url + "/app/view/v1/native/portfolio/export", "person": "alice",
                        "headers_file": secret(tmp, "hdr.json", json.dumps({"Authorization": "Bearer SERVICE-SECRET-1"})), **opt}}


def test_finance_dumps_the_package_as_the_person_and_checks_it_against_its_own_manifest(tmp_path):
    svc = Svc({("POST", "/app/view/v1/native/portfolio/export"): js(finance_package())})
    try:
        rc, gen, _ = run_export(tmp_path, {"finance-alice": fin_cfg(tmp_path, svc)})
        assert rc == 0 and ex.verify_generation(str(gen)) == []
        d = gen / "finance-alice"
        assert sorted(p.name for p in d.iterdir()) == ["activities.ndjson", "manifest.json", "settings.json"]
        assert svc.seen[0]["headers"]["X-Brain-User"] == "alice" and svc.seen[0]["auth"] == "Bearer SERVICE-SECRET-1"
        assert "SERVICE-SECRET" not in (gen / "MANIFEST.json").read_text()
    finally:
        svc.close()


def test_finance_refuses_a_tampered_package_a_missing_route_a_loose_secret_file_and_plain_http_to_the_internet(tmp_path):
    svc = Svc({("POST", "/app/view/v1/native/portfolio/export"): js(finance_package(tamper=True))})
    try:
        rc, gen, _ = run_export(tmp_path, {"f": fin_cfg(tmp_path, svc)})
        assert rc == 1 and "does not match its manifest" in manifest(gen)["modules"]["f"]["error"]
        assert not (gen / "f").exists()                                                          # nothing left on disk
        cfg = fin_cfg(tmp_path, svc, url=svc.url + "/absent")
        rc, gen, _ = run_export(tmp_path, {"f": cfg})
        assert "route is not present" in manifest(gen)["modules"]["f"]["error"]
        loose = fin_cfg(tmp_path, svc)
        loose["options"]["headers_file"] = secret(tmp_path, "loose.json", "{}", 0o644)
        rc, gen, _ = run_export(tmp_path, {"f": loose})
        assert "mode 0600" in manifest(gen)["modules"]["f"]["error"]
        rc, gen, _ = run_export(tmp_path, {"f": fin_cfg(tmp_path, svc, url="http://example.com/x")})
        assert "plain http" in manifest(gen)["modules"]["f"]["error"]
    finally:
        svc.close()


@pytest.mark.skipif(not AGE, reason="age is not installed")
def test_finance_encrypts_at_rest_to_public_recipients_only(tmp_path):
    ident = tmp_path / "id.txt"
    subprocess.run([AGE_KEYGEN, "-o", str(ident)], check=True, capture_output=True)
    pub = [ln.split(": ")[1] for ln in ident.read_text().splitlines() if ln.startswith("# public key:")][0]
    rec = secret(tmp_path, "rec.txt", pub + "\n")
    svc = Svc({("POST", "/app/view/v1/native/portfolio/export"): js(finance_package())})
    try:
        rc, gen, _ = run_export(tmp_path, {"f": fin_cfg(tmp_path, svc, age_recipients_file=rec, age=AGE)})
        assert rc == 0 and ex.verify_generation(str(gen)) == []
        names = sorted(p.name for p in (gen / "f").iterdir())
        assert names == ["activities.ndjson.age", "manifest.json.age", "settings.json.age"]
        assert b"qty" not in (gen / "f" / "activities.ndjson.age").read_bytes()
        dec = subprocess.run([AGE, "-d", "-i", str(ident), str(gen / "f" / "activities.ndjson.age")], capture_output=True)
        assert b'"qty": "1.5"' in dec.stdout
        priv = secret(tmp_path, "priv.txt", ident.read_text())                                     # a private key is refused
        rc, gen, _ = run_export(tmp_path, {"f": fin_cfg(tmp_path, svc, age_recipients_file=priv, age=AGE)})
        assert rc == 1 and "private key" in manifest(gen)["modules"]["f"]["error"]
    finally:
        svc.close()


def test_finance_restore_validates_in_a_dry_run_and_refuses_to_apply_without_an_importer(tmp_path, capfd):
    svc = Svc({("POST", "/app/view/v1/native/portfolio/export"): js(finance_package())})
    imp = tmp_path / "imp.sh"
    imp.write_text(f"#!/bin/sh\necho \"$ERI_EXPORT_APPLY\" > {tmp_path}/imported\n")
    imp.chmod(0o755)
    try:
        cfgd = fin_cfg(tmp_path, svc)
        cfgd["restore"] = [sys.executable, "-I", str(MODS / "finance.py"), "restore"]
        rc, gen, cfg = run_export(tmp_path, {"f": cfgd})
        capfd.readouterr()
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "f"]) == 0
        assert "package valid, 2 files, 2 rows" in capfd.readouterr().out
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "f", "--apply"]) == 2   # no importer: refused
        cfgd["restore"] += ["--importer", str(imp)]
        Path(cfg).write_text(json.dumps({"dest": str(tmp_path / "out"), "modules": {"f": cfgd}}))
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "f"]) == 0
        assert not (tmp_path / "imported").exists()                                                  # dry run never calls it
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "f", "--apply"]) == 0
        assert (tmp_path / "imported").read_text().strip() == "1"
    finally:
        svc.close()


# ----------------------------------------------------------------------------- mail
MBOX = (b"From MAILER-DAEMON Thu, 01 Jan 2026 10:00:00 +0000\nSubject: one\n\nbody one\n>From the start of a line\n\n"
        b"From MAILER-DAEMON Thu, 01 Jan 2026 11:00:00 +0000\nSubject: two\n\nbody two\n\n")


def mail_routes(mbox=MBOX, said=2, boxes=None):
    boxes = boxes if boxes is not None else [
        {"id": "inbox-1", "owner_kind": "person", "mode": "full"},
        {"id": "idx-2", "owner_kind": "person", "mode": "index"},
        {"id": "live-3", "owner_kind": "person", "mode": "live"},
        {"id": "agent-4", "owner_kind": "agent", "mode": "full"}]
    nd = b'{"mid": "a"}\n{"mid": "b"}\n{"mid": "c"}\n'
    r = {("GET", "/v1/mail/mailboxes"): js({"mailboxes": boxes})}
    for b in boxes:
        r[("GET", f"/v1/mail/mailboxes/{b['id']}/usage")] = js({"mode": b["mode"], "messages": {"inbox-1": 2, "idx-2": 3}.get(b["id"], 0)})
    r[("POST", "/v1/mail/mailboxes/inbox-1/export")] = js({"export_id": "x" + "0" * 16, "format": "mbox", "messages": said})
    r[("GET", "/v1/mail/mailboxes/inbox-1/exports/x" + "0" * 16)] = lambda h, b: (200, mbox, "application/octet-stream")
    r[("POST", "/v1/mail/mailboxes/idx-2/export")] = js({"export_id": "x" + "1" * 16, "format": "ndjson", "messages": 3})
    r[("GET", "/v1/mail/mailboxes/idx-2/exports/x" + "1" * 16)] = lambda h, b: (200, nd, "application/octet-stream")
    return r


def mail_cfg(tmp, svc, **opt):
    return {"kind": "python", "path": str(MODS / "mail.py"), "opaque": ["mailboxes"], "scope": {"owner": "alice"},
            "options": {"base_url": svc.url, "token_file": secret(tmp, "tok", "TOKEN-ALICE-1"), "person": "alice", **opt}}


def test_mail_exports_each_mailbox_checks_the_counts_and_skips_agents_and_live_only(tmp_path):
    svc = Svc(mail_routes())
    try:
        rc, gen, _ = run_export(tmp_path, {"mail-alice": mail_cfg(tmp_path, svc)})
        assert rc == 0 and ex.verify_generation(str(gen)) == []
        d = gen / "mail-alice"
        assert (d / "mailboxes/inbox-1/mail.mbox").read_bytes() == MBOX and (d / "mailboxes/idx-2/index.jsonl").exists()
        rows = {r["mailbox"]: r for r in map(json.loads, (d / "mailboxes.jsonl").read_text().splitlines())}
        assert set(rows) == {"inbox-1", "idx-2", "live-3"} and rows["live-3"]["exported"] is False
        assert rows["inbox-1"]["format"] == "mbox" and rows["idx-2"]["format"] == "ndjson" and rows["inbox-1"]["messages"] == 2
        assert all(s["auth"] == "Bearer TOKEN-ALICE-1" for s in svc.seen) and "TOKEN-ALICE" not in (gen / "MANIFEST.json").read_text()
    finally:
        svc.close()


def test_mail_waits_out_the_export_rate_limit_and_reports_a_refused_credential(tmp_path):
    routes = mail_routes()
    hits = {"n": 0}
    ok_export = routes[("POST", "/v1/mail/mailboxes/inbox-1/export")]

    def limited(h, b):
        hits["n"] += 1
        return (429, b"{}", "application/json") if hits["n"] <= 2 else ok_export(h, b)
    routes[("POST", "/v1/mail/mailboxes/inbox-1/export")] = limited
    svc = Svc(routes)
    try:
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc, mailboxes=["inbox-1"], rate_wait_s=0)})
        assert rc == 0 and hits["n"] == 3
        hits["n"] = -99                                                                    # always limited
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc, mailboxes=["inbox-1"], rate_wait_s=0, rate_retries=1)})
        assert rc == 1 and "HTTP 429" in manifest(gen)["modules"]["m"]["error"]
    finally:
        svc.close()
    routes = mail_routes()
    routes[("GET", "/v1/mail/mailboxes")] = js({"error": {"code": "mail.person_only"}}, 403)   # a token that is not the person's own session
    svc = Svc(routes)
    try:
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc)})
        assert rc == 1 and "refused the credential (HTTP 403)" in manifest(gen)["modules"]["m"]["error"]
    finally:
        svc.close()


def test_mail_eml_bundle_unescapes_mboxrd_and_matches_the_message_count(tmp_path):
    svc = Svc(mail_routes())
    try:
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc, format="eml", mailboxes=["inbox-1"])})
        assert rc == 0
        eml = sorted((gen / "m/mailboxes/inbox-1/eml").iterdir())
        assert [p.name for p in eml] == ["000001.eml", "000002.eml"] and not (gen / "m/mailboxes/inbox-1/mail.mbox").exists()
        assert eml[0].read_bytes() == b"Subject: one\n\nbody one\nFrom the start of a line\n"
        assert eml[1].read_bytes() == b"Subject: two\n\nbody two\n"
    finally:
        svc.close()


def test_mail_dry_run_writes_counts_only_and_asks_for_no_export(tmp_path):
    svc = Svc(mail_routes())
    try:
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc, dry_run=True)})
        assert rc == 0
        files = sorted(p.relative_to(gen / "m").as_posix() for p in (gen / "m").rglob("*") if p.is_file())
        assert files == ["mailboxes.jsonl"]
        assert not [s for s in svc.seen if s["method"] == "POST"] and manifest(gen)["modules"]["m"]["counts"]["records"] == 3
    finally:
        svc.close()


def test_mail_fails_when_the_file_holds_fewer_messages_than_the_server_said(tmp_path):
    svc = Svc(mail_routes(said=5))
    try:
        rc, gen, _ = run_export(tmp_path, {"m": mail_cfg(tmp_path, svc)})
        assert rc == 1 and "holds 2 messages, the server says 5" in manifest(gen)["modules"]["m"]["error"]
        assert not (gen / "m").exists()
    finally:
        svc.close()


def test_mail_restore_plans_then_only_imports_when_applied(tmp_path, capfd):
    state = {"phase": "planned", "calls": []}

    def create(h, b):
        state["calls"].append("create")
        return 200, json.dumps({"id": "j1", "chunk_bytes": 64, "offset": 0}).encode(), "application/json"

    def chunk(h, b):
        state["calls"].append("chunk")
        return 200, b"{}", "application/json"

    def get(h, b):
        rep = {"new": 2, "duplicates": 0, "note": "text is ignored"}
        return 200, json.dumps({"id": "j1", "phase": state["phase"], "confirm_token": "tok", "report": rep}).encode(), "application/json"

    def start(h, b):
        state["calls"].append("start")
        state["phase"] = "done"
        return 200, b"{}", "application/json"
    routes = mail_routes()
    routes.update({("POST", "/v1/mail/import/uploads"): create, ("PUT", "/v1/mail/import/uploads/j1/chunk"): chunk,
                   ("POST", "/v1/mail/import/uploads/j1/plan"): js({}), ("GET", "/v1/mail/import/uploads/j1"): get,
                   ("POST", "/v1/mail/import/uploads/j1/start"): start, ("DELETE", "/v1/mail/import/uploads/j1"): js({"deleted": True})})
    svc = Svc(routes)
    try:
        cfgd = mail_cfg(tmp_path, svc, mailboxes=["inbox-1"])
        cfgd["restore"] = [sys.executable, "-I", str(MODS / "mail.py"), "restore", "--base-url", svc.url,
                           "--token-file", cfgd["options"]["token_file"]]
        rc, gen, cfg = run_export(tmp_path, {"m": cfgd})
        capfd.readouterr()
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "m"]) == 0
        out = capfd.readouterr().out
        assert "dry run" in out and "duplicates=0, new=2" in out and "text is ignored" not in out and "start" not in state["calls"]
        assert [s for s in svc.seen if s["method"] == "DELETE"]                                       # the staged upload was dropped
        assert ex.main(["restore", str(gen), "--config", str(cfg), "--module", "m", "--apply"]) == 0
        assert "start" in state["calls"]
    finally:
        svc.close()


# ----------------------------------------------------------------------------- brain
def brain_zip(errors=None, rows=2, declared=2, extra_rows=(), scopes=("alice", "agent-alice")):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("README.txt", "readme")
        z.writestr("memories.jsonl", "".join(json.dumps({"user_id": "alice", "text": f"m{i}"}) + "\n" for i in range(rows))
                   + "".join(json.dumps(r) + "\n" for r in extra_rows))
        z.writestr("profile.json", "[]")
        z.writestr("MANIFEST.json", json.dumps({"person": "alice", "scopes": list(scopes), "files": {"memories.jsonl": declared, "profile.json": 1},
                                                "errors": errors or {}, "skipped": {}}))
    return buf.getvalue()


def brain_cfg(tmp, svc, **opt):
    return {"kind": "python", "path": str(MODS / "brain.py"),
            "options": {"base_url": svc.url, "token_file": secret(tmp, "adm", "ADMIN-TOKEN-1"), "kind": "user", "id": "alice", **opt}}


def test_brain_unpacks_the_admin_export_and_declares_the_row_count(tmp_path):
    svc = Svc({("GET", "/v1/admin/export/user/alice"): lambda h, b: (200, brain_zip(), "application/zip")})
    try:
        rc, gen, _ = run_export(tmp_path, {"brain-alice": brain_cfg(tmp_path, svc)})
        assert rc == 0 and ex.verify_generation(str(gen)) == []
        d = gen / "brain-alice"
        assert sorted(p.name for p in d.iterdir()) == ["memories.jsonl", "profile.json", "source-README.txt", "source-manifest.json"]
        c = manifest(gen)["modules"]["brain-alice"]
        assert c["counts"]["records"] == 2 and c["counts"]["records_declared"] == 2 and c["restore"] == "none"
        assert svc.seen[0]["auth"] == "Bearer ADMIN-TOKEN-1" and not (d / ".download.zip").exists()
    finally:
        svc.close()


def test_brain_accepts_the_persons_own_agents_but_refuses_a_row_of_anybody_else(tmp_path):
    agent = {"user_id": "agent-alice", "text": "agent fact"}
    svc = Svc({("GET", "/v1/admin/export/user/alice"): lambda h, b: (200, brain_zip(rows=2, declared=3, extra_rows=[agent]), "application/zip")})
    try:
        rc, gen, _ = run_export(tmp_path, {"b": brain_cfg(tmp_path, svc)})
        assert rc == 0 and ex.verify_generation(str(gen)) == []
    finally:
        svc.close()
    other = {"user_id": "bob", "text": "not alice"}
    svc = Svc({("GET", "/v1/admin/export/user/alice"): lambda h, b: (200, brain_zip(rows=2, declared=3, extra_rows=[other]), "application/zip")})
    try:
        rc, gen, _ = run_export(tmp_path, {"b": brain_cfg(tmp_path, svc)})
        assert rc == 1 and "SCOPING" in manifest(gen)["modules"]["b"]["error"] and not (gen / "b").exists()
    finally:
        svc.close()


def test_brain_refuses_an_archive_with_failed_layers_a_wrong_row_count_or_a_hostile_name(tmp_path):
    for body, text in ((brain_zip(errors={"documents": "Unreachable"}), "incomplete"),
                       (brain_zip(rows=2, declared=3), "different number of rows")):
        svc = Svc({("GET", "/v1/admin/export/user/alice"): lambda h, b, body=body: (200, body, "application/zip")})
        try:
            rc, gen, _ = run_export(tmp_path, {"b": brain_cfg(tmp_path, svc)})
            assert rc == 1 and text in manifest(gen)["modules"]["b"]["error"] and not (gen / "b").exists()
        finally:
            svc.close()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.txt", "x")
    svc = Svc({("GET", "/v1/admin/export/user/alice"): lambda h, b: (200, buf.getvalue(), "application/zip")})
    try:
        rc, gen, _ = run_export(tmp_path, {"b": brain_cfg(tmp_path, svc)})
        assert "plain file name" in manifest(gen)["modules"]["b"]["error"] and not (tmp_path / "evil.txt").exists()
        rc, gen, _ = run_export(tmp_path, {"b": brain_cfg(tmp_path, svc, kind="admin")})
        assert rc == 1
    finally:
        svc.close()


def test_the_example_config_loads_and_names_every_module():
    cfg = json.loads((MODS / "example-config.json").read_text())
    assert sorted(cfg["modules"]) == ["brain-alice", "contacts-calendar-alice", "files-alice", "finance-alice", "mail-alice"]
    for name, m in cfg["modules"].items():
        assert m["kind"] == "python" and m["path"].startswith("/opt/")
