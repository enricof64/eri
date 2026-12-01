# SPDX-License-Identifier: AGPL-3.0-only
"""Connector secrets at rest: seal/open, AAD binding, keyring, rotation,
migration idempotency, startup modes. Offline: the database is a small double
that understands the four statements the migration issues."""
import base64
import json
import os
import stat

import pytest

pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead")

from brain_core import connector_crypto as cc  # noqa: E402

K1 = "k1:" + base64.urlsafe_b64encode(b"\x01" * 32).decode()
K2 = "k2:" + base64.urlsafe_b64encode(b"\x02" * 32).decode()


def ring(*lines):
    return cc.parse_keyring("\n".join(lines))


# ── seal / open ──────────────────────────────────────────────────────────────

def test_round_trip_and_format():
    r = ring(K1)
    tok = cc.seal("s3cret-token", owner="bob", row_key="mealie", field_name="token", ring=r)
    assert tok.startswith("sbenc:v1:k1:") and "s3cret" not in tok
    assert cc.key_id(tok) == "k1"
    assert cc.open_(tok, owner="bob", row_key="mealie", field_name="token", ring=r) == "s3cret-token"


def test_nonce_is_random():
    r = ring(K1)
    a = cc.seal("x", owner="u", row_key="s", field_name="f", ring=r)
    b = cc.seal("x", owner="u", row_key="s", field_name="f", ring=r)
    assert a != b


@pytest.mark.parametrize("owner,row_key,field", [
    ("alice", "mealie", "token"),            # another user
    ("bob", "monica", "token"),            # another connector
    ("bob", "mealie", "password"),         # another field
    ("bob", "email:lavoro", "token"),      # another instance
    (cc.SHARED_OWNER, "mealie", "token"),     # shared table
])
def test_wrong_aad_fails(owner, row_key, field):
    r = ring(K1)
    tok = cc.seal("s3cret", owner="bob", row_key="mealie", field_name="token", ring=r)
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(tok, owner=owner, row_key=row_key, field_name=field, ring=r)


def test_wrong_key_and_tamper_fail():
    tok = cc.seal("s3cret", owner="u", row_key="s", field_name="token", ring=ring(K1))
    other = cc.parse_keyring("k1:" + base64.urlsafe_b64encode(b"\x09" * 32).decode())
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(tok, owner="u", row_key="s", field_name="token", ring=other)
    with pytest.raises(cc.ConnectorCryptoError, match="unknown key id"):
        cc.open_(tok, owner="u", row_key="s", field_name="token", ring=ring(K2))
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(tok, owner="u", row_key="s", field_name="token", ring=None)
    flipped = tok[:-3] + ("A" if tok[-3] != "A" else "B") + tok[-2:]
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(flipped, owner="u", row_key="s", field_name="token", ring=ring(K1))


# ── keyring ──────────────────────────────────────────────────────────────────

def test_keyring_parsing():
    r = ring("# comment", "", K2, K1)
    assert r.active == "k2" and set(r.keys) == {"k1", "k2"}
    assert len(r.fingerprint("k1")) == 12
    for bad in ("", "nokid", "k1:" + base64.b64encode(b"short").decode(), K1 + "\n" + K1, "bad kid!:AAAA"):
        with pytest.raises(cc.ConnectorCryptoError):
            cc.parse_keyring(bad)


def test_load_keyring_env_and_file(tmp_path):
    assert cc.load_keyring({}) is None
    assert cc.load_keyring({"CONNECTOR_KEY": K1}).active == "k1"
    f = tmp_path / "connector.key"
    f.write_text(K2 + "\n" + K1 + "\n")
    assert cc.load_keyring({"CONNECTOR_KEY_FILE": str(f)}).active == "k2"
    with pytest.raises(cc.ConnectorCryptoError):          # configured but missing: never "no key"
        cc.load_keyring({"CONNECTOR_KEY_FILE": str(tmp_path / "missing")})


