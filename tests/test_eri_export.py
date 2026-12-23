# SPDX-License-Identifier: MPL-2.0
"""scripts/eri-export.py: one export mechanism with a manifest, on invented data only."""
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "eri_export", Path(__file__).resolve().parents[1] / "scripts" / "eri-export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)


@pytest.fixture
def world(tmp_path):
    """A mirror tree (contacts), a command exporter (mail), a python exporter (brain), a config."""
    mirror = tmp_path / "mirror"
    (mirror / "books").mkdir(parents=True)
    (mirror / "books" / "alice.vcf").write_text("BEGIN:VCARD\nFN:Test One\nEND:VCARD\nBEGIN:VCARD\nFN:Test Two\nEND:VCARD\n")
    cmd = tmp_path / "mail_cmd.py"
    cmd.write_text(
        "import os, json\nout = os.environ['ERI_EXPORT_OUT']\n"
        "open(os.path.join(out, 'inbox.jsonl'), 'w').write(json.dumps({'owner': 'alice', 'subject': 'hi'}) + '\\n')\n")
    plug = tmp_path / "brain_plugin.py"
    plug.write_text(
        "import os, json\n"
        "def export(out, options):\n"
        "    rows = [{'user_id': 'alice', 'text': 'a'}, {'user_id': 'alice', 'text': 'b'}]\n"
        "    open(os.path.join(out, 'memories.jsonl'), 'w').write(''.join(json.dumps(r) + '\\n' for r in rows))\n"
        "    return {'records': 2, 'version': '7'}\n")
    cfg = {"dest": str(tmp_path / "out"), "keep": 2, "modules": {
        "contacts": {"kind": "tree", "source": str(mirror), "restore": [sys.executable, "-c", "pass"]},
        "mail": {"kind": "command", "command": [sys.executable, str(cmd)], "scope": {"owner": "alice"}},
        "brain": {"kind": "python", "path": str(plug), "scope": {"owner": "alice"}}}}
    cfgp = tmp_path / "export.json"
    cfgp.write_text(json.dumps(cfg))
    return tmp_path, cfg, cfgp


@pytest.fixture(autouse=True)
def ticking_clock(monkeypatch):
    """Each call of the export clock is one second later: no sleeping, no collisions, whatever other tests patch."""
    import datetime as dt
    state = {"t": dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)}

    def now():
        state["t"] += dt.timedelta(seconds=2)
        return state["t"]
    monkeypatch.setattr(ex, "now_utc", now)


def run(cfgp, *extra):
    return ex.main(["run", "--config", str(cfgp), *extra])


def latest(tmp):
    return (tmp / "out" / "latest").resolve()


def test_run_all_writes_manifest_and_verifies(world):
    tmp, _, cfgp = world
    assert run(cfgp) == 0
    gen = latest(tmp)
    man = json.loads((gen / "MANIFEST.json").read_text())
    assert set(man["modules"]) == {"contacts", "mail", "brain"}
    assert man["modules"]["contacts"]["counts"]["records"] == 2
    assert man["modules"]["brain"]["version"] == "7"
    assert man["modules"]["contacts"]["restore"] == "hook" and man["modules"]["mail"]["restore"] == "none"
    assert "Test One" not in (gen / "MANIFEST.json").read_text()      # no content in the manifest
    assert ex.verify_generation(str(gen)) == []
    assert ex.main(["verify", str(gen)]) == 0


def test_one_module_only(world):
    tmp, _, cfgp = world
    assert run(cfgp, "--module", "mail") == 0
    man = json.loads((latest(tmp) / "MANIFEST.json").read_text())
    assert list(man["modules"]) == ["mail"]


def test_unknown_module_is_usage_error(world):
    _, _, cfgp = world
    assert run(cfgp, "--module", "nope") == 2


def test_permissions(world):
    tmp, _, cfgp = world
    run(cfgp)
    gen = latest(tmp)
    assert stat.S_IMODE(os.stat(gen).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(gen / "MANIFEST.json").st_mode) == 0o600


def test_content_hash_is_stable(world):
    tmp, _, cfgp = world
    run(cfgp)
    a = json.loads((latest(tmp) / "MANIFEST.json").read_text())["content_sha256"]
    run(cfgp)
    b = json.loads((latest(tmp) / "MANIFEST.json").read_text())["content_sha256"]
    assert a == b


def test_retention_keeps_n(world):
    tmp, _, cfgp = world
    for _ in range(3):
        run(cfgp)
    gens = [p for p in (tmp / "out").iterdir() if p.name[0].isdigit()]
    assert len(gens) == 2


def test_failing_module_does_not_block_others(world):
    tmp, cfg, cfgp = world
    cfg["modules"]["mail"]["command"] = [sys.executable, "-c", "raise SystemExit(3)"]
    cfgp.write_text(json.dumps(cfg))
    assert run(cfgp) == 1
    gen = latest(tmp)
    man = json.loads((gen / "MANIFEST.json").read_text())
    assert man["modules"]["mail"]["status"] == "error" and man["modules"]["brain"]["status"] == "ok"
    assert not (gen / "mail").exists()
    assert any("mail" in p for p in ex.verify_generation(str(gen)))   # a failed module is reported on every verify


