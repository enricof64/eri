# SPDX-License-Identifier: AGPL-3.0-only
"""Project secrets (design 2026-11-17 §13.2-§13.3): T17 scrubber and run_with_secret, T19 names and file targets, T20 gitignore
and the canary in .env. Real git, no Docker, no network."""
import base64
import json
import os
import subprocess
import urllib.parse

import pytest

pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead")

from code_runner import project_secrets as ps  # noqa: E402

CANARY = "cnry-6b1f0d84a29e5c37f8d2b4a96e103c75"


@pytest.fixture
def store(tmp_path):
    kf = tmp_path / "key"
    kf.write_bytes(base64.urlsafe_b64encode(b"\x07" * 32))
    return ps.Store(str(tmp_path / "secrets"), str(kf))


@pytest.fixture
def wt(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    return str(d)


# ── names and values ────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["lower", "1ABC", "A", "A-B", "A B", "A;rm", "", "A" * 70, "$(id)", "A\nB"])
def test_names_must_be_shouty_identifiers(bad):
    with pytest.raises(ps.SecretError):
        ps.valid_name(bad)


@pytest.mark.parametrize("bad", ["PATH", "LD_PRELOAD", "LD_ANYTHING", "NODE_OPTIONS", "PYTHONPATH", "GIT_SSH_COMMAND", "HTTPS_PROXY",
                                 "DYLD_INSERT_LIBRARIES", "BASH_ENV", "GIT_CONFIG_COUNT"])
def test_names_that_change_how_programs_start_are_refused(bad):
    with pytest.raises(ps.SecretError) as e:
        ps.valid_name(bad)
    assert e.value.code == "name.reserved"


def test_values_too_short_or_multiline_are_refused_without_echo():
    for v in ("short", "line1\nline2", "a" * 9000):
        with pytest.raises(ps.SecretError) as e:
            ps.valid_value(v)
        assert v not in str(e.value) or len(v) < 6
    assert ps.valid_name("MY_API_KEY") == "MY_API_KEY"


# ── the sealed store ────────────────────────────────────────────────────────

def test_store_is_sealed_at_rest_and_bound_to_project_and_name(store, tmp_path):
    store.set("acme", "API_KEY", CANARY)
    raw = open(store._path("acme")).read()
    assert CANARY not in raw and "API_KEY" in raw
    assert oct(os.stat(store._path("acme")).st_mode & 0o777) == "0o600"
    assert store.get("acme", "API_KEY") == CANARY and store.names("acme") == ["API_KEY"]
    # a ciphertext moved to another name or project does not decrypt
    d = json.load(open(store._path("acme")))
    d["OTHER_KEY"] = d["API_KEY"]
    json.dump(d, open(store._path("acme"), "w"))
    assert store.get("acme", "OTHER_KEY") is None
    assert store.get("beta", "API_KEY") is None
    assert store.delete("acme", "API_KEY") is True


def test_no_key_means_nothing_is_stored(tmp_path):
    s = ps.Store(str(tmp_path / "secrets"), "")
    with pytest.raises(ps.SecretError) as e:
        s.set("acme", "API_KEY", CANARY)
    assert e.value.code == "store.no_key" and not os.path.exists(tmp_path / "secrets")


# ── scrubber (T17) ──────────────────────────────────────────────────────────

def test_scrubber_catches_the_value_in_every_known_encoding():
    sc = ps.Scrubber()
    v = CANARY + "+/ & é"
    sc.add(v)
    raw = v.encode()
    forms = [v, urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v), json.dumps(v)[1:-1], base64.b64encode(raw).decode(),
             base64.urlsafe_b64encode(raw).decode(), raw.hex(), raw.hex().upper(),
             # inside a larger base64 text, at the two other alignments
             base64.b64encode(b"x" + raw).decode(), base64.b64encode(b"xy" + raw).decode()]
    for f in forms:
        out = sc.scrub(f"before {f} after")
        assert "[REDACTED]" in out and CANARY not in out, f
    plain = ps.Scrubber()
    plain.add(CANARY)
    assert "[REDACTED]" in plain.scrub(f'{{"token": "{CANARY}"}}')
    assert sc.scrub("nothing here") == "nothing here"
    assert CANARY not in repr(sc) and CANARY not in str(sc.__dict__.get("x", ""))


def test_scrubber_per_session_and_short_values_refused():
    a, b = ps.scrubber_for("s1"), ps.scrubber_for("s2")
    a.add(CANARY)
    assert "[REDACTED]" in a.scrub(CANARY) and CANARY in b.scrub(CANARY)
    with pytest.raises(ps.SecretError):
        a.add("short")
    ps.forget_session("s1")
    assert not ps.scrubber_for("s1")


# ── run_with_secret (T17) ───────────────────────────────────────────────────

