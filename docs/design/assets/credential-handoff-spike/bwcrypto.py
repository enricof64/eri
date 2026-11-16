"""Minimal read-only Bitwarden crypto (account v1) -- spike reference, MIT.

Written from the public algorithm descriptions (Bitwarden contributing docs,
security white paper) and validated against ciphertexts produced by the
official `bw` CLI. NOT a copy of bitwarden/sdk-internal (licence: see README).
"""
import base64, hashlib, hmac, struct, time
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding as apad
from cryptography.hazmat.primitives.serialization import load_der_private_key

class CryptoError(Exception):
    pass

# --- KDF ------------------------------------------------------------------
def master_key(password: str, email: str, kdf: int, iters: int, mem=None, par=None) -> bytes:
    email = email.strip().lower().encode()
    pw = password.encode()
    if kdf == 0:                       # PBKDF2-SHA256
        if iters < 100_000:
            raise CryptoError("refusing PBKDF2 < 100k iterations")
        return hashlib.pbkdf2_hmac("sha256", pw, email, iters, 32)
    if kdf == 1:                       # Argon2id, salt = SHA256(email), memory in MiB
        from argon2.low_level import hash_secret_raw, Type
        salt = hashlib.sha256(email).digest()
        return hash_secret_raw(pw, salt, iters, (mem or 64) * 1024, par or 4, 32, Type.ID)
    raise CryptoError(f"unknown kdf {kdf}")

def master_password_hash(mk: bytes, password: str) -> str:
    return base64.b64encode(hashlib.pbkdf2_hmac("sha256", mk, password.encode(), 1, 32)).decode()

def hkdf_expand(prk: bytes, info: bytes, n=32) -> bytes:
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest(); out += t; i += 1
    return out[:n]

def stretch(mk: bytes):
    return hkdf_expand(mk, b"enc"), hkdf_expand(mk, b"mac")

# --- EncString ------------------------------------------------------------
def parse(s: str):
    if not isinstance(s, str) or "." not in s:
        raise CryptoError("not an EncString")
    t, rest = s.split(".", 1)
    return int(t), [base64.b64decode(p) for p in rest.split("|")]

def decrypt(s: str, enc: bytes, mac: bytes) -> bytes:
    t, parts = parse(s)
    if t == 2:                          # AesCbc256_HmacSha256_B64: iv|ct|mac
        iv, ct, tag = parts
        calc = hmac.new(mac, iv + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(calc, tag):
            raise CryptoError("MAC mismatch")   # verify BEFORE decrypting
        d = Cipher(algorithms.AES(enc), modes.CBC(iv)).decryptor()
        pt = d.update(ct) + d.finalize()
        u = padding.PKCS7(128).unpadder()
        return u.update(pt) + u.finalize()
    if t == 0:
        raise CryptoError("type 0 (AES-CBC, no MAC) refused: unauthenticated")
    if t in (3, 4, 5, 6):
        raise CryptoError(f"type {t} is RSA: not a symmetric field")
    if t == 7:
        raise CryptoError("type 7 (COSE / account encryption v2) not supported by this build")
    raise CryptoError(f"unknown EncString type {t}")

def dec_str(s, enc, mac):
    return None if s is None else decrypt(s, enc, mac).decode()

def encrypt(pt: bytes, enc: bytes, mac: bytes, iv: bytes) -> str:   # test helper only
    p = padding.PKCS7(128).padder(); d = p.update(pt) + p.finalize()
    e = Cipher(algorithms.AES(enc), modes.CBC(iv)).encryptor(); ct = e.update(d) + e.finalize()
    tag = hmac.new(mac, iv + ct, hashlib.sha256).digest()
    b = lambda x: base64.b64encode(x).decode()
    return f"2.{b(iv)}|{b(ct)}|{b(tag)}"

def unwrap_user_key(akey: str, mk: bytes):
    k, m = stretch(mk)
    uk = decrypt(akey, k, m)
    if len(uk) != 64:
        raise CryptoError(f"user key length {len(uk)} (expected 64 for v1)")
    return uk[:32], uk[32:]

def cipher_keys(cipher: dict, user_enc, user_mac):
    """Per-item key (cipher.key) when present, else the user key."""
    if cipher.get("key"):
        ik = decrypt(cipher["key"], user_enc, user_mac)
        if len(ik) != 64:
            raise CryptoError("bad item key length")
        return ik[:32], ik[32:]
    return user_enc, user_mac

# --- TOTP (RFC 6238) ------------------------------------------------------
def totp(seed_or_uri: str, at=None) -> str:
    import urllib.parse
    digits, period, algo = 6, 30, "sha1"
    s = seed_or_uri
    if s.startswith("otpauth://"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(s).query)
        s = q["secret"][0]; digits = int(q.get("digits", [6])[0]); period = int(q.get("period", [30])[0])
        algo = q.get("algorithm", ["sha1"])[0].lower()
    s = s.replace(" ", "").upper(); s += "=" * (-len(s) % 8)
    key = base64.b32decode(s)
    c = int((at if at is not None else time.time()) // period)
    h = hmac.new(key, struct.pack(">Q", c), getattr(hashlib, algo)).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o+4])[0] & 0x7FFFFFFF) % 10**digits).zfill(digits)

# --- origin match (host-exact, https only, honours the item's own match setting) ----------
def _host(h: str) -> str:
    import idna      # UTS-46 non-transitional, like Chromium (str.encode("idna") is IDNA2003: wrong for 'faß')
    try:
        return idna.encode(h, uts46=True, transitional=False).decode().lower()
    except idna.IDNAError:
        raise CryptoError("unencodable host")

def item_matches(page_url: str, uris: list) -> bool:
    """uris: [(uri, match)] with Bitwarden's match codes: None/0 base domain, 1 host, 2 starts-with,
    3 exact, 4 regex, 5 never. Our policy: 5 never matches; 2 and 4 make the WHOLE ITEM refused
    (Bitwarden itself warns against them); None/0/1 -> host-exact (we do NOT widen to the base
    domain: owner decision 2); 3 -> same host+port AND same path."""
    from urllib.parse import urlsplit
    p = urlsplit(page_url)
    if p.scheme != "https" or not p.hostname:
        return False
    if any(m in (2, 4) for _, m in uris):
        return False
    try:
        ph, pp = _host(p.hostname), p.port or 443
    except CryptoError:
        return False
    for u, m in uris:
        if m == 5: continue
        q = urlsplit(u if "://" in u else "https://" + u)
        if q.scheme != "https" or not q.hostname: continue
        try:
            if _host(q.hostname) != ph or (q.port or 443) != pp: continue
        except CryptoError:
            continue
        if m == 3 and (q.path or "/") != (p.path or "/"): continue
        return True
    return False

def rsa_unwrap_private(enc_priv: str, uenc, umac):
    return load_der_private_key(decrypt(enc_priv, uenc, umac), None)
