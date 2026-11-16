"""Tiny Vaultwarden/Bitwarden API client for the spike (stdlib urllib)."""
import base64, json, os, urllib.request, urllib.parse, uuid
import bwcrypto as bc
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization

def call(base, path, body=None, token=None, form=False, method=None):
    h = {"Accept": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode(); h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r) as f:
            t = f.read(); return json.loads(t) if t else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {path}: {e.read()[:300]!r}")

def register(base, email, password, kdf=0, iters=600000, mem=None, par=None):
    """Account encryption v1: 64-byte user key wrapped by the stretched master key."""
    mk = bc.master_key(password, email, kdf, iters, mem, par)
    uk = os.urandom(64)
    ek, mak = bc.stretch(mk)
    akey = bc.encrypt(uk, ek, mak, os.urandom(16))
    priv = rsa.generate_private_key(65537, 2048)
    der = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pub = priv.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    body = {"email": email, "name": "spike", "masterPasswordHash": bc.master_password_hash(mk, password),
            "key": akey, "kdf": kdf, "kdfIterations": iters,
            "keys": {"publicKey": base64.b64encode(pub).decode(),
                     "encryptedPrivateKey": bc.encrypt(der, uk[:32], uk[32:], os.urandom(16))}}
    if kdf == 1: body["kdfMemory"], body["kdfParallelism"] = mem, par
    return call(base, "/identity/accounts/register", body)

def login(base, email, password):
    pre = call(base, "/identity/accounts/prelogin", {"email": email})
    kdf = pre.get("kdf", pre.get("Kdf")); it = pre.get("kdfIterations", pre.get("KdfIterations"))
    mem = pre.get("kdfMemory", pre.get("KdfMemory")); par = pre.get("kdfParallelism", pre.get("KdfParallelism"))
    mk = bc.master_key(password, email, kdf, it, mem, par)
    tok = call(base, "/identity/connect/token", {
        "grant_type": "password", "username": email, "password": bc.master_password_hash(mk, password),
        "scope": "api offline_access", "client_id": "cli", "deviceType": "8",
        "deviceName": "eri-spike", "deviceIdentifier": str(uuid.uuid4())}, form=True)
    return mk, tok, pre

def sync(base, token):
    return call(base, "/api/sync?excludeDomains=true", token=token)
