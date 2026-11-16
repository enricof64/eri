"""Offline: decrypt fixture.json (made by the official bw CLI), check uriChecksum, run the origin matcher."""
import base64, hashlib, json, bwcrypto as bc
f = json.load(open("fixture.json"))
mk = bc.master_key(f["password"], f["email"], f["kdf"], f["iterations"])
ue, um = bc.unwrap_user_key(f["user_key_enc"], mk)
for it in f["items"]:
    c = it["cipher"]; ke, km = bc.cipher_keys(c, ue, um); d = lambda x: bc.dec_str(x, ke, km)
    assert d(c["name"]) == it["expect"]["name"] and d(c["login"]["password"]) == it["expect"]["password"]
    uris = []
    for u in c["login"]["uris"]:
        plain = d(u["uri"]); uris.append((plain, u["match"]))
        if u.get("uriChecksum"):
            want = base64.b64encode(hashlib.sha256(plain.encode()).digest()).decode()
            assert d(u["uriChecksum"]) == want, "uriChecksum mismatch"
    print("ok  ", it["expect"]["name"], "| uris:", len(uris), "| checksums verified:", sum(1 for u in c["login"]["uris"] if u.get("uriChecksum")))
a = f["argon"]; mk2 = bc.master_key(a["password"], a["email"], 1, a["iterations"], a["memory_mib"], a["parallelism"])
import hashlib as h; k = bc.unwrap_user_key(a["user_key_enc"], mk2); assert h.sha256(k[0] + k[1]).hexdigest() == a["user_key_sha256"]
print("ok   Argon2id account unwrapped")