def test_genkey_prepends_and_is_private(tmp_path, capsys):
    path = str(tmp_path / "connector.key")
    assert cc._genkey(path, "old") == 0
    assert cc._genkey(path, "new") == 0
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    r = cc.parse_keyring(open(path).read())
    assert r.active == "new" and set(r.keys) == {"new", "old"}
    out = capsys.readouterr().out
    for k in r.keys.values():                                # never printed
        assert base64.urlsafe_b64encode(k).decode() not in out
    assert cc._genkey(path, "new") == 2


# ── configs ──────────────────────────────────────────────────────────────────

def test_only_secret_fields_are_sealed():
    r = ring(K1)
    cfg = {"url": "http://mealie:9000", "token": "tok-123456789"}  # gitleaks:allow (test value)
    sealed = cc.seal_config("bob", "mealie", cfg, r)
    assert sealed["url"] == cfg["url"] and cc.is_sealed(sealed["token"])
    assert cc.seal_config("bob", "mealie", sealed, r) == sealed          # idempotent
    em = cc.seal_config("bob", "email:lavoro",
                        {"address": "c@x", "password": "pw", "imap_port": 993}, r)
    assert em["address"] == "c@x" and em["imap_port"] == 993 and cc.is_sealed(em["password"])
    orphan = cc.seal_config("u", "gone-service", {"api_key": "k", "host": "h"}, r)
    assert cc.is_sealed(orphan["api_key"]) and orphan["host"] == "h"
    plain, bad = cc.open_config("bob", "mealie", sealed, r)
    assert plain == cfg and bad == []


def test_open_config_drops_undecryptable():
    sealed = cc.seal_config("bob", "mealie", {"url": "u", "token": "t"}, ring(K1))
    plain, bad = cc.open_config("bob", "mealie", sealed, ring(K2))
    assert plain == {"url": "u"} and bad == ["token"]
    plain, bad = cc.open_config("alice", "mealie", sealed, ring(K1))       # swapped row
    assert "token" not in plain and bad == ["token"]


# ── migration ────────────────────────────────────────────────────────────────

class FakeDB:
    def __init__(self, users=None, shared=None):
        self.users = {k: dict(v) for k, v in (users or {}).items()}
        self.shared = {k: dict(v) for k, v in (shared or {}).items()}
        self.pending = None
        self.commits = 0

    def snapshot(self):
        return json.dumps([sorted(self.users.items()), sorted(self.shared.items())], sort_keys=True)

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        if self.pending:
            self.users, self.shared = self.pending
        self.pending = None
        self.commits += 1

    def rollback(self):
        self.pending = None


class FakeCursor:
    def __init__(self, db):
        self.db, self.rows = db, []

    def _work(self):
        if self.db.pending is None:
            self.db.pending = ({k: dict(v) for k, v in self.db.users.items()},
                               {k: dict(v) for k, v in self.db.shared.items()})
        return self.db.pending

    def execute(self, sql, args=()):
        users, shared = self._work()
        if sql.startswith("SELECT to_regclass"):
            self.rows = [(None,)]                       # no Google table in this double
        elif sql.startswith("SELECT user_id"):
            self.rows = [(u, s, json.dumps(c)) for (u, s), c in sorted(users.items())]
        elif sql.startswith("SELECT %s"):
            self.rows = [(args[0], s, c) for s, c in sorted(shared.items())]
        elif sql.startswith("UPDATE brain_user_services"):
            users[(args[1], args[2])] = json.loads(args[0])
        elif sql.startswith("UPDATE brain_service_config"):
            shared[args[1]] = json.loads(args[0])
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


def _db():
    return FakeDB(users={("bob", "mealie"): {"url": "http://m", "token": "bob-mealie-token"},
                         ("alice", "email:personale"): {"address": "e@x", "password": "mail-pw"},
                         ("alice", "monica"): {"url": "http://monica"}},
                  shared={"paperless": {"url": "http://p", "token": "paperless-tok"}})


def test_migration_dry_run_writes_nothing():
    db = _db()
    before = db.snapshot()
    rep = cc.migrate(db, ring(K1), commit=False)
    assert db.snapshot() == before and db.commits == 0
    assert rep.encrypted == 3 and rep.plaintext_left == 3 and rep.rows == 4 and rep.rows_changed == 3


