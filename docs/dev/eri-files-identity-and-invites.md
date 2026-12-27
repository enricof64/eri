# ERI Files: who a person is, and sharing with an answer

**Status: server side built (schema v9). The app side is a separate change.** Decision of the owner (2026-12-22): sharing inside the household is
between ERI people who already have an ERI identity. An invitation stays inside the system: it is an offer in the person's inbox with a push
notification, accepted or declined in the app. There are no codes or QR for family. Sharing with people OUTSIDE (public links, password-protected,
on a separate public domain) is a different service and is not in this page.

## 1. How a person authenticates to ERI Files with their ERI identity

**Decision (owner, 2026-12-23): the long-lived ERI token is never sent to the Files host.** The app exchanges it, at brain-assist, for a
**short-lived Files session token**, and the Files server verifies that offline. Two ways in, as for the other ERI apps:

1. **Reuse the ERI access of the phone**: the shared ERI profile (the one ERI Chat / Task / Note / Brain already share) gives the app its ERI
   token, and the app asks brain-assist `POST /v1/files/session` for a session. If there is no profile, the shared app sign-in of SPEC §94 is
   the fallback (it depends on #216/#217 and is a follow-up).
2. **Paste a token**: an `erif_` token (self-hosted installs with no Second Brain, WebDAV clients, service accounts). Unchanged.

| Credential | Who it is | Lifetime | Where it comes from / how it is checked |
|---|---|---|---|
| session token (`eyJ...`, compact JWS) | the person in `sub`, with the readable `rd` and writable `wr` scopes of the claims, from device `dev` | at most 15 min (`exp - iat <= ERI_FILES_SESSION_MAX_TTL`, 600 s as minted) | brain-assist `POST /v1/files/session`; the Files server checks the Ed25519 signature OFFLINE against the cached JWKS (`/v1/broker/jwks`), by `kid` |
| device token (`erif_...`) | a device that belongs to one person (`device.owner`) | until revoked or its `expires` (30 days for the owner scope, a year otherwise); a row with no expiry is refused, and the server gives it one at start | `eri-files device-add` or `POST /v1/files/devices`; hashed with BLAKE3 in this server; the Basic password of WebDAV clients |
| ERI token (`sbmcp_...`) | the person | long | **legacy path**: verified at eri-brain-api. Off by default as soon as `ERI_FILES_SESSION_JWKS_URL` is set (`ERI_FILES_ACCEPT_ERI_TOKENS=1` re-enables it for a mixed period) |
| identity header of the authenticating proxy | the person | per request | accepted ONLY on the internal listener |

The families are told apart by shape and never tried one as another (`auth.rs`): `erif_` prefix, then `eyJ` with two dots, then the rest.

### 1.1 The session token

Minted by `brain-assist/assist/files_session.py`, header `{alg: EdDSA, typ: eri-files-session+jwt, kid}`, claims
`{iss: second-brain, aud: eri-files, sub, dev, rd, wr, iat, nbf, exp, jti}`, signed with the **broker's key** (the one behind `X-Brain-Identity`).

* **It must not be confusable with the broker identity.** Every registered tool server receives a broker identity signed with the same key, with
  the person as `sub`; if Files accepted "any EdDSA token with a person in `sub`", any tool server could replay it and act as that person in
  Files. Three independent checks prevent it, each with its own test and golden case: the header `typ` is exactly `eri-files-session+jwt`; `aud`
  is exactly the configured audience, a fixed string that is not a URL (so it can never equal a tool server's base URL); and the Files-only claims
  (`dev`, `rd`, `wr`) must be present and well formed.
* `dev` is a hash of the app token (24 hex), never the token. `wr` is what the registry lets the person write: a reader grant never becomes write.
  The owner scope `all` is never in a session (the minter refuses the service credential; the verifier refuses `all` in a claim).
* brain-assist refuses to mint for: a token narrowed to some capabilities or a project (a chat-only token), the service credential, a work-space or
  agent turn, a request with no app token. Rate limit 12/min per person, audit line without secrets.
* The verifier (`session.rs`, reference `packages/brain_core/files_session.py`, golden `shared/authz-golden/files-session.jsonl`) checks, in order:
  shape, `alg`/`typ`, `kid` known, signature, issuer, audience, `exp` (30 s skew), `nbf`/`iat` (30 s skew), lifetime `<= max_ttl` and `exp > iat`,
  claims. Anything else is a 401 and nothing is logged beyond a debug code.
* **JWKS**: fetched lazily from `ERI_FILES_SESSION_JWKS_URL`, cached, refetched when older than an hour or when a token names an unknown `kid`
  (rotation), at most once per `ERI_FILES_SESSION_JWKS_MIN_GAP` (30 s), so unknown key ids are no amplifier at brain-assist. A failed or empty
  answer keeps the keys already known. **Rotation, honestly:** the broker publishes ONE key and has no overlap mechanism today, so rotating it breaks the
  sessions still live (and the broker identities of the tool servers) until they expire, at most one TTL; the Files side copes (a new `kid` is picked up
  after one rate-limited refetch, and a JWKS with several keys works), but publishing old and new keys together is work still to do in brain-assist.
* **My devices.** `GET /v1/files/devices` lists the `erif_` devices of the person. A phone signed in through ERI has no row here: it is revoked in
  ERI (revoke its ERI token: no new sessions, the live one dies within the TTL), and the app's "My devices" screen says so. The owner can deny a
  session device by its `dev` (below); nobody else sees that id.
* **Narrowed tokens.** A token restricted to `capabilities: ["files"]` or to a project is refused by brain-assist for every route, the session route
  included, so it cannot get a session. Once the Files host stops accepting `sbmcp_` it has no way in and needs an `erif_` token: a deliberate change.
* **Revocation, honestly.** Revoking the ERI token stops new sessions at once; a session already out works until its `exp` (at most 15 minutes).
  To cut it sooner the owner denies the device: `POST /v1/files/auth/invalidate {"device": "<dev>"}` (or `{"jti": ...}`), kept in a bounded in-memory
  denylist until the tokens would have expired anyway (a restart forgets it; the longest a forgotten entry matters is the remaining TTL).
  Revoking an `erif_` device is immediate, as before.
* No per-request replay detection: a bearer assertion is used many times in its lifetime, on purpose. `jti` serves the denylist.

The signed actor header of PR #197 (`eri-actorsig`, HMAC, service to service) is a different tool: it is for a service acting on behalf of a person
(an assistant tool "put this file in my folder"), and would be a further family in `auth.rs`. Not built here.

## 2. Sharing with an answer

An **offer** is a row in `share_invite`: "space X (or folder F of space X) to person P with role R, offered by Q". **An offer is not a grant.** It
changes no access query: nothing in the server reads `share_invite` to decide access. Accepting it writes the ordinary `space_member` /
`folder_member` row. That is the whole safety argument: a pending, declined, expired or withdrawn offer cannot leak anything because it is
never consulted by the code that says yes or no to a request.

| Route | Who | What |
|---|---|---|
| `POST /v1/files/{space}/invitations` `{member, role, item?}` | who may change access there (the exact checks of the direct `PUT .../members/{member}` routes) | creates the offer; `item` = a folder's public id, absent = the whole space. 201, or 409 `already_offered` when one is waiting |
| `GET /v1/files/invitations` | anyone | `received` (waiting for YOUR answer) and `sent` (what you offered and how it went; the owner credential sees all) |
| `POST /v1/files/invitations/{id}/accept` and `/decline` | only the person it is for, as themselves | accept claims the offer with one UPDATE (two taps cannot both win), re-checks the inviter's authority when it was a folder admin's, then writes the grant |
| `DELETE /v1/files/invitations/{id}` | who offered it, who manages the space, the owner | withdraws an offer nobody answered; an accepted one is taken back with the member routes |
| `GET /v1/files/devices`, `POST`, `DELETE /{id}` | a person | lists, mints and revokes **their own** devices; a credential with scope `all` sees and revokes all |

Rules: only `Principal::subject == member` answers (a device or token whose subject is `all`, the installation's service credential, and a shared scope such as `family` cannot answer for a person; an offer to a scope listed in `ERI_FILES_IDENTITY_SHARED_SCOPES` is refused); a folder
offer needs `ERI_FILES_FOLDER_SHARING=1`, like the folder routes; an offer expires after 30 days; if the folder or space is gone when the person says
yes the answer is a clean 404 and nothing is granted; one open offer per (space, folder, person); no offer to yourself or to the owner of the space.
The direct `PUT .../members/{member}` routes remain (the owner credential and self-hosted installs use them); the apps use offers.

**Devices and per-person isolation (v9).** Until now `GET /v1/files/devices` listed every device whose scopes you could read, so two people sharing
`family` saw each other's phones, and either could revoke the other's. A device now has an owner (its first scope; old rows were given theirs by the
migration). A person lists and revokes their own; a person mints devices only for themselves (the first scope must be their own, every scope one
they can write, `all` is the owner's); a device can be created read-only (no writable scope, so every write path refuses it, WebDAV included).

## 3. Notification and the deep link

The server announces an offer to the person (and the answer to the inviter) with ONE signed POST to the assistant's internal push endpoint:
`POST <ERI_FILES_NOTIFY_URL>/push-<person>`, body `{title, message, deep_link, category}`, header `X-Hub-Signature-256: sha256=HMAC(secret, body)`,
the same contract as every internal sender. It reuses the per-person routes of the assistant (`PUSH_ROUTES`, one HMAC secret per route); the secrets
are read from the JSON file `ERI_FILES_NOTIFY_SECRETS_FILE` (`{"push-bob": "..."}`) outside the repository. No assistant code changes.
Best effort and never in the way of the answer: if the endpoint is down, or the person has no route, the offer is still in the inbox and the app
shows it the next time it opens.

Deep link: `brain://files/invitations?id=<offer id>` (only the numeric id travels in the link). It lands on the invitations inbox of ERI Files.

## 4. Threat model

| Threat | Answer |
|---|---|
| A pending offer leaks content, or a revoked offer leaves access | An offer is never read by an access check; accept writes the grant, withdraw only closes the row |
| Someone answers for another person | Only `subject == member`; the service credential (scope `all`) has subject `all` and cannot |
| An offer outlives its author's authority | An offer made as the admin of a folder (`basis=folder`) is checked again at accept time: the inviter must still be an admin of that folder or a parent (and hold write for more than read), else it is closed. An offer made as (co-)owner of a space is not tied to a grant: if a person is removed from a group scope in the registry (which Files does not see), their open offers stand until they are withdrawn or expire (30 days); the owner sees and withdraws every offer in `sent` |
| Replay or double accept | One UPDATE `pending -> accepted` with `member` and `expires` in its WHERE; the second tap is a 404 |
| Offering above your own right | The checks of the direct grant routes are reused: only the one who manages the space or the folder, no write you do not hold, a folder admin never changes their own access |
| A person learns about spaces by offers | The inbox shows only offers addressed to them, with the names of the thing offered (that is the point) |
| Guessing an offer id | Ids are small numbers, and every route checks the person; a stranger gets 404 |
| Notification leaks | The push carries the inviter and the name of the space; the folder name is not in the push. Secrets are never logged, the HMAC is the only credential on that call |
| A spoofed notification | The assistant checks the HMAC; an attacker without the route secret cannot send one |
| Someone else's phone shows the notice | Push goes to the devices of the named person only; the accept needs that person's token anyway |
| Device list shows other people's phones | Fixed: owner column; list and revoke are per person |
| Stolen read-only device | It has no writable scope; revoke from the app |
| A token in a log | Offers carry no secrets; audit lines (`offer_created`, `offer_accepted`, `offer_declined`, `offer_withdrawn`, `device_added`, `device_revoked`) carry ids and person names only |

| The long-lived ERI token leaks through the Files host | It never reaches it: the app sends it to brain-assist only, the Files host sees only short-lived assertions (and `sbmcp_` is refused there once sessions are on) |
| A stolen session token | Works for at most the TTL (<= 15 min), only on ERI Files, only for that person's scopes, read-only if that is what it was minted with; deny the device to cut it sooner |
| The Files host is compromised | An attacker reads what the host holds and replays assertions it has seen for minutes; it can mint nothing (it holds no signing key) and learns no ERI credential |
| A tool server replays its broker identity to Files | Refused: wrong `typ`, wrong `aud`, no Files claims (three tests, one golden case) |
| A forged or tampered token | Ed25519 signature over the exact bytes; unknown `kid` is refused after at most one rate-limited JWKS refetch |
| A long-lived "session" | Refused whatever the signer says: `exp - iat` above the server's cap (default 900 s) |
| Key rotation breaks everybody | Both keys are published during the overlap; a new `kid` triggers a refetch; known keys survive a failed fetch |
| Clock skew | 30 s on `exp`, `nbf` and `iat`; the issuer and the Files host share NTP like everything else here |

Not covered: someone who holds the person's ERI token is the person (that is the ERI identity's own problem, solved by revoking the token there).

## 5. Schema impact (loud)

**Schema version 9, one-way**, like v6 and v7: an older build refuses a v9 database. It is additive: `device.owner`, `device.readonly`, the table
`share_invite` and two indexes; old devices get their first scope as owner. **v7 is already taken by the folder-admin work (#190), so this change is
stacked on that chain** (it needs the v7 column to exist) and must merge after it. (v8 is the public-links index, merged before this.) If another branch claims v9 first, renumber the step; the
migration test (`v9_gives_old_devices_...`) builds a v8 database by hand and migrates it.

## 6. What the owner does to share with a family member

1. The person has an ERI identity and the Files app with their ERI profile (nothing to create on the Files side).
2. Configure once, for each person to be notified: a route `push-<person>` in the assistant (`PUSH_ROUTES` with `{"user": "<person>"}` and its HMAC secret, `PUSH_ROUTE_SECRETS_FILE`), the same secret in the Files file `ERI_FILES_NOTIFY_SECRETS_FILE`, and `ERI_FILES_NOTIFY_URL` pointing at the assistant's `/v1/internal/push`.
3. In the Files app: Share on the space or folder, pick the person and the role. The person gets a push and finds it under Invitations: Accept or Decline.
4. To take it back: withdraw while it waits, or remove the member afterwards. Devices: Settings, My devices.

## 6b. Configuration

* brain-assist: `FILES_SESSION_AUDIENCE` (default `eri-files`), `FILES_SESSION_TTL_S` (default 600, clamped 120..900), `FILES_SESSION_PER_MIN`
  (default 12). The signing key and `GET /v1/broker/jwks` already exist (the broker's).
* Files server: `ERI_FILES_SESSION_JWKS_URL` (brain-assist's `/v1/broker/jwks`: the Files host must be able to reach it; it holds public keys
  only), `ERI_FILES_SESSION_AUDIENCE` (same string as brain-assist), `ERI_FILES_SESSION_MAX_TTL` (default 900), `ERI_FILES_SESSION_JWKS_MIN_GAP`
  (default 30). Setting the JWKS URL turns the long-lived ERI token off unless `ERI_FILES_ACCEPT_ERI_TOKENS=1`: **that is a change of production
  behaviour and is the owner's call**; until the URL is set nothing changes.
* **Deploy order:** brain-assist with `POST /v1/files/session` (#242) first; then the apps that exchange (the app PR); only then set
  `ERI_FILES_SESSION_JWKS_URL` on the Files host. Setting it earlier turns `sbmcp_` off and locks out the apps that still send it.

## 7. Tests

`rust/crates/eri-files-core/src/offers.rs` (unit), `db.rs` (the v9 migration), `rust/bins/eri-files-server/tests/session.rs` and `src/session.rs` (sessions: every refusal, the broker identity, a denied device, key rotation, an unreachable issuer, the families kept apart, the golden file replayed), `rust/bins/eri-files-server/tests/offers.rs`: the offer gives nothing
until accepted, only the right person answers, decline, withdraw, duplicates, who may offer what, a folder offer and a folder deleted before the answer,
the signed notification against a local receiver (the HMAC is checked against the RFC 4231 vector in `notify.rs`), per-person devices, read-only
devices, and the golden table `shared/authz-golden/files-offers.jsonl` (principal x route x case), regenerated with `ERI_FILES_GOLDEN_WRITE=1`.

## Who can mint a device (closing SEC-M6 / SEC-L6)

A device credential is minted only by a **person**: an interactive login (identity header) or a short-lived session that carries the explicit `devices`
step-up claim. A device token (`erif_`) and a long-lived ERI token (`sbmcp_`) can never mint another device (`devices_blocked`), so a stolen credential
cannot keep itself alive by creating a successor. A device row with no expiry (written by a build older than v10) is not a permanent credential: the
authentication query refuses it, and `Store::repair_device_expiry` (run at every start, no schema change) gives it the default lifetime of its scope, at
least 30 days from the repair. Tests: `bins/eri-files-server/src/auth.rs` (`a_device_and_an_eri_token_cannot_mint_devices_...`).
