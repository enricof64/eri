# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/privacy-guard: the engine that keeps personal data out of commits.

Every value below is INVENTED. Some are shaped like real ones on purpose (the
generic rules must fire on them); this file is allowlisted for the generic
rules in .privacy-guard.json, never for the personal blocklist.
"""
import importlib.util
import io
import os
import subprocess
import sys
from contextlib import redirect_stderr
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent.parent / "scripts" / "privacy-guard"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pg = _load("privacy_guard")
bf = _load("build_fingerprints")

SALT = b"0123456789abcdef-test-salt-not-real"
CFG = pg.Config(allow=[], skip=list(pg.DEFAULT_SKIP))


def rules(line):
    return pg.generic_findings(line)


# ── generic rules ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("line,rule", [
    ('HOST = "192.168.7.42"', "private-ip"),
    ("ssh admin@10.20.30.40", "private-ip"),
    ("tailscale peer 100.71.22.33", "private-ip"),
    ('to = "giulia.verdi@fastmail.fr"', "email"),
    ("call +39 347 812 6614 tomorrow", "phone"),
    ("tel: 06 71 82 93 14", "phone"),
    ("cell 347 812 6614", "phone"),
    ('GROUP = "120363041122334455@g.us"', "whatsapp-jid"),
    ('peer = "393478126614@s.whatsapp.net"', "whatsapp-jid"),
    ("home = 45.07123, 7.68654", "coordinates"),
    ('{"lat": 45.0712, "lon": 7.6865}', "coordinates"),
    ("cp /mnt/user/Documents/tax/2025.pdf .", "host-path"),
    ("see /mnt/cache/projects/x/notes/private.md", "host-path"),
    ("Giulia compleanno 14/03/1987", "birthdate"),
    ('{"name": "Marco", "birthday": "1979-11-02"}', "birthdate"),
])
def test_generic_rule_fires(line, rule):
    assert rule in rules(line)


@pytest.mark.parametrize("line", [
    'BLOCKED = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"]',
    'DOC_IP = "192.0.2.10"  # TEST-NET-1',
    "listen 127.0.0.1:8080 and 0.0.0.0",
    "gateway 192.168.0.1, broadcast 192.168.0.255",
    "version 10.2.3.4.5",
    'mail = "alice@example.com", "bob@example.org", "ops@acme.test"',
    "noreply@github.com 1234+octo@users.noreply.github.com git@github.com:owner/repo",
    "https://user:token@github.com/owner/repo",
    "+1 555 0100 and +1-202-555-0143",
    "+33 6 39 98 12 34 and 06 39 98 00 02",
    "+39 000 123 4567",
    "+39 333 1234567",
    "0000000199 00000 n",
    "id 1729700000123 ts 20261023101500",
    '"1234567890@g.us" 5550000000@s.whatsapp.net',
    "vector = [0.1234, -0.5678, 0.9012, 0.3456]",
    "point 1.5000, 2.2500",
    '{"lat": 45.0, "lon": 7.5}',
    "mount /mnt/user/appdata/eri/secrets/connectors and /mnt/cache/appdata/x",
    "/boot/config/plugins/compose.manager/projects/demo/docker-compose.yml",
    "Alice birthday 1990-01-01",
    "born on 2026-09-06 (a future date)",
    "3/4 of the year, version 1.5",
    "nessuna app esclusa né codice mascherato",
])
def test_generic_rule_quiet(line):
    assert rules(line) == []


def test_allow_marker_and_config():
    cfg = pg.Config(allow=[({"private-ip"}, ["tests/*"])], skip=[])
    line = 'HOST = "192.168.7.42"'
    assert pg.scan_line("tests/test_x.py", 1, line, cfg, None) == []
    assert [f.rule for f in pg.scan_line("app/x.py", 1, line, cfg, None)] == ["private-ip"]
    assert pg.scan_line("app/x.py", 1, line + "  # privacy-guard: allow", cfg, None) == []


# ── fingerprints ────────────────────────────────────────────────────────────

def blocklist(*pairs):
    entries, _, _ = bf.fingerprint(SALT, pairs)
    return pg.Blocklist(SALT, entries, pg.salt_check(SALT))


BL = blocklist(("contact", "Élodie Marchetti"), ("phone", "+39 347 812 6614"),
               ("manual", "examplecorp.io"), ("manual", "192.168.7.42"),
               ("whatsapp", "120363041122334455"), ("manual", "Via dei Tigli 14"))


@pytest.mark.parametrize("line,cat", [
    ('name = "elodie MARCHETTI"', "contact"),          # case and accents do not matter
    ("Marchetti, Élodie", None),                       # order matters for free text…
    ("contact: Elodie Marchetti (sister)", "contact"),
    ('"tel": "00393478126614"', "phone"),               # any spelling of the number
    ("347-812-66-14", "phone"),
    ("393478126614@s.whatsapp.net", "phone"),
    ("https://assist.examplecorp.io/app", "manual"),       # a subdomain of a listed domain
    ("ping 192.168.7.42", "manual"),
    ("ping 192.168.7.420", None),
    ("chat 120363041122334455@g.us", "whatsapp"),
    ("via dei tigli 14, Torino", "manual"),
    ("Alice Example lives at 1 Main St", None),
])
def test_fingerprint_match(line, cat):
    assert BL.match(line) == cat


def test_contact_names_are_stored_both_ways():
    bl = blocklist(*[("contact", n) for n in bf._name("Élodie", "", "Marchetti")])
    assert bl.match("Marchetti Elodie") == "contact"
    assert list(bf._name("Luca")) == []                 # one word alone is never stored


def test_fingerprint_wins_over_allowlists():
    cfg = pg.Config(allow=[({"*"}, ["*"])], skip=["*"])
    out = pg.scan_line("docs/x.md", 3, "ask Elodie Marchetti  # privacy-guard: allow", cfg, BL)
    assert [f.rule for f in out] == ["fingerprint:contact"]


def test_file_contents_never_contain_values(tmp_path):
    out = tmp_path / "fp.txt"
    bf.write_out(str(out), BL.entries, BL.check)
    text = out.read_text()
    assert "marchetti" not in text.lower() and "8126614" not in text and "examplecorp" not in text
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    entries, check = pg.parse_fingerprints(text)
    assert entries == BL.entries and check == pg.salt_check(SALT)


def test_wrong_salt_is_a_warning_not_a_silent_pass(tmp_path):
    fp = tmp_path / "fp.txt"
    bf.write_out(str(fp), BL.entries, BL.check)
    (tmp_path / "salt").write_text("another-salt-of-sufficient-length\n")
    bl, warn = pg.load_blocklist(str(fp), str(tmp_path / "salt"), env={})
    assert bl is None and "salt" in warn
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    bl, warn = pg.load_blocklist(str(fp), str(tmp_path / "salt"), env={})
    assert warn == "" and bl.match("Elodie Marchetti") == "contact"


def test_empty_blocklist_warns(tmp_path):
    fp = tmp_path / "fp.txt"
    bf.write_out(str(fp), {}, pg.salt_check(SALT))
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    bl, warn = pg.load_blocklist(str(fp), str(tmp_path / "salt"), env={})
    assert bl is None and "empty" in warn


def test_blocklist_never_comes_from_environment_values(tmp_path):
    # the old CI-secret variables must not be honoured: fingerprints stay on the machine
    env = {"PRIVACY_GUARD_FINGERPRINTS_DATA": "x", "PRIVACY_GUARD_SALT": SALT.decode(),
           pg.ENV_FINGERPRINTS: str(tmp_path / "none.txt")}
    bl, warn = pg.load_blocklist(env=env)
    assert bl is None and "not found" in warn


def test_home_variable_locates_the_files(tmp_path):
    bf.write_out(str(tmp_path / "fingerprints.txt"), BL.entries, BL.check)
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    bl, warn = pg.load_blocklist(env={pg.ENV_HOME: str(tmp_path)})
    assert warn == "" and bl.match("Elodie Marchetti") == "contact"


def test_phone_whole_number_and_tail():
    keys = dict(pg.entry_keys("+39 347 812 6614"))
    assert keys == {"t": "478126614", "p": "393478126614"}
    assert BL.match("0039 347 812 6614") == "phone"


def test_config_refuses_unknown_keys():
    with pytest.raises(ValueError):
        pg.Config.from_text('{"allow": [], "fingerprints": ["0123456789abcdef"]}')
    assert pg.Config.from_text('{"_comment": "x", "allow": [], "skip_paths": []}').allow == []


def test_missing_blocklist_warns(tmp_path):
    bl, warn = pg.load_blocklist(str(tmp_path / "none.txt"), env={})
    assert bl is None and "NOT checked" in warn


# ── generator sources ──────────────────────────────────────────────────────

def test_manual_file_categories_and_comments():
    got = list(bf.from_manual(["# a comment", "", "contact: Marco Bianchi", "examplecorp.io  # domain",
                               "phone: +33 6 71 82 93 14"]))
    assert got == [("contact", "Marco Bianchi"), ("manual", "examplecorp.io"), ("phone", "+33 6 71 82 93 14")]


def test_multiword_categories_skip_single_words():
    entries, per_cat, skipped = bf.fingerprint(SALT, [("customer", "Luna"), ("customer", "Luna Ferri"),
                                                      ("manual", "examplecorp"), ("company", "Acme")])
    bl = pg.Blocklist(SALT, entries)
    assert skipped == 2 and bl.match("Luna Ferri") == "customer" and bl.match("Luna") is None
    assert bl.match("examplecorp") == "manual"            # the manual source may list one word


def _plugin(d, name, body, mode=0o755):
    p = d / name
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(mode)
    return p


def test_sources_plugins_parts_and_failures(tmp_path):
    src, parts = tmp_path / "sources.d", tmp_path / "parts"
    src.mkdir()
    _plugin(src, "10-ok", "printf 'contact\\tElodie Marchetti\\nphone\\t+39 347 812 6614\\n'; echo 'pg: 2 rows' >&2; echo 'Elodie' >&2")
    flaky = _plugin(src, "20-flaky", "printf 'customer\\tOttavia Brunelleschi\\n'")
    _plugin(src, "30-off", "printf 'customer\\tNever Stored\\n'", mode=0o644)
    logs = []
    check = pg.salt_check(SALT)
    entries, status = bf.build_from_sources(SALT, check, str(src), str(parts), log=logs.append)
    bl = pg.Blocklist(SALT, entries)
    assert bl.match("Elodie Marchetti") == "contact" and bl.match("Ottavia Brunelleschi") == "customer"
    assert bl.match("Never Stored") is None and status["30-off"]["state"] == "disabled"
    assert not any("Elodie" in m for m in logs)          # stderr without `pg:` is never shown
    assert any("pg: 2 rows" in m for m in logs) and oct((parts / "10-ok.fp").stat().st_mode & 0o777) == "0o600"
    flaky.write_text("#!/bin/sh\nexit 7\n")           # fails tonight: yesterday's part is kept
    entries, status = bf.build_from_sources(SALT, check, str(src), str(parts), log=logs.append)
    assert pg.Blocklist(SALT, entries).match("Ottavia Brunelleschi") == "customer"
    assert status["20-flaky"]["state"].startswith("error")
    flaky.chmod(0o644)                                  # disabled: its fingerprints go away
    entries, _ = bf.build_from_sources(SALT, check, str(src), str(parts), log=logs.append)
    assert pg.Blocklist(SALT, entries).match("Ottavia Brunelleschi") is None


# ── end to end on a real repository ────────────────────────────────────────

def _git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, **kw)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    r.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "dev@example.com")
    _git(r, "config", "user.name", "Dev")
    (r / "README.md").write_text("hello\n")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "init")
    fp = tmp_path / "fp.txt"
    bf.write_out(str(fp), BL.entries, BL.check)
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    monkeypatch.setenv(pg.ENV_FINGERPRINTS, str(fp))
    monkeypatch.setenv(pg.ENV_SALT_FILE, str(tmp_path / "salt"))
    return r


def _main(*args):
    err = io.StringIO()
    with redirect_stderr(err):
        code = pg.main(list(args))
    return code, err.getvalue()


def test_staged_blocks_and_never_prints_the_value(repo):
    (repo / "test_x.py").write_text('BIRTHDAYS = {"Elodie Marchetti": "03-14"}\n')
    _git(repo, "add", ".")
    code, err = _main("scan", "--staged", "--repo", str(repo), "--no-gitleaks")
    assert code == 1
    assert "test_x.py:1" in err and "fingerprint:contact" in err
    assert "marchetti" not in err.lower()


def test_staged_clean_passes(repo):
    (repo / "x.py").write_text('USER = "alice@example.com"\nHOST = "192.0.2.10"\n')
    _git(repo, "add", ".")
    assert _main("scan", "--staged", "--repo", str(repo), "--no-gitleaks")[0] == 0


def test_range_sees_a_value_added_then_removed(repo):
    (repo / "a.md").write_text("ping 192.168.7.42\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add")
    (repo / "a.md").write_text("ping 192.0.2.1\n")
    _git(repo, "commit", "-qam", "remove")
    code, err = _main("scan", "--range", "HEAD~2..HEAD", "--repo", str(repo), "--no-gitleaks")
    assert code == 1 and "a.md:1" in err and "commit" in err


def test_commit_message_is_scanned(repo):
    (repo / "b.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "fix for Elodie Marchetti")
    code, err = _main("scan", "--range", "HEAD~1..HEAD", "--repo", str(repo), "--no-gitleaks")
    assert code == 1 and "commit message" in err


def test_pre_push_stdin(repo, monkeypatch):
    head0 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "c.txt").write_text("call 00393478126614\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "c")
    head1 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {head1} refs/heads/main {head0}\n"))
    code, err = _main("scan", "--pre-push", "origin", "--repo", str(repo), "--no-gitleaks")
    assert code == 1 and "fingerprint:phone" in err
    # a new branch: everything not on the remote (no remote here: all of it)
    assert pg.pre_push_revs(f"refs/heads/x {head1} refs/heads/x {pg.NULL_SHA}\n", "origin") == \
        [[head1, "--not", "--remotes=origin"]]
    assert pg.pre_push_revs(f"(delete) {pg.NULL_SHA} refs/heads/x {head1}\n", "origin") == []
    # an existing branch: what the remote has on ANY of its branches is not sent again
    assert pg.pre_push_revs(f"refs/heads/x {head1} refs/heads/x {head0}\n", "origin") == \
        [[head1, "--not", head0, "--remotes=origin"]]
    assert pg.pre_push_revs(f"refs/heads/x {head1} refs/heads/x {head0}\n", "https://forge.example.com/r.git") == \
        [[head1, "--not", head0]]


def test_pre_push_skips_commits_already_on_the_remote(repo, monkeypatch):
    _git(repo, "checkout", "-qb", "feature")
    (repo / "f.txt").write_text("clean\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "f")
    feature0 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", "main")
    (repo / "m.txt").write_text("call 00393478126614\n")   # already published on the remote's main
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "m")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/feature", feature0)
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "--no-edit", "main")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/feature {head} refs/heads/feature {feature0}\n"))
    code, err = _main("scan", "--pre-push", "origin", "--repo", str(repo), "--no-gitleaks")
    assert code == 0, err


def test_worktree_includes_untracked_files(repo):
    (repo / "new.txt").write_text("examplecorp.io\n")
    code, err = _main("scan", "--worktree", "--repo", str(repo), "--no-gitleaks")
    assert code == 1 and "new.txt:1" in err


def test_require_gitleaks_fails_without_it(repo, monkeypatch):
    (repo / "d.txt").write_text("ok\n")
    _git(repo, "add", ".")
    monkeypatch.setattr(pg, "find_gitleaks", lambda env=None: None)
    assert _main("scan", "--staged", "--repo", str(repo), "--require-gitleaks")[0] == 2


def test_cli_is_runnable_standalone(repo):
    r = subprocess.run([sys.executable, str(DIR / "privacy_guard.py"), "scan", "--patch", "-", "--no-gitleaks",
                        "--repo", str(repo)], input="+++ b/x.md\n@@ -0,0 +1 @@\n+call 00393478126614\n",
                       capture_output=True, text=True, env={**os.environ})
    assert r.returncode == 1 and "x.md:1" in r.stderr and "8126614" not in r.stderr


def test_config_rev_ignores_a_widened_work_tree_config(repo):
    (repo / "x.md").write_text("ssh 10.20.30.40\n")
    (repo / ".privacy-guard.json").write_text('{"allow": [{"rules": ["*"], "paths": ["*"]}]}')
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "widen")
    rng = "HEAD~1..HEAD"
    assert _main("scan", "--range", rng, "--repo", str(repo), "--no-gitleaks")[0] == 0
    code, err = _main("scan", "--range", rng, "--repo", str(repo), "--no-gitleaks", "--config-rev", "HEAD~1")
    assert code == 1 and "private-ip" in err


def test_range_accepts_not_remotes(repo):
    (repo / "y.md").write_text("ssh 10.20.30.40\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "y")
    code, err = _main("scan", "--range=HEAD --not --remotes", "--repo", str(repo), "--no-gitleaks")
    assert code == 1 and "y.md:1" in err


def test_no_generic_and_ignored_categories():
    cfg = pg.Config(allow=[], skip=[], generic=False, ignore_categories={"manual"})
    assert pg.scan_line("x.py", 1, "ssh 10.20.30.40 examplecorp.io", cfg, BL) == []
    assert [f.rule for f in pg.scan_line("x.py", 1, "Elodie Marchetti", cfg, BL)] == ["fingerprint:contact"]


# ── noise filter, ignore list, machine policy for vendored files ───────────

NOISE = bf.Noise(stopwords={"di", "de", "la", "inc", "the"}, common={"apple", "pasqua", "lunedi", "beta",
                                                                       "test", "macchina", "caffe", "del"})


@pytest.mark.parametrize("cat,value,why", [
    ("contact", "E F", "short"),                         # initials only
    ("contact", "Marco R", "short"),                     # a word and an initial
    ("manual", "AB", "short"),                           # under 3 characters
    ("company", "Apple Inc", "common"),                  # only common words
    ("calendar", "Lunedì di Pasqua 2026", "common"),     # common words and a number
    ("customer", "Beta Test", "common"),
    ("customer", "macchina del caffè", "common"),
    ("contact", "Beta Test", ""),                     # contacts: only stopwords count as common
    ("contact", "Élodie Marchetti", ""),
    ("customer", "Ottavia Brunelleschi", ""),
    ("customer", "apple.test@examplecorp.io", ""),         # an e-mail is never "common"
    ("address", "Via Pasqua 12", ""),                    # nor an address
    ("phone", "+39 347 812 6614", ""),
])
def test_noise_filter(cat, value, why):
    assert NOISE.reason(cat, value, bf.keys_for(cat, value)) == why


def test_noise_filter_counts_and_protects_manual_words():
    noise = bf.Noise(stopwords=set(NOISE.stopwords), common=set(NOISE.common), protected={"pasqua"})
    dropped = {}
    entries, _, _ = bf.fingerprint(SALT, [("calendar", "Lunedi di Pasqua"), ("company", "Apple Inc"),
                                          ("contact", "E F"), ("contact", "Elodie Marchetti")], noise, dropped)
    bl = pg.Blocklist(SALT, entries)
    assert dropped == {"common": 1, "short": 1}
    assert bl.match("lunedi di pasqua") == "calendar"    # "pasqua" is a one-word manual value
    assert bl.match("Apple Inc") is None and bl.match("Elodie Marchetti") == "contact"


def test_ignore_list_drops_values_from_sources_and_kept_parts(tmp_path):
    ign = tmp_path / "ignore.txt"
    ign.write_text("# false positives\ncustomer: Ottavia Brunelleschi\n+39 347 812 6614\n")
    noise = bf.Noise(ignored=bf.ignore_digests(SALT, [str(ign)]))
    src, parts = tmp_path / "sources.d", tmp_path / "parts"
    src.mkdir()
    _plugin(src, "10-crm", "printf 'customer\\tOttavia Brunelleschi\\ncustomer\\tLuna Ferri\\n"
                           "phone\\t0039 347 812 6614\\n'")
    check = pg.salt_check(SALT)
    entries, status = bf.build_from_sources(SALT, check, str(src), str(parts), log=lambda m: None, noise=noise)
    bl = pg.Blocklist(SALT, entries)
    assert bl.match("Ottavia Brunelleschi") is None and bl.match("347 812 6614") is None
    assert bl.match("Luna Ferri") == "customer" and status["10-crm"]["dropped"]["ignored"] >= 2
    # a part written before the value was ignored loses it at the next merge, even if the source fails
    stale = bf.fingerprint(SALT, [("customer", "Ottavia Brunelleschi"), ("customer", "Luna Ferri")])[0]
    bf.write_out(str(parts / "10-crm.fp"), stale, check)
    (src / "10-crm").write_text("#!/bin/sh\nexit 3\n")
    entries, _ = bf.build_from_sources(SALT, check, str(src), str(parts), log=lambda m: None, noise=noise)
    bl = pg.Blocklist(SALT, entries)
    assert bl.match("Ottavia Brunelleschi") is None and bl.match("Luna Ferri") == "customer"


def test_manual_plugin_is_not_filtered(tmp_path):
    src, parts = tmp_path / "sources.d", tmp_path / "parts"
    src.mkdir()
    _plugin(src, "10-manual", "printf 'company\\tApple Inc\\n'")
    _plugin(src, "20-crm", "printf 'company\\tApple Inc\\n'")
    entries, status = bf.build_from_sources(SALT, pg.salt_check(SALT), str(src), str(parts),
                                            log=lambda m: None, noise=NOISE)
    assert pg.Blocklist(SALT, entries).match("Apple Inc") == "company"
    assert status["20-crm"]["dropped"] == {"common": 1} and status["10-manual"]["dropped"] == {}


def test_generator_cli_with_word_lists(tmp_path):
    (tmp_path / "manual.txt").write_text("contact: Elodie Marchetti\ncompany: Apple Inc\n")
    (tmp_path / "ignore.txt").write_text("Elodie Marchetti\n")
    (tmp_path / "stop.txt").write_text("inc\n")
    (tmp_path / "common.txt").write_text("# words\napple\n")
    out = tmp_path / "fp.txt"
    with redirect_stderr(io.StringIO()):
        code = bf.main(["--salt-file", str(tmp_path / "salt"), "--new-salt", "--out", str(out),
                        "--manual", str(tmp_path / "manual.txt"), "--ignore", str(tmp_path / "ignore.txt"),
                        "--stopwords", str(tmp_path / "stop.txt"), "--common-words", str(tmp_path / "common.txt")])
    assert code == 0
    bl, _ = pg.load_blocklist(str(out), str(tmp_path / "salt"))
    assert bl.match("Elodie Marchetti") is None          # ignored
    assert bl.match("Apple Inc") == "company"            # a direct manual value is never "common"


@pytest.mark.parametrize("path,hit", [
    ("web/static/mermaid.tiny.js", False), ("a/b/vendor/d3/d3.js", False), ("vendor/x.js", False),
    ("app.min.js", False), ("LICENSE", False), ("docs/LICENSE", True), ("src/app.py", True),
])
def test_fp_skip_globs(path, hit):
    cfg = pg.Config(allow=[], skip=[], fp_skip=[pg.parse_fp_skip(g) for g in
                    ("**/*.min.js", "**/static/*tiny*.js", "**/vendor/**", "LICENSE=contact")])
    got = [f.rule for f in pg.scan_line(path, 1, "by Elodie Marchetti", cfg, BL)]
    assert got == (["fingerprint:contact"] if hit else [])


def test_fp_skip_keeps_generic_rules_and_other_categories():
    cfg = pg.Config(allow=[], skip=[], fp_skip=[pg.parse_fp_skip("LICENSE=contact")])
    got = [f.rule for f in pg.scan_line("LICENSE", 1, "Elodie Marchetti +39 347 812 6614", cfg, BL)]
    assert got == ["fingerprint:phone", "phone"]          # only the contact hit is skipped there
    cfg = pg.Config(allow=[], skip=[], fp_skip=[pg.parse_fp_skip("**/vendor/**")])
    assert [f.rule for f in pg.scan_line("vendor/a.js", 1, 'ip = "10.20.30.40"', cfg, BL)] == ["private-ip"]


def test_fp_skip_cli_flag(repo):
    (repo / "vendor").mkdir()
    (repo / "vendor" / "lib.min.js").write_text("x='Elodie Marchetti'\n")
    (repo / "app.py").write_text("x = 'Elodie Marchetti'\n")
    code, err = _main("scan", "--files", str(repo / "vendor" / "lib.min.js"), str(repo / "app.py"),
                      "--repo", str(repo), "--fp-skip", "**/vendor/**")
    assert code == 1 and "app.py:1" in err and "lib.min.js" not in err
    code, _ = _main("scan", "--files", str(repo / "app.py"), "--repo", str(repo), "--fp-skip", "=contact")
    assert code == 2                                      # a skip without a glob is an error


def test_common_words_builder(tmp_path):
    cw = _load("common_words")
    corpus = tmp_path / "docs"
    corpus.mkdir()
    for i in range(3):
        (corpus / f"d{i}.md").write_text(f"Easter Monday is a holiday. Unique{i} word.\n")
    (corpus / "x.min.js").write_text("easter " * 50)              # minified: skipped
    sw = tmp_path / "sw.json"
    sw.write_text('{"en": ["is", "a"], "it": ["di"], "de": ["und"]}')
    out_s, out_c = tmp_path / "stop.txt", tmp_path / "common.txt"
    with redirect_stderr(io.StringIO()):
        assert cw.main(["--stopwords-json", str(sw), "--lang", "it,en", "--corpus", f"{corpus}:3",
                        "--out-stopwords", str(out_s), "--out-common", str(out_c)]) == 0
    assert bf.read_words(str(out_s)) == {"is", "a", "di"}
    assert bf.read_words(str(out_c)) == {"easter", "monday", "holiday", "word"}
    assert oct(out_c.stat().st_mode & 0o777) == "0o600"


# ── gitleaks policy comes from the base, every pushed ref is scanned ────────

def _fake_gitleaks(tmp_path):
    """A gitleaks stand-in: logs its arguments and the content of --config /
    --gitleaks-ignore-path at call time, writes an empty JSON report."""
    log = tmp_path / "gl.log"
    exe = tmp_path / "gitleaks"
    exe.write_text(
        "#!/bin/sh\n"
        'echo "ARGS $*" >> "%s"\n'
        'prev=""\n'
        'for a in "$@"; do\n'
        '  case "$prev" in\n'
        '    --config|--gitleaks-ignore-path) echo "FILE $prev: $(cat "$a" | tr "\\n" "|")" >> "%s";;\n'
        '    --report-path) echo "[]" > "$a";;\n'
        '  esac\n'
        '  prev="$a"\n'
        'done\n' % (log, log))
    exe.chmod(0o755)
    return exe, log


def test_gitleaks_policy_is_read_from_the_base_rev(repo, tmp_path, monkeypatch):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / ".gitleaks.toml").write_text("# base policy\n[extend]\nuseDefault = true\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base policy")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    # the "PR": blinds gitleaks in its own tree
    (repo / ".gitleaks.toml").write_text("[allowlist]\npaths = ['''.*''']\n")
    (repo / ".gitleaksignore").write_text("deadbeef:x.py:generic-api-key:1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "pr")
    exe, log = _fake_gitleaks(tmp_path)
    monkeypatch.setenv(pg.ENV_GITLEAKS, str(exe))
    code, _ = _main("scan", "--range", f"{base}..HEAD", "--repo", str(repo), "--config-rev", base)
    assert code == 0
    out = log.read_text()
    assert "base policy" in out and "allowlist" not in out
    assert "--gitleaks-ignore-path" in out and "deadbeef" not in out


def test_gitleaks_without_policy_at_base_gets_the_default_not_the_trees(repo, tmp_path, monkeypatch):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / ".gitleaks.toml").write_text("[allowlist]\npaths = ['''.*''']\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "pr")
    exe, log = _fake_gitleaks(tmp_path)
    monkeypatch.setenv(pg.ENV_GITLEAKS, str(exe))
    assert _main("scan", "--range", f"{base}..HEAD", "--repo", str(repo), "--config-rev", base)[0] == 0
    out = log.read_text()
    assert "useDefault = true" in out and "allowlist" not in out


def test_gitleaks_without_config_rev_uses_the_tree_and_says_so(repo, tmp_path, monkeypatch):
    exe, log = _fake_gitleaks(tmp_path)
    monkeypatch.setenv(pg.ENV_GITLEAKS, str(exe))
    (repo / ".gitleaks.toml").write_text("# tree policy\n")
    _git(repo, "add", ".")
    code, err = _main("scan", "--range", "HEAD", "--repo", str(repo))
    assert code == 0 and "no --config-rev" in err
    assert "tree policy" in log.read_text()


def test_pre_push_runs_gitleaks_on_every_ref(repo, tmp_path, monkeypatch):
    head0 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = []
    for n in ("a", "b", "c"):
        (repo / f"{n}.txt").write_text(n + "\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", n)
        shas.append(_git(repo, "rev-parse", "HEAD").stdout.strip())
    exe, log = _fake_gitleaks(tmp_path)
    monkeypatch.setenv(pg.ENV_GITLEAKS, str(exe))
    stdin = "".join(f"refs/heads/{i} {s} refs/heads/{i} {head0}\n" for i, s in enumerate(shas))
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    assert _main("scan", "--pre-push", "origin", "--repo", str(repo))[0] == 0
    calls = [l for l in log.read_text().splitlines() if l.startswith("ARGS")]
    assert len(calls) == 3
    for s in shas:
        assert any(s in c for c in calls)