def test_migration_commit_then_idempotent():
    db = _db()
    rep = cc.migrate(db, ring(K1), commit=True)
    assert rep.encrypted == 3 and rep.plaintext_left == 0
    for secret in ("bob-mealie-token", "mail-pw", "paperless-tok"):
        assert secret not in db.snapshot()
    assert db.users[("alice", "monica")] == {"url": "http://monica"}
    assert db.users[("bob", "mealie")]["url"] == "http://m"
    snap = db.snapshot()
    rep2 = cc.migrate(db, ring(K1), commit=True)
    assert rep2.encrypted == 0 and rep2.rows_changed == 0 and rep2.already == 3
    assert db.snapshot() == snap
    plain, bad = cc.open_config("bob", "mealie", db.users[("bob", "mealie")], ring(K1))
    assert plain["token"] == "bob-mealie-token" and not bad
    st = cc.status(db, ring(K1))
    assert st.plaintext_left == 0 and st.by_kid == {"k1": 3}


def test_rotation():
    db = _db()
    cc.migrate(db, ring(K1), commit=True)
    both = ring(K2, K1)                                     # new key first = active
    dry = cc.migrate(db, both, commit=False, rotate=True)
    assert dry.rotated == 3
    assert cc.status(db, both).by_kid == {"k1": 3}           # dry run changed nothing
    rep = cc.migrate(db, both, commit=True, rotate=True)
    assert rep.rotated == 3
    assert cc.status(db, both).by_kid == {"k2": 3}
    # the old key can now be dropped
    plain, bad = cc.open_config("@shared", "paperless", db.shared["paperless"], ring(K2))
    assert plain["token"] == "paperless-tok" and not bad
    assert cc.migrate(db, ring(K2), commit=True, rotate=True).rotated == 0


def test_migration_reports_unreadable_without_destroying():
    db = _db()
    cc.migrate(db, ring(K1), commit=True)
    snap = db.snapshot()
    rep = cc.migrate(db, ring(K2), commit=True, rotate=True)
    assert rep.unreadable == 3 and rep.rotated == 0 and db.snapshot() == snap


def test_decrypt_rollback():
    db = _db()
    plain_snapshot = db.snapshot()
    cc.migrate(db, ring(K1), commit=True)
    dry = cc.migrate(db, ring(K1), commit=False, decrypt=True)
    assert dry.decrypted == 3 and cc.status(db, ring(K1)).by_kid == {"k1": 3}
    rep = cc.migrate(db, ring(K1), commit=True, decrypt=True)
    assert rep.decrypted == 3 and rep.encrypted == 0
    assert db.snapshot() == plain_snapshot
    assert cc.migrate(db, ring(K1), commit=True, decrypt=True).rows_changed == 0


# ── startup modes ────────────────────────────────────────────────────────────

def test_startup_warn_logs_counts_only():
    db, logs = _db(), []
    rep = cc.startup_check(db, env={"CONNECTOR_KEY": K1}, log=logs.append)
    assert rep.plaintext_left == 3
    text = " ".join(logs)
    assert "3 connector secret(s) still in clear" in text
    assert "bob-mealie-token" not in text and "mail-pw" not in text


def test_startup_required():
    with pytest.raises(cc.ConnectorCryptoError):
        cc.startup_check(_db(), env={"CONNECTOR_ENCRYPTION": "required"}, log=lambda m: None)
    with pytest.raises(cc.ConnectorCryptoError, match="still in clear"):
        cc.startup_check(_db(), env={"CONNECTOR_ENCRYPTION": "required", "CONNECTOR_KEY": K1},
                         log=lambda m: None)
    db = _db()
    cc.migrate(db, ring(K1), commit=True)
    assert cc.startup_check(db, env={"CONNECTOR_ENCRYPTION": "required", "CONNECTOR_KEY": K1},
                            log=lambda m: None).already == 3
    with pytest.raises(cc.ConnectorCryptoError, match="cannot be decrypted"):
        cc.startup_check(db, env={"CONNECTOR_ENCRYPTION": "required", "CONNECTOR_KEY": K2},
                         log=lambda m: None)
    assert cc.startup_check(db, env={"CONNECTOR_ENCRYPTION": "off"}) is None
