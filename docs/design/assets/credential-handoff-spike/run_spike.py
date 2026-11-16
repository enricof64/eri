"""End-to-end spike against a THROWAWAY Vaultwarden (see README). Synthetic data only."""
import sys, json, hmac
import vwclient as vc, bwcrypto as bc

BASE = sys.argv[1]; EMAIL = "spike@example.invalid"; PW = "correct horse battery staple (synthetic)"
def main(kdf, it, mem=None, par=None, email=EMAIL, do_register=True):
    print(f"--- KDF {kdf} iters={it}")
    if do_register: vc.register(BASE, email, PW, kdf, it, mem, par)
    mk, tok, pre = vc.login(BASE, email, PW)
    print("token keys:", sorted(k for k in tok if k.lower() in ("key","privatekey","accountkeys","userdecryptionoptions")))
    print("AccountKeys.signatureKeyPair/securityState present:", bool((tok.get("AccountKeys") or {}).get("signatureKeyPair") or (tok.get("AccountKeys") or {}).get("securityState")))
    ue, um = bc.unwrap_user_key(tok.get("Key") or tok.get("key"), mk)
    print("user key unwrapped: 64 bytes, EncString type", bc.parse(tok.get("Key") or tok.get("key"))[0])
    s = vc.sync(BASE, tok["access_token"])
    print("profile.key type:", bc.parse(s["profile"]["key"])[0], "| accountKeys:", {k: (v if not isinstance(v, dict) else list(v)) for k, v in (s["profile"].get("accountKeys") or {}).items()})
    out = []
    for c in s["ciphers"]:
        ke, km = bc.cipher_keys(c, ue, um)
        d = lambda x: bc.dec_str(x, ke, km)
        item = {"type": c["type"], "per_item_key": bool(c.get("key")), "name": d(c["name"])}
        if c["type"] == 1:
            l = c["login"]
            item.update(username=d(l.get("username")), password=d(l.get("password")), totp=d(l.get("totp")),
                        uris=[d(u["uri"]) for u in l.get("uris") or []],
                        uri_match=[u.get("match") for u in l.get("uris") or []],
                        enc_types=sorted({bc.parse(x)[0] for x in [c["name"], l.get("username"), l.get("password")] if x}))
            if item["totp"]: item["totp_now"] = bc.totp(item["totp"])
        out.append(item)
    print(json.dumps(out, indent=1))
    return out
if __name__ == "__main__":
    main(0, 600000, do_register=(len(sys.argv) < 3 or sys.argv[2] != 'existing'))
