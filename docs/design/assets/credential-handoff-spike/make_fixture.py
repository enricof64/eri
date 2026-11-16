"""Export a SYNTHETIC fixture: ciphertext written by the official `bw` CLI (and by our register for the
Argon2id account) against a THROWAWAY server. Needs the accounts built by build_throwaway.sh."""
import sys, json, hashlib
import vwclient as vc, bwcrypto as bc
B = sys.argv[1]
E, P = "spike@example.invalid", "correct horse battery staple (synthetic)"
mk, tok, _ = vc.login(B, E, P); ue, um = bc.unwrap_user_key(tok["Key"], mk)
s = vc.sync(B, tok["access_token"]); items = []
for c in s["ciphers"]:
    if c["type"] != 1 or not c.get("key"): continue
    ke, km = bc.cipher_keys(c, ue, um); d = lambda x: bc.dec_str(x, ke, km); l = c["login"]
    items.append({"cipher": {"key": c["key"], "name": c["name"], "login": {"username": l["username"], "password": l["password"],
                  "totp": l.get("totp"), "uris": [{"uri": u["uri"], "match": u.get("match"), "uriChecksum": u.get("uriChecksum")} for u in l.get("uris") or []]}},
                  "expect": {"name": d(c["name"]), "username": d(l["username"]), "password": d(l["password"]),
                             "uris": [d(u["uri"]) for u in l.get("uris") or []], "totp": d(l["totp"]) if l.get("totp") else None}})
AE, AP = "argon@example.invalid", "argon pw synthetic"
mk2, tok2, _ = vc.login(B, AE, AP); u2 = bc.unwrap_user_key(tok2["Key"], mk2)
json.dump({"email": E, "password": P, "kdf": 0, "iterations": 600000, "user_key_enc": tok["Key"], "items": items,
           "argon": {"email": AE, "password": AP, "iterations": 3, "memory_mib": 64, "parallelism": 4, "user_key_enc": tok2["Key"],
                     "user_key_sha256": hashlib.sha256(u2[0] + u2[1]).hexdigest()}},
          open("fixture.json", "w"), indent=1, ensure_ascii=False)
print(len(items), "items")
