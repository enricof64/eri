# Credential hand-off: let the assistant log in without ever seeing the secret

- Status: **proposal + Phase 0 spike done** (2026-11-16). Sections 1-13 are the original design; §14-§16 are the spike results, the owner decisions of 2026-11-16 and the revised plan, and **supersede §10 and §11 where they differ**. Spike code (throwaway, synthetic data only) is in `assets/credential-handoff-spike/`; the production vault, its data and its URL were never touched.
- **Roadmap status (2026-11-16): PARKED.** The server half is merged and OFF (SPEC §232, `CREDENTIAL_HANDOFF`), the Phase 0 spike is a GO-with-conditions. The owner postponed the rest (shared Rust core, Android/iOS/desktop/web clients, ~55 person-days): it takes too many resources for now. Owner decision on the PIN: the 4-digit app PIN is acceptable ONLY as a fallback for devices that have no screen lock/biometrics of their own, and only where the platform can count and limit attempts in hardware (Android single-use Keystore keys); the possibility is kept, the default stays biometrics or the device passcode. See `docs/ROADMAP.md`.
- Scope: the browser agent (SPEC §157, §223) first; ERI Chat, ERI Code and the dashboard as the places where the person approves.
- Method: repo read on `main` (SPEC §15, §26, §223, the vision/set-of-marks and approval-policy designs, `browser-agent/`, `brain-assist/assist/browser/`, the Android approval code); public sources fetched on 2026-11-16 (listed in §13, vendor claims labelled as such). The only thing inspected on the running stack was the Vaultwarden image tag (1.37.1).

## Riepilogo in italiano

> **Attenzione:** il paragrafo qui sotto è il riepilogo ORIGINALE. La prima fetta con il «caveau ERI» copiato a mano è stata **ritirata** il 2026-11-16 (§15): si aspetta la soluzione completa (lettura diretta da Vaultwarden). Lo stato attuale è nell'aggiornamento in fondo a questo riepilogo e in §14-§16.

Obiettivo: la persona fa entrare l'assistente in un sito con un accesso preso dal suo gestore di password, **senza che il modello veda mai il segreto**, e senza password master sul server. Raccomandazione: **opzione A** (la decifratura avviene sul telefono dopo la biometria; l'elemento scelto viene sigillato verso una chiave pubblica effimera generata dal browser-agent per quella sola richiesta; brain-assist fa da corriere cieco; solo il processo del browser-agent apre la busta e scrive nel DOM). Due rafforzamenti che rendono vera la parola «cieco»: il browser-agent firma la chiave effimera con una identità a lungo termine che il telefono ha fissato all'abbinamento (altrimenti brain-assist potrebbe sostituire la chiave), e il telefono firma la busta con una chiave Keystore che richiede la biometria a ogni uso (prova crittografica dello sblocco, cosa che oggi il §15.3 ammette di non avere). **Costo onesto:** l'app ERI non è un client Bitwarden, quindi non può leggere Vaultwarden finché non ne implementa la crittografia (cifratura account v1, e forse la v2/COSE: non verificata con Vaultwarden 1.37.1). Per questo la prima fetta usa un piccolo «caveau ERI» sul telefono (elementi copiati a mano una volta, protetti da Keystore), e il collegamento diretto a Vaultwarden arriva solo dopo uno spike di compatibilità. Il modello non ha strumenti per leggere o elencare il caveau: lo strumento si chiama «credenziali per la pagina corrente», senza URL né elemento. Cosa NON protegge: un browser-agent compromesso nel momento del riempimento, gli script della pagina legittima che leggono il campo, un telefono sbloccato o compromesso. Fetta minima: 8-10 giorni più 3-4 di spike preliminari, con test canarino; fasi successive in §10. L'abbinamento telefono/agente NON passa dalla dashboard né da brain-assist (QR da comando sull'host, con chiave condivisa). Decisioni del proprietario in §11.

