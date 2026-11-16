"""What does an API-key login give a client? (answer: tokens + the still-wrapped user key)"""
import sys, uuid
import vwclient as vc, bwcrypto as bc
B, E, P = sys.argv[1], "spike@example.invalid", "correct horse battery staple (synthetic)"
mk, tok, pre = vc.login(B, E, P)
k = vc.call(B, "/api/accounts/api-key", {"masterPasswordHash": bc.master_password_hash(mk, P)}, token=tok["access_token"])
cid = "user." + vc.call(B, "/api/accounts/profile", token=tok["access_token"])["id"]; sec = k["apiKey"]
t2 = vc.call(B, "/identity/connect/token", {"grant_type": "client_credentials", "client_id": cid, "client_secret": sec,
        "scope": "api", "deviceType": "8", "deviceName": "eri-spike-api", "deviceIdentifier": str(uuid.uuid4())}, form=True)
print("api-key token fields:", sorted(t2))
key = t2.get("Key") or t2.get("key")
print("returns wrapped user key:", bool(key), "(type", bc.parse(key)[0] if key else None, ")")
try:
    bc.unwrap_user_key(key, b"\x00" * 32); print("UNEXPECTED")
except bc.CryptoError as e:
    print("without the master key it cannot be unwrapped:", e)
n = len(vc.sync(B, t2["access_token"])["ciphers"]); print("sync with API-key token returns", n, "ciphertexts (all still encrypted)")
