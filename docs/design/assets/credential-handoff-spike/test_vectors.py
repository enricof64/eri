"""Offline tests (no server): negative cases, RFC vectors, origin matcher. python3 test_vectors.py"""
import base64, os, bwcrypto as bc

def expect_fail(fn, label):
    try: fn()
    except bc.CryptoError as e: print("ok  ", label, "->", e); return
    raise SystemExit("FAIL: " + label)

ek, mk = os.urandom(32), os.urandom(32)
s = bc.encrypt("hunter2-synthetic".encode(), ek, mk, os.urandom(16))
assert bc.decrypt(s, ek, mk) == b"hunter2-synthetic"; print("ok   roundtrip type 2")
t, (iv, ct, tag) = bc.parse(s)
b = lambda x: base64.b64encode(x).decode()
flip = lambda x: bytes([x[0] ^ 1]) + x[1:]
expect_fail(lambda: bc.decrypt(f"2.{b(iv)}|{b(flip(ct))}|{b(tag)}", ek, mk), "tampered ciphertext (MAC checked before decrypt)")
expect_fail(lambda: bc.decrypt(f"2.{b(flip(iv))}|{b(ct)}|{b(tag)}", ek, mk), "tampered IV")
expect_fail(lambda: bc.decrypt(s, ek, os.urandom(32)), "wrong MAC key")
expect_fail(lambda: bc.decrypt(f"0.{b(iv)}|{b(ct)}", ek, mk), "type 0 (no MAC) refused")
expect_fail(lambda: bc.decrypt(f"7.pQEEAlAAAAAAAAAAAAAAAAAAAAADOAA=", ek, mk), "type 7 (COSE, account v2) refused, fail closed")
expect_fail(lambda: bc.decrypt("garbage", ek, mk), "malformed")
expect_fail(lambda: bc.master_key("x", "a@b.c", 0, 1000), "weak PBKDF2 iterations refused")
# RFC 6238 appendix B SHA1 vector, 8 digits, T=59 -> 94287082 (6 digits: 287082)
seed = base64.b32encode(b"12345678901234567890").decode()
assert bc.totp(f"otpauth://totp/x?secret={seed}&digits=8", at=59) == "94287082"; print("ok   RFC 6238 vector")
assert bc.totp(f"otpauth://totp/x?secret={seed}&digits=8", at=1111111109) == "07081804"; print("ok   RFC 6238 vector 2")
# origin matcher
N = None
U = [("https://shop.example.invalid/login", N), ("https://www.shop.example.invalid:8443/", 1)]
cases = [("https://shop.example.invalid/x", True), ("https://shop.example.invalid:8443/", False),
         ("https://www.shop.example.invalid:8443/a", True), ("http://shop.example.invalid/", False),
         ("https://evil.shop.example.invalid/", False), ("https://shop.example.invalid.evil.invalid/", False),
         ("https://example.invalid/", False), ("https://shop-example.invalid/", False),
         ("https://SHOP.example.invalid/", True), ("https://shop.example.invalid@evil.invalid/", False)]
for url, want in cases:
    assert bc.item_matches(url, U) == want, url
print("ok   host-exact matcher,", len(cases), "cases")
assert not bc.item_matches("https://a.example.invalid/", [("https://a.example.invalid/", 5)]); print("ok   match=Never never matches")
assert not bc.item_matches("https://a.example.invalid/", [("https://a.example.invalid/", 2)]); print("ok   match=StartsWith: item refused")
assert not bc.item_matches("https://a.example.invalid/", [("https://a.example.invalid/", 4), ("https://a.example.invalid/", N)]); print("ok   match=Regex anywhere in the item: whole item refused")
assert bc.item_matches("https://a.example.invalid/login", [("https://a.example.invalid/login", 3)])
assert not bc.item_matches("https://a.example.invalid/other", [("https://a.example.invalid/login", 3)]); print("ok   match=Exact needs the same path")
assert bc.item_matches("https://a.example.invalid/x", [("https://a.example.invalid/", 0)]); assert not bc.item_matches("https://b.a.example.invalid/", [("https://a.example.invalid/", 0)])
print("ok   base-domain items are NOT widened to subdomains")
assert bc.item_matches("https://b\u00fccher.example.invalid/", [("https://xn--bcher-kva.example.invalid/", N)]); print("ok   IDN compared in punycode")
assert bc._host("fa\u00df.example") == "xn--fa-hia.example" and "fass" not in bc._host("fa\u00df.example"); print("ok   UTS-46 non-transitional (sharp s), IDNA2003 would give fass")
assert not bc.item_matches("https://fass.example/", [("https://fa\u00df.example/", N)]); print("ok   fass.example does not match a saved fa-sharp-s URI")
print("ALL OFFLINE TESTS PASSED")