**Aggiornamento 2026-11-16, esito dello spike (§14-§16):** **GO con condizioni.** Un client nostro, scritto in Rust (un solo nucleo per Android, iOS, Tauri e web via WASM), fa login contro Vaultwarden 1.37.1, sblocca la chiave utente e decifra gli elementi scritti dalla CLI ufficiale (PBKDF2 e Argon2id, chiavi per elemento, TOTP, URI, 2FA). Cifratura account **v1**: Vaultwarden 1.37.1 non produce né conserva la v2 (COSE); il nucleo la rileva e si ferma. **L'SDK ufficiale di Bitwarden NON si può dare per incorporabile**: doppia licenza GPL-3.0 oppure licenza SDK, che esclude Vaultwarden e la ridistribuzione; via GPL le app diventerebbero GPL (parere legale al proprietario). Si usano solo elementi con chiave per elemento (gli altri permettono lo scambio di campi da parte del server, misurato). Il PIN a 4 cifre è sicuro solo se agganciato all'hardware: su Android con una catena di 5 chiavi monouso del Keystore (solo se il telefono lo garantisce e l'attestazione lo conferma), su iOS **non esiste** un contatore hardware pubblico per un PIN dell'app, quindi si usano biometria e codice del dispositivo. Piano rivisto e giorni in §16.

## 1. What exists today and what this changes

| Today | Source | Consequence for the design |
|---|---|---|
| ERI never sees a password. The person logs in in the live view; only cookies are saved (AES-256-GCM, HKDF per owner, AAD owner+site). | `browser-agent/browser_agent/profiles.py`, SPEC §157.3 | Hand-off must end the same way: after login, the cookie profile is saved as today; the credential is never stored on the server. |
| The policy refuses to type into password and payment fields; `credentials` approvals are never auto-approved or remembered. | `brain-assist/assist/browser/policy.py:204`, approval-policy design §2 | The fill is **not** a model action. It is a separate browser-agent operation the model can request but never parameterise. |
| Approvals: `ops_approvals` row, nonce, push to the right app, inline card with `can_approve` only for an approver token or a real web login; the decision is `POST /v1/app/approvals/{id} {decision, nonce}`. | SPEC §15, §26.2-26.3 | We reuse the card, the push, the expiry, the dedup and the audit row. We add a **second leg** to the decision: the sealed envelope. |
| «Approva» runs `BiometricPrompt`, but with no `CryptoObject`. The Keystore key in `ApprovalAuth` is per-use (timeout 0) and only *probed* with `Cipher.init` to detect that the biometric set changed. | `ApprovalActivity.kt:147`, `ApprovalAuth.kt` | Today the biometric is a UI gate. The server cannot verify that a biometric happened (SPEC §15.3 says so). For credentials we want a cryptographic proof: a key that *cannot sign* without the biometric. |
| The egress proxy forces every Chromium connection through a vetted proxy; `ignore_https_errors=False`. | `proxy.py`, `sessions.py:215` | TLS validity is already enforced by the browser; we add the origin check on top. |
| `snapshot.py` has no occlusion test; it never returns a password field's value, but returns the value of other inputs. | set-of-marks design | Two direct gaps (hidden-field harvesting, a «show password» toggle). §6 closes them. |
| `profiles.site_of` strips only `www.` and says a public-suffix list is «not worth a dependency». | `profiles.py:39` | Fine for cookies, **wrong for credentials**. §5 specifies a separate matcher. |

## 2. Requirements, stated as invariants

1. The model never receives a secret value, an item list, an item name beyond what the person already sees, nor any tool that reads a vault.
2. No master password, no vault key, no long-lived API key on the server (brain-assist, browser-agent, host).
3. Each use is unlocked by the person's own biometric on their own device (no timer that lets a second use go through). *(§15 item 4: biometric, or device credential, or a hardware-bound app PIN; what the proof means in each mode is in §15.2.)*
4. brain-assist relays but cannot read **and cannot swap** what it relays.
5. A secret is filled only into the origin the person saw on the card, and only into a field that passes the checks in §5.
6. After a fill, nothing that leaves the browser-agent toward the model, a log or a trace contains the secret.
7. Fail closed: any doubt means no fill and a plain «cannot sign in here, use the live view».

## 3. Where does decryption happen: options compared

Two questions were tangled and must be separated. **Delivery** (how an unlocked item reaches the browser without the relay or the model reading it) and **source** (who can decrypt a Vaultwarden item at all).

### 3.1 Background facts (all fetched 2026-11-16)

- Bitwarden is end-to-end encrypted. The master key (PBKDF2-SHA256, default 600,000 iterations, or Argon2id) is stretched with HKDF; it protects a random user symmetric key; each item has its own cipher key encrypted by the user key; the server stores only the protected key, a double-hashed master-password hash and encrypted fields ([white paper](https://bitwarden.com/help/bitwarden-security-white-paper/)).
- `bw login --apikey` authenticates but **cannot decrypt**: «your API key is not a substitute for your master password», you still need `bw unlock`. `bw serve` exposes a local REST API and blocks requests with an `Origin` header ([CLI docs](https://bitwarden.com/help/cli/)). Consequence: a standing API key on the server is not a vault-reading key, but it is still a credential; and any server-side unlock needs the master password or a key derived from it.
- Newer Bitwarden accounts use a V2 account-crypto format (COSE-encoded keys, signing key, signed security state). Sources found disagree on the exact cipher (XAES-256-GCM vs XChaCha20-Poly1305), and I found no confirmation of Vaultwarden's V2 support. **Unverified.** ([SDK source](https://sdk-api-docs.bitwarden.com/src/bitwarden_core/key_management/account_cryptographic_state.rs.html), [crypto spec mirror](https://km-crypto-docs.contributing-docs.pages.dev/architecture/cryptography/specification/user-encryption).)
- URI matching in Bitwarden clients: base domain (default), host, starts-with, regex, exact, never; starts-with and regex are officially warned against; on Android clients cannot match port or path ([URI match detection](https://bitwarden.com/help/uri-match-detection/)).
- Android Keystore: key material never enters the app process; keys can be bound to TEE/StrongBox; a key can require user authentication **per cryptographic operation** via `BiometricPrompt` + `CryptoObject`; a biometric-only key is invalidated by default when a biometric is enrolled ([Android docs](https://developer.android.com/privacy-and-security/keystore)).
- iOS: Secure Enclave P-256 keys with `privateKeyUsage` + `biometryCurrentSet`, `ThisDeviceOnly` class. **The fetched Apple pages returned only titles; this is from general knowledge: unverified**, to be checked in the iOS phase.
- HPKE (RFC 9180): base mode has **no sender authentication** and «no other replay protection»; auth mode still has key-compromise impersonation; the RFC advises signing `(enc, ct)` when that matters ([RFC 9180](https://www.rfc-editor.org/rfc/rfc9180.html)).
- WebAuthn `prf` extension gives a per-credential pseudo-random output usable to derive a symmetric key; support varies and `create()` support is rare ([MDN](https://developer.mozilla.org/en-US/docs/Web/API/Web_Authentication_API/WebAuthn_extensions)).

### 3.2 Delivery: the sealed envelope (shared by every source)

```
 browser-agent                 brain-assist (blind relay)               phone (ERI app)
 ─────────────                 ──────────────────────────               ───────────────
 1 page needs a login
   (origin read from ITS OWN current URL, never from the model)
 2 generate ephemeral X25519 key (private stays in RAM)
   blob = {req_id, nonce, origin, session_id, eph_pub, expiry}
   sig  = Ed25519(agent_identity_key, blob)
                          ─blob+sig─►  3 create approval row (kind=credential)
                                          push card: site, origin (from blob),
                                          screenshot, «item chosen on phone»
                                                              ─push/inline►  4 verify sig vs pinned agent key
                                                                              show origin FROM THE BLOB
                                                                              biometric (CryptoObject) →
                                                                              pick/confirm item (filtered by origin)
                                                                              HPKE seal(eph_pub, info=origin|req_id|expiry)
                                                                              sign (enc,ct,req_id) with biometric-bound
                                                                              Keystore ECDSA key
                          ◄─envelope──  5 store envelope, forward as opaque bytes
 6 verify phone signature (pinned at pairing), req_id single-use,
   not expired, origin still equals blob.origin
   open envelope, DESTROY ephemeral key, fill DOM, submit
 7 return to the model ONLY: logged_in | failed | needs_2fa | blocked_origin
```

Why each piece exists (the adversarial reading):

- **Agent identity signature on the ephemeral key.** Without it, a compromised brain-assist substitutes its own ephemeral public key in step 3 and receives the plaintext in step 5. «Blind relay» is only true if the recipient key is authenticated end to end. The phone pins the agent's identity key at pairing (§8.1); the same signature also makes the phone display the **origin the agent attested**, not text brain-assist wrote on the card.
- **The card screenshot is advisory, not authoritative.** It is unsigned, so a compromised brain-assist can swap it; only the signed origin counts. (Alternatively the agent puts the screenshot hash in the signed blob; phase 1 keeps it advisory and the phone shows the signed origin above it.)
- **Origin from the agent's own URL.** The tool has no URL or item argument. A model that was injected by a page cannot ask «credentials for bank.example» while sitting on `evil.example`.
- **Phone signature over `(enc, ct, req_id)`.** HPKE base mode lets anyone with the public key (the relay, the model's host) forge an envelope. The signature key is a **new** EC P-256 Keystore key with `setUserAuthenticationRequired(true)`, parameters timeout 0, `AUTH_BIOMETRIC_STRONG`, invalidated on enrollment, used through `BiometricPrompt` with a `CryptoObject(Signature)`. The signature is a cryptographic proof that a biometric event happened for **this** request. It closes the gap SPEC §15.3 admits («the biometric unlock is guaranteed by the app, not verifiable by the server»). It is also literally the owner's «a secret already linked that unlocks only with my permission».
- **HPKE `info` binds origin, request id and expiry**; the agent re-checks them after opening.
- **Single-use recipient key.** HPKE gives no replay protection; the ephemeral private key is deleted after the first successful open or at expiry, so a replayed envelope has nothing to decrypt with. Request ids are also remembered until expiry.
- Prior art uses the same shape: the 1Password browser-agent flow sends the credential from the approving device to the extension in the remote browser over an end-to-end encrypted channel (Noise) after a human approval (vendor claim, [1Password/Browserbase post](https://1password.com/blog/closing-the-credential-risk-gap-for-browser-use-ai-agents)); Bitwarden's open-source Agent Access (alpha) uses a relay carrying opaque payloads, a Noise NNpsk2 tunnel and per-request approval, with an explicit note that a malicious relay can substitute identities during rendezvous unless the users compare a handshake fingerprint or use a PSK ([protocol v0](https://github.com/bitwarden/agent-access/blob/main/protocol-v0.md)). Our pairing step (§8.1) takes the same lesson. A Noise tunnel per request would also work; the sealed single envelope is simpler for a one-shot, one-direction transfer.

### 3.3 Source: where the plaintext item comes from

| Source | What it is | Honest cost | Verdict |
|---|---|---|---|
| **(a) Full client in the ERI app** | App logs in to the vault once on the phone with the master password (never sent to ERI servers), derives the user key, keeps it wrapped by a biometric-bound Keystore AES key, syncs ciphertexts from the vault, decrypts one item per approval. | Implement or embed Bitwarden crypto: KDF, EncString v2 (AES-CBC+HMAC), per-item cipher keys, plus the V2/COSE format if the account uses it. Embedding Bitwarden's Rust SDK (Kotlin/Swift bindings): **licence for a public repo against a third-party server is unverified**. Vaultwarden 1.37.1 compatibility unverified. Needs a spike. The phone must reach the vault (LAN/VPN). | The right end state: one source of truth, the person's real vault. |
| **(b) Ask the official Bitwarden app** | Android Autofill / Credential Manager provider answers us. | As far as I know those APIs return credentials to a *browser or app the OS has validated for the origin*, not to an arbitrary third-party app asking for an arbitrary web origin. **Unverified.** | Probably not possible; confirm in the spike, do not plan on it. |
| **(c) «ERI vault» on the phone** | The person copies chosen items once (username, password, TOTP seed, origin list) into a store in the ERI app, encrypted by a biometric-bound Keystore key. Never leaves the phone. | A duplicate of the secrets: drifts from the password manager (a changed password must be re-copied). Smaller attack surface (only items the person chose). No Bitwarden crypto needed. | **WITHDRAWN 2026-11-16** (owner decision 1, §15): no manual-copy shortcut. |

### 3.4 Delivery options compared

| | A. Decrypt on phone, sealed envelope to the agent | B. `bw` session on the server, unlocked per use by a person-held key | C. Server-side «ERI vault» of shared items |
|---|---|---|---|
| Where plaintext exists | Phone; then the browser-agent process only | A server process holding the **entire vault's** decryption key for the window | The server, encrypted at rest with a server key |
| Server holds a vault key | No | Yes, for the unlock window (and the person-held key must itself be released by something, which is a phone leg again) | Yes, always |
| Fits «unlock by me, fingerprint, no master password on the server» | Yes | Partly, but a compromised container during the window reads every item; §15.3 already says container compromise is not covered, so B is strictly worse than A | No |
| Biometric proof verifiable by the server | Yes (phone signature) | No | No |
| Cost | App-side crypto + a sealed channel + per-source work (3.3) | `bw` in a container, a key-release leg, `bw serve` lifecycle | Smallest, but it is the always-on credential store the owner rejected |

**Recommendation (original; source (c) withdrawn by §15, source (a) is now the plan): A for delivery, source (a) implemented as our own Rust core (§14.5).** The cost, in plain words: the app grows a small vault/crypto module and a Keystore key lifecycle, we ship a duplicate of the secrets until (a) lands, and the agent grows an identity key and a pairing step. B and C are rejected: both leave a decryption capability on the server.

## 4. User flows

- **Browser agent in ERI Chat / ERI Code.** The model reaches a login page and calls `credentials_for_page()` (no arguments). The agent responds `needs_approval`; brain-assist creates the approval (kind `credential`, class never auto, never «allow for the session»); the card shows: *site name*, *the attested origin* (punycode and Unicode if different), *«item: you choose on your phone»*, and the *page screenshot* with the login form outlined (the approval card already carries the outlined screenshot). The phone verifies the agent signature, asks the biometric (CryptoObject), lists **only** vault items whose URI list matches the origin (§5), the person taps one, the envelope goes back. The model receives «waiting», then `logged_in | failed | needs_2fa | blocked_origin`. A «yes» typed in chat approves nothing (existing rule).
- **Resumption follows the existing browser-approval pattern** (`assist/browser/tools.py`): the tool does nothing now and returns «waiting for the owner's approval, nothing was done; do not repeat the request»; the approval kind `credential` has an executor that, on the phone's decision, calls the browser-agent `/fill` with the envelope on the **same session** (as the `browser` kind runs its frozen step); the outcome reaches the conversation through the usual outcome notification and the `(Aggiornamento: …)` line. For this kind the `summary`, `outcome_title` and `body` are **fixed strings built only from the result enum** («sign-in succeeded on <origin>», «needs a second step», «could not sign in», «blocked: the page is not the expected site»). Item name and username are never in a summary, title, body, push or audit row; the audit row holds an opaque item handle and the item name stays on the phone. The auto-resumed turn keeps the read-only `AUTORESUME_TOOLS` set, so the model continues by reading the page on its next normal turn, never by a tool that carries the secret.
- **Inline approval in the chat.** `can_approve` today is true in the web chat after a real login. For credentials, **phase 1 sets `can_approve:false` on the web** and shows «Approva sul telefono»: the phone is where the key is. A web fulfilment (WebAuthn PRF to unwrap a browser-side vault, plus a browser Bitwarden client) is a later phase and a real cost (§10).
- **Voice pill.** The voice session can say «sign in to X for me» only as a *request*: it creates the same phone card. The pill never carries a secret and the spoken answer says only «waiting for your phone». Voice cannot approve (no `can_approve`).
- **WhatsApp: refuse.** No approval surface, the channel is third-party relayed and cannot carry a biometric proof. The tool answers «open the app to sign in» and creates nothing. Same for auto-resumed turns, schedules and background jobs (the existing «auto is never stronger than trusted» rule).
- **Live view stays.** Anything this design refuses (mismatch, passkeys, unusual forms) falls back to today's flow: the person logs in in the live view and saves the cookies.
- **Phone offline / app closed.** Push (existing machinery, 120 s expiry for ops; credentials use the same order of magnitude, §7). On expiry or delivery failure the request is cancelled (fail-closed) and the model hears «could not reach your phone»; the card offers the live view.

## 5. Origin binding (the part that decides phishing resistance)

The matcher lives in one place per side and is **not** `profiles.site_of`.

1. **What is compared.** The browser-agent reports the *top-level document origin* (scheme, host, port) of its own current page at request time. The phone filters items against it. The agent re-reads the origin immediately before fill and again after opening the envelope; any difference aborts.
2. **Match rule (default).** `https` only; **host-exact** (and port-exact) against the item's saved URIs; registrable-domain matching (base domain) only for an item the person explicitly marked that way in the ERI vault. The registrable domain comes from a **pinned public-suffix-list snapshot**, not string tricks. Bitwarden's «equivalent domains» are never honoured. Items whose only matching URI is starts-with or regex are rejected, for the reason Bitwarden itself gives. Whether base-domain should be the default (Bitwarden's default, convenient for `accounts.` subdomains) is an owner decision.
3. **TLS.** Chromium already runs with `ignore_https_errors=False` behind the egress proxy. We additionally require that the main-frame navigation ended without a certificate error and that the page is not a downgrade (`http`, mixed-content form action).
4. **Lookalike and IDN.** The card shows punycode next to the Unicode form with a mixed-script warning. A homograph host never matches a saved URI because comparison is on the ASCII (punycode) form.
5. **Redirects.** The request records the origin; if the document origin changes between request and fill (any `framenavigated` on the main frame to another registrable domain, JS redirects included), abort with `blocked_origin`. Same-site navigation within the host is allowed only if the host is still the same.
6. **Iframes.** Fill only fields whose frame origin equals the top-level origin; no fill in cross-origin iframes (this also forbids third-party login widgets in v1).
7. **Identifier-first logins.** Many sites show a username page and then a password page on the same origin. Decision: **one envelope per step**, each with its own biometric (the envelope carries a `field` kind: `username`, `password` or `otp`; a step that needs the same item again is a new request, the card says «step 2 of the same sign-in»). The agent never keeps an opened envelope across navigations. Cost: two taps on such sites. The sensitive state of §6 stays active between the two steps. The canary scenarios include an identifier-first fixture.
8. **Form action.** The form being filled must POST to the same origin (a `GET` form would put the password in the URL). Anything else: refuse. Legit cross-origin SSO is a later, explicit exception list.
9. **Mismatch UX.** No silent fallback. The model hears `blocked_origin` (no detail about items); the person sees on the phone «the page is `X`, none of your items match; nothing was sent». They can open the live view and log in by hand.
10. **Hidden-field harvesting.** This is an attack on password managers that fill invisible fields (documented for autofill; I could not fetch the specific papers, e.g. the 2025 DOM-based extension clickjacking research and the AutoSpill study: **cited from memory, unverified**). Our `snapshot.py` has no occlusion test, so the fill gate must itself check: the target is `type=password` (or the username field *immediately preceding it in the same form*), is visible, in the viewport, opacity and size non-zero, and `elementFromPoint` at its centre returns the field itself. Not satisfied: refuse.

## 6. The model never gets the value, and nothing downstream leaks it

**Tool surface.** The model gets exactly one new capability: `credentials_for_page()`, with no URL, no item, no field argument. There is no tool to list or read a vault, and no brain-assist code path that receives plaintext (the relay stores the envelope as bytes). Results are an enum.

**Atomic operation.** Fill, submit and the first observation are one browser-agent operation. No separate «type this» action exists for the model, and the existing refusal to type into password fields stays.

**Redaction cannot rely on `type=password`.** Concrete leak paths and answers:

| Leak path | Mitigation |
|---|---|
| A «show password» toggle flips the field to `type=text`, then `snapshot.py` returns its value | After a fill, the filled elements are registered; snapshots never return their value, whatever the type; CSS masks them for screenshots |
| Screenshots, live view, vision grounding | `/screenshot` toward the model, `/ground` and any API-model hop answer 409 **while any password input in any frame has a non-empty value, whoever filled it** (a DOM check at each call, not a navigation event: single-page apps log in without navigating, and the person may have typed in the live view). Between identifier-first steps the state is also held by the session flag set at fill. Playwright's `mask` option is used on the filled locators for the person's live view. The existing rule «screenshots of pages under a saved login are not sent to an API model» is extended to this state |
| Playwright `pw:api` debug log prints `fill()` arguments | Fill uses a path that does not log arguments (CDP `Input.insertText` after focus) and the debug env is rejected at startup; tracing, HAR and video are not enabled (verify in the code: none found in `browser_agent/*.py` on 2026-11-16) |
| Error messages, exceptions, Python repr | Secrets held in `bytearray`, wrapped in a type whose `repr` is `<redacted>`; exceptions around the fill are re-raised with a fixed message |
| Page echo (a failed login that reflects the username, a URL with `?password=`) | A value scrubber over every string leaving the agent (snapshot text, title, URL, console, network logs): the **HMAC of the secret** is kept in memory and the cleartext values are searched and replaced with `[redacted]` for the life of the session. This is last-line defence, not the primary one |
| Crash dumps | Core dumps disabled in the container (`ulimit -c 0`, no `ptrace`), no `/proc` exposure to other containers; documented residual |
| Failed submit | Clear the filled fields before returning control (the 1Password behaviour, vendor claim) |
| Python strings cannot be zeroed | Use `bytearray` and overwrite; accept the residual that the interpreter and CDP buffers may hold copies for a while |

**Everything after the fill is untrusted.** Page text and screenshots go through `wrap_untrusted` as today; nothing in them can approve, widen scope or re-request a credential in the same turn.

**The measurable bar: a canary test.** In CI, fill a known random canary secret against the fixture site, run a full session (success, failed login, a «show password» toggle, an echoing error page, a `GET` form), and search **every** artefact the model-side could receive or that gets written (snapshots, titles, URLs, screenshots through OCR, the agent and brain-assist logs, error bodies, approval rows, notifications, audit rows) for the canary and its base64/URL-encoded forms. The bar is zero hits. This is the only test that proves invariant 1 rather than asserting it.

## 7. TOTP, 2FA, passkeys, lifetimes, replay, revocation, audit

- **TOTP.** The seed never leaves the phone. At approval the phone computes the current RFC 6238 code and seals **only the code** (30 s validity, so even a captured envelope dies fast). Flow: the password step ends with `needs_2fa`; the agent starts a second request (same card machinery, a fresh biometric) whose envelope is the code. The agent types it into a recognised OTP field with the same origin/visibility gate. The person can also type a code into the phone sheet for email/SMS OTPs: it is sealed the same way. **Email and SMS OTPs never go through the model's mail tools** (a mailbox tool reading a code would put the secret in context).
- **Passkeys: out of scope.** Relaying a WebAuthn assertion breaks origin binding (the assertion is bound to the browser that asked), and cross-device (hybrid) needs Bluetooth proximity to the server, which is absent. Passkey-only sites fall back to the live view. Hardware keys: same.
- **Lifetimes.** Request TTL 120 s (same as ops approvals, SPEC §15.1); biometric required per request (timeout 0, no time window); one envelope per request; ephemeral key destroyed at first open or expiry; the filled session ends with the cookie save or a failure. No reuse across requests, no «allow for the session», no rememberable class.
- **Replay.** Single-use request id (atomic `pending → approved` transition as in §15.2), nonce in the signed blob, expiry in `info`, single-use recipient key, phone signature over `(enc, ct, req_id)`. A copied envelope has no key to open it and no valid binding to another request.
- **Revocation.** Pairing is revocable on both sides: delete the agent identity on the phone or the phone key in the agent (a dashboard action for the owner); biometric enrollment changes already invalidate the Keystore signing key (the person re-arms with the PIN, as `ApprovalAuth` does today). A pending request can be cancelled from the card.
- **Audit row (extend `ops_approvals`/`approvals`).** Who approved (token name, device id), request id, kind `credential`, **site/origin**, the *matched item's non-secret handle* (an opaque id or the item name the person already sees, never the username), decision, result enum, timestamps, whether the phone signature verified. **Never** a value, a length, a hash of a value or an envelope. The existing «reminder push» and dedup rules apply; the request limits (3 pending, 6 per 10 minutes) apply per owner.
- **Cookie profile after success.** Exactly as today: on `logged_in`, the agent offers or performs the cookie save (`profiles.py`), AES-256-GCM; the credential is not stored anywhere on the server. A later session uses the cookie (one `credentials` approval) and only asks for a new hand-off when the cookie has expired.
- **Undo log.** There is nothing to undo or log for the secret; the action-undo-log design is unaffected, except that a login must never be recorded with its parameters.

## 8. Phone side, web side, pairing

### 8.1 Pairing (once), out of band from brain-assist

The phone must pin the agent's identity key and the agent must pin the phone's signing key. brain-assist and the dashboard it serves are exactly the attacker this protects against, so **pairing must not pass through either**: a compromised brain-assist could draw its own QR and its own comparison code on a dashboard page, and «both screens agree» would prove nothing (Bitwarden's protocol v0 documents the same rendezvous weakness and notes a short fingerprint can be brute-forced by a malicious relay). Flow:

1. A one-off command run on the host by the owner (for example `docker exec` of a `browser_agent.pairing` module; the name is illustrative) prints a terminal QR. The QR carries the agent's identity public key and a fresh **32-byte PSK**. brain-assist is not on this path.
2. The phone scans it, creates its Keystore signing key, and sends its public key and the Keystore attestation chain to the agent, **MAC'd with the PSK**. The relay can carry that message but cannot substitute the phone key (a swapped phone key would let it forge envelopes that sign the person into an attacker-controlled account).
3. The agent checks the MAC and the attestation (hardware-backed, biometric-bound, per-use) and pins the key. The PSK is then discarded; pairing tokens expire in 5 minutes and are single use.
4. No short-code comparison fallback (about 20 bits is brute-forceable). If the camera path is impossible, the only alternative is a commit-then-reveal comparison, not planned for phase 1.

### 8.2 Android

> **Superseded by §14.7 and §15 item 4** where it says biometric-class-strong only: the owner chose biometric, device credential, or an app PIN as the last fallback; §14.7 states when the app PIN is hardware-bound.

Signing key: EC P-256, `AUTH_BIOMETRIC_STRONG`, timeout 0 (per use, `CryptoObject`), `setInvalidatedByBiometricEnrollment(true)`, StrongBox preferred, fall back to TEE. Vault (source c): items AES-GCM under a second per-use biometric-bound key (or the same unlock, one prompt). The existing `ApprovalAuth` limit still applies and is repeated in §9: the first approval after a biometric change is PIN-only, and a fingerprint enrolled before the owner's PIN confirmation is trusted. For credentials we require biometric-class-strong only (no PIN-only fallback after the first arming), because a shoulder-surfed PIN plus a stolen phone must not open the vault; the owner may relax this (§11).

### 8.3 iOS

> **Superseded by §14.8 and §16:** iOS is built in parallel (decision 6), not later.

Secure Enclave P-256 key with `privateKeyUsage` + `biometryCurrentSet`, `ThisDeviceOnly` (from general knowledge, unverified: Apple's pages did not load). The iOS app is a later phase; the design is the same.

### 8.4 Web dashboard

> **Superseded by §14.10, §15 item 3 and §16:** web is in scope (WASM core + WebAuthn PRF), not phase 3 at the earliest.

WebAuthn `prf` can derive a key from a passkey so a browser-side vault could unwrap items after a fingerprint or security-key tap, but it needs a browser vault client, authenticator support varies (the `create()` path is rarely supported), and the **dashboard browser** would then hold plaintext, which widens the surface. Phase 3 at the earliest; until then, credentials are phone-only and the web card says «Approva sul telefono».

## 9. Threat model

| # | Attacker | Asset | Mitigation | Residual risk |
|---|---|---|---|---|
| 1 | Injected page / prompt injection steering the model | Secret; choice of site | Tool has no URL/item args; origin from the agent's URL; per-request biometric; model gets an enum only; screenshot shown to the person | Person approves a card for a site they did not intend (they see the origin and the screenshot, but may tap anyway) |
| 2 | Phishing / lookalike / IDN host | Secret filled on a wrong site | Host-exact match, pinned PSL, punycode display, https+TLS, phone filters items by origin | Item with a loose URI (base-domain opt-in) matching an attacker-controlled subdomain on a shared-hosting suffix not in the PSL |
| 3 | Cross-site redirect or iframe trick after approval | Secret sent to another origin | Re-check origin at fill and after open; abort on cross-registrable navigation; top-frame-only fill; same-origin POST required | Same-origin open-redirect/XSS on the legitimate site |
| 4 | Hidden/offscreen form field | Secret harvested without the person's sight | Visibility, size, opacity and `elementFromPoint` gate; field must belong to the visible login form | A page that renders a visible fake form on the right origin (page already compromised) |
| 5 | Compromised **brain-assist** (or its host) | Anything relayed | Blind relay; ephemeral key signed by the agent identity pinned on the phone; phone signature pinned on the agent; no key or vault material in brain-assist | DoS, metadata (which site, when), denial or delay of approvals, a fake card text (the phone shows the signed origin, not the card text) |
| 6 | Compromised **browser-agent** at fill time | The one secret in flight, then the session cookies | Isolated egress proxy, no vault access, single-use key, no standing material | **Not protected.** The process sees the plaintext; the attacker gets that one secret, and can fill-and-exfiltrate to the allowed origin only |
| 7 | The page's own scripts | The filled field | Fill only on a matching https origin; GET forms refused | **Not protected.** Any script on that origin (XSS, third-party widgets) can read the field after input events; same as a human typing it |
| 8 | Stolen **unlocked** phone, or a coerced person | Everything in the vault | Per-use biometric key, StrongBox/TEE, enrollment-change invalidation, per-request origin filter, audit row | **Not protected** while the phone is unlocked and the biometric accepted; a fingerprint enrolled before the owner's PIN confirmation is trusted (documented `ApprovalAuth` limit) |
| 9 | Compromised phone OS / malicious app with accessibility | Plaintext on the phone screen or in app memory | Keystore isolation, screenshots blocked (`FLAG_SECURE`) on the vault screens | **Not protected** against a rooted/compromised device |
| 10 | Replay of an envelope or an approval | Reuse of a past approval | Single-use id, nonce, expiry, single-use recipient key, phone signature | None beyond the in-flight window |
| 11 | Approval fatigue, tap-through | The person approving without reading | Per-use biometric, origin and screenshot on the card, never rememberable, existing limit of 3 pending / 6 per 10 min, no auto, no auto-resume | The human factor; the card should make a mismatch obvious |
| 12 | Leak through logs, traces, screenshots, crash dumps | Secret at rest in the agent's artefacts | §6 table; canary test | Python memory copies; core dumps if the host is misconfigured |
| 13 | Malicious or compromised vault server swapping encrypted fields (source a only) | Item integrity | Per-item cipher keys with authentication; fail on MAC errors | Legacy items without per-item keys may allow field swapping (**unverified**); fixed by the item origin check and by source (c) |
| 14 | Side channel: model asks twice to probe items | Item existence | One card per request, the model never sees the item list or names | Timing of approval answers |

**What this design does not protect against, plainly:** a compromised browser-agent container at the moment of fill; any script on the legitimate site reading the field after fill; a stolen, unlocked or compromised phone; a person tricked into approving a legitimate-looking card; an attacker who already controls the vault. The guarantee covers storage, approval, delivery and filling; it does **not** cover what the page or the model does afterwards (the same boundary 1Password states for its own integration, vendor claim).

## 10. Phases, effort, what to measure

> **Superseded by §16** (owner decisions of 2026-11-16: no manual-copy vault, full Vaultwarden client, all platforms). Kept for the reasoning on measurement and the slice content that does not depend on the item source.

Effort is in working days for one engineer, with review.

| Phase | Content | Days |
|---|---|---|
| 0. Spikes | (i) Bitwarden crypto on Vaultwarden 1.37.1: which account format the owner's account uses (V1 or V2/COSE), can a small Kotlin module decrypt one item; SDK licence check. (ii) Android: signing with a `CryptoObject` key in the existing approval activity. (iii) HPKE library on both sides (Python and Kotlin) round trip, or fall back to X25519 + HKDF + AES-GCM ECIES | 3-4 |
| 1. **Minimal slice** (recommended first) | Source (c) vault on the phone; pairing; agent identity key; `credentials_for_page`; card with signed origin; envelope + phone signature; fill with the §5 gate, atomic submit; the `credential_sensitive` state; value scrubber; canary test; audit row; `can_approve:false` on web; WhatsApp/voice/auto turns refuse. Android only; one test site (the fixture) then one real low-risk site | 8-10 |
| 2. TOTP and the second leg | Phone-computed code, `needs_2fa` flow, OTP typed on the phone, cookie-profile hand-off on success | 3-4 |
| 3. Source (a) | The vault client in the app (reads Vaultwarden directly, biometric-wrapped user key), sync, item filter by URI; only after phase 0 (i) says yes | 7-12 (high variance) |
| 4. iOS | Secure Enclave key, same envelope | 4-6 |
| 5. Web fulfilment | WebAuthn PRF + browser vault client, only if the owner wants it | 8+ |

**What to measure.** Canary-leak count (must be 0 in CI and in a weekly run); approvals requested/approved/denied/expired per site; time from card to `logged_in`; origin-mismatch rate (a rising rate means either phishing or bad item URIs); login success rate; number of pairings and revocations; phone-signature verification failures (must be 0 in normal use); a quarterly manual review of the audit rows. Success criterion for the slice: ten real logins across at least three sites, zero canary hits, median card-to-login under 25 s (the measured median approval answer is 9 s).

## 11. Decisions for the owner

> **Answered on 2026-11-16, see §15.** Items 1, 2, 3, 5, 6 and 7 are settled (7: the SDK may **not** be assumed usable, §14.4). Item 4 (biometric-only or biometric-or-PIN) became: biometric, device credential, or a hardware-bound app PIN where §14.7 allows it.

1. **Source of items in the first slice:** accept a small copy of chosen logins on the phone (option c), or wait for the full Vaultwarden client (a) and its spike. Duplication versus time.
2. **Match strictness:** host-exact by default (recommended), or Bitwarden's base-domain default.
3. **Phone-only for credentials** (web card says «Approva sul telefono»), or invest in the web fulfilment later.
4. **Biometric-only** (recommended) or biometric-or-PIN for credential approvals.
5. **Which sites** are allowed in the first month (a short allowlist) and whether banks and payment sites are excluded outright (recommended: excluded, as `payment` stays separate).
6. **iOS timing**, and whether the shared household (a second person) gets the same: each person pairs their own phone and their own vault; no shared approver.
7. Whether the **Bitwarden Rust SDK** may be used if the licence allows it, or the small module is written in-house.

## 12. Not verified

> **Resolved by the spike (§14):** Bitwarden v2 versus Vaultwarden 1.37.1, the SDK licence, Vaultwarden crypto compatibility. **Still unverified:** the HPKE (or X25519+HKDF+AES-GCM) envelope round trip between Python and the apps (original phase-0 item iii: **not done**; HPKE is still needed for §3.2, it is only not needed for the vault read path), `CryptoObject` signing in the existing approval activity (item ii: **not done**), every real-device behaviour (Android Keystore features and attestation level on the owner's phones, iOS Secure Enclave flow, WebAuthn PRF on real authenticators, desktop OS key stores), Android Autofill/Credential Manager for arbitrary origins, Playwright `fill`/`mask` behaviour, Chromium crash dumps in the agent image.

- Bitwarden V2 account crypto details and Vaultwarden 1.37.1 support; the Rust SDK licence; Apple Keychain and LocalAuthentication specifics (fetch returned titles only); the autofill-attack papers named in §5.10; whether Android Autofill or Credential Manager can serve an arbitrary web origin to a third-party app; HPKE library availability for both ends; behaviour of Playwright's fill and `mask` under the pinned version; whether Chromium crash dumps are enabled in the agent image. No production run of anything here.

## 13. Sources (fetched 2026-11-16)

- Bitwarden security white paper: https://bitwarden.com/help/bitwarden-security-white-paper/
- Bitwarden CLI (`login`, `unlock`, API key, `serve`): https://bitwarden.com/help/cli/
- Bitwarden URI match detection: https://bitwarden.com/help/uri-match-detection/
- Bitwarden Agent Access announcement (vendor, 2026-03; alpha): https://community.bitwarden.com/t/stop-giving-ai-agents-the-keys-to-everything-introducing-the-agent-access-sdk/95244 , repo and protocol: https://github.com/bitwarden/agent-access
- 1Password for Claude (vendor claims): https://1password.com/blog/1password-for-claude , Anthropic support article: https://support.claude.com/en/articles/15936181-get-started-with-1password-for-claude
- 1Password Secure Agentic Autofill with Browserbase (vendor, 2025-10): https://1password.com/blog/closing-the-credential-risk-gap-for-browser-use-ai-agents
- Claude in Chrome safety guidance: https://support.claude.com/en/articles/12902428-use-claude-in-chrome-safely
- Android Keystore: https://developer.android.com/privacy-and-security/keystore
- RFC 9180 (HPKE): https://www.rfc-editor.org/rfc/rfc9180.html
- WebAuthn extensions (`prf`), MDN: https://developer.mozilla.org/en-US/docs/Web/API/Web_Authentication_API/WebAuthn_extensions
- Bitwarden SDK / crypto spec (V2): https://sdk-api-docs.bitwarden.com/src/bitwarden_core/key_management/account_cryptographic_state.rs.html

### What is publicly documented about Claude's own credential sharing

The model the owner saw (1Password for Claude, beta, with Claude in Chrome): Claude requests a credential at a login page, 1Password shows which item is wanted and the person can approve, swap the item or deny with a biometric; approval is scoped to the task; passwords and TOTP codes are filled directly into the page and never enter Claude's context; logins and TOTP only; after fill, 1Password checks that no secret remains exposed on the page and clears fields on a failed submit; Claude can see **which** login was used. The sources say nothing about origin checks or where decryption occurs. Everything here is vendor or Anthropic support text; there is no independent audit in what I found. Our design differs in that the remote browser is on the server, so the delivery leg (§3.2) must be authenticated end to end.

## 14. Phase 0 spike results (2026-11-16)

Method: a **throwaway** `vaultwarden/server:1.37.1` (same image digest as production, **separate container**, own docker network, data on tmpfs, loopback port, synthetic accounts and items), driven by (i) our own code and (ii) the **official `bw` CLI 2026.10.1** as an independent oracle: the oracle created the items, so the ciphertext under test was not written by our code. Everything is reproducible from `assets/credential-handoff-spike/README.md`. Torn down at the end (container, network, TLS shim; the image tag is shared with production and was not removed).

### 14.1 Verdicts

| Question | Verdict | Evidence |
|---|---|---|
| Can our own client log in, get the user key, sync and decrypt login items (name, username, password, TOTP seed, URIs) against Vaultwarden 1.37.1? | **GO** | Python reference and Rust prototype both decrypt items written by `bw`, PBKDF2-600k and Argon2id accounts, per-item keys, Unicode and emoji, TOTP seed, URIs (§14.2) |
| Account encryption v2 (COSE) on this server | **Not produced, not stored, fail closed** | §14.3 |
| (a) Embed the official Bitwarden SDK | **NO-GO** | §14.4 licence |
| (b) Own minimal read-only decrypt in **Rust**, one core for Android, iOS, Tauri, web (WASM) | **GO, recommended** | §14.5 |
| (b') Own Kotlin Multiplatform implementation | **Possible, not recommended; not built or run** (no JDK in the spike environment) | §14.5 |
| (c) Wrap `bw` CLI | **NO-GO as a product** (phones and desktop); **keep as the CI test oracle** | §14.6 |
| Android: biometric / device-credential unlock, StrongBox where present | **GO** (not run on a device) | §14.7 |
| Android: 4-digit app PIN as the fallback | **GO-WITH-CONDITIONS** | §14.7 |
| iOS: biometrics / device passcode via Secure Enclave | **GO** (not run on a device) | §14.8 |
| iOS: a separate 4-digit app PIN with a hardware attempt counter | **NO-GO**, nothing public provides it | §14.8 |
| Desktop (Tauri) | macOS and Windows **GO-WITH-CONDITIONS**; Linux **NO-GO for a hardware claim** | §14.9 |
| Web (WASM core + WebAuthn PRF) | **GO-WITH-CONDITIONS** | §14.10 |

Overall: **GO-WITH-CONDITIONS**. The conditions are in §14.11.

### 14.2 What ran (all against the throwaway 1.37.1)

- **Login and key.** `prelogin` returns KDF type and parameters; `identity/connect/token` with the master-password hash (PBKDF2-SHA256 of the master key, 1 iteration) succeeds; the response carries the user key wrapped as an EncString **type 2** (AES-256-CBC + HMAC-SHA256), which unwraps with the HKDF-stretched master key to 64 bytes (32 enc + 32 mac). Verified with **PBKDF2-600,000** and **Argon2id (t=3, m=64 MiB, p=4)**; for Argon2id the **official `bw` unlocked the account our code registered**, so our derivation matches the reference.
- **Sync and decrypt.** `GET /api/sync` returns ciphers; items created by `bw` carry a **per-item key** (`cipher.key`, type 2, 64 bytes) and every field is type 2. Decrypted correctly: name, username, password (including non-ASCII and emoji), TOTP otpauth URI (our RFC 6238 code equals `bw get totp`; the RFC 6238 appendix B vectors pass), URIs with their match types, and the `uriChecksum` of each URI (SHA-256 of the URI, base64, encrypted under the item key; present on `bw`-made items, absent on items written without it).
- **Negative tests (all pass):** tampered ciphertext, IV or MAC and a wrong password fail on the **MAC check before any decryption**; EncString type 0 (no MAC) is refused; type 7 (COSE) is refused as unsupported; PBKDF2 under 100k iterations is refused; malformed strings fail.
- **API key.** `client_credentials` with the API key returns tokens and the **same wrapped user key**, and `sync` returns ciphertext. Confirmed: **the API key cannot decrypt** (unwrapping fails without the master key). It is a bearer credential for the encrypted blobs only, and it still must not live on the server (invariant 2).
- **Two-factor.** With authenticator 2FA enabled, the password grant is refused (`Two factor required`, provider `0`); the retry with `twoFactorProvider=0` and a fresh code succeeds and returns the wrapped key. The server **rejected the code that had just been used to activate 2FA** (the same time step), so it tracks used codes. So the pairing step needs the master password **and**, if enabled, the current second factor, typed on the phone.
- **Rate limit.** The login endpoint answers 429 after a burst; the pairing UI must not retry in a loop.
- **Compatibility note.** The current `bw` (2026.10.1, built on the Rust SDK) logs a non-fatal error against 1.37.1 (`POST /api/accounts/key-management/user-key-id` returns 404). Login, unlock, create and sync still work. Newer client features can outrun Vaultwarden; our read-only core must therefore **ignore unknown fields and endpoints it does not need**.
- **Item eligibility (row 13 of §9, now measured).** On the same server, two legacy items (no `cipher.key`, fields under the user key) allow a server-side **field swap that decrypts without error** (a password from item B in item A: the MAC is valid under the shared user key). With per-item keys the same swap **fails with a MAC error**. **Measured fix: re-saving a legacy item with the current `bw` (`bw edit`) adds the per-item key** (the item still decrypts). **Rule for hand-off: refuse items without a per-item key**, show a pairing-time count of keyed versus legacy items (metadata only) with a «re-save in your Bitwarden client» hint (whether the web and mobile clients do the same on save is **unverified**; the CLI does), and, when the item has `uriChecksum`, require it to match the decrypted URI. This is a security property of the choice of items, not only of the code.
- **Origin matcher.** Written to the owner's rule (host-exact, `https` only, port-exact, no subdomain widening) and to each URI's own match setting: `Never` never matches; **`StartsWith` and `Regex` make the whole item ineligible**; `Exact` needs the same path; base-domain items are **not** widened. Hosts are normalised with **UTS-46 non-transitional** (as Chromium does), because Python's built-in `idna` codec is IDNA2003 and turns `faß` into `fass` while the browser shows `xn--fa-hia`: a test pins it.

### 14.3 Account encryption v1 versus v2 (precise)

- **Current clients and SDK** (`bitwarden/sdk-internal` main, 2026-11-16): `EncString` type 2 is the legacy AES-256-CBC-HMAC; **type 7 is COSE_Encrypt0**, whose algorithm is carried inside the COSE structure (AES-256-GCM, XAES-256-GCM or XChaCha20-Poly1305 are handled). An account is **V2** when its wrapped private key is type 7 and it also has a signing key, a signed public key and a signed security state (`WrappedAccountCryptographicState::V1 | V2`). New V2 registrations in the web client are behind feature flags (names include `enable-account-encryption-v2-*`).
- **Vaultwarden 1.37.1** (source read at the tag): login and sync return `accountKeys.signatureKeyPair: null` and `securityState: null`; the user and register models store only the wrapped private key and public key; the key-rotation request carries only those two fields; `/api/config` advertises one feature flag (`pm-19148-innovation-archive`), none for V2. **There is no write path for V2 fields.**
- **Measured:** the **current `bw`** unlocked our v1 account, created items and re-saved items (`bw edit`), and every ciphertext it wrote was type 2 with a type-2 per-item key; the server never returned signing material. (Our own registration writes v1 by construction, so it is not evidence; the evidence is the server source plus what `bw` wrote.)
- **Conclusion:** against Vaultwarden 1.37.1 the account is v1 and ciphers are type 2 with per-item keys. This is a statement about the server **as inspected**, not a promise for later versions or for an account some other client upgraded. **Design rule:** the core detects the format at pairing (`accountKeys.signatureKeyPair != null`, a type-7 private key or user key, or a user key that is not 64 bytes) and **fails closed with a clear message**; v2 support (COSE_Encrypt0 + the algorithms above) is an explicit later work item (≈4-6 days, own review), not a hidden assumption. I did not inspect the owner's real account.

### 14.4 Licence of the Bitwarden SDK (read from the repositories on 2026-11-16; **not legal advice, the owner decides**)

- `bitwarden/sdk-internal` is licensed **GPL-3.0 OR the "Bitwarden Software Development Kit License Agreement v2.0"** (Cargo: `GPL-3.0-only OR LicenseRef-Bitwarden-SDK`), your choice, except `bitwarden_license/` which is SDK-licence only. Its README says the password-manager SDK is **not intended for public use**, unsupported and **unstable**. `bitwarden/clients` and the `bw` CLI have the same dual structure (GPL-3.0 or Bitwarden licence).
- **SDK licence route: does not fit.** A "Compatible Application" must connect to "the Bitwarden server products distributed by the Company" (§1.3); §3.3 forbids using the SDK for "software other than Bitwarden (including non-compatible implementations of Bitwarden)", and Vaultwarden is an independent implementation; the grant is non-sublicensable and the app may **not be offered to third parties** (§3.1); redistribution and derivative works are barred (§3.4). A public MIT repository with downloadable APKs is outside it.
- **GPL-3.0 route: legal, but it changes our licence.** Linking the SDK would make the apps' combined work GPL-3.0 when distributed; that is incompatible with an **MIT** repository as a whole and, for iOS, with App Store terms in the usual reading (a known conflict; **unverified here**). It is a decision about relicensing the apps, not a technical detail.
- **Answer:** we **may not assume** we can embed it in the MIT public repo and the shipped Android, iOS and Tauri apps. Default: **do not**. If the owner ever wants it, it needs a legal read and a licence decision first.
- **Clean-room note.** The spike was written from the public algorithm descriptions (Bitwarden contributing docs and security white paper: PBKDF2/Argon2id, HKDF-Expand "enc"/"mac", EncString `type.iv|ct|mac`, per-item key) and checked only by **black-box comparison with the CLI's output**. I read `sdk-internal`'s `EncString` enum comments for the format list only; no code was copied. The spike's own licence is MIT; **a production implementation should keep that provenance rule** (public specification and test vectors, not the SDK source) and record it in the PR.

### 14.5 Own implementation: effort and audit risk

- **Rust prototype** (`rust-decrypt/`, ~70 lines of library code, `cargo test` green): PBKDF2 and Argon2id master key, HKDF stretch, type-2 decrypt with MAC-before-decrypt and constant-time compare, user key and per-item key unwrap, TOTP, zeroizing buffers; built from audited RustCrypto crates (`aes`, `cbc`, `hmac`, `sha2`, `argon2`, `pbkdf2`, `subtle`, `zeroize`), no `unsafe`, no custom primitives. Tests decrypt the `bw`-written fixture (generated, not committed), check Argon2id against the CLI-accepted account, TOTP and URIs, and reject tamper, wrong password, type 0 and type 7. It **cross-compiles** for `aarch64-linux-android`, `aarch64-apple-ios` and `wasm32-unknown-unknown` (**compiled only: not linked, not run on a device or a browser**).
- **Effort for the production core** (read-only: auth, sync parse, decrypt, TOTP, origin match, v2 detection; no write path), for one engineer: core + fixtures + CI oracle ≈ **5 days**; UniFFI Kotlin and Swift glue and a WASM binding ≈ **3 days**; fuzzing the parsers and an independent review ≈ **2 days**. Total ≈ **10 days** for all targets from one code base. A Kotlin Multiplatform version would need three crypto back ends (JCA, CryptoKit or CommonCrypto, WebCrypto, which is async-only) and three test matrices: more surface for the same functions, so not recommended.
- **Audit risk.** The code is small and its primitives are not ours; the risks left are (1) provenance and test-vector coverage (mitigated by the CI oracle: every release is checked against the current `bw` on a throwaway server), (2) format drift in newer servers and clients (§14.3, fail closed), (3) the unlock key handling around the core (§14.7-§14.10), which is where the real risk is. Plan one external review of the core and the unlock layer before the first real login.
- **Why not "decrypt everything and keep it".** The app caches **ciphertext** from sync and decrypts one item per approval; the user key exists in memory only during an approved operation (§14.7).

### 14.6 `bw` CLI

HTTPS-only (needed a self-signed TLS shim for the throwaway), Node runtime, a non-fatal error against 1.37.1, and an unlock model that hands out a long-lived **whole-vault `BW_SESSION`** to whatever process holds it. It does not run on phones, and on the desktop the Rust core in Tauri does the same job without a vault-wide session token and without a second runtime. Verdict: **NO-GO as a product**; it stays as the **independent test oracle** in CI.

### 14.7 Android: what the hardware actually guarantees (sources fetched 2026-11-16)

- **Keystore and StrongBox.** Keys can live in the TEE or in StrongBox (a separate secure element with its own CPU, storage and RNG, from Android 9); `getSecurityLevel()` reports which; StrongBox supports a reduced algorithm set (AES, HMAC-SHA256 with 8-64 byte keys, ECDSA P-256, RSA-2048) ([Android Keystore](https://developer.android.com/privacy-and-security/keystore)). Per-use authentication (`setUserAuthenticationParameters`, timeout 0, `BiometricPrompt` + `CryptoObject`) and invalidation on biometric enrollment are as in §8.2.
- **Device credential throttling.** Gatekeeper throttles consecutive failed verifications and "must refuse to service requests based on a given timeout and a given number of consecutive failed attempts"; the failure counter should be in **secure storage ("highly recommended")**, so that is a recommendation, not a guarantee ([Gatekeeper](https://source.android.com/docs/security/features/authentication/gatekeeper)). Throttling is not a wipe: after N wrong lock-screen entries the device is delayed, not erased, unless a device policy says so.
- **Usage-limited keys: the precise limit.** `KeyGenParameterSpec.Builder.setMaxUsageCount` (API 31) says that some secure hardware "may not support this feature at all, in which case it will be enforced in software", some "only with maxUsageCount = 1", some with larger values; `PackageManager.FEATURE_KEYSTORE_SINGLE_USE_KEY` and `FEATURE_KEYSTORE_LIMITED_USE_KEY` tell which ([API reference](https://developer.android.com/reference/android/security/keystore/KeyGenParameterSpec.Builder)). AOSP's KeyMint `Tag.aidl` for `USAGE_COUNT_LIMIT` is stricter: with count > 1 "it is not expected that any TEE will be able to enforce this feature in the hardware"; with count = 1 some can, and the tag then carries the TEE or StrongBox security level in the key characteristics and in the attestation record, otherwise `SecurityLevel::KEYSTORE` (software) ([Tag.aidl](https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/security/keymint/aidl/android/hardware/security/keymint/Tag.aidl)). **So a hardware counter of 5 is not something an app can count on; a single-use key is.** Unverified on any real device: which of the owner's phones report which feature.
- **Design that makes 4 digits safe (modelled, `pin-model/pin_model.py`, tests pass):** the vault unlock key is wrapped N=5 times, slot i under `w_i = HMAC(K_i, pin ‖ salt)` where `K_i` is a **single-use** Keystore HMAC key (imported at setup **and again after every successful unlock**, when the vault key is in memory anyway, and zeroed immediately; imported so that `w_i` can be computed without spending the key). Each unlock attempt spends one key and evaluates exactly one PIN guess; the Nth failure wipes. A correct PIN re-wraps everything under **fresh** keys and **deletes** the old ones (otherwise a snapshot taken before each legitimate unlock would accumulate spare attempts: the model has a test for exactly that). There is no hash of the PIN anywhere, so **nothing to attack offline**: the stored blobs depend on keys that never leave the secure element. Guess budget per cycle: 5 of 10,000 PINs = **0.05%**, then the app wipes and the person re-pairs from the master password. A rooted attacker can still burn the 5 attempts (denial of service, accepted).
- **What it really guarantees, and when.** Hardware-grade only if (1) `FEATURE_KEYSTORE_SINGLE_USE_KEY` (or limited-use) is present, (2) the key attestation of a **generated** single-use test key shows `USAGE_COUNT_LIMIT` at TEE or StrongBox level, **and** (3) each imported key reports `KeyInfo.getSecurityLevel()` of TEE or StrongBox. **Imported keys cannot be attested** (the attestation challenge exists only on generated keys), so (2) is an inference from the test key; that `KeyProtection.setMaxUsageCount(1)` on an *imported* HMAC key is hardware-enforced is **unverified**. If either fails, the counter is software (the Keystore daemon), a rooted attacker may roll it back, and 4 digits are **not** safe. **Rule: offer the app PIN only when both checks pass; otherwise the fallback is biometric or device credential only.** The app PIN is also the fallback for a phone **without a secure lock screen** (Keystore auth-bound keys need one): that device is explicitly outside the guarantee (threat #8 of §9) and the app says so.
- **Primary path stays biometric / device credential** (per-use `CryptoObject`, Gatekeeper/Weaver throttling), StrongBox when `getSecurityLevel()` reports it.

### 14.8 iOS (Apple pages fetched 2026-11-16; API facts that did not load are marked)

- The Secure Enclave is isolated from the main processor; an app can create **P-256 keys only**, usable for signing and ECDH, **non-exportable**, and cannot import keys ([Apple developer docs](https://developer.apple.com/documentation/security/protecting-keys-with-the-secure-enclave)). Access-control flags include `biometryCurrentSet`, `biometryAny`, `devicePasscode`, `privateKeyUsage`, `userPresence`.
- Escalating delays after wrong passcodes are **enforced by the Secure Enclave**, restart-proof; on devices from fall 2020 a **counter lockbox** in the Secure Storage Component holds the passcode entropy with a maximum attempt value, and exceeding it (10 on iPhone, where configured) erases the passcode-protected data ([Apple Platform Security: passcodes](https://support.apple.com/guide/security/passcodes-and-passwords-sec20230a10d/web), [Secure Enclave](https://support.apple.com/guide/security/the-secure-enclave-sec59b0b31ff/web)). **All of this protects the device passcode and biometrics.**
- **No public API gives an app its own hardware attempt counter.** `SecAccessControlCreateFlags.applicationPassword` is documented only as "an application-provided password for data encryption key generation"; I found **no documented attempt counting or lockout** for it (**unverified; do not rely**). A 4-digit app PIN on iOS would therefore be guarded by a software counter that a jailbroken or compromised device can reset, with the Secure Enclave key usable unthrottled. **Verdict: do not offer a hardware-grade app PIN on iOS.** Use biometrics with the **device passcode** as the fallback (a user-chosen, Secure-Enclave-throttled secret); if the owner wants an app PIN anyway, it is a software PIN, protected from offline attack by an SE key but **not** from on-device brute force on a compromised phone, and must be labelled as such. A device without a passcode cannot hold the vault key at all (refuse).
- Not tested on a device (no iOS toolchain here); the Rust core compiles for `aarch64-apple-ios`.

### 14.9 Desktop (Tauri): not spiked, only reasoned (all unverified)

Same Rust core natively. Unlock key protection per OS: **macOS** Secure Enclave key with biometry or device password through Keychain access control (as §14.8); **Windows** Windows Hello / TPM-backed key (CNG or KeyCredentialManager; TPMs implement dictionary-attack lockout, but the app-level API and its limits were not verified); **Linux** has no common hardware counter: Secret Service is software, TPM2 and FIDO2 `hmac-secret` are possible but not uniform. **Rule:** on Linux the desktop app does not offer a vault unlock by PIN; it uses a FIDO2 key or asks for the master password per session. No `bw` (§14.6).

### 14.10 Web: WebAuthn PRF (tested headless, real authenticators not)

- `prf_probe.py` (browser-agent image, Chromium 156, **virtual authenticator** through CDP, localhost): PRF **enabled at create**, output **32 bytes, deterministic for the same credential and salt, different for a different salt**, and usable as an AES-GCM wrap key (HKDF then wrap and unwrap round-trip). With the virtual authenticator's PRF switched off the extension reports not enabled (so the feature can be detected, and the code must handle it).
- **Real authenticators are not tested.** Platform authenticators, iCloud Keychain, Android credential managers and security keys differ; MDN notes PRF at `create()` is rarely supported (so a second `get()` is needed). A **Pocket ID passkey cannot be reused**: a passkey is bound to its relying party ID, so the ERI web origin needs its **own** credential registered with `prf` (one more enrolment step). **Condition:** an hour of manual testing on the owner's actual browsers and passkey managers before the web phase is committed.
- **No PIN on web.** There is no hardware counter in a browser; the web unlock is a WebAuthn assertion with user verification (the authenticator does the throttling) or nothing. If PRF is unsupported, the web app cannot unlock the vault and keeps the phone-only approval of §4.
- The approval signature on web (§3.2) is a WebAuthn assertion over the request, the web analogue of the Keystore signature. The dashboard browser then holds the decrypted item in memory for the duration of one approval: **a wider surface than the phone**, accepted by the owner's decision 3, and the reason for the web-specific hardening in §16 phase 6.

### 14.11 Conditions for GO

1. Own Rust core, no Bitwarden SDK code (§14.4, §14.5); CI oracle against the current `bw` on a throwaway server.
2. Only items **with a per-item key** (and a matching `uriChecksum` when present) are eligible (§14.2).
3. App PIN on Android only when the single-use feature and the attestation check pass (§14.7); never on iOS or web as a hardware claim.
4. v2 accounts and unknown EncString types **fail closed** (§14.3).
5. Real-device checks, none of which could be done here: Android Keystore behaviour on the owner's phones (feature flags, attestation level, StrongBox presence), iOS Secure Enclave flow, PRF on the real browsers.
6. An independent review of the core and unlock layer before the first real login; banks and payments excluded in the first month (owner decision 5).

## 15. Owner decisions of 2026-11-16 and what they change

1. **No manual-copy "ERI vault" shortcut.** The first slice waits for the complete solution: the apps decrypt items straight from the user's Vaultwarden. §3.3 option (c) and the §10 phase 1 "vault on the phone" are **withdrawn**; option (a) is the plan, implemented as §14.5 (own Rust core), not the SDK.
2. **Exact-host origin matching by default**; per-item opt-in to the registrable domain **later** (the §5 matcher as implemented in the spike; the opt-in must be stored by us, never inferred from Bitwarden's base-domain default, and uses a pinned public-suffix list).
3. **Mobile (Android, iOS), desktop (Tauri) and web** all in scope (§14.7-§14.10).
4. **Unlock** = biometrics, or the device PIN/passcode where available, else a 4-digit app PIN created at setup. **Deviation, for owner acknowledgement:** the decision asked that 4 digits be made safe; §14.7 and §14.8 show that this is achievable **only** on Android with single-use hardware keys, so the app PIN is **refused** on: iOS (no public hardware counter; biometrics + device passcode instead), web and Linux desktop (no counter), and Android phones that lack the single-use feature or whose test key does not attest at TEE/StrongBox level (biometric or device credential only). On those the person without biometrics or a device credential cannot use the feature. This is an engineering limit, not a preference; if the owner prefers a *software* app PIN there (safe against offline attack, not against on-device brute force on a compromised phone), say so and §14.7 changes to a labelled weaker mode.
5. **First-month allowed sites exclude banks and payments** (a deny rule in the origin gate and a deny list of payment domains; the `payment` approval class stays separate).
6. **iOS is built in parallel**: the core and the envelope are shared; the iOS-specific parts are §14.8.

### 15.2 What the approval signature proves in each unlock mode (changes §3.2 and §9)

The §3.2 phone signature is a cryptographic proof only as strong as the way its key is released. The audit row records the **mode**, and the card shows it.

| Mode | Key release | What the server can conclude |
|---|---|---|
| Biometric (Android) | EC P-256 Keystore key, `AUTH_BIOMETRIC_STRONG`, timeout 0, `CryptoObject`, invalidated on enrollment | A strong biometric event happened for this request (as §3.2) |
| Device credential (Android) | Same key with `AUTH_DEVICE_CREDENTIAL` (needs a secure lock screen) | The lock-screen secret was entered for this request; weaker against shoulder-surfing (§8.2) |
| App PIN (Android, single-use chain) | The PIN unwraps the vault key; the signing key is a **non-auth-bound** Keystore key, so the signature proves **possession of the paired phone and of the PIN-unwrapped state, not a biometric or lock-screen event** | Weaker; the card says «PIN» |
| iOS | Secure Enclave key with `biometryCurrentSet` or `devicePasscode`, `privateKeyUsage` | Biometric or device-passcode event (unverified API detail, §14.8) |
| Web | WebAuthn assertion with user verification over the request | The authenticator verified the user; the key is the passkey, not a Keystore key |

The agent decides per site and per risk which modes it accepts (default: biometric and device credential; PIN only for low-risk sites and never for a first use on a site). A phone with no secure lock screen cannot create auth-bound keys at all and falls under threat #8 of §9.

## 16. Revised phase plan (working days, one engineer per track, with review; the code core is shared)

| Phase | Content | Days | Track |
|---|---|---|---|
| 0. Spike | Done (this section) | 4 | - |
| 1. Shared core | Rust crate: auth, sync parse, decrypt, TOTP, origin matcher (§14.2 rules), v2 detection, fuzz targets; conformance CI against `bw` on a throwaway server; UniFFI Kotlin and Swift bindings, WASM binding | 10 | shared |
| 2. Agent side | Identity key, pairing (§8.1), `credentials_for_page`, fill gate, canary test, audit row (the §10 phase 1 items that do not depend on the vault source) | 8-10 | server (parallel with 1) |
| 3. Android | Pair to Vaultwarden on the phone (master password + 2FA typed on the phone, never sent to ERI), sync cache of ciphertext, per-use `CryptoObject` unlock, StrongBox when reported, single-use PIN chain behind the §14.7 checks, envelope signing, eligibility filter, on-device test matrix | 10-12 | Android |
| 4. iOS | Same on Secure Enclave with biometry and device passcode; no hardware PIN; envelope signing | 8-10 | iOS (parallel with 3) |
| 5. Desktop | Tauri on the core; macOS and Windows key protection; Linux without PIN (FIDO2 or master password) | 6-8 | desktop |
| 6. Web | WASM core, own PRF credential, assertion-based approval signature, web-specific hardening of the dashboard (plaintext only in a non-persistent worker, cleared after the approval, strict CSP) | 7-9 | web |
| 7. TOTP and the second leg | Phone-computed code, `needs_2fa` flow, OTP typed on the phone | 3-4 | server + apps |
| 8. v2 account format | COSE_Encrypt0 + XAES-256-GCM / XChaCha20-Poly1305, only when a server we run can produce it | 4-6 | shared, **deferred** |
| 9. Review | External review of the core and the unlock layer; real-device checks of §14.11 item 5 | 3-5 | all |

Critical path to a first real login on one platform: phases 1, 2 and 3 in parallel (about 3 weeks calendar for Android with phases 1 and 2 running alongside), then 9. iOS follows the same core with a one-week offset; web and desktop are independent after phase 1. Success criteria and measurements: §10 unchanged, plus **0 canary hits**, **0 MAC failures in normal use** and the CI oracle green on every release.

Sources added for §14 (fetched 2026-11-16): Bitwarden SDK repository and licences (`bitwarden/sdk-internal`, `LICENSE`, `LICENSE_SDK.txt`, `bitwarden/clients/LICENSE.txt`); Vaultwarden source at tag 1.37.1 (`src/api/identity.rs`, `src/api/core/accounts.rs`, `src/db/models/user.rs`); [Android Keystore](https://developer.android.com/privacy-and-security/keystore); [KeyGenParameterSpec.Builder](https://developer.android.com/reference/android/security/keystore/KeyGenParameterSpec.Builder); [KeyMint Tag.aidl](https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/security/keymint/aidl/android/hardware/security/keymint/Tag.aidl); [Gatekeeper](https://source.android.com/docs/security/features/authentication/gatekeeper); [Apple passcodes](https://support.apple.com/guide/security/passcodes-and-passwords-sec20230a10d/web); [Apple Secure Enclave](https://support.apple.com/guide/security/the-secure-enclave-sec59b0b31ff/web); [Apple: protecting keys with the Secure Enclave](https://developer.apple.com/documentation/security/protecting-keys-with-the-secure-enclave); [WebAuthn extensions (MDN)](https://developer.mozilla.org/en-US/docs/Web/API/Web_Authentication_API/WebAuthn_extensions).
