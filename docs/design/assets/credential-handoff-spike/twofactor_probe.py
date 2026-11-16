"""Password grant on an account with authenticator 2FA: first call is refused with the provider list,
the retry with two_factor_provider=0 + a fresh RFC 6238 code succeeds and still yields the wrapped key."""
import sys, uuid
import vwclient as vc, bwcrypto as bc
B, E, P = sys.argv[1], "twofa-%s@example.invalid" % __import__("os").urandom(3).hex(), "twofa pw synthetic"
try: vc.register(B, E, P)
except RuntimeError: pass
mk, tok, _ = vc.login(B, E, P); T = tok["access_token"]; mph = bc.master_password_hash(mk, P)
k = vc.call(B, "/api/two-factor/get-authenticator", {"masterPasswordHash": mph}, token=T)
secret = k["key"]
vc.call(B, "/api/two-factor/authenticator", {"masterPasswordHash": mph, "key": secret, "token": bc.totp(secret)}, token=T, method="PUT")
pre = vc.call(B, "/identity/accounts/prelogin", {"email": E})
body = {"grant_type": "password", "username": E, "password": mph, "scope": "api offline_access", "client_id": "cli",
        "deviceType": "8", "deviceName": "eri-spike", "deviceIdentifier": str(uuid.uuid4())}
try:
    vc.call(B, "/identity/connect/token", body, form=True); print("UNEXPECTED: no 2FA challenge")
except RuntimeError as e: print("first attempt refused:", str(e)[:140])
body.update({"twoFactorProvider": "0", "twoFactorToken": bc.totp(secret, at=__import__("time").time() + 30)})  # next step: the server refuses a replayed code
t = vc.call(B, "/identity/connect/token", body, form=True)
print("with 2FA code:", "access_token" in t, "| wrapped key returned:", bool(t.get("Key")))
