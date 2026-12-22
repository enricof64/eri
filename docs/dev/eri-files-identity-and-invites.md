# ERI Files: who a person is, and sharing with an answer

**Status: server side built (schema v9). The app side is a separate change.** Decision of the owner (2026-12-22): sharing inside the household is
between ERI people who already have an ERI identity. An invitation stays inside the system: it is an offer in the person's inbox with a push
notification, accepted or declined in the app. There are no codes or QR for family. Sharing with people OUTSIDE (public links, password-protected,
on a separate public domain) is a different service and is not in this page.

## 1. How a person authenticates to ERI Files with their ERI identity

Nothing new is needed: it already works that way, and this page only writes it down.

| Credential | Who it is | Where it comes from |
|---|---|---|
| ERI token of the person (`sbmcp_...`, the one the ERI apps hold in their profile) | the person: `Principal::subject` is the verdict's `person` (else `user_scope`) | the Files server asks eri-brain-api to verify the SHA-256 of the token (`/v1/mcp-tokens/verify`), caches the verdict 60 s (a denial 10 s), fails closed |
| identity header of the authenticating reverse proxy | the person (an e-mail mapped to a scope) | accepted ONLY on the internal listener |
| device token (`erif_...`) | a device that belongs to one person (`device.owner`, since v9) | `eri-files device-add` or `POST /v1/files/devices`; WebDAV clients send it as the Basic password |

So the app (the profile it already has) talks to Files under the person's own identity, and that identity is the same string the shares are
written against (people are scopes: `alice`, `bob`). The ERI login of the other apps is the only login.

**Why not the signed actor header (`eri-actorsig`, PR #197) now.** It solves a different problem: a SERVICE vouching for the person it acts for,
service to service. Files does not sit behind another service. It receives the person's own token from the person's own phone and can verify
it directly, which is stronger (no intermediary to trust) and needs no new contract. When a gateway or brain-assist starts calling Files on
behalf of a person (an assistant tool "put this file in my folder"), that call carries the actor signature; the verification belongs in
`auth.rs` next to the two existing paths and yields the same `Principal`. Not built here, deliberately.

**`erif_` tokens stay**, as the path for a self-hosted install with no Second Brain (`ERI_FILES_BRAIN_API` unset), for WebDAV clients (a Mac mount,
a scanner) that cannot use a bearer token, and for service accounts. They are no longer the way a family member gets in.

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

## 6b. Verified identity path, and what is left to the owner to decide

Checked in `packages/brain_core/auth/tokens.py` and `eri-brain-api/app_pairing.py`: the token an app gets from "connect the app" is minted with scope
`@me` and **no `capabilities` list**, so it is not restricted; its verdict carries `person` (the lowercase user id, the same string that owns the
person's spaces and appears in `space_member.member`), which is the `subject` here. A restricted token without `files` (for example a chat-only one)
is refused by Files (`tests/offers.rs`, `family_members_with_their_eri_tokens_...`, against a stand-in for the verifier). **Decision for the owner:**
the app sends the ERI token it already holds directly to Files, instead of exchanging it for a per-device Files token or a signed actor header.
It is simpler and stronger today (the person's own credential is verified at the source), but the ERI token then also travels to the Files host,
so Files is as trusted as the other ERI services. The alternative is a short-lived Files token minted by the assistant after login.

## 7. Tests

`rust/crates/eri-files-core/src/offers.rs` (unit), `db.rs` (the v9 migration), `rust/bins/eri-files-server/tests/offers.rs`: the offer gives nothing
until accepted, only the right person answers, decline, withdraw, duplicates, who may offer what, a folder offer and a folder deleted before the answer,
the signed notification against a local receiver (the HMAC is checked against the RFC 4231 vector in `notify.rs`), per-person devices, read-only
devices, and the golden table `shared/authz-golden/files-offers.jsonl` (principal x route x case), regenerated with `ERI_FILES_GOLDEN_WRITE=1`.
