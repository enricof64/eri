"""Protocol MODEL (no hardware) of the 4-digit PIN fallback: a CHAIN OF N SINGLE-USE KEYS.

Why single-use: AOSP KeyMint Tag.aidl (USAGE_COUNT_LIMIT) says that with a count > 1 "it is
not expected that any TEE will be able to enforce this feature in the hardware"; with count = 1
some TEEs can. So the only hardware-grade counter an app can ask for is a single-use key, and
attempts are counted by having N of them. Why the PIN must be an INPUT of the keyed operation:
if the key released a PIN-independent secret, one use would let an attacker brute-force the PIN
offline; HMAC(K_i, pin|salt) makes every guess cost one use. Why the keys are IMPORTED at setup:
w_i = HMAC(K_i, pin|salt) must be known to wrap the vault key, but a single-use key cannot be
used at setup and still be there for unlock. K_i exists in app memory only during setup (the
moment the PIN and the vault key are in memory anyway) and is zeroed after import.
(Android: KeyProtection.Builder.setMaxUsageCount(1) on an imported HmacSHA256 key; availability
and hardware enforcement are what the key attestation and PackageManager features must show.)

The 'secure element' is a Python class that never returns key bytes and deletes a key after one
use. This proves the LOGIC, NOT that any real device enforces it."""
import hashlib, hmac, os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

class SecureElement:
    def __init__(s): s._k = {}
    def import_key(s, alias, key): s._k[alias] = bytes(key)          # one-way: nothing reads it back
    def delete(s, alias): s._k.pop(alias, None)
    def alive(s): return len(s._k)
    def hmac_once(s, alias, data):                                   # single-use: gone after this call
        return hmac.new(s._k.pop(alias), data, hashlib.sha256).digest()   # KeyError if gone

N = 5
def aad(gen, i): return f"eri-pin-v1|{gen}|{i}".encode()

class PinVault:
    def __init__(s, se): s.se, s.gen, s.slots, s.next = se, 0, [], 0
    def setup(s, pin, vault_key):
        for sl in s.slots: s.se.delete(sl["alias"])                  # rotation DELETES old keys: no spare uses survive
        s.gen += 1; s.salt = os.urandom(16); s.slots = []; s.next = 0
        for i in range(N):
            k = bytearray(os.urandom(32)); alias = f"pin-{s.gen}-{i}"
            w = hmac.new(bytes(k), pin.encode() + s.salt, hashlib.sha256).digest()
            nonce = os.urandom(12)
            s.slots.append({"alias": alias, "nonce": nonce, "blob": AESGCM(w).encrypt(nonce, vault_key, aad(s.gen, i))})
            s.se.import_key(alias, k); k[:] = b"\0" * 32
    def unlock(s, pin):
        if s.next >= N: s.wipe(); return "WIPED"
        i = s.next; sl = s.slots[i]; s.next += 1                     # counted BEFORE the secret is used, and persisted
        try: w = s.se.hmac_once(sl["alias"], pin.encode() + s.salt)
        except KeyError: s.wipe(); return "WIPED"
        try: vk = AESGCM(w).decrypt(sl["nonce"], sl["blob"], aad(s.gen, i))
        except InvalidTag:
            if s.next >= N: s.wipe(); return "WIPED"                 # the Nth failure wipes at once
            return "WRONG"
        s.setup(pin, vk); return vk
    def wipe(s):
        for sl in s.slots: s.se.delete(sl["alias"])
        s.slots = []

se = SecureElement(); v = PinVault(se); VK = os.urandom(64); v.setup("4821", VK)
assert se.alive() == N
assert v.unlock("4821") == VK and se.alive() == N; print("ok   correct PIN unlocks; keys rotated; exactly", N, "live keys")
for g in ("0000", "1111", "2222", "3333"): assert v.unlock(g) == "WRONG"
assert se.alive() == 1 and v.unlock("4821") == VK and se.alive() == N
print("ok   4 wrong guesses burn 4 keys; the 5th (right) still works; success refills the budget")
snap = [dict(x) for x in v.slots]; assert v.unlock("4821") == VK
assert all(x["alias"] not in se._k for x in snap); print("ok   snapshot taken before a legitimate unlock: its keys are gone after rotation (budget does not accumulate)")
# a released key must not let the attacker test PINs offline: one use = ONE guess
v.setup("4821", VK); guesses_by_one_slot = 1
assert v.unlock("0000") == "WRONG" and se.alive() == N - 1; print("ok   one key use evaluates exactly one PIN guess")
r = [v.unlock(f"{i:04d}") for i in (1, 2, 3, 4)]
assert r[-1] == "WIPED" and v.slots == [] and se.alive() == 0
print("ok   exhausting the chain wipes; later the correct PIN gets nothing:", v.unlock("4821"))
print(f"guess budget per cycle: {N} of 10000 PINs = {N/100:.2f}%. MODEL TESTS PASSED.")
print("Accepted residual: burning the", N, "attempts is a denial of service (re-pair from the master password).")
