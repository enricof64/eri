# Credential hand-off, phase 0 spike (throwaway, synthetic data only)

Proves, against a **throwaway** `vaultwarden/server:1.37.1`, that a client of ours can log in with the Bitwarden API,
unwrap the user key, sync and decrypt login items. Results and verdicts: `../2026-11-16-credential-handoff.md` section 14.
Nothing here ships. **Never point any of it at the production vault.** All emails end in `.invalid`, all passwords and
items are synthetic, `fixture.json` (synthetic ciphertext, password and expected plaintexts) is **generated, not committed** (the privacy guard flags ciphertext as key-like): run `make_fixture.py` against the throwaway server, then the offline tests.

| File | What it does |
|---|---|
| `bwcrypto.py` | Reference read-only crypto (account v1): KDF, EncString type 2, per-item key, TOTP, origin matcher (UTS-46, per-URI match types) |
| `vwclient.py` | Tiny API client: register (old format), prelogin, password grant, sync |
| `run_spike.py` | Register, log in, sync, decrypt, print |
| `test_vectors.py` | Offline: tamper, wrong key, type 0 and 7, RFC 6238, origin matcher |
| `test_fixture.py` | Offline: decrypt `fixture.json` (written by the official `bw` CLI), check `uriChecksum` |
| `apikey_probe.py` | API-key login: tokens plus wrapped key, cannot decrypt |
| `twofactor_probe.py` | Password grant with authenticator 2FA |
| `swap_probe.py` | Field swap: legacy items vulnerable, per-item-key items rejected |
| `rust-decrypt/` | Rust prototype of the decrypt path, `cargo test` against the fixture; cross-compiles to Android, iOS, WASM |
| `pin-model/pin_model.py` | Protocol model of the single-use-key PIN chain (logic only, no hardware) |
| `webauthn-prf/prf_probe.py` | Headless Chromium virtual-authenticator PRF check |
| `build_throwaway.sh`, `bw_oracle.sh`, `tlsproxy.js` | Start the throwaway server; create items with the official CLI |

## Run

```
./build_throwaway.sh                       # isolated network, tmpfs data, loopback port
pip install cryptography argon2-cffi idna
python3 -c "import vwclient as v; B='http://127.0.0.1:18222'; v.register(B,'spike@example.invalid','correct horse battery staple (synthetic)'); v.register(B,'argon@example.invalid','argon pw synthetic',1,3,64,4)"
npm i --no-save --prefix "$PWD" @bitwarden/cli@2026.10.1 && ./bw_oracle.sh      # official CLI writes the items (starts the TLS shim itself)
python3 test_vectors.py && python3 pin-model/pin_model.py
python3 run_spike.py http://127.0.0.1:18222 existing
python3 swap_probe.py http://127.0.0.1:18222; python3 apikey_probe.py http://127.0.0.1:18222; python3 twofactor_probe.py http://127.0.0.1:18222
python3 make_fixture.py http://127.0.0.1:18222     # writes fixture.json (gitignored); needs the oracle items and the argon@ account
python3 test_fixture.py
(cd rust-decrypt && cargo test --release)
docker rm -f spike-vw; docker network rm spike-vw-net   # do NOT remove the image tag: production uses the same one
```

The server rate-limits logins (HTTP 429 after a burst): space the scripts out.

## Licence and provenance

MIT. Written from public descriptions (Bitwarden contributing docs and security white paper) and checked **only** by
black-box comparison with the official CLI. No code from `bitwarden/sdk-internal` (GPL-3.0 or the Bitwarden SDK licence,
see the design doc section 14.4). Keep that rule in any production implementation.

## Limits

No real device was used: the Android Keystore and iOS Secure Enclave parts are design, sources and a logic model, not runs.
The Rust Android, iOS and WASM builds were only compiled, not linked or executed.