def test_run_with_secret_injects_only_the_named_and_scrubs_every_stream(store, wt):
    store.set("acme", "API_KEY", CANARY)
    store.set("acme", "OTHER_KEY", "other-value-0123456789")
    sc = ps.Scrubber()
    cmd = 'echo "key=$API_KEY"; echo "err $API_KEY" >&2; echo "other=${OTHER_KEY:-unset}"; printenv API_KEY | base64; ' \
          'python3 -c "import os,sys; raise SystemExit(\'boom \'+os.environ[\'API_KEY\'])" 2>&1 | head -1 >&2; env | grep -c API_KEY'
    r = ps.run_with_secret(cmd, ["API_KEY"], "acme", store, sc, wt)
    blob = json.dumps(r)
    assert CANARY not in blob and base64.b64encode(CANARY.encode()).decode() not in blob
    assert "key=[REDACTED]" in r["stdout"] and "err [REDACTED]" in r["stderr"] and "other=unset" in r["stdout"]
    assert "boom [REDACTED]" in r["stderr"]                                           # a stack trace line


def test_run_with_secret_refuses_unknown_missing_and_reserved_names(store, wt):
    sc = ps.Scrubber()
    for names, code in ((["NOPE_KEY"], "secret.missing"), (["PATH"], "name.reserved"), ([], "names.empty"), (["bad name"], "name.invalid")):
        with pytest.raises(ps.SecretError) as e:
            ps.run_with_secret("true", names, "acme", store, sc, wt)
        assert e.value.code == code


def test_a_command_not_named_gets_nothing(store, wt):
    store.set("acme", "API_KEY", CANARY)
    sc = ps.Scrubber()
    r = ps.run_with_secret("env", ["API_KEY"], "acme", store, sc, wt, base_env={"PATH": os.environ["PATH"]})
    assert "API_KEY=[REDACTED]" in r["stdout"]
    plain = subprocess.run(["env"], capture_output=True, text=True).stdout
    assert CANARY not in plain                                                        # the runner's own environment never held it


# ── file target (T19, T20) ──────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["../.env", "sub/.env", ".envrc", "env", ".env/x", "/etc/.env", ".env.", ".env..local", ".env.a b", "README.md", ".git/config"])
def test_only_a_dotenv_file_in_the_root_is_a_target(wt, name):
    with pytest.raises(ps.SecretError):
        ps.env_file_target(wt, name)


def test_a_symlink_target_is_refused(wt, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.write_text("x")
    os.symlink(outside, os.path.join(wt, ".env.local"))
    with pytest.raises(ps.SecretError):
        ps.env_file_target(wt, ".env.local")


def test_nothing_is_written_to_a_file_git_would_commit(wt):
    with pytest.raises(ps.SecretError) as e:
        ps.write_env_var(wt, ".env.local", "API_KEY", CANARY)
    assert e.value.code == "target.not_ignored" and not os.path.exists(os.path.join(wt, ".env.local"))


def test_gitignore_is_extended_only_when_the_person_approved_and_the_canary_never_reaches_git(wt):
    r = ps.write_env_var(wt, ".env.local", "API_KEY", CANARY, add_to_gitignore=True)
    assert r == {"saved": "API_KEY", "file": ".env.local", "gitignore_changed": True}
    assert ".env.local" in open(os.path.join(wt, ".gitignore")).read()
    assert oct(os.stat(os.path.join(wt, ".env.local")).st_mode & 0o777) == "0o600"
    subprocess.run(["git", "-C", wt, "add", "-A"], check=True)
    staged = subprocess.run(["git", "-C", wt, "ls-files"], capture_output=True, text=True).stdout
    assert ".env.local" not in staged and ".gitignore" in staged                     # T20: not in the index
    subprocess.run(["git", "-C", wt, "-c", "user.email=a@b.c", "-c", "user.name=t", "commit", "-qm", "x"], check=True)
    diff = subprocess.run(["git", "-C", wt, "log", "-p", "--all"], capture_output=True, text=True).stdout
    assert CANARY not in diff
    # a second variable replaces its own line, not the file
    ps.write_env_var(wt, ".env.local", "OTHER_KEY", "other-value-0123456789")
    ps.write_env_var(wt, ".env.local", "API_KEY", CANARY + "2")
    lines = open(os.path.join(wt, ".env.local")).read().splitlines()
    assert sorted(l.split("=")[0] for l in lines) == ["API_KEY", "OTHER_KEY"]


def test_an_error_never_carries_the_value(wt):
    with pytest.raises(ps.SecretError) as e:
        ps.write_env_var(wt, ".env.local", "API_KEY", CANARY)
    assert CANARY not in str(e.value) and CANARY not in repr(e.value)


def test_more_process_shaping_names_are_refused():
    """Security audit 2026-12-04 (N9): names that change how a command starts or what it loads."""
    from code_runner import project_secrets as ps
    for n in ("PROMPT_COMMAND", "PS4", "SHELLOPTS", "BASHOPTS", "GLIBC_TUNABLES", "NODE_EXTRA_CA_CERTS",
              "GRADLE_OPTS", "MAVEN_OPTS", "JAVA_OPTS", "RUSTFLAGS", "PYTHONUSERBASE", "DOCKER_HOST"):
        with pytest.raises(ps.SecretError):
            ps.valid_name(n)
    # legitimate secrets that merely look similar keep working (the check also runs at injection time)
    for n in ("GOOGLE_API_KEY", "STRIPE_SECRET_KEY", "CARGO_REGISTRY_TOKEN", "PIP_INDEX_URL", "UV_INDEX_URL", "GOPROXY"):
        assert ps.valid_name(n) == n
