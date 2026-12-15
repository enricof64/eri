# SPDX-License-Identifier: MPL-2.0
"""Encryption at rest of the connector secrets ("Moduli collegati").

The credentials people paste in the dashboard (Mealie and Home Assistant
tokens, Jellyfin/*arr API keys, Wealthfolio and mail passwords…) live in two
JSONB tables, `brain_user_services` (one row per person and connector, or per
instance `<service>:<id>`) and `brain_service_config` (shared connectors).
Until 2026-10 they were stored in clear: a `pg_dump`, a backup or anyone with
read access to the database had every person's credentials (multi-user audit,
"connector secrets not encrypted at rest").

Only the **secret** fields are encrypted (`type="secret"` in the connector
catalog, plus a name heuristic for rows whose connector no longer exists), so
`url`, `user`, `address`… stay readable and queryable. Each value becomes

    sbenc:v1:<kid>:<base64url(nonce(12) || ciphertext || tag(16))>

AES-256-GCM (`cryptography`), a fresh random 96-bit nonce per value, and as
associated data `(owner, row key, field)`: a ciphertext copied into another
person's row, another connector or another field does not decrypt. `kid` names
the key, so a key can be rotated without a flag day (see `rotate`).

Key management
--------------
`CONNECTOR_KEY_FILE` (preferred: mode 600, mounted read-only) or
`CONNECTOR_KEY` (inline, tests). Content: one key per line, `kid:base64key`
(32 bytes, standard or url-safe base64); `#` comments allowed. The FIRST key is
the active one (encrypts); every key listed decrypts. Generate one with

    python -m brain_core.connector_crypto genkey --out /path/connector.key

`CONNECTOR_ENCRYPTION` = `off` | `warn` (default) | `required`:

- `off`      no startup check; values already encrypted still decrypt, new
             writes are encrypted if a key exists.
- `warn`     startup logs how many secrets are still in clear / unreadable.
- `required` eri-brain-api refuses to start without a usable key, with secrets
             still in clear, or with ciphertexts it cannot open.

Without any key configured (and not `required`) writes stay in clear, exactly
as before: the feature is inert until a key is deployed. A key variable that is
set but unusable (missing file, bad line) is a misconfiguration, never a
silent fallback to plaintext: secret writes are refused.

The module is a library (no database, no network) plus a small CLI that runs
inside the eri-brain-api container (it has psycopg2 and the POSTGRES_* env):

    python -m brain_core.connector_crypto status
    python -m brain_core.connector_crypto migrate            # dry run, counts only
    python -m brain_core.connector_crypto migrate --commit
    python -m brain_core.connector_crypto rotate [--commit]  # re-encrypt with the active key
    python -m brain_core.connector_crypto decrypt [--commit] # rollback: back to plaintext

Nothing here ever prints a secret: only counts, key ids and fingerprints.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets as _secrets
import sys
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

PREFIX = "sbenc:v1:"
SHARED_OWNER = "@shared"          # owner of brain_service_config rows (no user id starts with @)
MODES = ("off", "warn", "required")
_KID_RX = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
# Fields treated as secret when the catalog does not know the connector (orphan
# rows) — and in addition to the catalog for the known ones, so a field added
# later as `text` by mistake with a secret-looking name is still protected.
_SECRET_NAME_RX = re.compile(r"(^|_)(token|password|passwd|secret|api_?key|apikey|key)$", re.I)


class ConnectorCryptoError(RuntimeError):
    """Configuration or decryption problem. Messages never contain secrets."""


# ── keyring ──────────────────────────────────────────────────────────────────

@dataclass
class Keyring:
    keys: Dict[str, bytes]           # kid -> 32-byte key
    active: str                      # kid used to encrypt

    def fingerprint(self, kid: str) -> str:
        """Short, non-reversible id of a key (for logs / status)."""
        return hashlib.sha256(b"sb-connector-fp" + self.keys[kid]).hexdigest()[:12]


def _b64decode(s: str) -> bytes:
    s = s.strip()
    pad = "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s.replace("+", "-").replace("/", "_") + pad)
    except (ValueError, TypeError) as e:
        raise ConnectorCryptoError("key is not valid base64") from e


def parse_keyring(text: str) -> Keyring:
    keys: Dict[str, bytes] = {}
    order: List[str] = []
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kid, sep, b64 = line.partition(":")
        kid = kid.strip()
        if not sep or not _KID_RX.match(kid):
            raise ConnectorCryptoError(f"key line {n}: expected 'kid:base64key'")
        raw = _b64decode(b64)
        if len(raw) != 32:
            raise ConnectorCryptoError(f"key line {n} ({kid}): must be 32 bytes, got {len(raw)}")
        if kid in keys:
            raise ConnectorCryptoError(f"key line {n}: duplicate kid '{kid}'")
        keys[kid] = raw
        order.append(kid)
    if not keys:
        raise ConnectorCryptoError("no key in keyring")
    return Keyring(keys=keys, active=order[0])


_RING_CACHE: Dict[str, Tuple[tuple, Keyring]] = {}


def load_keyring(env=None) -> Optional[Keyring]:
    """The configured keyring, or None when no key variable is set.

    Raises ConnectorCryptoError when a key IS configured but unusable: that is
    a broken deployment, and treating it as "no key" would silently start
    writing secrets in clear again. Cached by file mtime, so replacing the file
    (rotation) is picked up without a restart.
    """
    env = os.environ if env is None else env
    path = (env.get("CONNECTOR_KEY_FILE") or "").strip()
    if path:
        try:
            st = os.stat(path)
        except OSError as e:
            raise ConnectorCryptoError("CONNECTOR_KEY_FILE unreadable") from e
        stamp = ("file", path, st.st_mtime_ns, st.st_size)
        hit = _RING_CACHE.get("ring")
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            with open(path, "r", encoding="utf-8") as f:
                ring = parse_keyring(f.read())
        except OSError as e:
            raise ConnectorCryptoError("CONNECTOR_KEY_FILE unreadable") from e
        _RING_CACHE["ring"] = (stamp, ring)
        return ring
    inline = (env.get("CONNECTOR_KEY") or "").strip()
    if inline:
        stamp = ("env", hashlib.sha256(inline.encode()).hexdigest())
        hit = _RING_CACHE.get("ring")
        if hit and hit[0] == stamp:
            return hit[1]
        ring = parse_keyring(inline.replace("\\n", "\n").replace(",", "\n"))
        _RING_CACHE["ring"] = (stamp, ring)
        return ring
    return None


def mode(env=None) -> str:
    env = os.environ if env is None else env
    m = (env.get("CONNECTOR_ENCRYPTION") or "warn").strip().lower()
    return m if m in MODES else "warn"


def new_key_line(kid: str) -> str:
    if not _KID_RX.match(kid or ""):
        raise ConnectorCryptoError("kid: 1-32 chars of letters, digits, '_', '-', '.'")
    return f"{kid}:{base64.urlsafe_b64encode(_secrets.token_bytes(32)).decode()}"


# ── seal / open ──────────────────────────────────────────────────────────────

def is_sealed(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def key_id(token: str) -> str:
    return token[len(PREFIX):].split(":", 1)[0] if is_sealed(token) else ""


def aad(owner: str, row_key: str, field_name: str) -> bytes:
    # \x1f (unit separator) cannot appear in a user id, a row key or a field
    # name, so the encoding is unambiguous.
    return "\x1f".join(("sb-connector", "v1", owner or "", row_key or "", field_name or "")).encode()


def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:                          # pragma: no cover
        raise ConnectorCryptoError("the 'cryptography' package is required") from e
    return AESGCM(key)


def seal(value: str, *, owner: str, row_key: str, field_name: str, ring: Keyring) -> str:
    if not isinstance(value, str):
        raise ConnectorCryptoError("only string secrets can be sealed")
    nonce = _secrets.token_bytes(12)
    ct = _aesgcm(ring.keys[ring.active]).encrypt(nonce, value.encode("utf-8"),
                                                 aad(owner, row_key, field_name))
    return f"{PREFIX}{ring.active}:{base64.urlsafe_b64encode(nonce + ct).decode().rstrip('=')}"


def open_(token: str, *, owner: str, row_key: str, field_name: str, ring: Optional[Keyring]) -> str:
    if not is_sealed(token):
        raise ConnectorCryptoError("not a sealed value")
    kid, sep, body = token[len(PREFIX):].partition(":")
    if not sep:
        raise ConnectorCryptoError("malformed sealed value")
    if ring is None:
        raise ConnectorCryptoError("no connector key configured")
    key = ring.keys.get(kid)
    if key is None:
        raise ConnectorCryptoError(f"unknown key id '{kid}'")
    blob = _b64decode(body)
    if len(blob) < 12 + 16:
        raise ConnectorCryptoError("malformed sealed value")
    try:
        from cryptography.exceptions import InvalidTag
    except ImportError as e:                          # pragma: no cover
        raise ConnectorCryptoError("the 'cryptography' package is required") from e
    try:
        pt = _aesgcm(key).decrypt(blob[:12], blob[12:], aad(owner, row_key, field_name))
    except InvalidTag as e:
        raise ConnectorCryptoError("sealed value does not authenticate "
                                   "(wrong key, or moved to another user/connector/field)") from e
    return pt.decode("utf-8")


# ── which fields are secret ──────────────────────────────────────────────────

def _default_is_secret() -> Callable[[str, str], bool]:
    try:
        from brain_core.connectors import registry as cat
    except ImportError:                               # pragma: no cover
        cat = None

    def check(row_key: str, field_name: str) -> bool:
        if _SECRET_NAME_RX.search(field_name or ""):
            return True
        if cat is None:
            return False
        base = cat.split_key(row_key)[0] if hasattr(cat, "split_key") else row_key
        return bool(cat.is_secret(base, field_name))
    return check


_IS_SECRET: Optional[Callable[[str, str], bool]] = None


def is_secret_field(row_key: str, field_name: str) -> bool:
    global _IS_SECRET
    if _IS_SECRET is None:
        _IS_SECRET = _default_is_secret()
    return _IS_SECRET(row_key, field_name)


# ── whole configurations ─────────────────────────────────────────────────────

def seal_config(owner: str, row_key: str, cfg: dict, ring: Keyring) -> dict:
    """Copy of `cfg` with every plaintext secret field sealed. Values already
    sealed are left untouched (idempotent)."""
    out = {}
    for k, v in (cfg or {}).items():
        if isinstance(v, str) and v and not is_sealed(v) and is_secret_field(row_key, k):
            out[k] = seal(v, owner=owner, row_key=row_key, field_name=k, ring=ring)
        else:
            out[k] = v
    return out


def open_config(owner: str, row_key: str, cfg: dict,
                ring: Optional[Keyring]) -> Tuple[dict, List[str]]:
    """(plaintext config, fields that could not be decrypted).

    An undecryptable field is DROPPED from the returned config rather than
    passed on: a ciphertext must never reach a consumer that would send it to a
    third party as a password, nor a browser. The caller learns which fields
    were dropped and can refuse writes that would lose them."""
    out, bad = {}, []
    for k, v in (cfg or {}).items():
        if is_sealed(v):
            try:
                out[k] = open_(v, owner=owner, row_key=row_key, field_name=k, ring=ring)
            except ConnectorCryptoError:
                bad.append(k)
        else:
            out[k] = v
    return out, sorted(bad)


def plaintext_secret_fields(row_key: str, cfg: dict) -> List[str]:
    return sorted(k for k, v in (cfg or {}).items()
                  if isinstance(v, str) and v and not is_sealed(v) and is_secret_field(row_key, k))


# ── migration over a DB-API connection ───────────────────────────────────────

TABLES = (
    # (label, select, update, owner-of-row)
    ("user", "SELECT user_id, service, config FROM brain_user_services ORDER BY user_id, service",
     "UPDATE brain_user_services SET config=%s WHERE user_id=%s AND service=%s"),
    ("shared", "SELECT %s, service, config FROM brain_service_config ORDER BY service",
     "UPDATE brain_service_config SET config=%s WHERE service=%s"),
    # Linked Google accounts: `secrets` = {refresh_token, email_secret}; the row key is
    # `google:<account id>`, the owner the person. Same (owner, key, field) AAD as the
    # connector rows, so rotation/migrate/status cover them.
    ("google", "SELECT user_id, 'google:' || id, secrets FROM brain_google_accounts ORDER BY user_id, id",
     "UPDATE brain_google_accounts SET secrets=%s WHERE user_id=%s AND ('google:' || id)=%s"),
)


@dataclass
class Report:
    rows: int = 0
    rows_changed: int = 0
    encrypted: int = 0             # plaintext secrets sealed now
    rotated: int = 0               # sealed values re-encrypted with the active key
    decrypted: int = 0             # sealed values written back in clear (rollback)
    already: int = 0               # sealed values left as they are
    plaintext_left: int = 0        # plaintext secrets left (dry run / no key)
    unreadable: int = 0            # sealed values that do not decrypt
    by_kid: Dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("rows", "rows_changed", "encrypted", "rotated", "decrypted",
                                              "already", "plaintext_left", "unreadable", "by_kid")}


def _iter_rows(cur, lock: bool = False) -> Iterable[Tuple[str, str, str, str, dict]]:
    """(table, owner, row_key, upd_sql, config) for both tables. `lock` takes
    the rows FOR UPDATE (migration): a dashboard save racing the migration
    waits instead of being overwritten with stale data."""
    for label, sel, upd in TABLES:
        if label == "google":
            # The table arrives with migration 0015: absent = nothing to do (and a
            # failed SELECT would abort the whole transaction).
            cur.execute("SELECT to_regclass('brain_google_accounts')")
            found = cur.fetchone()
            if not found or not found[0]:
                continue
        if lock:
            sel += " FOR UPDATE"
        if label == "shared":
            cur.execute(sel, (SHARED_OWNER,))
        else:
            cur.execute(sel)
        for owner, key, cfg in cur.fetchall():
            if isinstance(cfg, str):
                cfg = json.loads(cfg or "{}")
            yield label, owner, key, upd, dict(cfg or {})


def transform(owner: str, row_key: str, cfg: dict, ring: Optional[Keyring],
              rotate: bool, rep: Report, decrypt: bool = False) -> dict:
    """New config for one row (pure; updates `rep`). `decrypt` is the
    rollback direction: sealed values back to plaintext, nothing sealed."""
    out = {}
    for k, v in cfg.items():
        if is_sealed(v):
            kid = key_id(v)
            rep.by_kid[kid] = rep.by_kid.get(kid, 0) + 1
            try:
                plain = open_(v, owner=owner, row_key=row_key, field_name=k, ring=ring)
            except ConnectorCryptoError:
                rep.unreadable += 1
                out[k] = v
                continue
            if decrypt:
                out[k] = plain
                rep.decrypted += 1
            elif rotate and ring is not None and kid != ring.active:
                out[k] = seal(plain, owner=owner, row_key=row_key, field_name=k, ring=ring)
                rep.rotated += 1
            else:
                out[k] = v
                rep.already += 1
        elif isinstance(v, str) and v and is_secret_field(row_key, k):
            if ring is None or decrypt:
                rep.plaintext_left += 1
                out[k] = v
            else:
                out[k] = seal(v, owner=owner, row_key=row_key, field_name=k, ring=ring)
                rep.encrypted += 1
        else:
            out[k] = v
    return out


def migrate(conn, ring: Optional[Keyring], *, commit: bool = False, rotate: bool = False,
            decrypt: bool = False) -> Report:
    """Encrypt every plaintext secret (and with `rotate` re-encrypt every value
    not under the active key). One transaction, rows locked; without `commit`
    it is rolled back — a dry run that computes exactly what would change.
    Idempotent: a second run changes nothing."""
    rep = Report()
    cur = conn.cursor()
    try:
        for label, owner, key, upd, cfg in list(_iter_rows(cur, lock=True)):
            rep.rows += 1
            new = transform(owner, key, cfg, ring, rotate, rep, decrypt=decrypt)
            if new != cfg:
                rep.rows_changed += 1
                if commit:
                    args = (json.dumps(new), owner, key) if label in ("user", "google") else (json.dumps(new), key)
                    cur.execute(upd, args)
        if commit:
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            cur.close()
        except Exception:                             # pragma: no cover
            pass
    if not commit:
        # In a dry run nothing was written: what "would be encrypted" is still
        # plaintext in the database. Report both, unambiguously.
        rep.plaintext_left += rep.encrypted
    return rep


def status(conn, ring: Optional[Keyring]) -> Report:
    """Counts only, read-only (a dry run without the would-encrypt step)."""
    rep = Report()
    cur = conn.cursor()
    try:
        for label, owner, key, upd, cfg in list(_iter_rows(cur)):
            rep.rows += 1
            transform(owner, key, cfg, None if ring is None else ring, False, rep)
    finally:
        conn.rollback()
    # transform() with a ring counts plaintext as "encrypted": status reports
    # them as what they are, still in clear.
    rep.plaintext_left += rep.encrypted
    rep.encrypted = 0
    return rep


def startup_check(conn, env=None, log=print) -> Optional[Report]:
    """Run at eri-brain-api startup. Returns the report (None in mode off).

    `required` raises ConnectorCryptoError (the service must not start) when:
    no usable key, plaintext secrets remain, or ciphertexts do not decrypt.
    `warn` only logs those conditions."""
    m = mode(env)
    if m == "off":
        return None
    try:
        ring = load_keyring(env)
    except ConnectorCryptoError as e:
        if m == "required":
            raise
        log(f"connector-crypto: WARNING key misconfigured ({e}); secret writes will be refused")
        ring = None
    if ring is None and m == "required":
        raise ConnectorCryptoError("CONNECTOR_ENCRYPTION=required but no CONNECTOR_KEY_FILE/CONNECTOR_KEY")
    rep = status(conn, ring)
    problems = []
    if rep.plaintext_left:
        problems.append(f"{rep.plaintext_left} connector secret(s) still in clear "
                        "(run: python -m brain_core.connector_crypto migrate --commit)")
    if rep.unreadable:
        problems.append(f"{rep.unreadable} encrypted connector secret(s) cannot be decrypted "
                        "with the configured key(s)")
    if problems and m == "required":
        raise ConnectorCryptoError("; ".join(problems))
    for p in problems:
        log(f"connector-crypto: WARNING {p}")
    if not problems:
        log(f"connector-crypto: ok ({rep.already} encrypted value(s), keys in use {sorted(rep.by_kid)})")
    return rep


# ── CLI ──────────────────────────────────────────────────────────────────────

def _pg_conn():                                       # pragma: no cover - needs a database
    import psycopg2
    return psycopg2.connect(host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT", "5432"),
                            user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PASSWORD"),
                            dbname=os.getenv("POSTGRES_DB"))


def _genkey(path: str, kid: str) -> int:
    """Prepend a new key (it becomes the active one), file mode 600. Prints
    only the kid and its fingerprint, never the key."""
    line = new_key_line(kid)
    old = ""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            old = f.read()
        if kid in parse_keyring(old).keys:
            print(f"kid '{kid}' already present in {path}", file=sys.stderr)
            return 2
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(line + "\n" + old)
    os.replace(tmp, path)
    ring = parse_keyring(line + "\n" + old)
    print(f"active key: {ring.active} (fingerprint {ring.fingerprint(ring.active)}); "
          f"keys in file: {', '.join(ring.keys)}")
    return 0


def main(argv=None) -> int:                           # pragma: no cover - thin wrapper
    import argparse
    p = argparse.ArgumentParser(prog="python -m brain_core.connector_crypto",
                                description="Encrypt connector secrets at rest (counts only, never values).")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    m = sub.add_parser("migrate", help="encrypt plaintext secrets (dry run unless --commit)")
    m.add_argument("--commit", action="store_true")
    r = sub.add_parser("rotate", help="re-encrypt everything with the active (first) key")
    r.add_argument("--commit", action="store_true")
    d = sub.add_parser("decrypt", help="ROLLBACK: write every secret back in clear (dry run unless --commit)")
    d.add_argument("--commit", action="store_true")
    g = sub.add_parser("genkey", help="prepend a new active key to a key file (mode 600)")
    g.add_argument("--out", required=True)
    g.add_argument("--kid", default="")
    a = p.parse_args(argv)
    if a.cmd == "genkey":
        import datetime
        return _genkey(a.out, a.kid or "k" + datetime.date.today().strftime("%Y%m%d"))
    try:
        ring = load_keyring()
    except ConnectorCryptoError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if ring is not None:
        print(f"active key: {ring.active} (fingerprint {ring.fingerprint(ring.active)}); "
              f"known: {', '.join(ring.keys)}")
    else:
        print("no key configured (CONNECTOR_KEY_FILE / CONNECTOR_KEY)")
    conn = _pg_conn()
    try:
        if a.cmd == "status":
            rep = status(conn, ring)
        else:
            if ring is None:
                print("error: a key is required", file=sys.stderr)
                return 2
            rep = migrate(conn, ring, commit=a.commit, rotate=(a.cmd == "rotate"),
                          decrypt=(a.cmd == "decrypt"))
            print("COMMITTED" if a.commit else "DRY RUN (nothing written; add --commit)")
    finally:
        conn.close()
    print(json.dumps(rep.as_dict(), sort_keys=True))
    return 1 if rep.unreadable else 0


if __name__ == "__main__":                            # pragma: no cover
    sys.exit(main())