def test_scope_violation_fails_module(world):
    tmp, cfg, cfgp = world
    plug = Path(cfg["modules"]["brain"]["path"])
    plug.write_text(plug.read_text().replace("'user_id': 'alice', 'text': 'b'", "'user_id': 'bob', 'text': 'b'"))
    assert run(cfgp) == 1
    man = json.loads((latest(tmp) / "MANIFEST.json").read_text())
    assert "SCOPING" in man["modules"]["brain"]["error"] and not (latest(tmp) / "brain").exists()


def test_declared_records_mismatch(world):
    tmp, cfg, cfgp = world
    plug = Path(cfg["modules"]["brain"]["path"])
    plug.write_text(plug.read_text().replace("'records': 2", "'records': 3"))
    assert run(cfgp) == 1


def test_verify_detects_tampering_missing_and_orphans(world):
    tmp, _, cfgp = world
    run(cfgp)
    gen = latest(tmp)
    (gen / "contacts" / "books" / "alice.vcf").write_text("BEGIN:VCARD\nEND:VCARD\n")
    assert any("sha256" in p for p in ex.verify_generation(str(gen)))
    (gen / "mail" / "inbox.jsonl").unlink()
    assert any("missing" in p for p in ex.verify_generation(str(gen)))
    (gen / "brain" / "extra.txt").write_text("x")
    assert any("not in the manifest" in p for p in ex.verify_generation(str(gen)))


def test_verify_repeats_scoping_after_manifest_realigned(world):
    tmp, _, cfgp = world
    run(cfgp)
    gen = latest(tmp)
    f = gen / "brain" / "memories.jsonl"
    f.write_text(f.read_text() + json.dumps({"user_id": "bob"}) + "\n")
    man = json.loads((gen / "MANIFEST.json").read_text())
    e = man["modules"]["brain"]
    fe = e["files"][0]
    fe.update(bytes=f.stat().st_size, sha256=ex.sha256_file(str(f)), records=3)
    e["counts"]["records"] = 3
    man["content_sha256"] = ex.content_hash(man["modules"])
    (gen / "MANIFEST.json").write_text(json.dumps(man))
    assert any("SCOPING" in p for p in ex.verify_generation(str(gen)))


def test_verify_rejects_unsafe_manifest_path(world):
    tmp, _, cfgp = world
    run(cfgp)
    gen = latest(tmp)
    man = json.loads((gen / "MANIFEST.json").read_text())
    man["modules"]["mail"]["files"][0]["path"] = "../../etc/passwd"
    man["content_sha256"] = ex.content_hash(man["modules"])
    (gen / "MANIFEST.json").write_text(json.dumps(man))
    assert any("unsafe" in p for p in ex.verify_generation(str(gen)))


def test_verify_max_age(world):
    tmp, _, cfgp = world
    run(cfgp)
    assert any("too old" in p for p in ex.verify_generation(str(latest(tmp)), max_age_h=1))   # the clock says 2026-01
    assert not any("too old" in p for p in ex.verify_generation(str(latest(tmp)), max_age_h=10 ** 6))


def test_malformed_vcf_fails_module(world):
    tmp, cfg, cfgp = world
    (Path(cfg["modules"]["contacts"]["source"]) / "books" / "bad.vcf").write_text("BEGIN:VCARD\nFN:x\n")
    assert run(cfgp) == 1


def test_symlink_in_source_is_refused(world):
    tmp, cfg, cfgp = world
    os.symlink("/etc/hostname", Path(cfg["modules"]["contacts"]["source"]) / "link")
    assert run(cfgp) == 1


def test_command_output_never_in_manifest(world):
    tmp, cfg, cfgp = world
    cfg["modules"]["mail"]["command"] = [sys.executable, "-c", "import sys; print('SECRET-TOKEN'); sys.exit(1)"]
    cfgp.write_text(json.dumps(cfg))
    run(cfgp)
    assert "SECRET-TOKEN" not in (latest(tmp) / "MANIFEST.json").read_text()


def test_restore_hook_dry_run_apply_and_none(world, capsys):
    tmp, cfg, cfgp = world
    marker = tmp / "marker.txt"
    cfg["modules"]["contacts"]["restore"] = [
        sys.executable, "-c",
        f"import os; open({str(marker)!r}, 'w').write(os.environ['ERI_EXPORT_APPLY'] + os.path.basename(os.environ['ERI_EXPORT_MODULE_DIR']))"]
    cfgp.write_text(json.dumps(cfg))
    run(cfgp)
    gen = str(latest(tmp))
    assert ex.main(["restore", gen, "--config", str(cfgp), "--module", "contacts"]) == 0
    assert marker.read_text() == "0contacts"
    assert ex.main(["restore", gen, "--config", str(cfgp), "--module", "contacts", "--apply"]) == 0
    assert marker.read_text() == "1contacts"
    assert ex.main(["restore", gen, "--config", str(cfgp), "--module", "mail"]) == 1
    assert "not re-importable" in capsys.readouterr().out


def test_restore_refuses_a_generation_that_does_not_verify(world):
    tmp, _, cfgp = world
    run(cfgp)
    gen = latest(tmp)
    (gen / "mail" / "inbox.jsonl").write_text("{}\n")
    assert ex.main(["restore", str(gen), "--config", str(cfgp), "--module", "contacts"]) == 1


def test_bad_config(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"modules": {"Bad Name": {"kind": "tree"}}}))
    assert ex.main(["run", "--config", str(p), "--dest", str(tmp_path / "o")]) == 2
    p.write_text(json.dumps({"modules": {"x": {"kind": "magic"}}}))
    assert ex.main(["list", "--config", str(p)]) == 2
