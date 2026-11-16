"""Row-13 probe: can a malicious server swap encrypted fields between items undetected?
Legacy items (no per-item key, encrypted straight under the user key) vs items with a cipher.key."""
import os, sys
import vwclient as vc, bwcrypto as bc
B, E, P = sys.argv[1], "spike@example.invalid", "correct horse battery staple (synthetic)"
mk, tok, _ = vc.login(B, E, P); ue, um = bc.unwrap_user_key(tok["Key"], mk); T = tok["access_token"]
enc = lambda s: bc.encrypt(s.encode(), ue, um, os.urandom(16))
def mkitem(name, pw):   # a "legacy" item: no `key`, fields under the user key directly
    return vc.call(B, "/api/ciphers", {"type": 1, "name": enc(name), "login": {"username": enc("u"), "password": enc(pw), "uris": [{"uri": enc("https://bank.example.invalid/"), "match": None}]}}, token=T)
a = mkitem("legacy-A", "pw-of-A"); b = mkitem("legacy-B", "pw-of-B")
s = vc.sync(B, T); byid = {c["id"]: c for c in s["ciphers"]}
A, Bc = byid[a["id"]], byid[b["id"]]
print("legacy item has cipher.key:", bool(A.get("key")))
# the server (or anyone on the path) swaps B's password into A's slot:
swapped = bc.dec_str(Bc["login"]["password"], ue, um)
print("legacy swap: decrypt of A with B's password ->", repr(swapped), "(accepted, no error: the MAC is valid under the shared user key)")
# per-item-key items created by bw 2026.10
keyed = [c for c in s["ciphers"] if c.get("key") and c["type"] == 1 and c["login"].get("uris")]
k1, k2 = keyed[0], keyed[1]
ke1 = bc.cipher_keys(k1, ue, um)
try:
    bc.dec_str(k2["login"]["password"], *ke1); print("UNEXPECTED: keyed swap accepted")
except bc.CryptoError as e: print("per-item-key swap -> rejected:", e)
print("uriChecksum present on sync for the bw-made item:", [u.get("uriChecksum") is not None for u in k1["login"].get("uris", [])], "| on legacy:", [u.get("uriChecksum") is not None for u in A["login"]["uris"]])
